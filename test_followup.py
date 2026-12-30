"""Exercise recurrence and censoring with fictional weekly records."""
from pathlib import Path
import tempfile
import unittest

import followup


def row(week, code=1, effective=9, price='1.20', unit='EA'):
    return ['Synthetic', f'{code:011}', price, f'01/{effective:02}/2026', unit,
            '', '', '', '', '', '', f'01/{week:02}/2026']


class FollowupTests(unittest.TestCase):
    def test_disjoint_outcomes_include_censored_and_absent_codes(self):
        data = [row(7, code) for code in range(1, 5)]
        data += [row(14), row(14, 2, price='1.21'), row(14, 3, unit='ML'),
                 row(21), row(21, 2), row(21, 3, effective=10), row(21, 5, effective=23)]
        result = followup.summarize(data)
        self.assertEqual(result['held_rows'], 5)
        self.assertEqual(result['rows_with_followup_week'], 4)
        self.assertEqual(result['outcomes'], dict(matched_next_week=1, matched_only_later=1,
                         code_returned_without_match=1, code_did_not_return=1,
                         final_week_no_followup=1))

    def test_effective_date_price_scale_and_unit_are_not_interchangeable(self):
        for change in [dict(effective=10), dict(price='1.2'), dict(unit='ML')]:
            with self.subTest(change=change):
                result = followup.summarize([row(7), row(14, **change)])
                self.assertEqual(result['outcomes']['code_returned_without_match'], 1)

    def test_recurrence_does_not_remove_a_second_hold_for_the_same_code(self):
        result = followup.summarize([row(7, effective=15), row(14, effective=15)])
        self.assertEqual((result['held_codes'], result['held_rows']), (1, 2))
        self.assertEqual(result['outcomes']['matched_next_week'], 1)
        self.assertEqual(result['outcomes']['final_week_no_followup'], 1)

    def test_refuses_ambiguous_incomplete_or_malformed_series(self):
        for data in [[], [row(7), row(7)], [row(7), row(21)], [row(14), row(7)],
                     [row(7, price='-0.01')], [row(7, unit='XX')]]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                followup.summarize(data)

    def test_cli_input_must_match_the_pinned_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'fictional.csv'
            file.write_bytes(b'partial')
            with self.assertRaisesRegex(ValueError, 'different or incomplete'):
                followup.check(file)
