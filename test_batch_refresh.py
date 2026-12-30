"""Exercise promotion, recovery, lineage and opt-in scheduling with a controlled clock."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import batch_refresh
import refresh_demo


class RefreshTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        # The offline runner redirects temporary files under its own staging folder.
        for module in (batch_refresh, refresh_demo):
            stop = patch.object(module, 'ROOT', root / 'checkout')
            stop.start()
            self.addCleanup(stop.stop)
        self.now = datetime(2026, 1, 14, 12, tzinfo=timezone.utc)
        self.inbox = root / 'input'
        self.path = refresh_demo.write_example(self.inbox, 1)
        self.store = batch_refresh.Store(root / 'local', self.path, clock=lambda: self.now)
        self.csv = self.inbox / 'release.csv'

    def active(self):
        return self.store.status()['active']['sha256']

    def read(self, day='07', known='14', ndc='00000000001', unit='EA'):
        return self.store.lookup(dict(ndc=ndc, unit=unit, effective_date='2026-01-' + day,
                                      knowledge_date='2026-01-' + known))

    def test_manual_replay_and_two_cutoffs(self):
        self.assertIsNone(self.store.status()['active'])
        self.assertEqual(self.store.refresh(), 'promoted')
        first = self.active()
        self.assertEqual(self.store.refresh(), 'unchanged')
        self.assertEqual(len(self.store.status()['history']), 1)
        self.assertEqual(self.read(known='06')['status'], 'unavailable')
        refresh_demo.write_example(self.inbox, 2)
        self.store.refresh()
        self.assertEqual(self.read(known='07')['edition_sha256'], first)
        self.assertEqual(self.read(known='07')['candidate_price'], '2.10')
        self.assertEqual(self.read('14','07')['status'], 'stale')
        today = self.read('14')
        self.assertEqual(today['candidate_price'], '2.40')
        self.assertFalse(today['complete_source'])
        self.assertEqual(today['csv_record_number'], 5)
        self.assertNotIn('nadac_per_unit', today)
        self.assertEqual(self.read('14', ndc='00000000004')['status'], 'unmatched_or_uncovered')
        self.assertEqual(self.read('14', unit='ML')['status'], 'unit_mismatch')
        self.assertFalse(self.store.status()['enabled'])

    def test_off_on_due_off_with_no_early_reads(self):
        with patch('batch_source.load_spec', side_effect=AssertionError('unexpected intake')):
            self.assertEqual(self.store.tick(), 'skipped')
            self.store.configure(True, 6)
            self.now += timedelta(hours=5, minutes=59)
            self.assertEqual(self.store.tick(), 'skipped')
        self.now += timedelta(minutes=1)
        self.assertEqual(self.store.tick(), 'promoted')
        self.assertEqual(self.store.tick(), 'skipped')
        self.store.configure(False, 24)
        self.now += timedelta(days=28)
        self.path.unlink()
        self.assertEqual(self.store.tick(), 'skipped')
        self.assertEqual(self.store.status()['freshness'], 'stale')
        self.assertIsNone(self.store.status()['next_due'])

    def test_corruption_and_missing_input_preserve_good_pointer(self):
        self.store.refresh()
        old = self.active()
        self.csv.write_bytes(b'corrupt')
        with self.assertRaises(ValueError):
            self.store.refresh()
        refresh_demo.write_example(self.inbox, 2)
        self.csv.write_bytes(self.csv.read_bytes()[:-10])
        with self.assertRaises(ValueError):
            self.store.refresh()
        self.csv.unlink()
        with self.assertRaises(ValueError):
            self.store.refresh()
        self.assertEqual(self.active(), old)
        self.assertEqual(self.read()['candidate_price'], '2.10')
        self.assertEqual([e['outcome'] for e in self.store.status()['events'][:3]], ['failed']*3)

    def test_atomic_failure_after_rename_and_retry(self):
        self.store.refresh()
        old = self.active()
        refresh_demo.write_example(self.inbox, 2)
        with patch.object(self.store, '_verify', side_effect=OSError('readback failed')):
            with self.assertRaises(ValueError):
                self.store.refresh()
        self.assertEqual(self.active(), old)
        self.assertEqual(len(self.store.status()['history']), 1)
        self.assertEqual(self.store.refresh(), 'promoted')
        self.assertNotEqual(self.active(), old)

    def test_rollback_validates_predecessor_and_disarms_schedule(self):
        self.store.refresh()
        old = self.active()
        refresh_demo.write_example(self.inbox, 2)
        self.store.refresh()
        self.store.configure(True, 2)
        self.store.rollback(old)
        self.assertEqual(self.active(), old)
        self.assertFalse(self.store.status()['enabled'])
        self.assertEqual(self.read('14')['status'], 'stale')
        with self.assertRaises(ValueError):
            self.store.refresh()
        self.assertEqual(len(list(self.store.editions.iterdir())), 2)
        self.assertEqual(self.store.status()['events'][1]['outcome'], 'restored')

    def test_snapshot_tamper_blocks_result_and_rollback(self):
        self.store.refresh()
        first = self.active()
        db = next(self.store.editions.glob('*/snapshot.sqlite'))
        refresh_demo.write_example(self.inbox, 2)
        self.store.refresh()
        second = self.active()
        db.write_bytes(b'bad')
        with self.assertRaises(ValueError):
            self.store.rollback(first)
        self.assertEqual(self.active(), second)
        with self.assertRaises(ValueError):
            self.read(known='07')
        current = next(f for f in self.store.editions.glob('*/snapshot.sqlite') if f != db)
        current.write_bytes(b'bad')
        self.assertEqual(self.store.status()['freshness'], 'invalid')
        with self.assertRaises(ValueError):
            self.read('14')

    def test_conflicting_vintage_cannot_rewrite_history(self):
        self.store.refresh()
        old = self.active()
        spec = json.loads(self.path.read_bytes())
        raw = self.csv.read_bytes().replace(b'2.10', b'9.00')
        self.csv.write_bytes(raw)
        spec['sha256'] = hashlib.sha256(raw).hexdigest()
        self.path.write_text(json.dumps(spec))
        with self.assertRaises(ValueError):
            self.store.refresh()
        self.assertEqual(self.active(), old)
        spec['observed_on'] = '2026-01-14'
        self.path.write_text(json.dumps(spec))
        self.store.refresh()
        self.assertEqual(self.read(known='13')['candidate_price'], '2.10')
        self.assertEqual(self.read(known='14')['candidate_price'], '9.00')

    def test_transaction_audit_failure_cannot_publish(self):
        self.store.refresh()
        old = self.active()
        refresh_demo.write_example(self.inbox, 2)
        with closing(sqlite3.connect(self.store.catalog)) as conn:
            conn.execute("""CREATE TRIGGER stop_event BEFORE INSERT ON event
                            BEGIN SELECT RAISE(ABORT,'simulated failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.refresh()
        self.assertEqual(self.active(), old)
        self.assertEqual(len(self.store.status()['history']), 1)

    def test_strict_configuration_and_no_mixed_store(self):
        for enabled, interval in ((1, 3), (True, True), (False, 0), (True, 169)):
            with self.assertRaises(ValueError):
                self.store.configure(enabled, interval)
        with self.assertRaises(ValueError):
            batch_refresh.Store(self.store.root, self.path, 'cms')
        with self.assertRaises(ValueError):
            batch_refresh.Store(self.store.root, self.path, allow_network=True)


if __name__ == '__main__':
    unittest.main()
