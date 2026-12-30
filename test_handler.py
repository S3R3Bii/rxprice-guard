"""Synthetic REST events and in-memory object bodies. No SDK or account required."""
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import core
import handler

ACCOUNT = '0' * 12
IDENTITY = f'arn:aws:sts::{ACCOUNT}:assumed-role/fixture/analyst'
REQUEST = {'ndc': '00000000001', 'effective_date': '2026-01-07',
           'knowledge_date': '2026-12-30', 'unit': 'EA'}
EVENT = {'httpMethod': 'POST', 'path': '/lookup',
         'headers': {'Content-Type': 'application/json'},
         'requestContext': {'identity': {'userArn': IDENTITY}},
         'body': json.dumps(REQUEST)}


class HandlerTests(unittest.TestCase):
    def invoke(self, principal=IDENTITY, **changes):
        event = dict(EVENT, **changes)
        with patch.object(handler.os, 'environ', {'ALLOWED_PRINCIPAL': principal}), \
                contextlib.redirect_stdout(io.StringIO()) as logs:
            response = handler.handler(event, None)
        self.assertEqual(response['headers']['Cache-Control'], 'no-store')
        self.assertEqual(json.loads(logs.getvalue()), {
            'event': 'lookup', 'status': json.loads(response['body'])['status'],
            'http_code': response['statusCode']})
        for sensitive in (REQUEST['ndc'], 'private detail', IDENTITY):
            self.assertNotIn(sensitive, logs.getvalue())
        return response['statusCode'], json.loads(response['body'])

    def test_local_handler_parity(self):
        with tempfile.TemporaryDirectory(dir='.') as tmp:
            db = Path(tmp) / 's.sqlite'
            core.ingest(db, Path('demo.json'), '2026-01-07', False, kind='synthetic')
            with patch.object(handler, 'snapshot_path', return_value=db):
                code, data = self.invoke(multiValueHeaders={'content-type': ['application/json']})
                self.assertEqual((code, data), (200, core.lookup(db, REQUEST)))

    def test_denied_and_malformed(self):
        with patch.object(handler, 'snapshot_path') as fetch:
            for ctx in [None, [], {}, {'identity': []}, {'identity': {'userArn': IDENTITY+'2'}}]:
                self.assertEqual(self.invoke(requestContext=ctx)[0], 403)
            for setting in ['', '*', IDENTITY[:-7], IDENTITY+'*', 'arn:test:analyst',
                            f'arn:aws:iam::{ACCOUNT}:root']:
                with self.subTest(setting=setting):
                    self.assertEqual(self.invoke(principal=setting)[0], 403)
                    self.assertEqual(self.invoke(principal=setting,
                                                 requestContext={'identity': {'userArn': setting}})[0], 403)
            for changes in [{'path': '/lookup/'}, {'httpMethod': 'GET'}]:
                self.assertEqual(self.invoke(**changes)[0], 404)
            fetch.assert_not_called()

    def test_bad_transport_never_fetches(self):
        with patch.object(handler, 'snapshot_path') as fetch:
            for changes in [{'headers': None}, {'headers': {'content-type': 'text/plain'}},
                            {'headers': {'Content-Type': 'application/json', 'content-type': 'text/plain'}},
                            {'multiValueHeaders': {'Content-Type': ['application/json'] * 2}},
                            {'multiValueHeaders': {'Content-Type': ['text/plain']}},
                            {'queryStringParameters': {'role': 'analyst'}},
                            {'isBase64Encoded': True}, {'isBase64Encoded': 'false'}]:
                self.assertEqual(self.invoke(**changes)[0], 400)
            fetch.assert_not_called()

    def test_validation_before_fetch(self):
        with patch.object(handler, 'snapshot_path') as fetch:
            for body in [None, '1e9999999999999999999999999999999', '', '{', '\udfff', '漢' * 2048, '[' * 1500 + ']' * 1500,
                         EVENT['body'][:-1] + ',"unit":"EA"}', EVENT['body'].ljust(4097),
                         json.dumps(dict(REQUEST, ndc=123)),
                         json.dumps(dict(REQUEST, knowledge_date='2026-02-29')),
                         json.dumps(dict(REQUEST, unit=[])),
                         json.dumps(dict(REQUEST, price=1))]:
                self.assertEqual(self.invoke(body=body)[0], 400)
            fetch.assert_not_called()

    def test_snapshot_failure(self):
        with patch.object(handler, 'snapshot_path', side_effect=RuntimeError('private detail')):
            self.assertEqual(self.invoke(), (503, {'status': 'snapshot_unavailable'}))
        with patch.object(handler, 'snapshot_path'), \
                patch.object(core, 'lookup', side_effect=RuntimeError('private detail')):
            self.assertEqual(self.invoke(), (503, {'status': 'lookup_unavailable'}))


    def test_unexpected_lookup_status_redacted(self):
        with patch.object(handler, 'snapshot_path'), \
                patch.object(core, 'lookup', return_value={'status': 'private detail'}):
            self.assertEqual(self.invoke(), (503, {'status': 'lookup_unavailable'}))


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir='.')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = b'inert fixture bytes' * 5000
        self.env = {'SNAPSHOT_KEY': 'fixture.sqlite', 'SNAPSHOT_BUCKET': 'synthetic',
                    'SNAPSHOT_VERSION': 'v1',
                    'SNAPSHOT_SHA256': hashlib.sha256(self.data).hexdigest()}
        self.sdk = Mock()
        self.fetch = self.sdk.client.return_value.get_object
        for fake in [patch.object(handler.os, 'environ', self.env),
                     patch.object(handler, 'CACHE', self.root / 'rxprice.sqlite'),
                     patch.dict(sys.modules, {'boto3': self.sdk})]:
            fake.start()
            self.addCleanup(fake.stop)

    def body(self, data=None, version='v1'):
        stream = io.BytesIO(self.data if data is None else data)
        self.fetch.return_value = {'VersionId': version, 'Body': stream}
        return stream

    def test_pinned_read_cache_repair_and_version_switch(self):
        stream = self.body()
        path = handler.snapshot_path()
        self.assertTrue(stream.closed)
        self.assertEqual(path.read_bytes(), self.data)
        self.assertEqual(path, handler.snapshot_path())
        self.fetch.assert_called_once_with(Bucket='synthetic', Key='fixture.sqlite', VersionId='v1')
        path.write_bytes(b'broken cache')
        self.body()
        self.assertEqual(handler.snapshot_path().read_bytes(), self.data)
        self.assertEqual(self.fetch.call_count, 2)
        self.env['SNAPSHOT_VERSION'] = 'v2'
        self.body(version='v2')
        self.assertNotEqual(path, handler.snapshot_path())
        self.fetch.assert_called_with(Bucket='synthetic', Key='fixture.sqlite', VersionId='v2')

    def test_incomplete_pins_rejected_before_sdk(self):
        for key, value in [('SNAPSHOT_SHA256', '0' * 63), ('SNAPSHOT_SHA256', 'z' * 64),
                           ('SNAPSHOT_VERSION', 'null'), ('SNAPSHOT_VERSION', ' '),
                           ('SNAPSHOT_KEY', ''), ('SNAPSHOT_BUCKET', '')]:
            with patch.dict(self.env, {key: value}), self.assertRaises(ValueError):
                handler.snapshot_path()
        self.sdk.client.assert_not_called()

    def test_size_hash_version_and_interrupted_download_fail_closed(self):
        for data, version, limit in [(None, 'v1', 32), (b'altered', 'v1', 32),
                                     (b'', 'v1', 32), (None, 'v2', 100000),
                                     (None, None, 100000)]:
            stream = self.body(data, version)
            with patch.object(handler, 'MAX_BYTES', limit), self.assertRaises(ValueError):
                handler.snapshot_path()
            self.assertTrue(stream.closed)
            self.assertEqual(list(self.root.iterdir()), [])
        stream = Mock()
        stream.read.side_effect = [b'first', OSError('private detail')]
        self.fetch.return_value = {'VersionId': 'v1', 'Body': stream}
        with self.assertRaises(OSError):
            handler.snapshot_path()
        stream.close.assert_called_once()
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
