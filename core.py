"""Point-in-time reference lookup. No network or application configuration here."""
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path

SOURCE = 'https://data.medicaid.gov/dataset/fbb83258-11c7-47f5-8b18-5f8e79f7e704'
UNITS = {'EA', 'ML', 'GM'}
FIELDS = {'ndc', 'effective_date', 'knowledge_date', 'unit'}
HASH = re.compile('[a-f0-9]{64}')
SCHEMA_VERSION = 2
ANNUAL_URL = 'https://download.medicaid.gov/data/nadac-national-average-drug-acquisition-cost-12-30-2026.csv'
ANNUAL_SHA = '0cf1f0c2c24d2bbe18cc69121df8364bb013ce4fcfbce39d69a9fd69cd86e8ed'
ANNUAL_ID = 'fbb83258-11c7-47f5-8b18-5f8e79f7e704'
# Independently counted in the pinned CSV. Any other edition requires a new intake review.
HELD = {'2026-01-07': 3, '2026-01-28': 7, '2026-02-25': 6, '2026-07-08': 7,
        '2026-09-30': 13, '2026-12-30': 178}


def day(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        raise ValueError('date must be YYYY-MM-DD')
    return date.fromisoformat(value)


def loads(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate JSON key')
            result[key] = value
        return result

    def reject(_):
        raise ValueError('invalid JSON number')

    try:
        if isinstance(raw, bytes):
            raw = raw.decode('utf-8')
        return json.loads(raw, object_pairs_hook=unique, parse_float=Decimal, parse_constant=reject)
    except (RecursionError, ArithmeticError) as exc:
        raise ValueError('invalid JSON nesting or numeric range') from exc


def price_text(value):
    # Preserve the original decimal scale. Avoid binary float coercion and large exponents.
    text = str(value)
    if not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,12})?', text) or Decimal(text) <= 0:
        raise ValueError('expected positive decimal price')
    return text


def validate_request(request):
    if not isinstance(request, dict) or set(request) != FIELDS:
        raise ValueError('exactly ndc, effective_date, knowledge_date and unit required')
    ndc, unit = request['ndc'], request['unit']
    if not isinstance(ndc, str) or not re.fullmatch('[0-9]{11}', ndc):
        raise ValueError('NDC must be an 11-digit string')
    if not isinstance(unit, str) or unit not in UNITS:
        raise ValueError('unit must be EA, ML or GM')
    day(request['effective_date'])
    day(request['knowledge_date'])


def ingest(db, path, observed_on, complete=False, **metadata):
    # The offline writer is deliberately outside the read-only Lambda package.
    from snapshot import ingest as load_file
    return load_file(db, path, observed_on, complete, **metadata)


HEADS = """SELECT s.id,s.sha256,s.observed_on,s.uri,s.complete,s.kind,s.snapshot_date,
       s.publication_date,s.record_count,s.reported_count,s.page_offset,s.resource_id,s.revision
FROM source s
WHERE s.snapshot_date=(
    SELECT MAX(snapshot_date) FROM source WHERE snapshot_date<=:service AND observed_on<=:known
) AND s.observed_on<=:known
AND NOT EXISTS (
    SELECT 1 FROM supersession e JOIN source newer ON newer.id=e.child
    WHERE e.parent=s.id AND newer.observed_on<=:known
) ORDER BY s.sha256"""
ROWS = """SELECT record_index,description,effective,price,unit FROM rate
WHERE source_id=:source_id AND ndc=:ndc AND effective<=:service ORDER BY record_index"""


def decide(request, heads, fetch_rows):
    """Apply the same release policy to both adapters within one read transaction."""
    if not heads:
        return dict(status='unavailable', reason='no eligible snapshot known by cutoff')
    snap = heads[0]['snapshot_date']
    context = dict(snapshot_as_of=snap)
    if len(heads) == 1:
        s = heads[0]
        context.update(source_sha256=s['sha256'], source_url=s['uri'], source_kind=s['kind'],
                       revision=s['revision'], source_publication_date=s['publication_date'],
                       observed_on=s['observed_on'], complete_source=bool(s['complete']),
                       record_count=s['record_count'], reported_count=s['reported_count'],
                       resource_id=s['resource_id'], page_offset=s['page_offset'])
        if s['uri'] == ANNUAL_URL:
            held = HELD.get(snap, 0)
            context.update(annual_sha256=ANNUAL_SHA, held_count=held,
                           source_record_count=s['record_count'] + held)
    else:
        context.update(source_hashes=[s['sha256'] for s in heads], count=len(heads))
    if snap != request['effective_date']:
        return dict(context, status='stale', reason='interval coverage unverified')
    if len(heads) != 1:
        return dict(context, status='conflict', reason='unresolved source versions')
    rows = fetch_rows(s['id'])
    if not rows:
        return dict(context, status='unmatched_or_uncovered', reason='no eligible record in this snapshot')
    if len(rows) > 1:
        values = {(Decimal(r['price']), r['unit'], r['effective']) for r in rows}
        return dict(context, status='duplicate' if len(values) == 1 else 'conflict',
                    count=len(rows), record_indices=[r['record_index'] for r in rows])
    row = rows[0]
    context.update(record_index=row['record_index'], effective_date=row['effective'])
    if s['uri'] == ANNUAL_URL:
        context['csv_record_number'] = s['page_offset'] + row['record_index']
    if row['unit'] != request['unit']:
        return dict(context, status='unit_mismatch', source_unit=row['unit'], requested_unit=request['unit'])
    if not s['complete'] or s['kind'] != 'synthetic':
        return dict(context, status='partial_evidence', ndc=request['ndc'], candidate_price=row['price'],
                    candidate_unit=row['unit'],
                    reason=('Annual file observed later. Historical publication and interval coverage unverified.'
                            if s['uri'] == ANNUAL_URL else 'partial source cannot establish uniqueness'))
    return dict(context, status='ok', ndc=request['ndc'], description=row['description'],
                nadac_per_unit=row['price'], unit=row['unit'], note='Synthetic acquisition-cost reference only.')


