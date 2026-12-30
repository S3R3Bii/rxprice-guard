"""Independent assertions for time cutoffs, correction lineage, replay safety and recovery."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import core
import snapshot
from test_core import row

ASOF = '2026-01-07'
CODE = '00000000001'


class VersionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / 'test.sqlite'
        self.file = self.db.with_suffix('.json')

    def write(self, price, known=ASOF, complete=True, **metadata):
        self.file.write_text(json.dumps({'results': [row(CODE, ASOF, price)]}))
        return core.ingest(self.db, self.file, known, complete, kind='synthetic', **metadata)['sha256']

    def lookup(self, cutoff=ASOF, service=ASOF):
        return core.lookup(self.db, dict(ndc=CODE, effective_date=service, knowledge_date=cutoff, unit='EA'))

    def test_missing_inputs_and_bad_values_never_create_store(self):
        for payload in (b'null', b'[]', b'{}', b'{"results":[null]}', b'{"results":[],"results":[]}',
                        b'{"results":[NaN]}', b'{"results":[Infinity]}', b'\xff', b'{',
                        b'{"results":[1e9999999999999999999999999]}'):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.file.write_bytes(payload)
                core.ingest(self.db, self.file, ASOF, kind='synthetic')
        for price in (None, [], {}, True, '1e6', 'NaN', '0', '-1', ' 1', '0.0000000000001', '９'):
            with self.subTest(price=price), self.assertRaises(ValueError):
                self.write(price)
        self.assertFalse(self.db.exists())
        with self.assertRaises(sqlite3.OperationalError):
            self.lookup()
        self.assertFalse(self.db.exists())

    def test_temporal_and_coverage_integrity(self):
        original = row(CODE, ASOF, '3.00')
        for bad in [dict(effective_date='2026-01-08'), dict(as_of_date='2026-01-08'),
                    dict(as_of_date='2026-01-06', effective_date='2026-01-06'), dict(ndc_description=None),
                    dict(effective_date='2026-02-29'), dict(pricing_unit=['EA']), dict(ndc='１２３４５６７８９０１')]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.file.write_text(json.dumps({'results': [original, dict(original, **bad)]}))
                core.ingest(self.db, self.file, ASOF, True, kind='synthetic')
        for count in [True, 0, 2, -1, 1.5, '2']:
            self.file.write_text(json.dumps({'results': [original], 'count': count}))
            with self.assertRaises(ValueError):
                core.ingest(self.db, self.file, ASOF, True, kind='synthetic')
        for changes in [dict(complete=1), dict(complete='false'), dict(publication_date='2026-01-06'),
                        dict(publication_date='2026-01-08'), dict(expected_sha256='0' * 64)]:
            with self.assertRaises(ValueError):
                self.write('2.00', **changes)
        self.assertFalse(self.db.exists())

    def test_known_correction_without_future_leakage(self):
        first = self.write('1.2000', complete=False)
        second = self.write('2.30', '2026-01-10', supersedes=[first], publication_date='2026-01-08')
        self.assertEqual(self.lookup('2026-01-06')['status'], 'unavailable')
        for cutoff in [ASOF, '2026-01-08', '2026-01-09']:
            with self.subTest(cutoff=cutoff):
                r = self.lookup(cutoff)
                self.assertEqual((r['status'], r['candidate_price'], r['source_sha256']),
                                 ('partial_evidence', '1.2000', first))
                self.assertNotIn('nadac_per_unit', r)
        r = self.lookup('2026-01-10')
        self.assertEqual((r['revision'], r['source_sha256'], r['source_publication_date'], r['nadac_per_unit']),
                         (2, second, '2026-01-08', '2.30'))
        self.assertIsNone(r['source_url'])
        self.assertEqual(snapshot.inventory(self.db)[1]['supersedes'], [first])
        self.assertEqual(self.lookup('2026-01-12', '2026-01-08')['status'], 'stale')

    def test_parallel_files_require_explicit_resolution(self):
        a = self.write('1.10')
        b = self.write('1.20', '2026-01-08')
        # Same date and code, distinct files. Later arrival alone is insufficient.
        r = self.lookup('2026-01-08')
        self.assertEqual((r['status'], r['source_hashes']), ('conflict', sorted([a, b])))
        self.assertNotIn('nadac_per_unit', r)
        self.assertNotIn('candidate_price', r)
        c = self.write('1.30', '2026-01-09', supersedes=[a, b])
        self.assertEqual(self.lookup('2026-01-08'), r)
        self.assertEqual(self.lookup('2026-01-09')['source_sha256'], c)
        for links in [[a], [b], [c, c], ['0' * 64]]:
            with self.assertRaises(ValueError):
                self.write('1.50', '2026-01-10', supersedes=links)
        self.assertEqual(len(snapshot.inventory(self.db)), 3)

    def test_same_day_and_cross_date_replacements_rejected(self):
        a = self.write('1.00')
        with self.assertRaises(ValueError):
            self.write('1.25', ASOF, supersedes=[a])
        self.file.write_text(json.dumps({'results': [row(CODE, '2026-01-09', '1.26')]}))
        with self.assertRaises(ValueError):
            core.ingest(self.db, self.file, '2026-01-10', True, kind='synthetic', supersedes=[a])
        self.assertEqual(len(snapshot.inventory(self.db)), 1)

    def test_replay_cannot_rewrite_history(self):
        sha = self.write('1.230', complete=False)
        self.assertEqual(core.ingest(self.db, self.file, ASOF, kind='synthetic')['status'], 'already_ingested')
        for args in [dict(known='2026-01-09', complete=False), dict(complete=True),
                     dict(complete=False, publication_date=ASOF), dict(complete=False, supersedes=[sha])]:
            with self.assertRaises(ValueError):
                self.write('1.230', **args)
        self.assertEqual(len(snapshot.inventory(self.db)), 1)

    def test_transaction_failure_and_retry(self):
        previous = self.write('1.00')
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("CREATE TRIGGER interrupt BEFORE INSERT ON rate BEGIN SELECT RAISE(ABORT,'interrupt'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.write('2.00', '2026-01-09', supersedes=[previous])
        self.assertEqual(self.lookup('2026-01-09')['nadac_per_unit'], '1.00')
        self.assertEqual(len(snapshot.inventory(self.db)), 1)
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute('DROP TRIGGER interrupt')
        self.write('2.00', '2026-01-09', supersedes=[previous])
        self.assertEqual(self.lookup('2026-01-09')['nadac_per_unit'], '2.00')
        self.assertEqual(self.lookup()['nadac_per_unit'], '1.00')

    def test_removed_duplicate_or_modified_provenance_cannot_release(self):
        core.ingest(self.db, 'demo.json', ASOF, True, kind='synthetic')
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('DELETE FROM rate WHERE record_index=3')
        with self.assertRaisesRegex(RuntimeError, 'rows changed'):
            core.lookup(self.db, dict(ndc='00000000002', effective_date=ASOF, knowledge_date=ASOF, unit='EA'))
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE source SET observed_on='2026-01-08'")
        with self.assertRaisesRegex(RuntimeError, 'provenance'):
            self.lookup('2026-01-08')

    def test_legacy_database_untouched(self):
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute('CREATE TABLE source (id INTEGER)')
        old = self.db.read_bytes()
        with self.assertRaises(ValueError):
            self.write('1.23')
        with self.assertRaises(RuntimeError):
            self.lookup()
        self.assertEqual(self.db.read_bytes(), old)

    def test_decimal_equivalence_and_sql_reference(self):
        core.ingest(self.db, 'demo.json', ASOF, True, kind='synthetic')
        q = dict(ndc='00000000002', effective_date=ASOF, knowledge_date=ASOF, unit='EA')
        r = core.lookup(self.db, q)
        self.assertEqual((r['status'], r['record_indices']), ('duplicate', [2, 3]))
        sql = Path('queries.sql').read_text(encoding='utf-8')
        statements = '\n'.join(x for x in sql.splitlines() if not x.startswith('--')).split(';')
        self.assertEqual([s.strip() for s in statements if s.strip()], [core.HEADS, core.ROWS])
        with closing(sqlite3.connect(self.db)) as c:
            src = c.execute(statements[0], dict(service=ASOF, known=ASOF)).fetchone()
            rows = c.execute(statements[1], dict(source_id=src[0], ndc=q['ndc'], service=ASOF)).fetchall()
            self.assertEqual([v[3] for v in rows], ['4.00', '4.0'])
