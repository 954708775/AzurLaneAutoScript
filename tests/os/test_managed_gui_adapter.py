"""Loopback launcher integration with real Uvicorn, explicitly gated workers."""

import fcntl
import hashlib
import json
import os
import selectors
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from module.webui.managed.gui import ADAPTER, REQUIRED, STARTUP_MODULES


class ManagedLaunchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path.cwd()
        self.fixture = tempfile.TemporaryDirectory()
        self.addCleanup(self.fixture.cleanup)
        self.directory = Path(self.fixture.name)
        self.log = (self.directory / 'gui.log').open('w+')
        self.addCleanup(self.log.close)
        self.lock = (self.directory / 'gui.lock').open('a')
        self.addCleanup(self.lock.close)
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.manifest = self.directory / 'manifest.json'
        self.files = {name: hashlib.sha256((self.root / name).read_bytes()).hexdigest()
                      for name in REQUIRED}
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            self.port = probe.getsockname()[1]

    def spawn(self, corrupt=False):
        files = dict(self.files)
        if corrupt:
            files['module/webui/app.py'] = '0' * 64
        self.manifest.write_text(json.dumps({'files': files}))
        arguments = [sys.executable, '-B', ADAPTER, '--manifest', str(self.manifest),
                     '--instance', 'test-instance', '--lock-fd', str(self.lock.fileno()),
                     '--', '--host', '127.0.0.1', '--port', str(self.port), '--run', 'alas']
        proc = subprocess.Popen(arguments, cwd=str(self.root), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=self.log, universal_newlines=True,
                                pass_fds=(self.lock.fileno(),))
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.stdin.close)
        self.addCleanup(self.stop_fixture, proc)
        return proc

    @staticmethod
    def stop_fixture(proc):
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)

    def read(self, proc):
        with selectors.DefaultSelector() as matcher:
            matcher.register(proc.stdout, selectors.EVENT_READ)
            if not matcher.select(timeout=15):
                self.log.seek(0)
                self.fail('timed out waiting for managed GUI\n' + self.log.read())
            line = proc.stdout.readline()
            if not line:
                self.log.seek(0)
                self.fail('managed GUI pipe closed\n' + self.log.read())
            receipt = json.loads(line)
        self.assertEqual((receipt['v'], receipt['instance']), (1, 'test-instance'))
        return receipt

    def call(self, proc, ident, op, **parameters):
        proc.stdin.write(json.dumps(dict(parameters, v=1, id=ident, op=op)) + '\n')
        proc.stdin.flush()
        result = self.read(proc)
        self.assertEqual(result['id'], ident)
        return result

    def test_actual_listener_attestation_and_gated_lifecycle(self):
        proc = self.spawn()
        receipt = self.read(proc)
        self.assertEqual(receipt['type'], 'ready')
        self.assertTrue(receipt['gated'])
        self.assertEqual(receipt['pid'], proc.pid)
        self.assertEqual(receipt['files'], self.files)
        self.assertEqual(receipt['imported'], {name: self.files[name] for name in STARTUP_MODULES})
        with socket.create_connection(('127.0.0.1', self.port), timeout=2):
            pass
        status = self.call(proc, 1, 'status')
        self.assertEqual((status['profile'], status['worker_pid'], status['gated']), (None, None, True))
        self.assertEqual(self.call(proc, 2, 'drain', expected_worker_pid=proc.pid)['type'], 'error')
        self.assertEqual(self.call(proc, 3, 'resume', profile=None)['gated'], False)
        self.assertEqual(self.call(proc, 4, 'shutdown')['type'], 'error')
        status = self.call(proc, 5, 'drain', expected_worker_pid=None)
        self.assertEqual((status['restore_profile'], status['worker_pid'], status['gated']), (None, None, True))
        self.assertEqual(self.call(proc, 6, 'shutdown')['type'], 'ok')
        self.assertEqual(proc.wait(timeout=10), 0)

    def test_gated_supervisor_eof_shuts_down_without_starting_worker(self):
        proc = self.spawn()
        self.assertEqual(self.read(proc)['type'], 'ready')
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=10), 0)

    def test_real_processmanager_with_simulated_game_worker(self):
        if 'ISOLATED_MANAGED_WORKER_STUB' not in (self.root / 'alas.py').read_text():
            self.skipTest('requires isolated no-game worker fixture')
        proc = self.spawn()
        self.assertEqual(self.read(proc)['type'], 'ready')
        restored = self.call(proc, 1, 'resume', profile='alas')
        self.assertEqual(restored['profile'], 'alas')
        self.assertFalse(restored['gated'])
        self.assertNotEqual(restored['worker_pid'], proc.pid)
        self.assertIsInstance(restored['worker_pid'], int)
        stopped = self.call(proc, 2, 'drain', expected_worker_pid=restored['worker_pid'])
        self.assertEqual((stopped['profile'], stopped['worker_pid'], stopped['gated']), ('alas', None, True))
        self.assertEqual(stopped['restore_profile'], 'alas')
        self.assertEqual(self.call(proc, 3, 'shutdown')['restore_profile'], 'alas')
        self.assertEqual(proc.wait(timeout=10), 0)

    def test_open_supervisor_eof_retains_gui(self):
        proc = self.spawn()
        self.assertEqual(self.read(proc)['type'], 'ready')
        self.assertFalse(self.call(proc, 1, 'resume', profile=None)['gated'])
        proc.stdin.close()
        with self.assertRaises(subprocess.TimeoutExpired):
            proc.wait(timeout=0.5)

    def test_wrong_digest_prevents_real_gui_startup(self):
        proc = self.spawn(corrupt=True)
        receipt = self.read(proc)
        self.assertEqual(receipt['type'], 'error')
        self.assertIn('source manifest mismatch', receipt['error'])
        self.assertNotEqual(proc.wait(timeout=10), 0)


if __name__ == '__main__':
    unittest.main()
