"""Measure recurrence of early CMS records, without changing lookup eligibility."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import timedelta
import json
from pathlib import Path
import sys

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import annual
import core


def summarize(records):
    """Process validated weekly slices in order, retaining only codes with holds."""
    dates, held, history = [], [], {}
    count = 0
    for count, fields in enumerate(records, 1):
        record, hold = annual.parse_record(fields, count)
        if hold:
            day, code, effective, _ = hold
        else:
            _, code, _, effective, day, _, _ = record

        if not dates or day != dates[-1]:
            if dates and core.day(day) - core.day(dates[-1]) != timedelta(days=7):
                raise ValueError('expected consecutive weekly snapshots')
            dates.append(day)
            seen = set()
        if code in seen:
            raise ValueError('duplicate code within a snapshot')
        seen.add(code)

        if hold:
            held.append((code, day))
            history.setdefault(code, {})
        if code in history:
            # Preserve the supplied price text, including its decimal scale.
            history[code][day] = (effective, fields[2], fields[4])

    if not dates:
        raise ValueError('empty snapshot series')
    following = dict(zip(dates, dates[1:]))
    categories = ('matched_next_week', 'matched_only_later', 'code_returned_without_match',
                  'code_did_not_return', 'final_week_no_followup')
    totals = dict.fromkeys(categories, 0)
    by_date = defaultdict(Counter)
    for code, day in held:
        observations = history[code]
        original = observations[day]
        later = [key for when, key in observations.items() if when > day]
        if day == dates[-1]:
            outcome = 'final_week_no_followup'
        elif observations.get(following[day]) == original:
            outcome = 'matched_next_week'
        elif original in later:
            outcome = 'matched_only_later'
        elif later:
            outcome = 'code_returned_without_match'
        else:
            outcome = 'code_did_not_return'
        totals[outcome] += 1
        by_date[day][outcome] += 1
    return dict(rows=count, weeks=len(dates), first_week=dates[0], last_week=dates[-1],
                held_rows=len(held), held_codes=len(history),
                rows_with_followup_week=len(held) - totals['final_week_no_followup'],
                outcomes=totals, by_hold_date=dict(by_date))


def check(path):
    annual.validate_file(path)
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = csv.reader(stream, strict=True)
        if next(rows, None) != annual.HEADER:
            raise ValueError('unexpected CMS header')
        report = summarize(rows)
    annual.validate_file(path)
    if (report['rows'] != annual.TOTAL or report['weeks'] != len(annual.WEEKS)
            or report['first_week'] != annual.WEEKS[0] or report['last_week'] != annual.WEEKS[-1]):
        raise ValueError('unexpected weekly inventory')
    if {day: sum(counts.values()) for day, counts in report['by_hold_date'].items()} != core.HELD:
        raise ValueError('exception counts disagree with the pinned edition')
    return dict(sha256=core.ANNUAL_SHA, **report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path, help='Local copy of the pinned annual CSV')
    print(json.dumps(check(parser.parse_args().csv), indent=2, sort_keys=True))
