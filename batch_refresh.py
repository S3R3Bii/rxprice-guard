"""Opt-in, single-operator NADAC batches. Nothing polls, downloads or schedules on import."""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parent
if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(ROOT))

import annual
import batch_csv
import batch_source
import core

CATALOG = """
CREATE TABLE IF NOT EXISTS edition (
    sha TEXT PRIMARY KEY, folder TEXT UNIQUE NOT NULL, spec TEXT NOT NULL,
    summary TEXT NOT NULL, hashes TEXT NOT NULL, parent TEXT REFERENCES edition(sha)
);
CREATE TABLE IF NOT EXISTS control (
    id INTEGER PRIMARY KEY CHECK(id=1), kind TEXT NOT NULL,
    active TEXT REFERENCES edition(sha), enabled INTEGER NOT NULL DEFAULT 0,
    hours INTEGER NOT NULL DEFAULT 24, due TEXT, attempted TEXT, succeeded TEXT
);
CREATE TABLE IF NOT EXISTS event (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, action TEXT NOT NULL,
    outcome TEXT NOT NULL, detail TEXT NOT NULL
);
"""
FILES = ('source.csv', 'snapshot.sqlite', 'held.csv', 'weeks.csv', 'manifest.json')
MAX_AGE = 14  # Local review threshold, not a CMS service commitment.


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def log(conn, at, action, outcome, detail):
    conn.execute('INSERT INTO event(at,action,outcome,detail) VALUES (?,?,?,?)',
                 (at, action, outcome, detail))


def load(conn, sha):
    if sha is None:
        return None
    row = conn.execute('SELECT * FROM edition WHERE sha=?', (sha,)).fetchone()
    if row is None:
        raise ValueError('missing edition')
    return dict(row)


def describe(row):
    spec = json.loads(row['spec'])
    return dict(json.loads(row['summary']), **{k: spec[k] for k in
                ('sha256', 'observed_on', 'published_on', 'uri', 'kind', 'rows', 'resource_id')})


def lineage(conn, sha):
    seen = set()
    while sha is not None:
        if sha in seen:
            raise ValueError('cycle in version history')
        seen.add(sha)
        row = load(conn, sha)
        yield row
        sha = row['parent']


