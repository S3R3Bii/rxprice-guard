"""Exercise new editions without fetching CMS data or changing RC3 fixtures."""
from contextlib import closing
import csv
import hashlib
import io
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import annual
import batch_csv
import core
import snapshot


def row(code, day, *, effective=None, price='2.10', unit='EA'):
    return ['Example, fictional', f'{code:011}', price, effective or day, unit, '', '', '', '', '', '', day]


class BatchCsvTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage = Path(tmp.name)
        self.src = self.stage / 'source.csv'
        self.db = self.stage / 'snapshot.sqlite'
        self.rows = [row(1, '01/07/2026'), row(1, '01/14/2026', effective='01/16/2026'),
                     row(2, '01/14/2026', effective='01/10/2026', price='0.32650', unit='ML')]

    def prepare(self, header=None, **updates):
        data = io.StringIO(newline='')
        csv.writer(data).writerows([header or annual.HEADER, *self.rows])
        raw = data.getvalue().encode('utf-8-sig')
        self.src.write_bytes(raw)
        spec = dict(kind='synthetic', sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw),
                    rows=3, weeks={'2026-01-14': 2, '2026-01-07': 1}, observed_on='2026-01-15',
                    published_on='2026-01-15', uri=None, resource_id=None)
        return dict(spec, **updates)

    def reject(self, spec):
        with self.assertRaises(ValueError):
            batch_csv.build(self.src, self.stage, spec)
        self.assertEqual(list(self.stage.iterdir()), [self.src])

    def test_retains_offsets_and_withholds_future_rows(self):
        result = batch_csv.build(self.src, self.stage, self.prepare())
        self.assertEqual(result, dict(indexed=2, withheld=1, slices=2, newest='2026-01-14'))
        request = dict(ndc='00000000002', unit='ML', effective_date='2026-01-14', knowledge_date='2026-01-15')
        found = core.lookup(self.db, request)
        self.assertEqual(found['status'], 'partial_evidence')
        self.assertEqual(found['candidate_price'], '0.32650')
        self.assertFalse(found['complete_source'])
        self.assertIsNone(found['source_publication_date'])
        self.assertEqual(found['record_index'] + found['page_offset'], 3)
        self.assertEqual(core.lookup(self.db, dict(request, knowledge_date='2026-01-14'))['status'], 'unavailable')
        self.assertEqual(core.lookup(self.db, dict(request, effective_date='2026-01-15'))['status'], 'stale')
        self.assertEqual(core.lookup(self.db, dict(request, ndc='00000000001'))['status'], 'unmatched_or_uncovered')
        self.assertEqual(core.lookup(self.db, dict(request, unit='GM'))['status'], 'unit_mismatch')
        with (self.stage / 'held.csv').open(encoding='utf-8') as f:
            self.assertEqual(list(csv.reader(f))[1:], [['2', '2026-01-14', '00000000001', '2026-01-16', '2']])
        with (self.stage / 'weeks.csv').open(encoding='utf-8') as f:
            weeks = list(csv.reader(f))
        self.assertEqual(weeks[2][:-1], ['2026-01-14', '1', '2', '1', '1'])
        raw_slice = b''.join(self.src.read_bytes().splitlines(keepends=True)[2:])
        self.assertEqual(weeks[2][-1], hashlib.sha256(raw_slice).hexdigest())
        self.assertEqual(found['source_sha256'], weeks[2][-1])

    def test_rejects_wrong_bytes_or_inventory(self):
        for changes in [dict(sha256='0' * 64), dict(bytes=1), dict(rows=4), dict(observed_on='2026-01-12'),
                        dict(weeks={'2026-01-07': 2, '2026-01-14': 1}),
                        dict(weeks={'2026-01-07': 1, '2026-01-14': 1}, rows=2),
                        dict(weeks={'2026-01-07': 1, '2026-01-14': 3}, rows=4),
                        dict(header=annual.HEADER[::-1]),
                        dict(kind='cms', uri=core.ANNUAL_URL, resource_id=core.ANNUAL_ID)]:
            with self.subTest(changes=changes):
                self.reject(self.prepare(**changes))

    def test_validates_even_withheld_records_and_detects_duplicates(self):
        for column, value in [(0, ''), (1, '123'), (2, 'NaN'), (2, '0'), (3, '02/30/2026'),
                              (4, 'KG'), (11, '01/07/2026')]:
            with self.subTest(column=column):
                self.rows[1] = row(1, '01/14/2026', effective='01/16/2026')
                self.rows[1][column] = value
                self.reject(self.prepare())
        for price in ('0.32650', '99.00'):
            self.rows[1] = list(self.rows[2])
            self.rows[1][2] = price
            self.reject(self.prepare())

    def test_rollback_on_post_write_change(self):
        original = snapshot.write_source

        def damage(conn, metadata, rows):
            original(conn, metadata, rows)
            with conn:
                conn.execute("UPDATE rate SET price='999'")

        with patch.object(snapshot, 'write_source', side_effect=damage):
            self.reject(self.prepare())

    def test_does_not_overwrite_existing_snapshot(self):
        spec = self.prepare()
        batch_csv.build(self.src, self.stage, spec)
        before = self.db.read_bytes()
        with self.assertRaises(FileExistsError):
            batch_csv.build(self.src, self.stage, spec)
        self.assertEqual(self.db.read_bytes(), before)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT SUM(complete) FROM source').fetchone(), (0,))


if __name__ == '__main__':
    unittest.main()
