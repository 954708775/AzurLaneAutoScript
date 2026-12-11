"""Offline scheduler barrier tests. No GUI or device is launched."""

import multiprocessing
import os
import threading
import time
import unittest

from module.webui.maintenance import MaintenanceBlocked, MaintenanceLease, SchedulerMaintenance


def simulated_worker(channel, started, finish_task, next_task, finish_shutdown):
    started.set()
    if not finish_task.wait(8):
        raise SystemExit(3)
    try:
        channel.checkpoint()
    except SystemExit:
        if not finish_shutdown.wait(8):
            raise SystemExit(4)
        raise
    next_task.set()


class FakeManager:
    config_name = 'original-profile'
    _recovery_func = 'alas'

    def __init__(self, worker, channel):
        self._process = worker
        self._maintenance_channel = channel
        self._worker_update_event = object()
        self.starts = []

    def _start(self, func, event):
        self.starts.append((func, event))


class FakeOwner:
    def __init__(self, managers):
        self.managers = managers
        self._maintenance_lock = threading.RLock()
        self._maintenance_lease = None

    def running_instances(self):
        return [slot for slot in self.managers if slot._process.is_alive()]


class MaintenanceBridgeTests(unittest.TestCase):
    def make_worker(self, delay_shutdown=False):
        channel = SchedulerMaintenance()
        started = multiprocessing.Event()
        finish_task = multiprocessing.Event()
        next_task = multiprocessing.Event()
        finish_shutdown = multiprocessing.Event()
        if not delay_shutdown:
            finish_shutdown.set()
        worker = multiprocessing.Process(target=simulated_worker,
                                         args=(channel, started, finish_task, next_task, finish_shutdown))
        worker.start()
        self.addCleanup(self.stop_worker, worker, finish_task, finish_shutdown)
        self.assertTrue(started.wait(5))
        slot = FakeManager(worker, channel)
        result = FakeOwner([slot]), slot, worker, finish_task, next_task
        return (*result, finish_shutdown) if delay_shutdown else result

    @staticmethod
    def stop_worker(worker, finish_task, finish_shutdown):
        if worker.is_alive():
            finish_task.set()
            finish_shutdown.set()
        worker.join(timeout=1)
        if worker.is_alive():
            worker.terminate()
            worker.join(timeout=5)

    def test_abort_restores_original_profile_and_event_after_clean_retirement(self):
        owner, slot, worker, finish_task, next_task = self.make_worker()
        with MaintenanceLease(owner, expected_server_pid=os.getpid(), expected_worker_pid=worker.pid) as lease:
            self.assertTrue(worker.is_alive())
            finish_task.set()
            lease.wait(timeout=5)
            self.assertEqual(worker.exitcode, 0)
            self.assertFalse(next_task.is_set())
            self.assertEqual(lease.profile_to_restore(), slot.config_name)
        self.assertEqual(slot.starts, [('alas', slot._worker_update_event)])
        self.assertIsNone(owner._maintenance_lease)

    def test_timeout_does_not_stop_worker_or_replay_a_late_request(self):
        owner, slot, worker, finish_task, next_task = self.make_worker()
        with self.assertRaisesRegex(MaintenanceBlocked, 'scheduler boundary'):
            with MaintenanceLease(owner) as lease:
                lease.wait(timeout=0.2)
        self.assertTrue(worker.is_alive())
        finish_task.set()
        self.assertTrue(next_task.wait(5))
        worker.join(timeout=5)
        self.assertEqual(worker.exitcode, 0)
        self.assertEqual(slot.starts, [])

    def test_delayed_exit_preserves_start_gate_and_restores_without_signals(self):
        owner, slot, worker, finish_task, next_task, finish_shutdown = self.make_worker(delay_shutdown=True)
        with self.assertRaisesRegex(MaintenanceBlocked, 'did not exit cleanly'):
            with MaintenanceLease(owner) as lease:
                finish_task.set()
                lease.wait(timeout=5, exit_timeout=0.1)
        self.assertTrue(worker.is_alive())
        self.assertFalse(next_task.is_set())
        self.assertIs(owner._maintenance_lease, lease)
        self.assertEqual(slot.starts, [])
        finish_shutdown.set()
        deadline = time.monotonic() + 5
        while owner._maintenance_lease is not None and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertIsNone(owner._maintenance_lease)
        self.assertEqual(worker.exitcode, 0)
        self.assertEqual(slot.starts, [('alas', slot._worker_update_event)])

    def test_manual_stop_precedes_restore_and_durable_handoff(self):
        owner, slot, _, finish_task, _ = self.make_worker()
        published = []
        with MaintenanceLease(owner) as lease:
            finish_task.set()
            lease.wait(timeout=5)
            with owner._maintenance_lock:
                lease.mark_manual_stop(slot)
            lease.handoff(published.append)
        self.assertEqual(published, [None])
        self.assertEqual(slot.starts, [])
        self.assertIs(owner._maintenance_lease, lease)

    def test_manual_stop_after_publish_suppresses_durable_restore(self):
        owner, slot, _, finish_task, _ = self.make_worker()
        published = []
        with MaintenanceLease(owner) as lease:
            finish_task.set()
            lease.wait(timeout=5)
            lease.handoff(published.append, lambda: published.append(None))
            with owner._maintenance_lock:
                lease.mark_manual_stop(slot)
        self.assertEqual(published, [slot.config_name, None])
        self.assertEqual(slot.starts, [])

    def test_stale_identity_and_second_lease_are_refused(self):
        owner, _, worker, finish_task, next_task = self.make_worker()
        for kwargs, reason in (({'expected_server_pid': os.getpid() + 1}, 'GUI'),
                               ({'expected_worker_pid': worker.pid + 1}, 'worker'),
                               ({'expected_worker_pid': None}, 'worker')):
            with self.assertRaisesRegex(MaintenanceBlocked, reason + ' maintenance request is stale'):
                with MaintenanceLease(owner, **kwargs):
                    self.fail('stale request acquired maintenance')
        with MaintenanceLease(owner):
            with self.assertRaisesRegex(MaintenanceBlocked, 'another GUI'):
                with MaintenanceLease(owner):
                    self.fail('another request acquired maintenance')
        finish_task.set()
        self.assertTrue(next_task.wait(5))

    def test_no_running_worker_stays_stopped(self):
        owner = FakeOwner([])
        with MaintenanceLease(owner, expected_worker_pid=None) as lease:
            lease.wait()
            self.assertIsNone(lease.profile_to_restore())
        self.assertIsNone(owner._maintenance_lease)

    def test_abnormal_exit_does_not_count_as_a_boundary(self):
        owner, slot, worker, _, _ = self.make_worker()
        with self.assertRaisesRegex(MaintenanceBlocked, 'before acknowledging'):
            with MaintenanceLease(owner) as lease:
                worker.terminate()
                worker.join(timeout=5)
                lease.wait(timeout=1)
        self.assertEqual(slot.starts, [])

    def test_manual_tool_is_refused(self):
        owner, slot, _, _, _ = self.make_worker()
        slot._recovery_func = 'OpsiShop'
        with self.assertRaisesRegex(MaintenanceBlocked, 'manual tool'):
            with MaintenanceLease(owner):
                self.fail('manual tool acquired maintenance')


if __name__ == '__main__':
    unittest.main()
