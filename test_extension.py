"""Fast release checks for the annual-file path and optional model experiment."""
from pathlib import Path
import csv
import json
import tempfile
import unittest
from unittest.mock import patch

import annual
import blind_review
import core
import desk
import model_check
import server


class AnnualTests(unittest.TestCase):
    def test_future_row_is_held_without_changing_its_date(self):
        fields = ['Synthetic', '00000000001', '1.20', '01/09/2026', 'EA', '', '', '', '', '', '', '01/07/2026']
        row, exception = annual.parse_record(fields, 1)
        self.assertIsNone(row)
        self.assertEqual(exception, ('2026-01-07','00000000001','2026-01-09',2))
        for index, value in [(1,'bad'),(2,'-1'),(3,'02/29/2026'),(4,'XX'),(11,'1/7/2026')]:
            invalid = fields[:]
            invalid[index] = value
            with self.assertRaises(ValueError):
                annual.parse_record(invalid, 1)

    def test_partial_download_never_installed(self):
        with tempfile.TemporaryDirectory() as d:
            raw = Path(d) / 'tiny.csv'
            raw.write_bytes(b'truncated')
            target = Path(d) / 'ready'
            with self.assertRaises(ValueError):
                annual.build(raw, target)
            self.assertFalse(target.exists())
            target.mkdir()
            with self.assertRaises(FileExistsError):
                annual.build(raw, target)
            with self.assertRaises(FileExistsError):
                annual.fetch(raw)
            self.assertEqual(raw.read_bytes(), b'truncated')

    def test_weekly_positions_and_duplicate_detection(self):
        with tempfile.TemporaryDirectory() as d:
            raw = Path(d) / 'tiny.csv'
            first = ['Synthetic', '00000000001', '1.20', '01/09/2026', 'EA', '', '', '', '', '', '', '01/07/2026']
            second = first[:]
            second[1], second[3] = '00000000002', '01/07/2026'
            for extra in [second, first]:
                with raw.open('w', newline='') as out:
                    csv.writer(out).writerows([annual.HEADER, first, extra])
                with patch.object(core, 'ANNUAL_SHA', annual.sha(raw)):
                    if extra is first:
                        with self.assertRaisesRegex(ValueError, 'competing'):
                            list(annual.iter_slices(raw))
                    else:
                        week, = annual.iter_slices(raw)
                        self.assertEqual(week[2][0][0], 2)
                        self.assertEqual(week[3][0][0], 1)

    def test_local_synthetic_start_and_corrupt_annual(self):
        with tempfile.TemporaryDirectory() as d, patch.multiple(server, ROOT=None, DB=None, LOOKUP=None):
            root = Path(d)
            desk.configure(root)
            self.assertEqual(server.LOOKUP(server.DB, dict(ndc='00000000001', unit='EA',
                             effective_date='2026-01-07', knowledge_date='2026-01-07'))['status'], 'ok')
            (root / 'receipt.json').write_text(json.dumps(dict(raw_sha256=core.ANNUAL_SHA,
                scope='all', sha256={'snapshot.sqlite':'0'*64})))
            (root / 'snapshot.sqlite').write_bytes(b'invalid')
            with self.assertRaises(ValueError):
                desk.configure(root, root)


class ModelTests(unittest.TestCase):
    def test_only_explicit_yes_can_support(self):
        self.assertEqual(model_check.decision('YES [end of text]\r\n'), 'YES')
        self.assertEqual(model_check.decision('NO'), 'NO')
        for output in ('', 'Yes', 'YES because', 'YES NO', 'recommend approval', 'yes'):
            self.assertEqual(model_check.decision(output), 'INVALID')

    def test_result_summary_recomputed_from_individual_responses(self):
        data = json.loads(Path('model-results.json').read_bytes())
        self.assertEqual(data['model_sha256'], model_check.MODEL_SHA)
        self.assertEqual(data['rule'], model_check.RULE)
        self.assertEqual(data['options'], model_check.OPTIONS)
        labels = {c['id']: c['expected_explanation'] == 'supported' for c in model_check.challenge.cases()}
        self.assertEqual(len(data['cases']), len(labels))
        for row in data['cases']:
            self.assertEqual(row['label'], labels.pop(row['id']))
            self.assertEqual(row['model'], model_check.decision(row['output']) == 'YES')
            self.assertEqual(row['both'], row['model'] and row['gate'])
        for key in ('model','gate','both'):
            self.assertEqual(model_check.score(data['cases'], key), data['summary'][key])

    def test_blank_forms_hide_both_labels_and_predictions(self):
        form = blind_review.packet()
        self.assertEqual(form.count('## Case '),26)
        self.assertEqual(form.count('Rate or WITHHOLD __________'),26)
        for text in ('expected_status', 'rationale', 'expected_explanation', 'expected_price', 'L01', 'L26'):
            self.assertNotIn(text, form)
