"""Validate an approved CSV edition in private staging. The caller owns promotion."""
from contextlib import closing
import csv
import hashlib
from pathlib import Path
import sqlite3
import tempfile

import annual
import core
import snapshot


def _inventory(path, spec):
    weeks = spec['weeks']
    if not isinstance(weeks, dict) or not weeks:
        raise ValueError('missing intake counts')
    observed = core.day(spec['observed_on'])
    for day, count in weeks.items():
        if core.day(day) > observed or type(count) is not int or count <= 0:
            raise ValueError('invalid snapshot date or count')
    if type(spec['rows']) is not int or sum(weeks.values()) != spec['rows']:
        raise ValueError('expected weekly counts do not match total')
    if spec['kind'] not in ('cms', 'synthetic'):
        raise ValueError('unknown input type')
    if spec['kind'] == 'synthetic' and (spec['uri'] is not None or spec['resource_id'] is not None):
        raise ValueError('unexpected external identifiers for synthetic input')
    # core.decide has edition-specific source labels for this exact annual URL.
    if spec['uri'] == core.ANNUAL_URL or spec['sha256'] == core.ANNUAL_SHA:
        if (spec['uri'] != core.ANNUAL_URL or spec['sha256'] != core.ANNUAL_SHA
                or spec['resource_id'] != core.ANNUAL_ID or spec['kind'] != 'cms'):
            raise ValueError('pinned annual source identity mismatch')
    if path.stat().st_size != spec['bytes'] or annual.sha(path) != spec['sha256']:
        raise ValueError('CSV size or digest mismatch')
    return sorted(weeks.items())


def _record(stream, full, number):
    # Keep physical record positions reproducible. Reject multiline fields and oversized lines.
    line = stream.readline(65537)
    if not line or len(line) > 65536 or b'\x00' in line:
        raise ValueError(f'missing or invalid CSV record {number}')
    try:
        fields = next(csv.reader([line.decode('utf-8' if number else 'utf-8-sig')], strict=True))
    except (UnicodeError, csv.Error, StopIteration) as exc:
        raise ValueError(f'malformed CSV record {number}') from exc
    if len(fields) != len(annual.HEADER):
        raise ValueError(f'unexpected CSV width at record {number}')
    full.update(line)
    return fields, line


def _slice(stream, full, hold_writer, day, offset, count, observed):
    rows, seen, digest = [], set(), hashlib.sha256()
    for index in range(1, count + 1):
        number = offset + index
        fields, raw = _record(stream, full, number)
        digest.update(raw)
        name, ndc, price, effective, unit = fields[:5]
        if annual.iso(fields[-1]) != day:
            raise ValueError(f'unequal snapshot date or count at record {number}')
        if ndc in seen:
            raise ValueError(f'duplicate or competing NDC at record {number}')
        seen.add(ndc)
        effective = annual.iso(effective)
        row = snapshot.clean_row(dict(ndc_description=name, ndc=ndc, nadac_per_unit=price,
                                      effective_date=effective, as_of_date=day, pricing_unit=unit),
                                 index, observed, inspect_future=True)
        if effective > day:
            hold_writer.writerow((number, day, ndc, effective, (core.day(effective) - core.day(day)).days))
        else:
            rows.append(row)
    if not rows:
        raise ValueError('no eligible reference rows for a snapshot')
    return rows, digest.hexdigest()


def _reconcile(db, expected):
    with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        if (conn.execute('PRAGMA integrity_check').fetchall() != [('ok',)]
                or conn.execute('PRAGMA foreign_key_check').fetchone()):
            raise ValueError('staged database integrity failure')
        conn.row_factory = sqlite3.Row
        sources = conn.execute('SELECT * FROM source ORDER BY snapshot_date').fetchall()
        if len(sources) != len(expected):
            raise ValueError('snapshot inventory changed')
        for source, meta in zip(sources, expected):
            if any(source[k] != meta[k] for k in snapshot.COLUMNS) or snapshot.parents(conn, source['id']):
                raise ValueError('snapshot metadata changed')
            snapshot.read_rows(conn, source)  # recompute count and digest after closing the writer


def build(csv_path: Path, output: Path, spec: dict) -> dict:
    """Reconcile bytes, each contiguous date group and the stored rows against intake pins."""
    inventory = _inventory(csv_path, spec)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        stage = Path(tmp)
        db = stage / 'snapshot.sqlite'
        expected = []
        full = hashlib.sha256()
        offset = indexed = 0
        with (csv_path.open('rb') as stream, closing(sqlite3.connect(db)) as conn,
              (stage / 'held.csv').open('x', encoding='utf-8', newline='') as holds,
              (stage / 'weeks.csv').open('x', encoding='utf-8', newline='') as weeks):
            if _record(stream, full, 0)[0] != annual.HEADER:
                raise ValueError('unexpected CMS schema')
            hold_writer, week_writer = csv.writer(holds), csv.writer(weeks)
            hold_writer.writerow(['csv_record_number', 'snapshot_date', 'ndc', 'effective_date', 'days_ahead'])
            week_writer.writerow(['as_of', 'offset', 'raw', 'indexed', 'held', 'slice_sha256'])
            for day, count in inventory:
                rows, digest = _slice(stream, full, hold_writer, day, offset, count, spec['observed_on'])
                # A reconciled file does not establish complete coverage or weekly availability.
                meta = dict(sha256=digest, observed_on=spec['observed_on'], uri=spec['uri'],
                            complete=0, kind=spec['kind'], snapshot_date=day, publication_date=None,
                            record_count=len(rows), reported_count=spec['rows'], page_offset=offset,
                            resource_id=spec['resource_id'], rows_sha256=snapshot.fingerprint(rows))
                snapshot.write_source(conn, meta, rows)
                expected.append(meta)
                week_writer.writerow([day, offset, count, len(rows), count - len(rows), digest])
                offset += count
                indexed += len(rows)
            if stream.read(1) or stream.tell() != spec['bytes'] or full.hexdigest() != spec['sha256']:
                raise ValueError('extra records or changed CSV')
        _reconcile(db, expected)
        for name in ('held.csv', 'weeks.csv', 'snapshot.sqlite'):
            (output / name).hardlink_to(stage / name)
    return dict(indexed=indexed, withheld=offset - indexed, newest=inventory[-1][0], slices=len(inventory))
