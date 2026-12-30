import unittest
import tempfile
from pathlib import Path

import challenge
import core


class EvidenceTests(unittest.TestCase):
    def test_frozen_cases(self):
        outcomes = challenge.score()
        self.assertEqual(outcomes['failed_case_ids'], [])
        self.assertEqual((outcomes['cases'], outcomes['rate_released'], outcomes['supported']), (26, 11, 5))

    def test_missing_or_inconsistent_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'demo.sqlite'
            core.ingest(db, 'demo.json', '2026-01-07', True, kind='synthetic')
            request = dict(ndc='00000000001', effective_date='2026-01-07', knowledge_date='2026-01-07', unit='EA')
            result = core.lookup(db, request)
        facts = dict(ndc=request['ndc'], unit='EA', price='2.10', citation=result['source_sha256'])
        self.assertEqual(core.explain(result, facts)['status'], 'supported')
        for field in ('ndc', 'unit', 'complete_source', 'source_sha256', 'observed_on',
                      'record_count', 'record_index', 'source_publication_date', 'source_kind'):
            with self.subTest(missing=field):
                broken = result.copy()
                del broken[field]
                self.assertEqual(core.explain(broken, facts), {'status': 'abstain'})
        for bad in [None, 1, {}, {'status': 'ok'}, dict(result, revision=True), dict(result, page_offset=1),
                    dict(result, observed_on='2026-01-05'), dict(result, record_count=1),
                    dict(result, complete_source=1), dict(result, candidate_price='2.10'),
                    dict(result, source_publication_date='2026-10-01'), dict(result, source_kind='cms')]:
            self.assertEqual(core.explain(bad, facts), {'status': 'abstain'})
        for bad in [None, [], '2.10', dict(facts, price=2.1), dict(facts, price='2.1'),
                    dict(facts, citation=''), dict(facts, patient_price='2.10'), dict(facts, unit=['EA'])]:
            self.assertEqual(core.explain(result, bad), {'status': 'abstain'})
