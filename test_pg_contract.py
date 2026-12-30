"""Exercise the adapter on a SQL test double. These checks are not PostgreSQL executions."""
import json
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

import core
import pg_backend as pg
import snapshot
from test_core import row


class Cursor:
    def __init__(self, sql):
        self.sql = sql

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.sql.close()

    def executemany(self, sql, rows):
        return self.sql.executemany(sql.replace('%s', '?'), rows)


class AdapterDouble:
    """Map psycopg placeholders into a separate in-memory target and simulate date decoding."""
    def __init__(self):
        self.conn = sqlite3.connect(':memory:')
        snapshot.initialize(self.conn)
        self.conn.execute('ALTER TABLE rate ADD COLUMN price_repr TEXT NOT NULL')
        self.commands = []

    def cursor(self):
        return Cursor(self.conn.cursor())

    def execute(self, statement, args=()):
        self.commands.append(statement)
        if statement in (pg.READ_ONLY, 'LOCK TABLE source, rate, supersession IN ACCESS EXCLUSIVE MODE'):
            return
        if isinstance(args, dict):
            args = {k: pg.iso(v) for k, v in args.items()}
        sql = re.sub(r'%\(([a-z_]+)\)s', r':\1', statement).replace('%s', '?')
        return self.conn.execute(sql, args)

    def begin_reader(self):
        self.conn.execute('PRAGMA query_only=ON')
        def decode(cursor, values):
            result = dict(zip([x[0] for x in cursor.description], values))
            for key in ('snapshot_date', 'publication_date', 'observed_on', 'effective'):
                if result.get(key):
                    result[key] = date.fromisoformat(result[key])
            return result
        self.conn.row_factory = decode


class AdapterContract(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.src = self.root / 'input.sqlite'
        self.target = AdapterDouble()
        self.addCleanup(self.target.conn.close)
        self.req = dict(ndc='00000000001', effective_date='2026-01-07',
                        knowledge_date='2026-01-07', unit='EA')
        self.sha = core.ingest(self.src, 'demo.json', '2026-01-07', True, kind='synthetic')['sha256']

    def test_copy_and_lookup_matrix(self):
        # An unrelated replacement creates a conflict until both sources are explicitly reconciled.
        for cutoff, price in [('2026-01-08', '7.00'), ('2026-01-09', '7.50000')]:
            f = self.root / 'source.json'
            f.write_text(json.dumps({'results': [row(self.req['ndc'], '2026-01-07', price)]}))
            links = [] if cutoff.endswith('08') else [self.sha, second]
            saved = core.ingest(self.src, f, cutoff, False, kind='synthetic',
                                supersedes=links, publication_date=cutoff)
            second = saved['sha256']
        with self.target.conn:
            pg.copy_into(self.target, self.src)
        self.assertEqual(self.target.conn.execute('SELECT count(*) FROM supersession').fetchone()[0], 2)
        self.target.conn.execute("UPDATE rate SET price='2.1' WHERE price_repr='2.10'")
        self.target.begin_reader()
        for change, expected in [
            ({}, 'ok'), ({'unit': 'ML'}, 'unit_mismatch'),
            ({'knowledge_date': '2026-01-06'}, 'unavailable'),
            ({'knowledge_date': '2026-01-08'}, 'conflict'),
            ({'knowledge_date': '2026-01-09'}, 'partial_evidence'),
            ({'ndc': '00000000002'}, 'duplicate'), ({'ndc': '00000000003'}, 'conflict'),
            ({'ndc': '99999999999'}, 'unmatched_or_uncovered'), ({'effective_date': '2026-01-08'}, 'stale')
        ]:
            req = dict(self.req, **change)
            with self.subTest(request=req):
                self.target.commands.clear()
                output = pg.select(self.target, req)
                self.assertEqual(self.target.commands[0], 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
                self.assertEqual(output['status'], expected)
                self.assertEqual(output, core.lookup(self.src, req))
                self.assertTrue(all(req['ndc'] not in sql for sql in self.target.commands))

    def test_copy_rejects_nonempty_destination(self):
        with self.target.conn:
            pg.copy_into(self.target, self.src)
        with self.assertRaisesRegex(ValueError, 'empty'):
            pg.copy_into(self.target, self.src)

    def test_corrupt_input_is_not_transferred(self):
        with closing(sqlite3.connect(self.src)) as source, source:
            source.execute("UPDATE rate SET price='8.00' WHERE id=1")
        with self.assertRaisesRegex(ValueError, 'digest'), self.target.conn:
            pg.copy_into(self.target, self.src)
        self.assertEqual(self.target.conn.execute('SELECT count(*) FROM source').fetchone()[0], 0)

    def test_invalid_request_fails_before_driver(self):
        for change in [dict(ndc="1' OR 1=1"), dict(unit=[]), dict(knowledge_date='2025-02-29')]:
            with self.assertRaises(ValueError):
                pg.lookup(None, dict(self.req, **change))
