"""Build immutable local evidence from one pinned public CMS edition.

Default execution reads local bytes only. --fetch explicitly retrieves the public CSV.
"""
import argparse
from collections import Counter
from contextlib import closing
import csv
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import core
import snapshot

OBSERVED = '2026-12-30'  # First verified retrieval of these exact bytes by this project.
SIZE = 136116436
TOTAL = 1570044
WEEKS = [(date(2026, 1, 7) + timedelta(weeks=i)).isoformat() for i in range(52)]
HEADER = ['NDC Description', 'NDC', 'NADAC Per Unit', 'Effective Date', 'Pricing Unit',
          'Pharmacy Type Indicator', 'OTC', 'Explanation Code', 'Classification for Rate Setting',
          'Corresponding Generic Drug NADAC Per Unit', 'Corresponding Generic Drug Effective Date',
          'As of Date']


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def validate_file(path):
    if path.stat().st_size != SIZE or sha(path) != core.ANNUAL_SHA:
        raise ValueError('different or incomplete CMS file, review a new edition separately')


def fetch(path):
    """No redirects, credentials or automatic acceptance of a changed file."""
    from urllib.request import build_opener, HTTPRedirectHandler

    class Strict(HTTPRedirectHandler):
        def redirect_request(self, *args):
            raise ValueError('unexpected redirect')

    if path.exists():
        raise FileExistsError('choose a new file for the verified download')
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        target = Path(tmp) / 'download.csv'
        with build_opener(Strict).open(core.ANNUAL_URL, timeout=90) as response, target.open('xb') as out:
            if response.status != 200:
                raise ValueError('unexpected HTTP status')
            for block in iter(lambda: response.read(1024 * 1024), b''):
                if out.tell() + len(block) > SIZE:
                    raise ValueError('unexpected CSV size')
                out.write(block)
        validate_file(target)
        # The exclusive destination prevents a rerun from overwriting a preserved input.
        path.hardlink_to(target)
    print(json.dumps(dict(fetched_utc=datetime.now(timezone.utc).isoformat(),
                          sha256=core.ANNUAL_SHA, url=core.ANNUAL_URL)))


@lru_cache(maxsize=512)
def iso(raw):
    parsed = datetime.strptime(raw, '%m/%d/%Y').date()
    if parsed.strftime('%m/%d/%Y') != raw:
        raise ValueError('date is not MM/DD/YYYY')
    return parsed.isoformat()


def parse_record(fields, index):
    if len(fields) != len(HEADER):
        raise ValueError('unexpected CSV width')
    name, ndc, price, effective, unit = fields[:5]
    effective, asof = iso(effective), iso(fields[-1])
    # Validate every other field used by the lookup even when the date requires withholding.
    validated = snapshot.clean_row(dict(ndc_description=name, ndc=ndc, nadac_per_unit=price,
                                       effective_date=effective, as_of_date=asof,
                                       pricing_unit=unit), index, OBSERVED, inspect_future=True)
    if effective > asof:
        return None, (asof, ndc, effective, (core.day(effective) - core.day(asof)).days)
    return validated, None


def iter_slices(path):
    """The verified edition has exactly one physical line per record. Reject structure drift."""
    with path.open('rb') as f:
        header = next(csv.reader([f.readline().decode('utf-8-sig')], strict=True))
        if header != HEADER:
            raise ValueError('unexpected CMS schema')
        full = hashlib.sha256()
        f.seek(0)
        full.update(f.readline())
        current, offset, rows, withheld, seen = None, 0, [], [], set()
        for number, line in enumerate(f, 1):
            full.update(line)
            fields = next(csv.reader([line.decode('utf-8')], strict=True))
            if len(fields) != len(header):
                raise ValueError(f'invalid record width at {number}')
            day = iso(fields[-1])
            if day != current:
                if current:
                    yield current, offset, rows, withheld, digest.hexdigest()
                    if day <= current:
                        raise ValueError('non-contiguous or unsorted dates')
                current, offset = day, number - 1
                rows, withheld, seen, digest = [], [], set(), hashlib.sha256()
            digest.update(line)
            if fields[1] in seen:
                raise ValueError(f'competing records in annual file at {number}')
            seen.add(fields[1])
            item, hold = parse_record(fields, number - offset)
            if hold:
                withheld.append((number, *hold))
            else:
                rows.append(item)
        if not current or full.hexdigest() != core.ANNUAL_SHA:
            raise ValueError('input changed during processing')
        yield current, offset, rows, withheld, digest.hexdigest()


