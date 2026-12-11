"""No-purchase overflow and local-update guard regressions (stdlib runner)."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from module.commission.commission import RewardCommission
from module.config.config import TaskEnd
from module.exception import OilMaxed
from module.research.selector import ResearchSelector

spec = importlib.util.spec_from_file_location('local_git_guard', Path(__file__).resolve().parents[2] / 'config/local-git-guard.py')
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class SafeResumeTest(unittest.TestCase):
    def test_oil_overflow_defers_without_buying_when_feed_disabled(self):
        config = SimpleNamespace(Dorm_Feed=False, task_delay=Mock(), task_stop=Mock(side_effect=TaskEnd))
        receiver = SimpleNamespace(config=config, device=object(), _commission_receive=Mock(side_effect=OilMaxed))
        with patch('module.commission.commission.RewardDorm') as dorm:
            with self.assertRaises(TaskEnd):
                RewardCommission.commission_receive(receiver)
            dorm.assert_not_called()
        config.task_delay.assert_called_once_with(minute=30)

    def test_existing_food_recovery_is_retained_when_feed_enabled(self):
        receiver = SimpleNamespace(config=SimpleNamespace(Dorm_Feed=True), device=object(),
                                   _commission_receive=Mock(side_effect=[OilMaxed, True]), ui_ensure=Mock())
        with patch('module.commission.commission.RewardDorm') as dorm:
            self.assertTrue(RewardCommission.commission_receive(receiver))
            dorm.return_value.dorm_food_run.assert_called_once_with(amount=10)

    def test_no_inventory_research_excludes_equipment_even_when_enforced(self):
        config = SimpleNamespace(Research_UseCube='do_not_use', Research_UseCoin='do_not_use',
                                 Research_UsePart='do_not_use', SERVER='cn')
        selector = SimpleNamespace(config=config, storage_has_boxes=True)
        project = SimpleNamespace(valid=True, genre='E', duration='2', need_cube=False,
                                  need_coin=False, need_part=False, task='disassemble')
        for enforce in [False, True]:
            self.assertFalse(ResearchSelector._research_check(selector, project, enforce=enforce))
        project.genre = 'C'
        self.assertTrue(ResearchSelector._research_check(selector, project, enforce=True))
        project.genre = 'E'
        config.Research_UsePart = 'always_use'
        self.assertTrue(ResearchSelector._research_check(selector, project, enforce=True))

    def test_update_guard_blocks_dirty_or_failed_check(self):
        for code in [1, 128]:
            with self.subTest(code=code), patch.object(guard.shutil, 'which', return_value='git'), \
                    patch.object(guard.subprocess, 'run', return_value=SimpleNamespace(returncode=code)), \
                    patch.object(guard.os, 'execv') as execute:
                self.assertEqual(guard.main(['reset', '--hard', 'origin/master']), 2)
                execute.assert_not_called()

    def test_update_guard_allows_clean_reset_and_normal_commands(self):
        with patch.object(guard.shutil, 'which', return_value='git') as resolve, \
                patch.object(guard.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as probe, \
                patch.object(guard.os, 'execv') as execute:
            guard.main(['reset', '--hard', 'origin/master'])
            resolve.assert_called_once_with('git')
            probe.assert_called_once_with(['git', 'diff', '--quiet', 'HEAD', '--'])
            execute.assert_called_once_with('git', ['git', 'reset', '--hard', 'origin/master'])
        with patch.object(guard.shutil, 'which', return_value='git'), \
                patch.object(guard.subprocess, 'run') as probe, patch.object(guard.os, 'execv') as execute:
            guard.main(['fetch', 'origin', 'master'])
            probe.assert_not_called()
            execute.assert_called_once_with('git', ['git', 'fetch', 'origin', 'master'])

    def test_update_guard_refuses_missing_or_recursive_git(self):
        for git in (None, guard.__file__):
            with self.subTest(git=git), patch.object(guard.shutil, 'which', return_value=git), \
                    patch.object(guard.subprocess, 'run') as probe, patch.object(guard.os, 'execv') as execute:
                self.assertEqual(guard.main(['reset', '--hard']), 2)
                probe.assert_not_called()
                execute.assert_not_called()


if __name__ == '__main__':
    unittest.main()
