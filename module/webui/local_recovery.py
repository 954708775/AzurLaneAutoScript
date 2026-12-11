"""Opt-in, filesystem-only health/recovery bridge for the local launchd watchdog.

No network endpoint, notifications, credentials or emulator operations live here.
The normal ProcessManager remains the sole owner of starting/stopping its worker.
"""
import json
import os
import threading
import time
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / 'config' / 'local-recovery'


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(path.name + '.tmp-' + str(os.getpid()))
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    os.chmod(str(temporary), 0o600)
    os.replace(str(temporary), str(path))


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def apply_request(manager, request, server_id):
    """Compare identity under the same lock as GUI operations; reject stale requests."""
    with manager._recovery_control_lock:
        if getattr(manager, 'maintenance_active', False):
            return 'rejected'
        worker = manager._process
        pid = worker.pid if worker else None
        if (request.get('server_id') != server_id
                or request.get('worker_pid') != pid
                or request.get('action') != 'restart'
                or not 0 <= time.time() - request.get('created_at', 0) <= 120
                or manager._recovery_reason == 'manual'
                or manager._recovery_func != 'alas'):
            return 'rejected'
        if worker and worker.is_alive():
            manager.stop(reason='recovery')
        manager.start(func='alas')
        return 'started'


def attach(manager):
    if manager.config_name != 'alas':
        return
    policy_path = DIRECTORY / 'policy.json'
    try:
        policy = read_json(policy_path)
        if not policy.get('enabled') or policy.get('root') != str(ROOT):
            return
    except (OSError, ValueError):
        return
    server_id = uuid.uuid4().hex

    def observe():
        acknowledgement = None
        while True:
            try:
                policy = read_json(policy_path)
                if not policy.get('enabled'):
                    return
                request_path = DIRECTORY / 'request-alas.json'
                if request_path.exists():
                    request = read_json(request_path)
                    acknowledgement = {'id': request.get('id'),
                                       'result': apply_request(manager, request, server_id)}
                    request_path.unlink()
                worker = manager._process
                health = {'schema': 1, 'root': str(ROOT), 'profile': 'alas',
                          'server_id': server_id, 'server_pid': os.getpid(),
                          'observed_at': time.time(),
                          'worker_pid': worker.pid if worker else None,
                          'worker_alive': bool(worker and worker.is_alive()),
                          'exitcode': worker.exitcode if worker else None,
                          'reason': manager._recovery_reason,
                          'func': manager._recovery_func,
                          'ack': acknowledgement}
                atomic_json(DIRECTORY / 'health-alas.json', health)
            except Exception:
                # Fail locally; a stale bridge is never authority to kill a worker.
                pass
            time.sleep(5)

    threading.Thread(target=observe, name='alas-local-recovery', daemon=True).start()
