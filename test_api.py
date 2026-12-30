"""Exercise HTTP parsing and responses in memory without opening sockets."""
import io
import json
import tempfile
import unittest
from http.client import HTTPResponse
from pathlib import Path
from unittest.mock import patch

import server


class MemoryConnection:
    def __init__(self, request):
        self.request = request
        self.response = bytearray()

    def makefile(self, *args):
        return io.BytesIO(self.request)

    def sendall(self, data):
        self.response.extend(data)


REQUEST = {'ndc': '00000000001', 'effective_date': '2026-01-07',
           'knowledge_date': '2026-12-30', 'unit': 'EA'}
BODY = json.dumps(REQUEST).encode()


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(dir='.')
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        db = root / 'snapshot.sqlite'
        setup = patch.multiple(server, ROOT=root, DB=db, LOOKUP=server.core.lookup)
        setup.start()
        cls.addClassCleanup(setup.stop)
        server.core.ingest(db, Path('demo.json'), '2026-01-07', False, kind='synthetic')

    def post(self, data=BODY, role='analyst', path='/lookup', extra=(), size=None,
             media='application/json'):
        headers = [f'POST {path} HTTP/1.0', f'Content-Type: {media}',
                   f'Content-Length: {len(data) if size is None else size}', *extra]
        if role:
            headers.append(f'X-Demo-Role: {role}')
        request = ('\r\n'.join(headers) + '\r\n\r\n').encode('ascii') + data
        conn = MemoryConnection(request)
        server.Handler(conn, ('127.0.0.1', 0), None)
        with HTTPResponse(MemoryConnection(conn.response)) as response:
            response.begin()
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            self.assertEqual(response.getheader('X-Content-Type-Options'), 'nosniff')
            return response.status, json.loads(response.read())

    def test_role_and_lookup(self):
        with patch.object(server, 'LOOKUP') as lookup:
            for role in [None, 'viewer', 'ANALYST', 'analyst,viewer']:
                self.assertEqual(self.post(role=role)[0], 403)
            self.assertEqual(self.post(extra=['X-Demo-Role: analyst'])[0], 403)
            self.assertEqual(self.post(path='/lookup?ndc=hidden')[0], 404)
            lookup.assert_not_called()
        code, data = self.post(media='application/json; charset=utf-8')
        self.assertEqual((code, data['status']), (200, 'partial_evidence'))
        self.assertEqual(data['candidate_price'], '2.10')

    def test_malformed_and_extra(self):
        with patch.object(server, 'LOOKUP') as lookup:
            for body in (b'{', b'1e9999999999999999999999999999999', b'\xff', BODY[:-1]+b',"unit":"EA"}', b'['*1500+b']'*1500,
                         json.dumps(dict(REQUEST, sql='select')).encode(),
                         json.dumps(dict(REQUEST, unit=[])).encode()):
                with self.subTest(length=len(body)):
                    self.assertEqual(self.post(body)[0], 400)
            lookup.assert_not_called()

    def test_ambiguous_framing_rejected(self):
        with patch.object(server, 'LOOKUP') as lookup:
            for extra in [f'Content-Length: {len(BODY)}', 'Content-Type: text/plain',
                          'Transfer-Encoding: chunked', 'Content-Encoding: gzip']:
                self.assertEqual(self.post(extra=[extra])[0], 400)
            for size in [0, -1, '+1', len(BODY)+1, 4097]:
                self.assertEqual(self.post(size=size)[0], 400)
            self.assertEqual(self.post(media='text/plain')[0], 400)
            lookup.assert_not_called()

    def test_audit_redaction(self):
        self.post(b'bad-secret-value')
        self.post()
        log = (server.ROOT / 'audit.log').read_text(encoding='utf-8')
        for record in log.splitlines():
            self.assertEqual(set(json.loads(record)), {'time', 'event', 'status'})
        self.assertNotIn('bad-secret-value', log)
        self.assertNotIn(REQUEST['ndc'], log)
        self.assertIn('bad_request', log)

    def test_no_release_on_disk_or_backend_failure(self):
        with patch.object(server, 'LOOKUP', side_effect=RuntimeError('private detail')):
            self.assertEqual(self.post(), (503, {'error': 'lookup unavailable'}))
        with patch.object(server, 'LOOKUP', return_value={'status': 'private detail'}):
            self.assertEqual(self.post(), (503, {'error': 'lookup unavailable'}))
        self.assertNotIn('private detail', (server.ROOT / 'audit.log').read_text())
        with patch.object(server, 'ROOT', server.ROOT / 'missing'):
            self.assertEqual(self.post(), (503, {'error': 'audit unavailable'}))


if __name__ == '__main__':
    unittest.main()
