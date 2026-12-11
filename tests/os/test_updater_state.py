"""Exercise the real updater methods without importing/starting the GUI."""
import ast
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from module.webui.safe_update import UpdateBlocked, update_startup_instances, update_text

SOURCE = Path('module/webui/updater.py').read_text()
tree = ast.parse(SOURCE)
cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Updater')
names = {'run_update', '_start_update', '_block_update', '_wait_update', '_resume_update_instances',
         'schedule_update', 'check_update', 'update', 'managed_updates', 'bind_update_supervisor',
         '_delegate_update', '_require_legacy_update', '_run_update'}
methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in names]
namespace = {'UpdateBlocked': UpdateBlocked, 'UpdatePlan': Mock(), 'logger': Mock(),
             'ProcessManager': Mock(), 'State': SimpleNamespace(restart_event=object()),
             'sys': SimpleNamespace(executable='python'), 'time': Mock(),
             'List': list, 'Generator': object, 'TaskHandler': object, 'get_next_time': lambda _: 0}
# Avoid evaluating the original typing.List[ProcessManager] annotation here.
for method in methods:
    method.returns = None
    for arg in method.args.args: arg.annotation = None
node = ast.ClassDef(name='Updater', bases=[], keywords=[], body=methods, decorator_list=[])
exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), 'real-updater-methods', 'exec'), namespace)
Updater = namespace['Updater']


