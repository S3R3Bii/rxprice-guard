"""Fixture and HTTP double tests. No contact with CMS or AWS."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import batch_source as source
import core
import snapshot


class Reply(BytesIO):
    def __init__(self, body, status=200, headers=None):
        super().__init__(body)
        self.status = status
        self.getheader = (headers or {}).get


class SourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.manifest = self.root / 'approved.json'
        self.local = self.root / 'release.csv'
        self.target = self.root / 'source.csv'
        self.data = b'fixture bytes\n'
        self.local.write_bytes(self.data)
        self.template = dict(kind='synthetic', sha256=sha256(self.data).hexdigest(),
                             bytes=len(self.data), rows=2, weeks={'2026-01-07': 1, '2026-01-14': 1},
                             observed_on='2026-01-15', published_on=None, uri=None, resource_id=None)
        self.cms = dict(kind='cms', resource_id=core.ANNUAL_ID, published_on='2026-01-14',
                        uri=f'https://{source.HOST}{source.PREFIX}01-14-2026.csv')

    def approved(self, **changes):
        self.manifest.write_bytes(json.dumps({**self.template, **changes}).encode())
        return source.load_spec(self.manifest, '2026-01-15')

    def test_manifest_shape_and_limits(self):
        for raw in [b'{"rows":1,"rows":2}', b'{"weeks":{"x":1,"x":2}}', b'[',
                    b' ' * (source.MAX_SPEC + 1), b'{}', b'[]', b'NaN']:
            self.manifest.write_bytes(raw)
            with self.assertRaises(ValueError):
                source.load_spec(self.manifest, '2026-01-15')
        for changed in [dict(page=1), dict(kind='page'), dict(sha256=snapshot.SAMPLE),
                        dict(sha256=core.ANNUAL_SHA), dict(sha256='f' * 63),
                        dict(bytes=source.MAX_CSV + 1), dict(rows=True), dict(bytes=0),
                        dict(weeks={'2026-01-07': True}, rows=1), dict(weeks={}), dict(rows=1),
                        dict(weeks={'2026-01-07': 2.0}), dict(weeks={'2026-01-07': -1}),
                        dict(weeks={'2026-01-07': source.MAX_WEEK + 1}, rows=source.MAX_WEEK + 1)]:
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.approved(**changed)

    def test_dates_and_provenance(self):
        self.assertEqual(self.approved(**self.cms)['observed_on'], '2026-01-15')
        for changed in [dict(observed_on='2026-01-13'), dict(observed_on='2026-01-16'),
                        dict(published_on='2026-01-09'), dict(published_on='2026-01-16'),
                        dict(weeks={'2025-12-31': 1, '2026-01-14': 1}), dict(uri=core.ANNUAL_URL),
                        dict(resource_id=core.ANNUAL_ID), dict(kind='cms')]:
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.approved(**changed)
        uri = self.cms['uri']
        for changed in [dict(uri=uri + '?page=1'), dict(uri=uri.replace('14-2026', '07-2026')),
                        dict(uri=uri.replace('https:', 'http:')), dict(uri=uri.replace('.gov', '.gov.example')),
                        dict(uri=uri.replace('//', '//user@')), dict(uri=core.ANNUAL_URL),
                        dict(resource_id=snapshot.RESOURCE), dict(resource_id='x')]:
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.approved(**{**self.cms, **changed})

    def test_default_is_local_exclusive_and_pinned(self):
        spec = self.approved(**self.cms)
        with patch.object(source, 'HTTPSConnection') as connect:
            source.stage(spec, self.manifest, self.target)
            self.assertEqual(self.target.read_bytes(), self.data)
            with self.assertRaises(FileExistsError):
                source.stage(spec, self.manifest, self.target)
            self.assertEqual(self.target.read_bytes(), self.data)
            self.target.unlink()
            for contents in [self.data[:-1], self.data + b'!', b'?' + self.data[1:]]:
                self.local.write_bytes(contents)
                with self.assertRaises(ValueError):
                    source.stage(spec, self.manifest, self.target)
                self.assertFalse(self.target.exists())
            self.approved()
            with self.assertRaises(ValueError):
                source.stage(spec, self.manifest, self.target)
            with self.assertRaises(ValueError):
                source.stage(self.approved(), self.manifest, self.target, allow_network=True)
            connect.assert_not_called()

    def test_fetch_only_exact_approved_origin(self):
        spec = self.approved(**self.cms)
        with patch.object(source, 'HTTPSConnection') as connect:
            conn = connect.return_value
            conn.getresponse.return_value = Reply(self.data, headers={'Content-Length': str(len(self.data))})
            source.stage(spec, self.manifest, self.target, allow_network=True)
            self.assertEqual(self.target.read_bytes(), self.data)
            connect.assert_called_once_with('download.medicaid.gov', timeout=source.TIMEOUT_SECONDS)
            conn.request.assert_called_once_with(
                'GET', '/data/nadac-national-average-drug-acquisition-cost-01-14-2026.csv',
                headers={'Accept-Encoding': 'identity'})
            conn.close.assert_called_once()

    def test_bad_responses_leave_no_partial_file(self):
        spec = self.approved(**self.cms)
        answers = [Reply(self.data, 302, {'Location': 'https://example.org/'}),
                   Reply(self.data, 206), Reply(self.data, headers={'Content-Range': 'bytes 0-2/10'}),
                   Reply(self.data, headers={'Content-Encoding': 'gzip'}),
                   Reply(self.data, headers={'Content-Length': '2'}), Reply(self.data[:-1]),
                   Reply(self.data + b'x'), Reply(b'!' + self.data[1:])]
        with patch.object(source, 'HTTPSConnection') as connect:
            for reply in answers:
                connect.return_value.getresponse.return_value = reply
                with self.assertRaises(ValueError):
                    source.stage(spec, self.manifest, self.target, allow_network=True)
                self.assertFalse(self.target.exists())
            self.assertEqual(connect.call_count, len(answers))
            connect.return_value.getresponse.return_value = Reply(self.data)
            with patch.object(source.time, 'monotonic', side_effect=[0, source.TRANSFER_SECONDS + 1]):
                with self.assertRaises(TimeoutError):
                    source.stage(spec, self.manifest, self.target, allow_network=True)
            self.assertFalse(self.target.exists())


if __name__ == '__main__':
    unittest.main()