class Store:
    """The catalog transaction commits the pointer and its audit event together."""

    def __init__(self, root, manifest, kind='synthetic', *, allow_network=False, clock=utc_now):
        self.root = Path(os.path.abspath(root))
        self.manifest = Path(os.path.abspath(manifest))
        self.kind = kind
        self.clock = clock
        self.allow_network = allow_network
        if kind not in ('synthetic', 'cms') or type(allow_network) is not bool:
            raise ValueError('invalid source mode')
        if allow_network and kind != 'cms':
            raise ValueError('network requires an explicit CMS intake')
        if ROOT == self.root.resolve() or ROOT in self.root.resolve().parents:
            raise ValueError('keep operational data outside the checkout')
        self.root.mkdir(parents=True, exist_ok=True)
        batch_source._plain_path(self.root, directory=True)
        self.catalog = self.root / 'catalog.sqlite'
        if self.catalog.exists() or self.catalog.is_symlink():
            batch_source._plain_path(self.catalog)
        self.editions = self.root / 'editions'
        self.editions.mkdir(exist_ok=True)
        batch_source._plain_path(self.editions, directory=True)
        with closing(self._connection()) as conn, conn:
            conn.executescript(CATALOG)
            conn.execute('INSERT OR IGNORE INTO control(id,kind) VALUES(1,?)', (kind,))
            if self._control(conn)['kind'] != kind:
                raise ValueError('use separate stores for synthetic and CMS inputs')

    def _connection(self):
        conn = sqlite3.connect(self.catalog, timeout=3)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('PRAGMA synchronous=FULL')
        return conn

    @staticmethod
    def _control(conn):
        return conn.execute('SELECT * FROM control WHERE id=1').fetchone()

    @contextmanager
    def _write(self):
        with closing(self._connection()) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            yield conn, self._control(conn)

    def _verify(self, row, *, full=False):
        path = self.editions / row['folder']
        if path.parent != self.editions or len(row['folder']) != 32:
            raise ValueError('unexpected directory')
        batch_source._plain_path(path, directory=True)
        hashes = json.loads(row['hashes'])
        if set(hashes) != set(FILES) or row['sha'] != hashes['source.csv']:
            raise ValueError('broken inventory')
        if {p.name for p in path.iterdir()} != set(FILES):
            raise ValueError('unexpected artifact or database sidecar')
        for name in FILES if full else ('snapshot.sqlite', 'manifest.json'):
            batch_source._plain_path(path / name)
            if annual.sha(path / name) != hashes[name]:
                raise ValueError('artifact digest mismatch')
        if json.loads((path / 'manifest.json').read_bytes()) != json.loads(row['spec']):
            raise ValueError('edition metadata changed')
        return path / 'snapshot.sqlite'

    def configure(self, enabled, interval_hours):
        if type(enabled) is not bool or type(interval_hours) is not int or not 1 <= interval_hours <= 168:
            raise ValueError('invalid cadence')
        with self._write() as (conn, _):
            now = self.clock()
            due = (now + timedelta(hours=interval_hours)).isoformat() if enabled else None
            conn.execute('UPDATE control SET enabled=?,hours=?,due=? WHERE id=1',
                         (int(enabled), interval_hours, due))
            log(conn, now.isoformat(), 'configure', 'enabled' if enabled else 'disabled',
                f'{interval_hours} h interval. External trigger required.')

    def _candidate(self, conn, ctl, today):
        spec = batch_source.load_spec(self.manifest, today)
        sha = spec['sha256']
        if spec['kind'] != self.kind:
            raise ValueError('wrong source type')
        old = load(conn, ctl['active'])
        if old is not None:
            prior = json.loads(old['spec'])
            if old['sha'] == sha:
                if prior != spec:
                    raise ValueError('repeated bytes with different provenance')
                # Repeated local files must still match their pin. An unchanged remote
                # manifest needs no download when the retained bytes pass verification.
                if not self.allow_network:
                    with tempfile.TemporaryDirectory(dir=self.root) as scratch:
                        batch_source.stage(spec, self.manifest, Path(scratch) / 'source.csv')
                self._verify(old, full=True)
                return 'unchanged', sha
            if (spec['observed_on'] <= prior['observed_on'] or max(spec['weeks']) < max(prior['weeks'])
                    or not set(prior['weeks']).issubset(spec['weeks'])
                    or spec['resource_id'] != prior['resource_id']):
                raise ValueError('conflicting or older release')
        if conn.execute('SELECT 1 FROM edition WHERE sha=?', (sha,)).fetchone():
            raise ValueError('edition withdrawn by rollback')
        if self.kind == 'cms' and sha != core.ANNUAL_SHA:
            if spec['observed_on'] != today or (core.day(today) - core.day(max(spec['weeks']))).days > MAX_AGE:
                raise ValueError('new CMS releases need current observation and fresh evidence')
        with tempfile.TemporaryDirectory(dir=self.root) as scratch:
            staging = Path(scratch) / 'edition'
            staging.mkdir()
            batch_source.stage(spec, self.manifest, staging / 'source.csv', self.allow_network)
            summary = batch_csv.build(staging / 'source.csv', staging, spec)
            if summary['indexed'] + summary['withheld'] != spec['rows']:
                raise ValueError('unreconciled batch')
            encoded = json.dumps(spec, sort_keys=True, indent=2)
            (staging / 'manifest.json').write_bytes(encoded.encode())
            hashes = {name: annual.sha(staging / name) for name in FILES}
            if hashes['source.csv'] != sha or batch_source.load_spec(self.manifest, today) != spec:
                raise ValueError('intake changed')
            # A crash after rename can leave an unreferenced folder, never an active partial build.
            folder = uuid.uuid4().hex
            staging.rename(self.editions / folder)
            conn.execute('INSERT INTO edition VALUES (?,?,?,?,?,?)',
                         (sha, folder, encoded, json.dumps(summary), json.dumps(hashes), ctl['active']))
            self._verify(load(conn, sha), full=True)
            conn.execute('UPDATE control SET active=? WHERE id=1', (sha,))
        return 'promoted', sha

    def _run(self, scheduled):
        action = 'tick' if scheduled else 'refresh'
        error = None
        with self._write() as (conn, ctl):
            now = self.clock()
            at = now.isoformat()
            if scheduled and (not ctl['enabled'] or not ctl['due'] or ctl['due'] > at):
                log(conn, at, action, 'skipped', 'Disabled' if not ctl['enabled'] else 'Not due')
                return 'skipped'
            conn.execute('UPDATE control SET attempted=? WHERE id=1', (at,))
            if ctl['enabled']:
                due = (now + timedelta(hours=ctl['hours'])).isoformat()
                conn.execute('UPDATE control SET due=? WHERE id=1', (due,))
            conn.execute('SAVEPOINT candidate')
            try:
                outcome, sha = self._candidate(conn, ctl, now.date().isoformat())
                conn.execute('UPDATE control SET succeeded=? WHERE id=1', (self.clock().isoformat(),))
                log(conn, self.clock().isoformat(), action, outcome, sha)
                conn.execute('RELEASE candidate')
            except Exception as exc:
                conn.execute('ROLLBACK TO candidate')
                conn.execute('RELEASE candidate')
                # Log only predefined categories, never paths, headers or CSV values.
                reason = {
                    'release byte count or digest mismatch': 'File does not match the approved size or hash',
                    'repeated bytes with different provenance': 'Source metadata conflicts with retained bytes',
                    'conflicting or older release': 'Conflicting or older edition',
                    'edition withdrawn by rollback': 'Previously withdrawn edition',
                    'artifact digest mismatch': 'Retained artifact failed verification',
                    'new CMS releases need current observation and fresh evidence': 'Review observation and freshness',
                    'weekly inventory has a gap or irregular interval': 'Weekly gap',
                    'expected raw weekly counts do not reconcile': 'Weekly totals do not reconcile',
                }
                error = reason.get(str(exc), type(exc).__name__ + ' during intake or validation')
                log(conn, self.clock().isoformat(), action, 'failed', error + ' · Previous selection retained')
        if error:
            raise ValueError('batch failed: ' + error)
        return outcome

    def refresh(self):
        return self._run(False)

    def tick(self):
        return self._run(True)

    def rollback(self, sha256):
        failed = False
        with self._write() as (conn, ctl):
            now = self.clock().isoformat()
            try:
                prior = next(row for row in lineage(conn, ctl['active'])
                             if row['sha'] == sha256 and row['sha'] != ctl['active'])
                self._verify(prior, full=True)
            except (StopIteration, ValueError, OSError):
                failed = True
                log(conn, now, 'rollback', 'failed', 'Select a verified predecessor')
            else:
                conn.execute('UPDATE control SET active=?,enabled=0,due=NULL WHERE id=1', (sha256,))
                log(conn, now, 'rollback', 'restored', sha256 + ' · Schedule disabled')
        if failed:
            raise ValueError('rollback refused')

    def status(self):
        with closing(self._connection()) as conn:
            conn.execute('BEGIN')
            ctl = self._control(conn)
            history = list(lineage(conn, ctl['active']))
            events = [dict(r) for r in conn.execute(
                'SELECT at,action,outcome,detail FROM event ORDER BY id DESC LIMIT 30')]
        active = describe(history[0]) if history else None
        freshness = 'empty'
        if active:
            age = (self.clock().date() - core.day(active['newest'])).days
            try:
                self._verify(history[0])
                freshness = 'current' if 0 <= age <= MAX_AGE else 'stale'
            except (ValueError, OSError):
                freshness = 'invalid'
        return dict(enabled=bool(ctl['enabled']), interval_hours=ctl['hours'], next_due=ctl['due'],
                    last_attempt=ctl['attempted'], last_success=ctl['succeeded'], source=self.kind,
                    active=active, freshness=freshness, history=[describe(r) for r in history], events=events)

    def lookup(self, request):
        core.validate_request(request)
        with closing(self._connection()) as conn:
            conn.execute('BEGIN')
            row = next((r for r in lineage(conn, self._control(conn)['active'])
                        if describe(r)['observed_on'] <= request['knowledge_date']), None)
        if not row:
            return {'status': 'unavailable', 'reason': 'no eligible release known by cutoff'}
        db = self._verify(row)
        answer = core.lookup(db, request)
        answer.update(edition_sha256=row['sha'], release_published_on=describe(row)['published_on'])
        if 'record_index' in answer:
            answer['csv_record_number'] = answer['page_offset'] + answer['record_index']
        if answer['status'] == 'partial_evidence':
            answer['reason'] = 'Review only. A file match cannot prove interval coverage or publication history.'
        return answer
