"""Run separately with python -I -B -S check_batch_admin.py (real loopback, fake store)."""
from contextlib import closing, redirect_stderr
import http.client
from io import StringIO
import json
from pathlib import Path
import sys
from threading import Thread
import unittest
from unittest.mock import Mock, call

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import batch_admin

CONTROL = '/admin/control'
REFRESH = b'{"action":"refresh"}'
QUERY = dict(ndc='00000000001', unit='EA', effective_date='2026-01-07',
             knowledge_date='2026-01-14')


class BatchPanelTests(unittest.TestCase):
    def setUp(self):
        self.store = Mock()
        self.store.status.return_value = {'enabled': False, 'source': 'synthetic'}
        self.http = batch_admin.make_server(self.store)
        self.assertEqual(self.http.server_address[0], '127.0.0.1')
        self.thread = Thread(target=self.http.serve_forever, kwargs={'poll_interval': 0.015})
        self.thread.start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.thread.join)
        self.addCleanup(self.http.shutdown)
        self.host = '127.0.0.1:' + str(self.http.server_port)
        self.admin = {'X-Refresh-Nonce': self.http.refresh_nonce}
        self.reader = {'X-Demo-Role': 'analyst'}

    def send(self, path, expected, body=None, headers=None, extra=(), method=None):
        method = method or ('GET' if body is None else 'POST')
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        fields = {'Host': self.host}
        if body is not None:
            fields.update({'Content-Type': 'application/json', 'Content-Length': str(len(body)),
                           'Origin': 'http://' + self.host})
        fields.update(headers or {})
        with closing(http.client.HTTPConnection('127.0.0.1', self.http.server_port, timeout=3)) as c:
            c.putrequest(method, path, skip_host=True)
            for name, value in [*fields.items(), *extra]:
                if value is not None:
                    c.putheader(name, value)
            c.endheaders(body)
            response = c.getresponse()
            data = response.read()
            self.assertEqual(response.status, expected)
            self.assertIsNone(response.getheader('Access-Control-Allow-Origin'))
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            self.assertEqual(response.getheader('X-Frame-Options'), 'DENY')
            self.assertEqual(int(response.getheader('Content-Length')), len(data))
            if path == '/admin' and expected == 200:
                self.assertIn("script-src 'nonce-", response.getheader('Content-Security-Policy'))
                return data
            self.assertNotIn(self.http.refresh_nonce.encode(), data)
            self.assertNotIn(b'private-marker', data)
            return json.loads(data)

    def test_panel_and_status_do_not_start_jobs(self):
        html = self.send('/admin', 200)
        self.assertIn(self.http.refresh_nonce.encode(), html)
        self.assertNotIn(b'__LOCAL_NONCE__', html)
        self.assertIn(b'<script nonce="', html)
        self.assertFalse(self.send('/admin/status', 200)['enabled'])
        self.assertEqual(self.store.method_calls, [call.status()])

    def test_allowlisted_controls_return_refreshed_status(self):
        for command in [dict(action='refresh'), dict(action='configure', enabled=True, interval_hours=1),
                        dict(action='tick'), dict(action='configure', enabled=False, interval_hours=168),
                        dict(action='rollback', sha256='a' * 64)]:
            self.assertEqual(self.send(CONTROL, 200, command, self.admin), self.store.status.return_value)
        self.assertEqual(self.store.method_calls, [
            call.refresh(), call.status(), call.configure(True, 1), call.status(),
            call.tick(), call.status(), call.configure(False, 168), call.status(),
            call.rollback('a' * 64), call.status()])

    def test_browser_origin_and_host(self):
        for change in [{'Host': 'localhost'}, {'Host': None}, {'Origin': None},
                       {'Origin': 'null'}, {'Origin': 'https://example.invalid'},
                       {'Sec-Fetch-Site': 'cross-site'}]:
            self.send(CONTROL, 403, REFRESH, {**self.admin, **change})
        for key, value in [('Host', self.host), ('Origin', 'http://' + self.host)]:
            self.send(CONTROL, 403, REFRESH, self.admin, [(key, value)])
        self.send('/admin', 403, headers={'Host': 'example.invalid'})
        self.send('/admin/status', 403, headers={'Origin': 'null'})
        self.send(CONTROL, 501, method='OPTIONS')
        self.assertFalse(self.store.method_calls)

    def test_analyst_and_invalid_nonces_cannot_mutate(self):
        self.send('/admin', 403, headers=self.reader)
        self.send('/admin/status', 403, headers=self.reader)
        for headers in [{}, self.reader, {**self.admin, **self.reader},
                        {'X-Refresh-Nonce': 'wrong'}, {'X-Refresh-Nonce': '\xe0'}]:
            self.send(CONTROL, 403, REFRESH, headers)
        self.send(CONTROL, 403, REFRESH, self.admin, self.admin.items())
        with batch_admin.make_server(self.store) as fresh:
            self.send(CONTROL, 403, REFRESH, {'X-Refresh-Nonce': fresh.refresh_nonce})
        self.assertFalse(self.store.method_calls)

    def test_reject_invalid_controls_before_store(self):
        for body in [b'[]', b'\xff', b'{"action":"bad","action":"refresh"}',
                     dict(action='refresh', url='https://example.invalid'),
                     dict(action='configure', enabled='on', interval_hours=2),
                     dict(action='rollback', sha256='../other'), dict(action='unknown'),
                     *(dict(action='configure', enabled=True, interval_hours=i)
                       for i in [0, 169, True, 1.5, '1'])]:
            self.send(CONTROL, 400, body, self.admin)
        self.assertFalse(self.store.method_calls)

    def test_reject_ambiguous_transport(self):
        for change in [{'Content-Length': None}, {'Content-Length': '0001'},
                       {'Content-Length': '4097'}, {'Content-Type': 'text/plain'},
                       {'Content-Encoding': 'gzip'}, {'Transfer-Encoding': 'chunked'}]:
            self.send(CONTROL, 400, REFRESH, {**self.admin, **change})
        for h in [('Content-Length', str(len(REFRESH))), ('Content-Type', 'application/json')]:
            self.send(CONTROL, 400, REFRESH, self.admin, [h])
        self.send('/admin/status', 400, headers={'Content-Length': '0'})
        self.assertFalse(self.store.method_calls)

    def test_analyst_can_only_submit_valid_lookups(self):
        self.send('/lookup', 403, QUERY, self.admin)
        self.send('/lookup', 403, QUERY, {})
        self.send('/lookup', 400, dict(QUERY, unit='BOX'), self.reader)
        self.send('/lookup', 400, dict(QUERY, action='refresh'), self.reader)
        self.store.lookup.return_value = {'status': 'partial_evidence'}
        self.assertEqual(self.send('/lookup', 200, QUERY, self.reader)['status'], 'partial_evidence')
        self.assertEqual(self.store.method_calls, [call.lookup(QUERY)])

    def test_failures_and_routes_do_not_echo_sensitive_details(self):
        with redirect_stderr(StringIO()) as errors:
            for fn in [self.store.refresh, self.store.status, self.store.lookup]:
                fn.side_effect = ValueError('private-marker')
            self.send(CONTROL, 409, REFRESH, self.admin)
            self.send('/admin/status', 503)
            self.send('/lookup', 503, QUERY, self.reader)
            self.send('/admin?private-marker', 404)
            self.send('/private-marker', 404, REFRESH, self.admin)
            self.send('/admin/control', 404)
            self.send('/admin/status', 404, REFRESH, self.admin)
        self.assertEqual(errors.getvalue(), '')


if __name__ == '__main__':
    unittest.main(verbosity=2)
