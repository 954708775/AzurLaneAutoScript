import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from module.ui.ui import UI


class RecoveryCombatWaitTest(unittest.TestCase):
    def receiver(self):
        return SimpleNamespace(device=SimpleNamespace(stuck_record_clear=Mock(), sleep=Mock(), click=Mock()))

    def test_existing_combat_waits_without_clicks_or_new_sortie(self):
        obj = self.receiver()
        with patch('module.ui.ui.time.monotonic', return_value=10), patch('module.combat.combat.Combat.is_combat_executing', return_value=True):
            self.assertTrue(UI.ui_wait_for_existing_combat(obj, 250))
        obj.device.sleep.assert_called_once_with(1)
        obj.device.click.assert_not_called()

    def test_absolute_deadline_cannot_be_extended_by_combat(self):
        obj = self.receiver()
        with patch('module.ui.ui.time.monotonic', return_value=250), patch('module.combat.combat.Combat.is_combat_executing') as detect:
            self.assertFalse(UI.ui_wait_for_existing_combat(obj, 250))
            detect.assert_not_called()
        obj.device.sleep.assert_not_called()

    def test_notification_opt_out_blocks_provider_before_import(self):
        from module.notify import handle_notify
        with patch('pathlib.Path.is_file', return_value=True), patch.dict('sys.modules', {'module.notify.notify': None}):
            self.assertFalse(handle_notify('provider: deliberately-invalid', title='offline test'))

    def test_recovery_state_without_opt_out_still_uses_the_provider(self):
        from module.notify import handle_notify
        provider = SimpleNamespace(handle_notify=Mock(return_value=True))
        with patch('pathlib.Path.exists', return_value=True), patch('pathlib.Path.is_file', return_value=False):
            with patch.dict('sys.modules', {'module.notify.notify': provider}):
                self.assertTrue(handle_notify('example', title='test'))
        provider.handle_notify.assert_called_once_with('example', title='test')

    def test_noncombat_keeps_existing_unknown_page_handling(self):
        obj = self.receiver()
        with patch('module.ui.ui.time.monotonic', return_value=10), patch('module.combat.combat.Combat.is_combat_executing', return_value=False):
            self.assertFalse(UI.ui_wait_for_existing_combat(obj, 250))
        obj.device.sleep.assert_not_called()


if __name__ == '__main__':
    unittest.main()
