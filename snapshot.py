"""Offline import and readback of one dated extract at a time."""
import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
import sys

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import core

SAMPLE = '69e50f8e50034ddef6802d6d4d396e7da1814c1cf6c2caebeb61a10921edbfb0'
RESOURCE = '576289ef-c534-5d0c-8262-87f6d266f983'
COLUMNS = ('sha256', 'observed_on', 'uri', 'complete', 'kind', 'snapshot_date',
           'publication_date', 'record_count', 'reported_count', 'page_offset',
           'resource_id', 'revision', 'rows_sha256', 'metadata_sha256')
RATE = ('record_index', 'ndc', 'description', 'effective', 'as_of', 'price', 'unit')
MAX_FILE = 32 * 1024 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(rows):
    return digest(json.dumps(rows, ensure_ascii=True, separators=(',', ':')).encode('ascii'))


def metadata_digest(meta, links):
    evidence = [meta[k] for k in COLUMNS if k != 'metadata_sha256']
    return fingerprint([evidence, sorted(links)])


def natural(value):
    if type(value) is int and 0 <= value < 2**63:
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 18:
        return int(value)
    raise ValueError('invalid count or page offset')


def clean_row(row, index, observed, *, inspect_future=False):
    if not isinstance(row, dict):
        raise ValueError('expected a record')
    effective, as_of = row.get('effective_date'), row.get('as_of_date')
    code, unit = row.get('ndc'), row.get('pricing_unit')
    core.validate_request(dict(ndc=code, effective_date=effective, knowledge_date=observed, unit=unit))
    if core.day(as_of) > core.day(observed) or (not inspect_future and effective > as_of):
        raise ValueError('invalid chronology')
    description = row.get('ndc_description')
    if (not isinstance(description, str) or not description.strip() or len(description) > 512
            or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in description)):
        raise ValueError('invalid description')
    return (index, code, description, effective, as_of, core.price_text(row.get('nadac_per_unit')), unit)


def prepare(path, observed_on, complete, kind, publication_date, expected_sha256):
    core.day(observed_on)
    if type(complete) is not bool:
        raise ValueError('completeness must be boolean')
    with Path(path).open('rb') as f:
        raw = f.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise ValueError('extract exceeds offline limit')
    sha = digest(raw)
    if expected_sha256 is not None and expected_sha256 != sha:
        raise ValueError('source digest mismatch')
    data = core.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get('results'), list) or not data['results']:
        raise ValueError('no source records')
    records = data['results']
    count, offset, resource, uri = None, 0, None, None
    if sha == SAMPLE:
        if observed_on != '2026-12-30' or kind not in (None, 'cms'):
            raise ValueError('bundled sample metadata is pinned')
        kind = 'cms'
    if kind == 'cms':
        if sha != SAMPLE and not expected_sha256:
            raise ValueError('supply expected SHA-256 from intake record')
        if complete or publication_date is not None:
            raise ValueError('CMS completeness and publication have not been established')
        query = data.get('query')
        if (not isinstance(query, dict) or query.get('resources') != [{'id': RESOURCE, 'alias': 't'}]
                or not isinstance(data.get('schema'), dict) or RESOURCE not in data['schema']):
            raise ValueError('unrecognized resource or missing query metadata')
        count = natural(data.get('count'))
        offset = natural(query.get('offset'))
        if natural(query.get('limit')) < len(records):
            raise ValueError('page exceeds limit')
        resource, uri = RESOURCE, core.SOURCE
    elif kind == 'synthetic':
        if set(data) - {'results', 'count'}:
            raise ValueError('synthetic envelope must contain only results and optional count')
        count = natural(data['count']) if 'count' in data else (len(records) if complete else None)
    else:
        raise ValueError('explicit source kind required')
    if count is not None and (offset + len(records) > count or (complete and count != len(records))):
        raise ValueError('count inconsistent with source scope')
    rows = []
    for i, row in enumerate(records, 1):
        try:
            rows.append(clean_row(row, i, observed_on))
        except ValueError as exc:
            raise ValueError(f'bad record {i}: {exc}') from exc
    snap = rows[0][4]
    if any(row[4] != snap for row in rows):
        raise ValueError('mixed snapshot dates require separate reviewed extracts')
    if publication_date is not None and not core.day(snap) <= core.day(publication_date) <= core.day(observed_on):
        raise ValueError('publication outside snapshot and observation bounds')
    meta = dict(sha256=sha, observed_on=observed_on, uri=uri, complete=int(complete), kind=kind,
                snapshot_date=snap, publication_date=publication_date, record_count=len(rows),
                reported_count=count, page_offset=offset, resource_id=resource, rows_sha256=fingerprint(rows))
    return meta, rows


