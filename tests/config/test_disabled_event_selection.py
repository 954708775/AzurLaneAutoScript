import unittest

from module.config.config import AzurLaneConfig
from module.config.config_updater import EVENTS, GEMS_FARMINGS, ConfigUpdater


class DisabledEventSelection(unittest.TestCase):
    legacy_event = 'event_20261022_cn'
    tasks = EVENTS + GEMS_FARMINGS

    def setUp(self):
        self.updater = ConfigUpdater()

    def old_config(self, enable):
        return {
            'Alas': {
                'Emulator': {'PackageName': 'com.bilibili.azurlane'},
                'DropRecord': {'AzurStatsID': 'fixture-id'},
            },
            **{
                task: {
                    'Scheduler': {'Enable': enable},
                    'Campaign': {'Event': self.legacy_event},
                } for task in self.tasks
            },
        }

    def selection(self, data, task):
        return data[task]['Campaign']['Event']

    def latest(self, task):
        return self.updater.args[task]['Campaign']['Event']['option_cn'][0]

    def test_disabled_selections_survive_an_unrelated_profile_write(self):
        migrated = self.updater.config_update(self.old_config(False))
        migrated['Alas']['DropRecord']['AzurStatsID'] = 'unrelated-change'
        migrated = self.updater.config_update(migrated)
        for task in self.tasks:
            with self.subTest(task=task):
                self.assertIs(migrated[task]['Scheduler']['Enable'], False)
                self.assertEqual(self.selection(migrated, task), self.legacy_event)
        self.assertEqual(migrated['Alas']['DropRecord']['AzurStatsID'], 'unrelated-change')

    def test_reenabling_an_event_uses_the_current_supported_selection(self):
        old = self.old_config(False)
        for task in self.tasks:
            with self.subTest(task=task):
                old[task]['Scheduler']['Enable'] = True
                migrated = self.updater.config_update(old)
                self.assertIs(migrated[task]['Scheduler']['Enable'], True)
                self.assertEqual(self.selection(migrated, task), self.latest(task))
                old[task]['Scheduler']['Enable'] = False

    def test_explicit_binding_uses_current_event_without_rewriting_saved_value(self):
        config = AzurLaneConfig.__new__(AzurLaneConfig)
        config.bound = {}
        config.overridden = {}
        config.data = self.updater.config_update(self.old_config(False))
        for task in self.tasks:
            with self.subTest(task=task):
                config.bind(task)
                self.assertEqual(config.Campaign_Event, self.latest(task))
                self.assertEqual(self.selection(config.data, task), self.legacy_event)

    def test_unknown_and_missing_selections_keep_upstream_defaults(self):
        old = self.old_config(False)
        old['Event']['Campaign']['Event'] = '../../not-a-campaign'
        old['Event2']['Campaign'].pop('Event')
        old.pop('EventA')
        migrated = self.updater.config_update(old)
        for task in ('Event', 'Event2', 'EventA'):
            with self.subTest(task=task):
                self.assertEqual(self.selection(migrated, task), self.latest(task))

    def test_already_supported_enabled_selection_keeps_existing_policy(self):
        old = self.old_config(True)
        old['Event']['Campaign']['Event'] = self.latest('Event')
        self.assertEqual(self.selection(self.updater.config_update(old), 'Event'),
                         self.latest('Event'))
