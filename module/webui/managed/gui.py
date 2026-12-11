"""Owned GUI entry. Stdout is reserved for authenticated launcher receipts."""

import argparse
import fcntl
import hashlib
import importlib.abc
import importlib.util
import json
import multiprocessing
import os
import re
import sys
import threading
from pathlib import Path


ADAPTER = 'module/webui/managed/gui.py'
RECONNECT_SOURCES = {'module/webui/managed/control.py', 'module/webui/managed/reconnect.py'}
REQUIRED = {
    'gui.py', 'alas.py', ADAPTER, 'module/webui/app.py',
    'module/webui/process_manager.py', 'module/webui/maintenance.py',
    'module/webui/updater.py', 'module/webui/local_recovery.py',
}
STARTUP_MODULES = REQUIRED - {ADAPTER, 'alas.py'}
DIGEST = re.compile(r'[0-9a-f]{64}\Z')
PROFILE = re.compile(r'[a-zA-Z0-9_-]{1,64}\Z')
LIMIT = 65536


class RuntimeBlocked(RuntimeError):
    pass


def source_digest(path):
    if path.is_symlink() or not path.is_file():
        raise RuntimeBlocked('manifest path is not a regular file')
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PinnedSource(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Compile the actual checked bytes for managed Python modules."""

    def __init__(self, root, files):
        if not isinstance(files, dict) or not REQUIRED.issubset(files):
            raise RuntimeBlocked('incomplete source manifest')
        self.root = root
        self.files = files
        self.imported = {}
        self.modules = {}
        for name, digest in files.items():
            relative = Path(name)
            path = root / relative
            if (not isinstance(digest, str) or not DIGEST.fullmatch(digest)
                    or relative.is_absolute() or relative.as_posix() != name
                    or '..' in relative.parts or path.resolve() != path
                    or source_digest(path) != digest):
                raise RuntimeBlocked('source manifest mismatch: ' + name)
            if relative.suffix == '.py' and name != ADAPTER:
                module = '.'.join(relative.with_suffix('').parts)
                if relative.name == '__init__.py':
                    module = module.rsplit('.', 1)[0]
                if module in self.modules:
                    raise RuntimeBlocked('ambiguous source manifest module')
                self.modules[module] = name

    def find_spec(self, fullname, path=None, target=None):
        source = self.modules.get(fullname)
        if source is None:
            return None
        filename = self.root / source
        locations = [str(filename.parent)] if filename.name == '__init__.py' else None
        return importlib.util.spec_from_file_location(
            fullname, str(filename), loader=self, submodule_search_locations=locations)

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        name = self.modules[module.__name__]
        path = self.root / name
        if path.resolve() != path or path.is_symlink() or not path.is_file():
            raise RuntimeBlocked('import path changed: ' + name)
        source = path.read_bytes()
        actual = hashlib.sha256(source).hexdigest()
        if actual != self.files[name]:
            raise RuntimeBlocked('import source changed: ' + name)
        exec(compile(source, str(path), 'exec', dont_inherit=True), module.__dict__)
        self.imported[name] = actual

    def assert_startup(self):
        missing = STARTUP_MODULES - set(self.imported)
        if missing:
            raise RuntimeBlocked('startup modules bypassed digest validation: ' + ', '.join(sorted(missing)))


class Pipe:
    def __init__(self, writer, instance):
        self.writer = writer
        self.instance = instance
        self.lock = threading.Lock()
        self.connected = True
        self.claimed = True

    def send(self, kind, **fields):
        with self.lock:
            if not self.connected:
                return False
            try:
                message = dict(fields, v=1, instance=self.instance, type=kind)
                self.writer.write(json.dumps(message, separators=(',', ':')) + '\n')
                self.writer.flush()
                return True
            except (OSError, ValueError):
                self.connected = False
                return False

    def attach(self, writer, loaded):
        with self.lock:
            if self.claimed:
                return False
            self.writer = writer
            self.connected = self.claimed = True
        if self.send('attached', **loaded):
            return True
        self.detach()
        return False

    def detach(self):
        with self.lock:
            self.connected = self.claimed = False

    def ready(self):
        return self.connected

    def request(self, origin, purpose):
        if origin == 'webui' and purpose in ('check', 'apply'):
            return self.send('request', origin=origin, purpose=purpose)
        return False


class WorkerGate:
    def __init__(self, owner, source, wire, update_event, stop_marker):
        self.owner = owner
        self.source = source
        self.wire = wire
        self.update_event = update_event
        self.stop_marker = stop_marker
        self.restore_profile = None
        self.lease = owner.begin_maintenance(expected_worker_pid=None)
        self.lease.__enter__()
        self.lease.wait()

    def snapshot(self):
        with self.owner._maintenance_lock:
            running = self.owner.running_instances()
            if len(running) > 1 or (running and running[0]._recovery_func != 'alas'):
                raise RuntimeBlocked('an unrelated worker is active')
            slot = running[0] if running else None
            return {
                'profile': slot.config_name if slot else None,
                'worker_pid': slot._process.pid if slot else None,
                'gated': self.owner._maintenance_lease is not None,
                'restore_profile': self.restore_profile,
            }

    def drain(self, expected_worker_pid):
        current = self.snapshot()
        if (expected_worker_pid is not None and type(expected_worker_pid) is not int
                or expected_worker_pid != current['worker_pid']):
            raise RuntimeBlocked('drain worker identity changed')
        if self.lease is not None:
            return dict(self.snapshot(), profile=self.restore_profile)
        lease = self.owner.begin_maintenance(expected_server_pid=os.getpid(),
                                             expected_worker_pid=current['worker_pid'])

        def publish(profile):
            self.restore_profile = profile

        def suppress():
            profile = self.restore_profile
            self.restore_profile = None
            with self.stop_marker.open('a') as recorded:
                os.fsync(recorded.fileno())
            directory = os.open(str(self.stop_marker.parent), os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
            self.wire.send('manual_stop', profile=profile)

        with lease:
            lease.wait()
            lease.handoff(publish, suppress)
            self.lease = lease
        return dict(self.snapshot(), profile=self.restore_profile)

    def resume(self, profile):
        if profile is not None and (not isinstance(profile, str) or not PROFILE.fullmatch(profile)):
            raise RuntimeBlocked('invalid restore profile')
        with self.owner._maintenance_lock:
            if self.lease is None:
                current = self.snapshot()
                if current['profile'] == profile and not current['gated']:
                    return current
                raise RuntimeBlocked('resume requires a gated GUI')
            if self.lease is not self.owner._maintenance_lease:
                raise RuntimeBlocked('GUI worker gate changed')
            if self.lease.manual and profile is not None:
                raise RuntimeBlocked('profile was manually stopped while gated')
            self.source.assert_startup()
            stored = self.source.root / 'config' / (profile + '.json') if profile else None
            if stored and (stored.is_symlink() or not stored.is_file()):
                raise RuntimeBlocked('restore profile is unavailable')
            self.owner._maintenance_lease = None
            try:
                if profile:
                    self.owner.get_manager(profile).start('alas', self.update_event())
            except Exception:
                self.owner._maintenance_lease = self.lease
                raise
            self.lease = None
            self.restore_profile = None
            return self.snapshot()

    def may_shutdown(self):
        with self.owner._maintenance_lock:
            return self.lease is not None and not self.owner.running_instances()


def command_loop(reader, wire, gate, server, retain=False):
    seen = set()
    try:
        for line in iter(lambda: reader.readline(LIMIT + 1), ''):
            ident = None
            try:
                if len(line) > LIMIT or not line.endswith('\n'):
                    break
                command = json.loads(line)
                if isinstance(command, dict):
                    ident = command.get('id')
                if (not isinstance(command, dict) or command.get('v') != 1
                        or not isinstance(ident, (int, str)) or type(ident) is bool
                        or command.get('instance', wire.instance) != wire.instance or ident in seen):
                    raise RuntimeBlocked('invalid or repeated command envelope')
                seen.add(ident)
                op = command.get('op')
                if op == 'status':
                    result = gate.snapshot()
                elif op == 'resume' and 'profile' in command:
                    result = gate.resume(command['profile'])
                elif op == 'drain' and 'expected_worker_pid' in command:
                    result = gate.drain(command['expected_worker_pid'])
                elif op == 'shutdown':
                    with gate.owner._maintenance_lock:
                        if not gate.may_shutdown():
                            raise RuntimeBlocked('GUI workers are not gated')
                        wire.send('ok', id=ident, **gate.snapshot())
                        server.should_exit = True
                    return
                else:
                    raise RuntimeBlocked('unsupported command or GUI workers are not gated')
                wire.send('ok', id=ident, **result)
            except Exception as error:
                # Do not emit tracebacks or arbitrary runtime paths on the pipe.
                detail = str(error) if isinstance(error, RuntimeBlocked) else type(error).__name__
                wire.send('error', id=ident, error=detail)
    finally:
        wire.detach()
        if not retain and gate.may_shutdown():
            server.should_exit = True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--instance', required=True)
    parser.add_argument('--lock-fd', type=int, required=True)
    parser.add_argument('--control', type=Path)
    parser.add_argument('gui_args', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not PROFILE.fullmatch(args.instance) or args.lock_fd < 3:
        raise RuntimeBlocked('invalid launcher identity')

    # Keep the inherited open file description for the entire GUI lifespan.
    # Child worker/manager forks must not own the GUI lock or protocol pipe.
    fcntl.flock(args.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    os.set_inheritable(args.lock_fd, False)
    writer = os.fdopen(os.dup(sys.stdout.fileno()), 'w', encoding='utf-8', buffering=1)
    protocol_fd = writer.fileno()
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())

    reconnect = None

    def close_supervisor_fds():
        os.close(args.lock_fd)
        os.close(protocol_fd)
        if reconnect is not None:
            reconnect.close_fork()

    os.register_at_fork(after_in_child=close_supervisor_fds)
    wire = Pipe(writer, args.instance)
    try:
        if multiprocessing.get_start_method() != 'fork':
            raise RuntimeBlocked('managed GUI requires a verified fork-mode ALAS runtime')
        root = Path.cwd().resolve()
        if Path(__file__).resolve() != root / ADAPTER:
            raise RuntimeBlocked('managed entry is not from this ALAS checkout')
        source = PinnedSource(root, json.loads(args.manifest.read_text())['files'])
        if set(source.modules) & set(sys.modules):
            raise RuntimeBlocked('managed modules were imported before attestation')
        sys.path.insert(0, str(root))
        sys.meta_path.insert(0, source)

        import uvicorn
        from gui import server_config
        from module.webui import local_recovery
        from module.webui.app import app, updater
        from module.webui.process_manager import ProcessManager

        source.assert_startup()
        if args.control is not None:
            if not RECONNECT_SOURCES.issubset(source.files):
                raise RuntimeBlocked('reconnect sources are missing from the manifest')
            from module.webui.managed.reconnect import Reconnect
            if not RECONNECT_SOURCES.issubset(source.imported):
                raise RuntimeBlocked('reconnect imports bypassed digest validation')
            reconnect = Reconnect(args.control, args.instance)
        stop_marker = Path(args.manifest).parent / ('stop-' + args.instance)
        gate = WorkerGate(ProcessManager, source, wire, lambda: updater.event, stop_marker)
        gui_args = args.gui_args[1:] if args.gui_args[:1] == ['--'] else args.gui_args
        sys.argv = [str(root / 'gui.py')] + gui_args

        class ManagedServer(uvicorn.Server):
            async def startup(self, sockets=None):
                await super().startup(sockets)
                if not self.started:
                    return
                source.assert_startup()
                if not updater.managed_updates or not gate.may_shutdown():
                    raise RuntimeBlocked('managed application started without worker fencing')
                loaded = dict(pid=os.getpid(), files=source.files, imported=dict(source.imported))
                if reconnect is not None:
                    reconnect.publish()
                    threading.Thread(target=reconnect.serve, args=(wire, gate, self, loaded, command_loop),
                                     daemon=True, name='alas-supervisor-reconnect').start()
                if wire.send('ready', **loaded, gated=True):
                    threading.Thread(target=command_loop, args=(sys.stdin, wire, gate, self, reconnect is not None),
                                     daemon=True, name='alas-supervisor-pipe').start()
                else:
                    wire.detach()
                    if reconnect is None:
                        self.should_exit = True

        ManagedServer(server_config(lambda: app(update_supervisor=wire))).run()
    except Exception as error:
        detail = str(error) if isinstance(error, RuntimeBlocked) else type(error).__name__
        wire.send('error', id=None, error=detail)
        raise
    finally:
        if reconnect is not None:
            reconnect.close()


if __name__ == '__main__':
    main()
