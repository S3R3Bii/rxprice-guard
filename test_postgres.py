"""Opt-in isolated PostgreSQL parity and permission tests."""
from contextlib import closing, contextmanager
import json
import os
import sqlite3
import unittest
import uuid
import core
import test_core

ENABLED = os.environ.get('RX_RUN_ISOLATED_PG') == 'disposable'

def drop_test_schema(dsn, name):
    import psycopg
    from psycopg import sql
    with psycopg.connect(dsn) as db:
        db.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(name)))

@contextmanager
def empty_schema(admin, reader):
    """Fresh objects for one import, always under an isolated temporary schema."""
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    import pg_backend
    name = 'rx_test_' + uuid.uuid4().hex
    schema = sql.Identifier(name)
    with psycopg.connect(reader) as db:
        user = sql.Identifier(db.execute('SELECT current_user').fetchone()[0])
    with psycopg.connect(admin) as db:
        db.execute(sql.SQL('CREATE SCHEMA {}').format(schema))
    try:
        opts = '-c search_path=' + name
        owner_dsn = make_conninfo(admin, options=opts)
        pg_backend.init(owner_dsn)
        with psycopg.connect(admin) as db:
            db.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(schema, user))
            db.execute(sql.SQL('GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}').format(schema, user))
        yield owner_dsn, make_conninfo(reader, options=opts)
    finally:
        drop_test_schema(admin, name)