def initialize(conn):
    version = conn.execute('PRAGMA user_version').fetchone()[0]
    if not version and not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
        conn.executescript(Path(__file__).with_name('schema.sql').read_text(encoding='utf-8'))
    elif version != core.SCHEMA_VERSION:
        raise ValueError('legacy or foreign database, rebuild in a new file')
    conn.execute('PRAGMA foreign_keys=ON')


def parents(conn, sid):
    return [r[0] for r in conn.execute(
        'SELECT s.sha256 FROM source s JOIN supersession e ON e.parent=s.id WHERE e.child=? ORDER BY s.sha256',
        (sid,))]


def ingest(db, path, observed_on, complete=False, *, kind=None, publication_date=None,
           expected_sha256=None, supersedes=()):
    meta, rows = prepare(path, observed_on, complete, kind, publication_date, expected_sha256)
    if (not isinstance(supersedes, (tuple, list))
            or any(not isinstance(d, str) or not core.HASH.fullmatch(d) for d in supersedes)
            or len(set(supersedes)) != len(supersedes)):
        raise ValueError('invalid predecessor hashes')
    with closing(sqlite3.connect(db)) as conn, conn:
        return write_source(conn, meta, rows, supersedes)


def write_source(conn, meta, rows, supersedes=()):
    # The annual importer writes only to an isolated staging database after verifying its raw pin.
    observed_on = meta['observed_on']
    with conn:
        conn.row_factory = sqlite3.Row
        initialize(conn)
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('SELECT 1 FROM source WHERE kind<>?', (meta['kind'],)).fetchone():
            raise ValueError('keep CMS and synthetic data in separate databases')
        prior = conn.execute('SELECT * FROM source WHERE sha256=?', (meta['sha256'],)).fetchone()
        if prior:
            if any(prior[k] != v for k, v in meta.items()) or parents(conn, prior['id']) != sorted(supersedes):
                raise ValueError('same bytes, inconsistent provenance')
            if prior['metadata_sha256'] != metadata_digest(prior, supersedes) or read_rows(conn, prior) != rows:
                raise ValueError('stored records differ from original')
            return dict(status='already_ingested', sha256=meta['sha256'], revision=prior['revision'])
        links, revision = [], 1
        for predecessor in supersedes:
            prev = conn.execute('SELECT * FROM source WHERE sha256=?', (predecessor,)).fetchone()
            if (not prev or prev['snapshot_date'] != meta['snapshot_date']
                    or prev['observed_on'] >= observed_on
                    or conn.execute('SELECT 1 FROM supersession WHERE parent=?', (prev['id'],)).fetchone()):
                raise ValueError('expected an earlier, unresolved version of the same snapshot')
            links.append(prev['id'])
            revision = max(revision, prev['revision'] + 1)
        meta['revision'] = revision
        meta['metadata_sha256'] = metadata_digest(meta, supersedes)
        fields = ','.join(COLUMNS)
        values = ','.join(':' + k for k in COLUMNS)
        sid = conn.execute(f'INSERT INTO source({fields}) VALUES({values})', meta).lastrowid
        conn.executemany('INSERT INTO supersession(child,parent) VALUES(?,?)', [(sid, p) for p in links])
        conn.executemany('INSERT INTO rate(source_id,' + ','.join(RATE) + ') VALUES(?,?,?,?,?,?,?,?)',
                         ((sid, *row) for row in rows))
        if read_rows(conn, dict(meta, id=sid)) != rows:
            raise ValueError('inserted records failed readback')
    return dict(status='ingested', count=len(rows), sha256=meta['sha256'], revision=revision)