def build(path, target, only=None):
    if target.exists():
        raise FileExistsError('keep prior builds intact, choose a new directory')
    if only and only not in WEEKS:
        raise ValueError('select a date in this edition')
    validate_file(path)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(dir=target.parent) as staging:
        out = Path(staging) / 'build'
        out.mkdir()
        db = out / 'snapshot.sqlite'
        summary, holds, units = [], [], Counter()
        with closing(sqlite3.connect(db)) as conn:
            for day, offset, rows, excluded, digest in iter_slices(path):
                if len(excluded) != core.HELD.get(day, 0) or not rows:
                    raise ValueError('new exception profile')
                units.update(r[-1] for r in rows)
                holds.extend(excluded)
                summary.append([day, offset, len(rows) + len(excluded), len(rows), len(excluded), digest])
                if only and only != day:
                    continue
                metadata = dict(sha256=digest, observed_on=OBSERVED, uri=core.ANNUAL_URL,
                                complete=0, kind='cms', snapshot_date=day, publication_date=None,
                                record_count=len(rows), reported_count=TOTAL, page_offset=offset,
                                resource_id=core.ANNUAL_ID, rows_sha256=snapshot.fingerprint(rows))
                snapshot.write_source(conn, metadata, rows)
        if [r[0] for r in summary] != WEEKS or sum(r[2] for r in summary) != TOTAL:
            raise ValueError('incomplete weekly inventory')
        for filename, columns, records in [
            ('weeks.csv', ['as_of', 'offset', 'raw', 'indexed', 'held', 'slice_sha256'], summary),
            ('held.csv', ['csv_record_number', 'snapshot_date', 'ndc', 'effective_date', 'days_ahead'], holds)
        ]:
            with (out / filename).open('x', encoding='utf-8', newline='') as fp:
                writer = csv.writer(fp)
                writer.writerow(columns)
                writer.writerows(records)
        with closing(sqlite3.connect(db)) as conn:
            if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or conn.execute('PRAGMA foreign_key_check').fetchone():
                raise ValueError('failed integrity check')
            counts = conn.execute('SELECT count(*), count(DISTINCT source_id) FROM rate').fetchone()
            expected = [s for s in summary if not only or s[0] == only]
            if counts != (sum(s[3] for s in expected), len(expected)):
                raise ValueError('stored totals differ')
        result = dict(source=core.ANNUAL_URL, raw_sha256=core.ANNUAL_SHA, observed_on=OBSERVED,
                      build_utc=datetime.now(timezone.utc).isoformat(), scope=only or 'all',
                      scanned=TOTAL, withheld=len(holds), indexed=counts[0], loaded_weeks=counts[1],
                      all_weeks_eligible_units=dict(units), elapsed_seconds=round(time.monotonic()-started, 2),
                      sha256={name: sha(out / name) for name in ['snapshot.sqlite', 'weeks.csv', 'held.csv']})
        (out / 'receipt.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
        if target.exists():
            raise FileExistsError(target)
        out.rename(target)
        return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--only', help='store one weekly slice, still validate all input records')
    parser.add_argument('--fetch', action='store_true', help='explicit public CMS network request')
    options = parser.parse_args()
    if options.fetch:
        fetch(options.csv)
    print(json.dumps(build(options.csv, options.destination, options.only), indent=2))
