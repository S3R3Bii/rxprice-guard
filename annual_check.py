"""Reconcile a full-year build against CSV record positions without using the writer's parser."""
import csv
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path
import sys

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import core
from annual import sha


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def iso(text):
    if not text:
        return None
    return date(int(text[-4:]), int(text[:2]), int(text[3:5])).isoformat()


def validate(raw, build, sample=None):
    require(sha(raw) == core.ANNUAL_SHA, 'raw source changed')
    receipt = json.loads((build / 'receipt.json').read_bytes())
    for name in ('snapshot.sqlite', 'weeks.csv', 'held.csv'):
        require(sha(build / name) == receipt['sha256'][name], 'build hash mismatch')
    with (build / 'held.csv').open(encoding='utf-8', newline='') as fp:
        held = {int(r['csv_record_number']): r for r in csv.DictReader(fp)}
    page = None
    if sample:
        import snapshot
        require(sha(sample) == snapshot.SAMPLE, 'attached extract hash mismatch')
        page = json.loads(sample.read_bytes())
    database = build / 'snapshot.sqlite'
    units, future, days, ref = Counter(), Counter(), Counter(), {}
    query = ('SELECT s.page_offset+r.record_index, r.ndc,r.description,r.effective,r.as_of,r.price,r.unit '
             'FROM rate r JOIN source s ON s.id=r.source_id ORDER BY r.id')
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        cursor = conn.execute(query)
        with raw.open(newline='', encoding='utf-8-sig') as f:
            reader = csv.reader(f, strict=True)
            next(reader)
            for n, row in enumerate(reader, 1):
                desc, code, price, effective, unit, *_, asof = row
                snap, eff = iso(asof), iso(effective)
                days[snap] += 1
                if page and n <= 1000:
                    reconstructed = dict(zip(page['query']['properties'], row))
                    for field in ('effective_date','corresponding_generic_drug_effective_date','as_of_date'):
                        reconstructed[field] = iso(reconstructed[field])
                    require(page['results'][n-1] == reconstructed, f'page diverged at {n}')
                if eff > snap:
                    h = held.pop(n)
                    require((snap,code,eff) == (h['snapshot_date'],h['ndc'],h['effective_date']), 'hold differs')
                    future[snap] += 1
                    q = dict(ndc=code, unit=unit, knowledge_date='2026-12-30', effective_date=snap)
                    require(core.lookup(database, q)['status'] == 'unmatched_or_uncovered', 'future released')
                else:
                    require(cursor.fetchone() == (n,code,desc,eff,snap,price,unit), f'mismatch at row {n}')
                    units[unit] += 1
                if code == '24385005452':
                    ref[snap] = (price, n)
        require(n == 1570044 and len(days) == 52 and not held and cursor.fetchone() is None, 'inventory mismatch')
        require(len(ref) == len(days), 'example weekly coverage')
        require(conn.execute('PRAGMA integrity_check').fetchone()[0]=='ok', 'integrity')
        require(not conn.execute('PRAGMA foreign_key_check').fetchone(), 'foreign keys')
    for snap, (price, n) in ref.items():
        q = dict(ndc='24385005452', unit='EA', effective_date=snap, knowledge_date='2026-12-30')
        r = core.lookup(database, q)
        require(r['status'] == 'partial_evidence' and r['candidate_price'] == price and
                r['csv_record_number'] == n and r['source_record_count'] == days[snap] and
                'nadac_per_unit' not in r, 'unverified rate or loss of provenance')
        require(core.lookup(database, dict(q, knowledge_date='2026-12-29'))['status'] == 'unavailable',
                'future source visible')
        next_date = date.fromordinal(date.fromisoformat(snap).toordinal() + 1).isoformat()
        require(core.lookup(database, dict(q, effective_date=next_date))['status'] == 'stale', 'carry-forward')
    return dict(indexed_verified=sum(units.values()), held_verified=sum(future.values()), units=units,
                affected_weeks=future, rows=sum(days.values()), weekly_candidates=len(ref),
                earlier_cutoffs=len(ref), next_day_stale=len(ref), attached_page_exact_matches=1000 if page else None)


if __name__ == '__main__':
    if len(sys.argv) not in (3, 4):
        raise SystemExit('annual_check.py CSV BUILD_DIR [OPTIONAL_ATTACHED_JSON]')
    print(json.dumps(validate(*map(Path,sys.argv[1:])), indent=2))
