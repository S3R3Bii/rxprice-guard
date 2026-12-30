"""Local-only demo. Anyone can supply X-Demo-Role. It provides no authentication."""
import json
import os
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import core

ROOT = Path(__file__).resolve().parent
DB = ROOT / 'snapshot.sqlite'
LOOKUP = core.lookup
OUTCOMES = {'ok', 'partial_evidence', 'duplicate', 'conflict', 'stale', 'unavailable',
            'unit_mismatch', 'unmatched_or_uncovered'}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Never write raw paths or request data to the default access log.
        pass

    def reply(self, code, body, kind='application/json; charset=utf-8'):
        data = body if isinstance(body, bytes) else json.dumps(body).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == '/':
            self.reply(200, (ROOT / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        else:
            self.reply(404, {'error': 'not found'})

    def read_lookup(self):
        lengths = self.headers.get_all('Content-Length', [])
        types = self.headers.get_all('Content-Type', [])
        if ('Transfer-Encoding' in self.headers or 'Content-Encoding' in self.headers
                or len(lengths) != 1 or not re.fullmatch(r'[1-9][0-9]{0,3}', lengths[0])
                or int(lengths[0]) > 4096 or len(types) != 1
                or not re.fullmatch(r'application/json(?:; *charset=utf-8)?', types[0].lower())):
            raise ValueError('invalid framing or media type')
        size = int(lengths[0])
        data = self.rfile.read(size)
        if len(data) != size:
            raise ValueError('truncated request')
        request = core.loads(data.decode('utf-8'))
        core.validate_request(request)
        return request

    def do_POST(self):
        if self.path != '/lookup':
            self.reply(404, {'error': 'not found'})
            return
        if self.headers.get_all('X-Demo-Role', []) != ['analyst']:
            self.audited_reply(403, 'denied', {'error': 'demo role denied'})
            return
        try:
            request = self.read_lookup()
        except (ValueError, TypeError, ArithmeticError, RecursionError, OSError):
            self.audited_reply(400, 'bad_request', {'error': 'invalid request'})
            return
        try:
            result = LOOKUP(DB, request)
            if result['status'] not in OUTCOMES:
                raise ValueError('unexpected backend result')
        except Exception:
            self.audited_reply(503, 'lookup_unavailable', {'error': 'lookup unavailable'})
            return
        self.audited_reply(200, result['status'], result)

    def audited_reply(self, code, status, body):
        event = {'time': datetime.now(timezone.utc).isoformat(), 'event': 'lookup', 'status': status}
        try:
            with (ROOT / 'audit.log').open('a', encoding='utf-8') as f:
                f.write(json.dumps(event) + '\n')
        except OSError:
            self.reply(503, {'error': 'audit unavailable'})
            return
        self.reply(code, body)


if __name__ == '__main__':
    pg_dsn = os.getenv('RX_PG_DSN')
    if pg_dsn:
        from pg_backend import lookup as LOOKUP
        DB = pg_dsn
    print('LOCAL DEMO ONLY: http://127.0.0.1:8765')
    HTTPServer(('127.0.0.1', 8765), Handler).serve_forever()
