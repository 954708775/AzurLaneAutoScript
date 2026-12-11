"""Cooperative, GUI-owned maintenance barrier for the ALAS scheduler."""

import logging
import multiprocessing
import os
import threading
import time


class MaintenanceBlocked(RuntimeError):
    pass


_RUNNING, _REQUESTED, _PARKED, _RETIRING = range(4)
_UNSPECIFIED = object()


class SchedulerMaintenance:
    """One channel per exact child process. Task code never sees this signal."""

    def __init__(self, context=None):
        context = context or multiprocessing.get_context()
        self._state = context.Value('b', _RUNNING, lock=False)
        self._lock = context.Lock()

    def _transition(self, before, after):
        if not self._lock.acquire(timeout=2):
            raise MaintenanceBlocked('scheduler maintenance lock unavailable')
        try:
            if self._state.value not in before:
                return False
            self._state.value = after
            return True
        finally:
            self._lock.release()

    def request(self):
        return self._transition((_RUNNING,), _REQUESTED)

    def cancel(self):
        return self._transition((_REQUESTED, _PARKED), _RUNNING)

    def retire(self):
        return self._transition((_PARKED,), _RETIRING)

    @property
    def parked(self):
        return self._state.value == _PARKED

    def checkpoint(self):
        """Called in the scheduler, after previous work and before dispatch."""
        if self._state.value != _REQUESTED:
            return
        if not self._transition((_REQUESTED,), _PARKED):
            return
        while self._state.value == _PARKED:
            time.sleep(0.1)
        if self._state.value == _RETIRING:
            raise SystemExit(0)


class MaintenanceLease:
    """Block new workers, retire only a parked child, and restore on abort."""

    def __init__(self, owner, expected_server_pid=None, expected_worker_pid=_UNSPECIFIED):
        self.owner = owner
        self.expected_server_pid = expected_server_pid
        self.expected_worker_pid = expected_worker_pid
        self.manager = None
        self.worker = None
        self.channel = None
        self.func = None
        self.event = None
        self.manual = False
        self.retiring = False
        self.ready = False
        self.handed_off = False
        self.suppress = None

    def __enter__(self):
        with self.owner._maintenance_lock:
            if self.owner._maintenance_lease is not None:
                raise MaintenanceBlocked('another GUI maintenance lease is active')
            if self.expected_server_pid is not None and self.expected_server_pid != os.getpid():
                raise MaintenanceBlocked('GUI maintenance request is stale')
            running = self.owner.running_instances()
            if len(running) > 1 or (running and running[0]._recovery_func != 'alas'):
                raise MaintenanceBlocked('another profile or a manual tool is running')
            worker = running[0]._process if running else None
            pid = worker.pid if worker else None
            if self.expected_worker_pid is not _UNSPECIFIED and pid != self.expected_worker_pid:
                raise MaintenanceBlocked('worker maintenance request is stale')
            if worker:
                self.manager = running[0]
                self.worker = worker
                self.channel = self.manager._maintenance_channel
                self.func = self.manager._recovery_func
                self.event = self.manager._worker_update_event
                if self.channel is None or not self.channel.request():
                    raise MaintenanceBlocked('worker has no available maintenance channel')
            self.owner._maintenance_lease = self
        return self

    def mark_manual_stop(self, manager):
        """Called under the owner lock, before the ordinary GUI stop."""
        if manager is self.manager:
            self.manual = True
            if self.handed_off and self.suppress is not None:
                self.suppress()

    def wait(self, timeout=600, exit_timeout=10):
        if self.worker is None:
            self.ready = True
            return
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.owner._maintenance_lock:
                if self.manual:
                    raise MaintenanceBlocked('worker manually stopped during maintenance')
                if self.worker is not self.manager._process or not self.worker.is_alive():
                    raise MaintenanceBlocked('worker changed before acknowledging maintenance')
                if self.channel.parked and self.channel.retire():
                    self.retiring = True
                    break
            time.sleep(0.1)
        if not self.retiring:
            raise MaintenanceBlocked('worker did not reach a scheduler boundary in time')
        self.worker.join(timeout=exit_timeout)
        if self.worker.exitcode != 0:
            raise MaintenanceBlocked('acknowledged worker did not exit cleanly')
        self.ready = True

    def profile_to_restore(self):
        with self.owner._maintenance_lock:
            if not self.ready:
                raise MaintenanceBlocked('maintenance boundary is unverified')
            return self.manager.config_name if self.manager and not self.manual else None

    def handoff(self, publish, suppress=None):
        """Publish the restore profile atomically with respect to manual Stop."""
        with self.owner._maintenance_lock:
            publish(self.profile_to_restore())
            self.suppress = suppress
            self.handed_off = True

    def _restore_and_release(self):
        try:
            if not self.manual and self.worker is self.manager._process:
                self.manager._start(self.func, self.event)
        finally:
            self.owner._maintenance_lease = None

    def _await_delayed_exit(self):
        self.worker.join()
        with self.owner._maintenance_lock:
            try:
                self._restore_and_release()
            except Exception:
                logging.getLogger(__name__).exception('could not restore the retired ALAS worker')

    def __exit__(self, exception_type, exception, traceback):
        with self.owner._maintenance_lock:
            if self.handed_off:
                return
            if self.retiring and self.worker.is_alive() and not self.manual:
                # Let the parked worker finish shutdown. Keep starts fenced
                # until that exact process truly exits, even after a timeout.
                threading.Thread(target=self._await_delayed_exit, daemon=True,
                                 name='alas-maintenance-reaper').start()
                return
            if self.retiring:
                self._restore_and_release()
                return
            try:
                if self.worker and self.worker.is_alive() and not self.manual:
                    self.channel.cancel()
            finally:
                self.owner._maintenance_lease = None