class UpdaterStateTest(unittest.TestCase):
    def make(self):
        namespace['UpdatePlan'].reset_mock(); namespace['ProcessManager'].reset_mock()
        namespace['UpdatePlan'].return_value.prepare.side_effect = None
        namespace['UpdatePlan'].return_value.prepare.return_value = Mock()
        namespace['time'].time.side_effect = None
        u = Updater(); u.state = 1; u.root_filepath = '/isolated'; u.git = 'git'; u.Branch = 'master'
        u.Repository = 'official'; u.read = Mock(); u.event = Mock(); u._safe_plan = None
        u._update_supervisor = None
        u._wait_update = Mock(return_value=True)
        namespace['ProcessManager'].running_instances.return_value = []
        return u

    def test_failed_preflight_never_stops_workers_or_sets_event(self):
        u = self.make()
        namespace['UpdatePlan'].return_value.prepare.side_effect = UpdateBlocked('overlap')
        self.assertIsNone(u.run_update()); self.assertEqual(u.state, 'blocked')
        u.event.set.assert_not_called(); u._wait_update.assert_not_called()
        namespace['ProcessManager'].running_instances.assert_not_called()

    def test_validated_plan_propagates_real_success(self):
        u = self.make(); namespace['UpdatePlan'].return_value.prepare.side_effect = None
        namespace['UpdatePlan'].return_value.prepare.return_value = Mock()
        self.assertTrue(u.run_update()); u._wait_update.assert_called_once()

    def test_already_current_does_not_stop_or_install(self):
        u = self.make(); namespace['UpdatePlan'].return_value.prepare.side_effect = None
        namespace['UpdatePlan'].return_value.prepare.return_value = None
        self.assertTrue(u.run_update()); self.assertEqual(u.state, 0)
        u.event.set.assert_not_called(); u._wait_update.assert_not_called()

    def test_other_profile_or_manual_tool_blocks_before_stop(self):
        for name, func in [('xnhc', 'alas'), ('alas', 'EventStory')]:
            u = self.make(); namespace['UpdatePlan'].return_value.prepare.return_value = Mock()
            namespace['ProcessManager'].running_instances.return_value = [SimpleNamespace(config_name=name, _recovery_func=func)]
            self.assertIsNone(u.run_update()); u.event.set.assert_not_called()

    def test_update_cannot_call_old_installer_without_plan(self):
        u = self.make()
        with self.assertRaises(UpdateBlocked): u.update()

    def test_timeout_never_force_kills_and_preserves_running_worker(self):
        u = self.make(); worker = SimpleNamespace(alive=True, config_name='alas', _recovery_reason='running', stop=Mock())
        namespace['time'].time.side_effect = [0, 601]
        self.assertIsNone(Updater._wait_update(u, [worker], ['alas\n']))
        worker.stop.assert_not_called(); u.event.clear.assert_called_once()

    def test_user_manual_stop_not_restarted(self):
        u = self.make(); manual = SimpleNamespace(_recovery_reason='manual'); normal = SimpleNamespace(_recovery_reason='running')
        u._resume_update_instances([manual, normal])
        namespace['ProcessManager'].restart_processes.assert_called_once_with([normal], u.event)

    def test_scheduled_update_does_not_call_none_or_blocked_failed(self):
        for result, final in [(None, 'blocked'), (True, 'reload'), (None, 'finish'), (False, 'failed')]:
            u = self.make(); u.schedule_time = '03:50'; u.check_update = Mock()
            def perform(): u.state = final; return result
            u.run_update = perform
            flow = u.schedule_update(); next(flow)
            flow.send(SimpleNamespace(_task=SimpleNamespace(delay=None))); next(flow); flow.close()
            self.assertEqual(u.state, final)

    def test_no_capability_preserves_legacy_check(self):
        u = self.make()
        u.state = 0
        u._check_update = Mock(return_value=1)
        u.check_update()
        u._check_update.assert_called_once()
        self.assertEqual(u.state, 1)

    def test_inactive_capability_refused_before_binding(self):
        u = self.make()
        u.event = None
        supervisor = Mock()
        supervisor.ready.return_value = False
        for unavailable in (object(), supervisor):
            with self.assertRaises(UpdateBlocked):
                u.bind_update_supervisor(unavailable)
        self.assertFalse(u.managed_updates)

    def test_bound_manual_and_scheduled_triggers_never_run_legacy(self):
        u = self.make()
        u.event = None
        u.schedule_time = '03:50'
        u._check_update = Mock()
        supervisor = Mock()
        supervisor.ready.return_value = True
        supervisor.request.return_value = True
        u.bind_update_supervisor(supervisor)
        self.assertTrue(u.check_update())
        self.assertTrue(u.run_update())
        flow = u.schedule_update()
        next(flow)
        flow.send(SimpleNamespace(_task=SimpleNamespace(delay=None)))
        next(flow)
        flow.close()
        self.assertEqual([call[0] for call in supervisor.request.call_args_list],
                         [('webui', 'check'), ('webui', 'apply'), ('webui', 'apply')])
        self.assertEqual(u.state, 'managed_queued')
        u._check_update.assert_not_called()
        namespace['UpdatePlan'].assert_not_called()
        u._wait_update.assert_not_called()
        for writer in (u.update, u._start_update, lambda: u._run_update([], [])):
            with self.assertRaises(UpdateBlocked):
                writer()

    def test_lost_or_busy_capability_does_not_enable_legacy_fallback(self):
        u = self.make()
        u.event = None
        supervisor = Mock()
        supervisor.ready.return_value = True
        supervisor.request.return_value = False
        u.bind_update_supervisor(supervisor)
        self.assertFalse(u.run_update())
        self.assertEqual(u.state, 'managed_busy')
        supervisor.ready.return_value = False
        self.assertIsNone(u.run_update())
        self.assertIsNone(u.check_update())
        self.assertEqual(u.state, 'managed_unavailable')
        self.assertTrue(u.managed_updates)
        supervisor.request.assert_called_once_with('webui', 'apply')
        with self.assertRaises(UpdateBlocked):
            u.bind_update_supervisor(Mock())
        namespace['UpdatePlan'].assert_not_called()

    def test_reload_receipt_overrides_cli_autostart_even_when_empty(self):
        with patch('module.webui.safe_update.Path.exists', return_value=True):
            self.assertEqual(update_startup_instances(['alas']), [])
        with patch('module.webui.safe_update.Path.exists', return_value=False):
            self.assertEqual(update_startup_instances(['alas']), ['alas'])

    def test_blocked_update_ui_is_translated(self):
        for language in ['zh-CN', 'en-US', 'ja-JP', 'zh-TW']:
            self.assertTrue(update_text('blocked', language)); self.assertTrue(update_text('retry', language))
        app = Path('module/webui/app.py').read_text(); ast.parse(app)
        self.assertIn("elif state == 'blocked':", app)


if __name__ == '__main__': unittest.main()