def read_rows(conn, source):
    sql = 'SELECT ' + ','.join(RATE) + ' FROM rate WHERE source_id=? ORDER BY record_index'
    rows = [tuple(r) for r in conn.execute(sql, (source['id'],))]
    if len(rows) != source['record_count'] or fingerprint(rows) != source['rows_sha256']:
        raise ValueError('row inventory or digest mismatch')
    return rows


def verified_sources(conn):
    """Check the normalized export before a backend transfer. Does not authenticate the writer."""
    if (conn.execute('PRAGMA user_version').fetchone()[0] != core.SCHEMA_VERSION
            or conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok'
            or conn.execute('PRAGMA foreign_key_check').fetchone()):
        raise ValueError('database integrity check failed')
    conn.row_factory = sqlite3.Row
    sources = conn.execute('SELECT * FROM source ORDER BY id').fetchall()
    if not sources or len({s['kind'] for s in sources}) != 1:
        raise ValueError('empty or mixed source inventory')
    seen = {}
    for source in sources:
        s = dict(source)
        rows = read_rows(conn, s)
        links = parents(conn, s['id'])
        if s['metadata_sha256'] != metadata_digest(s, links):
            raise ValueError('source provenance digest mismatch')
        if any(d not in seen or seen[d]['snapshot_date'] != s['snapshot_date']
               or seen[d]['observed_on'] >= s['observed_on'] for d in links):
            raise ValueError('invalid version lineage')
        if s['revision'] != 1 + max((seen[d]['revision'] for d in links), default=0):
            raise ValueError('invalid revision number')
        annual = s['kind'] == 'cms' and s['uri'] == core.ANNUAL_URL
        if annual and (s['observed_on'] != '2026-12-30' or s['reported_count'] != 1570044):
            raise ValueError('unexpected annual vintage')
        if s['kind'] == 'cms' and ((s['uri'], s['resource_id']) not in
                                    ((core.SOURCE, RESOURCE), (core.ANNUAL_URL, core.ANNUAL_ID))
                                    or s['complete'] or s['publication_date'] is not None):
            raise ValueError('unsupported CMS metadata')
        if s['reported_count'] is not None and s['page_offset'] + len(rows) > s['reported_count']:
            raise ValueError('invalid reported count')
        if s['sha256'] == SAMPLE and (s['kind'] != 'cms' or s['observed_on'] != '2026-12-30'
                                      or s['snapshot_date'] != '2026-01-07' or len(rows) != 1000
                                      or s['reported_count'] != 1570044 or s['page_offset']):
            raise ValueError('sample provenance mismatch')
        if s['publication_date'] is not None:
            core.day(s['publication_date'])
        for i, (idx, code, desc, effective, snap, price, unit) in enumerate(rows, 1):
            # The annual table keeps physical positions even across withheld records.
            max_position = s['record_count'] + core.HELD.get(s['snapshot_date'], 0)
            if (idx != i and not annual) or idx > max_position or snap != s['snapshot_date']:
                raise ValueError('invalid row position or date')
            clean_row(dict(ndc=code, ndc_description=desc, effective_date=effective, as_of_date=snap,
                           nadac_per_unit=price, pricing_unit=unit), i, s['observed_on'])
        seen[s['sha256']] = s
        yield s, rows, links


def inventory(path):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        conn.execute('BEGIN')
        return [dict(s, supersedes=links) for s, _, links in verified_sources(conn)]


def main():
    parser = argparse.ArgumentParser(description='Local files only. No downloading or database replacement.')
    parser.add_argument('db', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--sample', action='store_true', help='use the separately supplied partial CMS file')
    args = parser.parse_args()
    if not args.sample and not args.check:
        print(json.dumps(ingest(args.db, Path(__file__).with_name('demo.json'),
                                '2026-01-07', True, kind='synthetic')))
    elif args.sample:
        print(json.dumps(ingest(args.db, Path(__file__).with_name('nadac-sample.json'),
                                '2026-12-30', expected_sha256=SAMPLE)))
    print(json.dumps(inventory(args.db), indent=2))


if __name__ == '__main__':
    main()
