import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from module.reward.reward import MISSION_SUBMIT_HEADER, MISSION_TEMPURA_LABEL, Reward
from module.reward.assets import MISSION_EMPTY, MISSION_MULTI


class RewardBulkBugTest(unittest.TestCase):
    def receiver(self):
        obj = Reward.__new__(Reward)
        obj.config = SimpleNamespace(SERVER='cn', config_name='alas')
        obj.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8),
                                     click=Mock(), stuck_record_clear=Mock(), click_record_clear=Mock())
        obj._mission_claim_guard = SimpleNamespace(bulk_disabled=Mock(return_value=False),
                                                   blocked=Mock(return_value=False),
                                                   defer=Mock(), block_bulk=Mock())
        obj.loop = Mock(return_value=iter([None]))
        obj.ui_page_appear = Mock(return_value=False)
        obj._reward_submission_kind = Mock(return_value=None)
        obj._reward_abort_claim = Mock(side_effect=lambda scope, reason: reason)
        obj.appear_then_click = Mock(return_value=False)
        obj.handle_mission_popup_ack = Mock(return_value=False)
        obj.handle_vote_popup = Mock(return_value=False)
        obj.handle_story_skip = Mock(return_value=False)
        obj.handle_popup_confirm = Mock(return_value=False)
        return obj

    def test_tempura_submission_is_cancelled_before_generic_confirm(self):
        obj = self.receiver(); obj._reward_submission_kind.return_value = 'inventory_blocked'
        self.assertEqual(obj._reward_mission_claim_receive(), 'inventory_blocked')
        obj._reward_abort_claim.assert_called_once()
        obj.handle_popup_confirm.assert_not_called()
        obj._mission_claim_guard.block_bulk.assert_called_once()

    def test_normal_items_then_completed_list_still_collects(self):
        obj = self.receiver(); obj.loop.return_value = iter([None, None])
        obj.ui_page_appear.side_effect = [False, True]
        obj._reward_get_state = Mock(return_value=MISSION_EMPTY)
        obj.appear_then_click.return_value = True
        self.assertEqual(obj._reward_mission_claim_receive(), MISSION_EMPTY)
        obj._reward_abort_claim.assert_not_called()

    def test_normal_confirmation_is_not_blanket_blocked(self):
        obj = self.receiver(); obj.loop.return_value = iter([None, None])
        obj.ui_page_appear.side_effect = [False, True]
        obj._reward_get_state = Mock(return_value=MISSION_EMPTY)
        obj.handle_popup_confirm.return_value = True
        self.assertEqual(obj._reward_mission_claim_receive(), MISSION_EMPTY)
        obj.handle_popup_confirm.assert_called_once_with('MISSION_REWARD')
        obj._reward_abort_claim.assert_not_called()

    def test_unknown_popup_exits_subtask_instead_of_looping(self):
        obj = self.receiver()
        self.assertEqual(obj._reward_mission_claim_receive(), 'unknown_popup')
        obj._reward_abort_claim.assert_called_once()

    def test_two_identical_confirmation_attempts_do_not_become_fifteen(self):
        obj = self.receiver(); obj.loop.return_value = iter([None] * 20)
        obj.handle_popup_confirm.return_value = True
        self.assertEqual(obj._reward_mission_claim_receive(), 'no_progress')
        self.assertEqual(obj.handle_popup_confirm.call_count, 2)

    def test_known_bulk_day_uses_daily_single_claims_and_keeps_weekly(self):
        obj = self.receiver(); obj._mission_claim_guard.bulk_disabled.return_value = True
        obj.reward_side_navbar_ensure = Mock()
        obj._reward_mission_collect = Mock(return_value=MISSION_EMPTY)
        self.assertEqual(obj._reward_mission_all(), MISSION_EMPTY)
        obj.reward_side_navbar_ensure.assert_called_once_with(upper=4)
        obj._reward_mission_collect.assert_called_once_with(scope='daily', single=True)

    def test_normal_empty_mission_list_completes_without_deferral(self):
        obj = self.receiver(); obj._reward_wait_mission_list = Mock(return_value=MISSION_EMPTY)
        self.assertEqual(obj._reward_mission_collect(), MISSION_EMPTY)
        obj._mission_claim_guard.defer.assert_not_called()

    def test_known_bug_after_bulk_attempt_falls_back_without_repeating_bulk(self):
        obj = self.receiver(); obj.reward_side_navbar_ensure = Mock()
        obj._reward_mission_collect = Mock(side_effect=['inventory_blocked', MISSION_EMPTY])
        self.assertEqual(obj._reward_mission_all(), MISSION_EMPTY)
        self.assertEqual([call[1]['upper'] for call in obj.reward_side_navbar_ensure.call_args_list], [1, 4])
        obj._reward_mission_collect.assert_any_call(scope='daily', single=True)

    def test_single_claim_mode_never_presses_collect_all_when_no_individual_button(self):
        from unittest.mock import patch
        obj = self.receiver(); obj.match_template_color = Mock(return_value=False)
        timer = Mock(); timer.reached.return_value = True
        with patch('module.reward.reward.Timer', return_value=timer):
            self.assertFalse(obj._reward_mission_claim_click(single=True))
        obj.appear_then_click.assert_not_called(); obj.device.click.assert_not_called()

    def test_inventory_submission_popup_cancels_and_never_submits(self):
        from module.handler.info_handler import InfoHandler
        from module.handler.assets import POPUP_CANCEL, POPUP_CONFIRM
        obj = self.receiver()
        for button in (MISSION_SUBMIT_HEADER, MISSION_TEMPURA_LABEL, POPUP_CANCEL, POPUP_CONFIRM):
            button.ensure_template()
            x1, y1, x2, y2 = button.area
            obj.device.image[y1:y2, x1:x2] = button.image
        obj.loop.return_value = iter([None, None])
        obj.appear = lambda button, **kw: button.match(obj.device.image, offset=kw.get('offset', (5, 5)), similarity=kw.get('similarity', .85))
        obj._reward_submission_kind = lambda: Reward._reward_submission_kind(obj)
        self.assertEqual(obj._reward_submission_kind(), 'inventory_blocked')
        obj.handle_popup_cancel = lambda *a, **kw: InfoHandler.handle_popup_cancel(obj, *a, **kw)
        obj.ui_page_appear.return_value = True
        obj.device.click.side_effect = lambda _: setattr(obj.device, 'image', np.zeros((720, 1280, 3), dtype=np.uint8))
        self.assertEqual(Reward._reward_abort_claim(obj, 'all', 'inventory_blocked'), 'inventory_blocked')
        obj.device.click.assert_called_once_with(POPUP_CANCEL)
        obj.handle_popup_confirm.assert_not_called()

    def test_other_submission_is_deferred_not_auto_confirmed_or_called_tempura_bug(self):
        obj = self.receiver(); obj._reward_submission_kind.return_value = 'unknown_submission'
        self.assertEqual(obj._reward_mission_claim_receive(), 'unknown_submission')
        obj.handle_popup_confirm.assert_not_called(); obj._mission_claim_guard.block_bulk.assert_not_called()

    def test_unchanged_list_stops_before_twenty_bulk_rounds(self):
        obj = self.receiver(); obj._reward_wait_mission_list = Mock(return_value=MISSION_MULTI)
        obj.interval_clear = Mock(); obj._reward_mission_claim_click = Mock(return_value=True)
        obj._reward_mission_claim_receive = Mock(return_value=MISSION_MULTI)
        self.assertEqual(obj._reward_mission_collect(), 'no_progress')
        self.assertEqual(obj._reward_mission_claim_click.call_count, 3)

    def test_corrupt_guard_only_suspends_claiming_without_destroying_evidence(self):
        from module.reward.claim_guard import MissionClaimGuard
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'guard.json'; path.write_text('{broken')
            guard = MissionClaimGuard(path=path)
            self.assertTrue(guard.bulk_disabled()); self.assertTrue(guard.blocked('daily'))
            guard.block_bulk('test'); guard.defer('daily', 'test')
            self.assertEqual(path.read_text(), '{broken')

    def test_weekly_rewards_continue_with_single_claims_on_bug_day(self):
        obj = self.receiver(); obj._mission_claim_guard.bulk_disabled.return_value = True
        obj.image_color_count = Mock(return_value=True)
        obj.reward_side_navbar_ensure = Mock(); obj._reward_mission_collect = Mock(return_value=MISSION_EMPTY)
        self.assertEqual(obj._reward_mission_weekly(), MISSION_EMPTY)
        obj.reward_side_navbar_ensure.assert_called_once_with(upper=5)
        obj._reward_mission_collect.assert_called_once_with(scope='weekly', single=True)

    def test_passive_oil_coin_exp_and_normal_scheduler_delay_are_retained(self):
        obj = self.receiver()
        obj.config.Reward_CollectOil = obj.config.Reward_CollectCoin = obj.config.Reward_CollectExp = True
        obj.config.Reward_CollectMission = obj.config.Reward_CollectWeeklyMission = True
        obj.config.task_delay = Mock(); obj.ui_ensure = Mock(); obj.ui_goto = Mock()
        obj.reward_receive = Mock(); obj.reward_mission = Mock(return_value=False)
        obj.run()
        obj.reward_receive.assert_called_once_with(oil=True, coin=True, exp=True)
        obj.config.task_delay.assert_called_once_with(success=True)

    def test_guard_is_persistent_same_day_and_resets_next_day(self):
        from module.reward.claim_guard import MissionClaimGuard
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'guard.json'
            a = MissionClaimGuard(path=path, clock=lambda: 1000, day=lambda: '2026-11-25')
            a.block_bulk('verified incident')
            b = MissionClaimGuard(path=path, clock=lambda: 2000, day=lambda: '2026-11-25')
            self.assertTrue(b.bulk_disabled())
            c = MissionClaimGuard(path=path, clock=lambda: 90000, day=lambda: '2026-11-26')
            self.assertFalse(c.bulk_disabled())


if __name__ == '__main__': unittest.main()
