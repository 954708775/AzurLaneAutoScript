import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    'release_notes', str(Path(__file__).resolve().parents[2] / 'module/webui/release_notes.py'))
notes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notes)


class ReleaseNotesTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.git('init', '-q')
        self.git('config', 'user.name', 'Release notes test')
        self.git('config', 'user.email', 'release-notes@example.invalid')
        self.git('remote', 'add', 'origin', notes.UPSTREAM_URL)
        self.base = self.commit('README.md', 'Initial revision')
        self.main = self.git('symbolic-ref', '--short', 'HEAD')
        self.git('checkout', '-qb', 'topic')
        self.child = self.commit('module/guild/logistics.py', 'Fix: [TW] <img onerror=alert(1)>')
        self.git('checkout', '-q', self.main)
        self.git('merge', '--no-ff', '--quiet', '-m',
                 'Merge pull request #9 from topic', 'topic')
        self.target = self.git('rev-parse', 'HEAD')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args], text=True).strip()

    def commit(self, path, subject):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(subject)
        self.git('add', '--', path)
        self.git('commit', '-qm', subject)
        return self.git('rev-parse', 'HEAD')

    def test_merge_range_surfaces_truthful_child_and_no_merge_noise(self):
        test = notes.build_notes(self.root, self.base, self.target)
        self.assertEqual(test['pr'], '9')
        self.assertEqual([item['sha'] for item in test['items']], [self.child])
        item = test['items'][0]
        self.assertEqual(item['scope'], '台服')
        self.assertEqual(item['title'], '公会 · 修复')
        self.assertEqual(item['subject'], 'Fix: [TW] <img onerror=alert(1)>')
        self.assertFalse(item['verified'])

    def test_rejects_side_branch_and_a_different_remote(self):
        with self.assertRaises(notes.NotesUnavailable):
            notes.build_notes(self.root, self.child, self.target)
        self.git('remote', 'set-url', 'origin', 'https://example.invalid/ALAS')
        with self.assertRaises(notes.NotesUnavailable):
            notes.build_notes(self.root, self.base, self.target)

    def test_install_availability_requires_matching_head_and_validation(self):
        self.git('checkout', '-q', '--detach', self.base)
        pending = notes.build_notes(self.root, self.base, self.target)
        cache = self.root / 'cache.json'
        notes.publish_overview(cache, pending=pending, status='available', installable=False)
        self.assertFalse(notes.read_overview(self.root, cache)['installable'])
        notes.publish_overview(cache, pending=pending, status='available', installable=True)
        self.assertTrue(notes.read_overview(self.root, cache)['installable'])
        self.git('checkout', '-q', self.main)
        self.assertFalse(notes.read_overview(self.root, cache)['installable'])
        self.assertIsNone(notes.read_overview(self.root, cache)['pending'])

    def test_failures_visible_without_current_notes_and_never_installable(self):
        cache = self.root / 'cache.json'
        notes.publish_overview(cache, installed=self.target, status='failed',
                               checked_at='2026-12-07T12:00:00+08:00',
                               message='检查失败', installable=True)
        result = notes.read_overview(self.root, cache)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['message'], '检查失败')
        self.assertFalse(result['installable'])
        self.assertIsNone(result['current'])

    def test_packaged_case_has_exactly_five_reviewed_items(self):
        from unittest.mock import patch
        with patch.object(notes, '_git', return_value=notes.LATEST_TARGET):
            result = notes.read_overview(self.root)
        self.assertEqual(result['current']['pr'], '6237')
        self.assertEqual(len(result['current']['items']), 5)
        self.assertTrue(all(item['verified'] for item in result['current']['items']))


if __name__ == '__main__':
    unittest.main()
