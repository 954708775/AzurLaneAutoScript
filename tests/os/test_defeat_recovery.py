import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from module.combat.assets import BATTLE_STATUS_S, GET_ITEMS_1
from module.combat.combat import Combat, LOCAL_DEFEAT, LOCAL_DEFEAT_CLOSE
from module.combat_ui.assets import PAUSE
from module.ui.ui import UI


class DefeatRecoveryTest(unittest.TestCase):
    @staticmethod
    def scene(*buttons, offset=(0, 0)):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        dx, dy = offset
        for button in buttons:
            button.ensure_template()
            x1, y1, x2, y2 = button.area
            image[y1 + dy:y2 + dy, x1 + dx:x2 + dx] = button.image
        return image

    def receiver(self, image, server='cn'):
        return SimpleNamespace(config=SimpleNamespace(SERVER=server),
                               device=SimpleNamespace(click=Mock()),
                               appear=lambda button, **kw: button.match(image, offset=kw['offset'], similarity=kw['similarity']))

    def test_defeat_overlay_closes_only_with_both_templates(self):
        for offset in ((0, 0), (4, -3), (-2, 4)):
            with self.subTest(offset=offset):
                obj = self.receiver(self.scene(LOCAL_DEFEAT, LOCAL_DEFEAT_CLOSE, offset=offset))
                self.assertTrue(Combat.handle_combat_defeat(obj))
                obj.device.click.assert_called_once_with(LOCAL_DEFEAT_CLOSE)

    def test_reward_screen_never_clicked(self):
        obj = self.receiver(self.scene(GET_ITEMS_1))
        self.assertFalse(Combat.handle_combat_defeat(obj))
        obj.device.click.assert_not_called()

    def test_header_without_close_label_never_clicked(self):
        obj = self.receiver(self.scene(LOCAL_DEFEAT))
        self.assertFalse(Combat.handle_combat_defeat(obj))
        obj.device.click.assert_not_called()

    def test_resume_from_victory_result_only_continues(self):
        image = self.scene(BATTLE_STATUS_S)
        clicks = []

        def detect(button, **kw):
            found = button.match(image, offset=kw['offset'], similarity=kw['similarity'])
            if found:
                clicks.append(button.name)
            return found
        obj = SimpleNamespace(appear_then_click=detect)
        with patch('module.combat.combat.Combat.is_combat_executing', return_value=False):
            self.assertTrue(UI.ui_handle_existing_combat_result(obj))
        self.assertEqual(clicks, ['BATTLE_STATUS_S'])

    def test_unknown_result_never_clicked(self):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        obj = SimpleNamespace(appear_then_click=lambda button, **kw: button.match(image, offset=kw['offset'], similarity=kw['similarity']))
        with patch('module.combat.combat.Combat.is_combat_executing', return_value=False):
            self.assertFalse(UI.ui_handle_existing_combat_result(obj))

    def test_active_battle_cannot_be_clicked_as_a_result(self):
        image = self.scene(PAUSE, BATTLE_STATUS_S)
        obj = SimpleNamespace(config=SimpleNamespace(SERVER='cn'),
                              device=SimpleNamespace(image=image, stuck_record_add=Mock()),
                              appear_then_click=Mock())
        self.assertTrue(Combat.is_combat_executing(obj))
        self.assertFalse(UI.ui_handle_existing_combat_result(obj))
        obj.appear_then_click.assert_not_called()

    def test_other_server_never_clicked(self):
        obj = self.receiver(self.scene(LOCAL_DEFEAT, LOCAL_DEFEAT_CLOSE), server='en')
        self.assertFalse(Combat.handle_combat_defeat(obj))
        obj.device.click.assert_not_called()


if __name__ == '__main__':
    unittest.main()