def verify_selected(conn, source_id):
    """Prevent a lost duplicate or altered value from turning into a released rate."""
    source = conn.execute('SELECT * FROM source WHERE id=?', (source_id,)).fetchone()
    if source is None:
        raise RuntimeError('missing source')
    links = [r[0] for r in conn.execute(
        'SELECT s.sha256 FROM source s JOIN supersession e ON e.parent=s.id WHERE e.child=? ORDER BY s.sha256',
        (source_id,))]
    evidence = [source[k] for k in source.keys() if k not in ('id', 'metadata_sha256')]
    packed = json.dumps([evidence, links], ensure_ascii=True, separators=(',', ':')).encode('ascii')
    if hashlib.sha256(packed).hexdigest() != source['metadata_sha256']:
        raise RuntimeError('source provenance mismatch')
    # Bounded local prototype. Hash a row at a time to avoid retaining a second full extract.
    digest = hashlib.sha256(b'[')
    count = 0
    query = ('SELECT record_index,ndc,description,effective,as_of,price,unit FROM rate '
             'WHERE source_id=? ORDER BY record_index')
    for row in conn.execute(query, (source_id,)):
        if count:
            digest.update(b',')
        digest.update(json.dumps(tuple(row), ensure_ascii=True, separators=(',', ':')).encode('ascii'))
        count += 1
    digest.update(b']')
    if count != source['record_count'] or digest.hexdigest() != source['rows_sha256']:
        raise RuntimeError('source rows changed')


def lookup(db, request):
    validate_request(request)
    uri = Path(db).resolve().as_uri() + '?mode=ro'
    params = dict(service=request['effective_date'], known=request['knowledge_date'], ndc=request['ndc'])
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN')
        if conn.execute('PRAGMA user_version').fetchone()[0] != SCHEMA_VERSION:
            raise RuntimeError('unrecognized snapshot schema')
        heads = conn.execute(HEADS, params).fetchall()
        result = decide(request, heads, lambda sid: conn.execute(ROWS, dict(params, source_id=sid)).fetchall())
        if result['status'] in ('ok', 'partial_evidence'):
            verify_selected(conn, heads[0]['id'])
        return result


def explain(result, proposed):
    """Accept only an exact four-field proposal against a trusted, fresh lookup result."""
    abstain = {'status': 'abstain'}
    if not isinstance(result, dict) or result.get('status') != 'ok' or not isinstance(proposed, dict):
        return abstain
    try:
        if (result['complete_source'] is not True or result['source_kind'] != 'synthetic'
                or result['source_url'] is not None or 'candidate_price' in result
                or not HASH.fullmatch(result['source_sha256'])
                or not day(result['effective_date']) <= day(result['snapshot_as_of']) <= day(result['observed_on'])
                or result['source_publication_date'] is not None and not (
                    day(result['snapshot_as_of']) <= day(result['source_publication_date']) <= day(result['observed_on']))
                or not isinstance(result['nadac_per_unit'], str)
                or any(type(result[k]) is not int for k in
                       ('revision', 'record_index', 'record_count', 'reported_count', 'page_offset'))
                or not 1 <= result['record_index'] <= result['record_count'] == result['reported_count']
                or result['page_offset'] != 0 or result['revision'] < 1):
            return abstain
        validate_request(dict(ndc=result['ndc'], effective_date=result['snapshot_as_of'],
                              knowledge_date=result['observed_on'], unit=result['unit']))
        facts = dict(ndc=result['ndc'], price=price_text(result['nadac_per_unit']),
                     unit=result['unit'], citation=result['source_sha256'])
    except (KeyError, TypeError, ValueError):
        return abstain
    return {'status': 'supported', 'facts': facts} if proposed == facts else abstain
