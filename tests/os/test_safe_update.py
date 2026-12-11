import unittest
from module.webui.safe_update import compatible_paths, validate_migration, UpdateBlocked


class SafeUpdateRulesTest(unittest.TestCase):
    def test_disjoint_repairs_and_upstream_are_allowed(self):
        compatible_paths(['module/os/camera.py'], ['module/coalition/ui.py'], ['module/reward/claim_guard.py'])

    def test_user_changes_on_same_file_are_never_overwritten(self):
        with self.assertRaises(UpdateBlocked):
            compatible_paths(['module/ui/page.py'], ['module/ui/page.py'], [])

    def test_untracked_file_and_directory_collisions_are_blocked(self):
        for untracked in [['assets/new.png'], ['assets/custom/'], ['module/new.py/child']]:
            incoming = ['assets/new.png'] if untracked[0] == 'assets/new.png' else (['assets/custom/new.png'] if untracked[0].endswith('/') else ['module/new.py'])
            with self.assertRaises(UpdateBlocked): compatible_paths([], incoming, untracked)

    def test_dependency_and_bulk_changes_need_separate_review(self):
        for paths in [['requirements.txt'], ['deploy/pip.py'], ['pyproject.toml'], [str(i) for i in range(61)]]:
            with self.assertRaises(UpdateBlocked): compatible_paths([], paths, [])

    def test_disabled_activity_id_migration_does_not_enable_activity(self):
        old = {'Coalition': {'Scheduler': {'Enable': False}, 'Campaign': {'Event': 'old'}}}
        new = {'Coalition': {'Scheduler': {'Enable': False}, 'Campaign': {'Event': 'new'}}}
        changes = validate_migration(old, new)
        self.assertEqual(changes, [{'path': 'Coalition.Campaign.Event', 'before': 'old', 'after': 'new'}])

    def test_enabled_activity_cannot_silently_change_maps(self):
        old = {'Event': {'Scheduler': {'Enable': True}, 'Campaign': {'Event': 'old'}}}
        new = {'Event': {'Scheduler': {'Enable': True}, 'Campaign': {'Event': 'new'}}}
        with self.assertRaises(UpdateBlocked): validate_migration(old, new)

    def test_fleet_resource_or_scheduler_change_is_blocked(self):
        for key in ['Fleet', 'OilLimit', 'UseGems', 'Enable']:
            with self.assertRaises(UpdateBlocked): validate_migration({'Task': {key: False}}, {'Task': {key: True}})


if __name__ == '__main__': unittest.main()
