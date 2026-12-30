"""Loopback control panel for a single trusted operator.

The nonce and Origin checks prevent other websites from issuing controls. Anyone
with access to this local process can open /admin. This is not multiuser auth.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets

import core

PAGE = Path(__file__).with_name('refresh.html')
OUTCOMES = {'ok', 'partial_evidence', 'duplicate', 'conflict', 'stale', 'unavailable',
            'unit_mismatch', 'unmatched_or_uncovered'}


def command(body, store):
    """Resolve an exact command without accepting URLs, file paths or arbitrary methods."""
    if not isinstance(body, dict):
        raise ValueError('invalid command')
    action = body.get('action')
    if action == 'refresh' and set(body) == {'action'}:
        return store.refresh, ()
    if action == 'tick' and set(body) == {'action'}:
        return store.tick, ()
    if action == 'configure' and set(body) == {'action', 'enabled', 'interval_hours'}:
        enabled, hours = body['enabled'], body['interval_hours']
        if type(enabled) is bool and type(hours) is int and 1 <= hours <= 168:
            return store.configure, (enabled, hours)
    if action == 'rollback' and set(body) == {'action', 'sha256'}:
        key = body['sha256']
        if isinstance(key, str) and core.HASH.fullmatch(key):
            return store.rollback, (key,)
    raise ValueError('invalid command')


class LocalServer(ThreadingHTTPServer):
    # Let an in-progress refresh finish its transaction when closing the server.
    daemon_threads = False
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        # Never write request-dependent exceptions or local paths to stderr.
        pass


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        # The stdlib's default error response may echo parts of the request.
        self.reply(code, {'error': 'request rejected'})

    def reply(self, code, body, script_nonce=None):
        self.close_connection = True
        if script_nonce is None:
            try:
                data = json.dumps(body, allow_nan=False).encode()
            except (TypeError, ValueError, RecursionError):
                code, data = 503, b'{"error":"response unavailable"}'
            media = 'application/json; charset=utf-8'
            policy = "default-src 'none'; frame-ancestors 'none'"
        else:
            data = body.encode('utf-8')
            media = 'text/html; charset=utf-8'
            policy = ("default-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
                      "form-action 'none'; connect-src 'self'; style-src 'unsafe-inline'; "
                      f"script-src 'nonce-{script_nonce}'")
        self.send_response_only(code)
        for name, val in [
            ('Content-Type', media), ('Content-Length', str(len(data))),
            ('Content-Security-Policy', policy), ('Cache-Control', 'no-store'),
            ('X-Content-Type-Options', 'nosniff'), ('X-Frame-Options', 'DENY'),
            ('Referrer-Policy', 'no-referrer'), ('Cross-Origin-Resource-Policy', 'same-origin'),
            ('Connection', 'close')
        ]:
            self.send_header(name, val)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def same_origin(self):
        host = f'127.0.0.1:{self.server.server_port}'
        origins = self.headers.get_all('Origin', [])
        # Browsers normally omit Origin on top-level navigation and same-origin GET.
        return (self.headers.get_all('Host', []) == [host]
                and (origins == ['http://' + host] or (self.command == 'GET' and not origins))
                and self.headers.get('Sec-Fetch-Site', 'none') in ('none', 'same-origin')
                and not self.headers.defects)

    def do_GET(self):
        if not self.same_origin():
            return self.reply(403, {'error': 'origin denied'})
        if any(k in self.headers for k in ('Transfer-Encoding', 'Content-Length', 'Content-Encoding')):
            return self.reply(400, {'error': 'unexpected body'})
        if 'X-Demo-Role' in self.headers:
            return self.reply(403, {'error': 'admin page denied'})
        if self.path == '/admin':
            try:
                page = PAGE.read_text(encoding='utf-8')
                if '__LOCAL_NONCE__' not in page or page.count('<script>') != 1:
                    raise ValueError('invalid page')
                nonce = secrets.token_urlsafe(32)
                page = page.replace('__LOCAL_NONCE__', self.server.refresh_nonce)
                page = page.replace('<script>', f'<script nonce="{nonce}">')
            except (ValueError, OSError):
                return self.reply(503, {'error': 'panel unavailable'})
            return self.reply(200, page, nonce)
        if self.path == '/admin/status':
            return self.status_reply()
        return self.reply(404, {'error': 'not found'})

    def status_reply(self):
        try:
            state = self.server.store.status()
        except Exception:
            return self.reply(503, {'error': 'status unavailable'})
        return self.reply(200, state)

    def read_body(self):
        lengths = self.headers.get_all('Content-Length', [])
        types = self.headers.get_all('Content-Type', [])
        if (any(k in self.headers for k in ('Transfer-Encoding', 'Content-Encoding', 'Expect'))
                or len(lengths) != 1 or not re.fullmatch('[1-9][0-9]{0,3}', lengths[0])
                or int(lengths[0]) > 4096 or len(types) != 1
                or not re.fullmatch('application/json(?:; *charset=utf-8)?', types[0].lower())):
            raise ValueError('invalid framing')
        size = int(lengths[0])
        raw = self.rfile.read(size)
        if len(raw) != size:
            raise ValueError('truncated body')
        return core.loads(raw)

    def do_POST(self):
        if not self.same_origin():
            return self.reply(403, {'error': 'origin denied'})
        roles = self.headers.get_all('X-Demo-Role', [])
        tokens = self.headers.get_all('X-Refresh-Nonce', [])
        store = self.server.store
        if self.path == '/admin/control':
            if (roles or len(tokens) != 1 or not tokens[0].isascii()
                    or not secrets.compare_digest(tokens[0], self.server.refresh_nonce)):
                return self.reply(403, {'error': 'control denied'})
            try:
                operation, args = command(self.read_body(), store)
            except (ValueError, OSError):
                return self.reply(400, {'error': 'invalid control'})
            try:
                operation(*args)
            except Exception:
                return self.reply(409, {'error': 'Action failed. Check the latest refresh event.'})
            return self.status_reply()
        if self.path == '/lookup':
            if roles != ['analyst'] or tokens:
                return self.reply(403, {'error': 'lookup denied'})
            try:
                request = self.read_body()
                core.validate_request(request)
            except (ValueError, OSError):
                return self.reply(400, {'error': 'invalid lookup'})
            try:
                result = store.lookup(request)
                if result['status'] not in OUTCOMES:
                    raise ValueError('invalid outcome')
            except Exception:
                return self.reply(503, {'error': 'lookup unavailable'})
            return self.reply(200, result)
        return self.reply(404, {'error': 'not found'})


def make_server(store):
    """Create a loopback-only server. No periodic work runs on startup."""
    server = LocalServer(('127.0.0.1', 0), Handler)
    server.store = store
    server.refresh_nonce = secrets.token_urlsafe(32)
    return server