@unittest.skipUnless(ENABLED, 'real PostgreSQL requires explicit disposable database opt-in')
class PostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ADMIN = os.environ['RX_TEST_PG_ADMIN']
        READER = os.environ['RX_TEST_PG_READ']
        import psycopg
        import pg_backend
        cls.psycopg, cls.pg = psycopg, pg_backend
        cls.fixture = test_core.CoreTests()
        cls.fixture.setUp()
        cls.addClassCleanup(cls.fixture.tearDown)
        synthetic = cls.fixture.p / 'revision.json'
        synthetic.write_text('{"results":[{"ndc":"00000000001","ndc_description":"Synthetic",'
                             '"effective_date":"2026-01-08","as_of_date":"2026-01-08",'
                             '"nadac_per_unit":"2.70000","pricing_unit":"EA"}]}')
        original = cls.fixture.load(cls.fixture.second, '2026-01-08', True, 'b.json')
        core.ingest(cls.fixture.db, synthetic, '2026-01-10', False, kind='synthetic',
                    publication_date='2026-01-09', supersedes=[original['sha256']])
        identity = 'SELECT current_user,current_database(),inet_server_addr(),inet_server_port()'
        with psycopg.connect(ADMIN) as db:
            a = db.execute(identity).fetchone()
        with psycopg.connect(READER) as db:
            r = db.execute(identity).fetchone()
        if a[0] == r[0] or a[1:] != r[1:]:
            raise ValueError('use distinct roles on the same test database')
        cls.scope = empty_schema(ADMIN, READER)
        cls.admin, cls.reader = cls.scope.__enter__()
        cls.addClassCleanup(cls.scope.__exit__, None, None, None)
        pg_backend.import_snapshot(cls.admin, cls.fixture.db)

    def test_parity(self):
        cases = [
            ('00000000001','2026-01-01','2026-01-08','EA'),
            ('00000000001','2026-01-08','2026-01-08','EA'),
            ('00000000001','2025-12-31','2026-01-08','EA'),
            ('00000000001','2026-01-08','2026-01-08','ML'),
            ('99999999999','2026-01-08','2026-01-08','EA'),
            ('00000000001','2026-01-08','2026-01-07','EA'),
            ('00000000001','2026-12-01','2026-01-08','EA'),
            ('00000000002','2026-01-08','2026-01-08','EA'),
            ('00000000003','2026-01-08','2026-01-08','EA'),
            ('00000000001','2026-01-08','2026-01-09','EA'),
            ('00000000001','2026-01-08','2026-01-10','EA'),
            ('00000000002','2026-01-08','2026-01-10','EA'),
        ]
        for args in cases:
            with self.subTest(args=args):
                req = dict(zip(('ndc','effective_date','knowledge_date','unit'),args))
                self.assertEqual(core.lookup(self.fixture.db,req),self.pg.lookup(self.reader,req))

    def test_reader_cannot_write(self):
        with self.psycopg.connect(self.reader) as db:
            with self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
                db.execute('DELETE FROM rate')

    def test_reimport_does_not_overwrite(self):
        with self.assertRaisesRegex(ValueError, 'empty'):
            self.pg.import_snapshot(self.admin, self.fixture.db)

    def test_original_scale_and_cutoff(self):
        req = dict(ndc='00000000001', effective_date='2026-01-08', knowledge_date='2026-01-10', unit='EA')
        result = self.pg.lookup(self.reader, req)
        self.assertEqual((result['status'], result['revision'], result['candidate_price']),
                         ('partial_evidence', 2, '2.70000'))
        self.assertEqual(self.pg.lookup(self.reader, dict(req, knowledge_date='2026-01-09'))['nadac_per_unit'],
                         '2.00')

    def test_reader_has_no_mutating_privileges(self):
        with self.psycopg.connect(self.reader) as db:
            for table in ('source', 'rate', 'supersession'):
                flags = db.execute("SELECT has_table_privilege(current_user,%s,'SELECT'), "
                                   "has_table_privilege(current_user,%s,'INSERT,UPDATE,DELETE,TRUNCATE')",
                                   (table, table)).fetchone()
                self.assertEqual(flags, (True, False))
            self.assertFalse(db.execute("SELECT has_schema_privilege(current_user,current_schema(),'CREATE')").fetchone()[0])

    def test_malformed_rejected(self):
        req = {'ndc':"1' OR '1'='1", 'effective_date':'2026-01-08', 'knowledge_date':'2026-01-08', 'unit':'EA'}
        with self.assertRaises(ValueError):
            self.pg.lookup(self.reader,req)

    def test_frozen_challenge_parity(self):
        import challenge
        cases = challenge.cases()
        self.assertEqual(len(cases), 26)
        with empty_schema(self.admin, self.reader) as (owner, reader):
            for number, case in enumerate(cases):
                with self.subTest(case=case['id']):
                    src = self.fixture.p / f'case{number}.json'
                    db = src.with_suffix('.sqlite')
                    src.write_text(json.dumps({'results': case['results']}, sort_keys=True,
                                              separators=(',', ':')), encoding='utf-8')
                    core.ingest(db, src, case['observed_on'], case['complete'], kind='synthetic')
                    self.pg.import_snapshot(owner, db)
                    expected = core.lookup(db, case['request'])
                    actual = self.pg.lookup(reader, case['request'])
                    self.assertEqual(actual, expected)
                    self.assertEqual(actual['status'], case['expected_status'])
                    self.assertEqual(actual.get('nadac_per_unit'), case['expected_price'])
                    # This schema was created by empty_schema solely for this test.
                    with self.psycopg.connect(owner) as target:
                        target.execute('TRUNCATE rate, source, supersession')

    def test_failed_import_rolls_back_first_source(self):
        bad = self.fixture.p / 'damaged.sqlite'
        with closing(sqlite3.connect(self.fixture.db)) as src, closing(sqlite3.connect(bad)) as db:
            src.backup(db)
            with db:
                db.execute("UPDATE rate SET price='9.99' WHERE source_id=2")
        with empty_schema(self.admin, self.reader) as (owner, reader):
            with self.assertRaisesRegex(ValueError, 'digest'):
                self.pg.import_snapshot(owner, bad)
            with self.psycopg.connect(reader) as db:
                counts = db.execute('SELECT (SELECT count(*) FROM source), (SELECT count(*) FROM rate), '
                                    '(SELECT count(*) FROM supersession)').fetchone()
                self.assertEqual(counts, (0, 0, 0))
            self.pg.import_snapshot(owner, self.fixture.db)
            req = dict(ndc='00000000001', unit='EA', effective_date='2026-01-08', knowledge_date='2026-01-10')
            self.assertEqual(self.pg.lookup(reader, req), core.lookup(self.fixture.db, req))

    def test_reader_mutations_blocked_and_read_transaction_isolated(self):
        from psycopg.rows import dict_row
        with self.psycopg.connect(self.reader) as db:
            for command in ("UPDATE rate SET price=0 WHERE false", 'INSERT INTO rate DEFAULT VALUES',
                            'TRUNCATE rate', 'CREATE TABLE unauthorized (id int)'):
                with self.subTest(command=command), self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
                    with db.transaction(force_rollback=True):
                        db.execute(command)
        with self.psycopg.connect(self.reader, row_factory=dict_row) as db:
            req = dict(ndc='00000000001', unit='EA', effective_date='2026-01-08', knowledge_date='2026-01-10')
            self.pg.select(db, req)
            flags = db.execute("SELECT current_setting('transaction_read_only') AS access, "
                               "current_setting('transaction_isolation') AS isolation").fetchone()
            self.assertEqual(flags, {'access': 'on', 'isolation': 'repeatable read'})
