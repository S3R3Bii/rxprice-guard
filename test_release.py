import tempfile
import unittest
from pathlib import Path

import release


class ReleaseTests(unittest.TestCase):
    def test_inventory_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / '.env').touch()
            with self.assertRaisesRegex(ValueError, 'inventory'):
                release.read_tree(root)

    def test_no_sample_in_ship_list(self):
        self.assertFalse(release.SHIP & release.LOCAL)
        self.assertFalse(any(s.endswith(('.log', '.sqlite', '.jpeg', '.key', '.pem', '.zip'))
                             for s in release.SHIP))

    def test_content_scan_and_hash_drift(self):
        self.assertTrue(release.SENSITIVE.search(b'AK' + b'IA' + b'Z' * 16))
        self.assertTrue(release.SENSITIVE.search(b'postgresql:' + b'//user:example@invalid'))
        self.assertNotEqual(release.manifest({'core.py': b'a'}), release.manifest({'core.py': b'b'}))

    def test_ci_is_read_only_and_has_no_deploy_or_secret_reference(self):
        text = Path('.github/workflows/ci.yml').read_text(encoding='utf-8')
        self.assertIn('workflow_dispatch:', text)
        self.assertIn('  push:', text)
        self.assertIn('  pull_request:', text)
        actions = [line.split('uses: ')[1].split()[0] for line in text.splitlines() if 'uses: ' in line]
        self.assertEqual(len(actions), 3)
        for action in actions:
            self.assertRegex(action, r'^actions/[a-z-]+@[0-9a-f]{40}$')
        self.assertIn('persist-credentials: false', text)
        self.assertIn('contents: read', text)
        self.assertIn('python -I -B -S verify.py', text)
        self.assertIn('node dashboard_test.js', text)
        for red_flag in ('pull_request_target', 'id-token:', 'secrets.', 'aws-actions/', 'sam deploy'):
            self.assertNotIn(red_flag, text)
