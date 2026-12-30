"""Optional psycopg 3 adapter. All DDL is for an empty, isolated schema."""
import re
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import core
import snapshot

SCHEMA = """
CREATE TABLE source (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sha256 text UNIQUE NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    observed_on date NOT NULL, uri text, complete boolean NOT NULL,
    kind text NOT NULL CHECK(kind IN ('cms','synthetic')),
    snapshot_date date NOT NULL CHECK(snapshot_date<=observed_on),
    publication_date date CHECK(publication_date BETWEEN snapshot_date AND observed_on),
    record_count bigint NOT NULL CHECK(record_count>0),
    reported_count bigint CHECK(reported_count>=record_count),
    page_offset bigint NOT NULL CHECK(page_offset>=0), resource_id text,
    revision bigint NOT NULL CHECK(revision>0),
    rows_sha256 text NOT NULL CHECK(rows_sha256 ~ '^[0-9a-f]{64}$'),
    metadata_sha256 text NOT NULL CHECK(metadata_sha256 ~ '^[0-9a-f]{64}$'),
    CHECK(NOT complete OR (page_offset=0 AND reported_count IS NOT NULL AND reported_count=record_count)),
    CHECK((kind='cms' AND NOT complete AND uri IS NOT NULL AND resource_id IS NOT NULL)
       OR (kind='synthetic' AND uri IS NULL AND resource_id IS NULL))
);
CREATE INDEX source_cutoff ON source(snapshot_date, observed_on);
CREATE TABLE supersession (
    child bigint NOT NULL REFERENCES source(id), parent bigint NOT NULL REFERENCES source(id),
    PRIMARY KEY(child,parent), CHECK(child<>parent)
);
CREATE INDEX by_parent ON supersession(parent);
CREATE TABLE rate (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id bigint NOT NULL REFERENCES source(id),
    record_index bigint NOT NULL CHECK(record_index>=1),
    ndc text NOT NULL CHECK(ndc ~ '^[0-9]{11}$'),
    description text NOT NULL, effective date NOT NULL, as_of date NOT NULL CHECK(effective<=as_of),
    price numeric NOT NULL CHECK(price>0 AND price<'Infinity'::numeric),
    price_repr text NOT NULL CHECK(price_repr::numeric=price),
    unit text NOT NULL CHECK(unit IN ('EA','ML','GM')), UNIQUE(source_id,record_index)
);
CREATE INDEX rate_lookup ON rate(source_id,ndc,effective);
"""
READ_ONLY = 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'


def init(dsn):
    import psycopg
    with psycopg.connect(dsn) as db:
        db.execute(SCHEMA)


def import_snapshot(dsn, path):
    """One transaction. No merge, replacement or implicit access grants."""
    import psycopg
    with psycopg.connect(dsn) as db:
        copy_into(db, path)


def copy_into(db, path):
    uri = Path(path).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as src:
        src.execute('BEGIN')
        db.execute('LOCK TABLE source, rate, supersession IN ACCESS EXCLUSIVE MODE')
        if db.execute('SELECT EXISTS(SELECT 1 FROM source)').fetchone()[0]:
            raise ValueError('destination must be empty')
        mapping = {}
        columns = ','.join(snapshot.COLUMNS)
        binds = ','.join(['%s'] * len(snapshot.COLUMNS))
        for meta, rows, links in snapshot.verified_sources(src):
            meta['complete'] = bool(meta['complete'])
            params = tuple(meta[k] for k in snapshot.COLUMNS)
            sid = db.execute(f'INSERT INTO source({columns}) VALUES({binds}) RETURNING id', params).fetchone()[0]
            mapping[meta['sha256']] = sid
            for parent in links:
                db.execute('INSERT INTO supersession(child,parent) VALUES(%s,%s)', (sid, mapping[parent]))
            sql = ('INSERT INTO rate(source_id,record_index,ndc,description,effective,as_of,price,price_repr,unit) '
                   'VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)')
            with db.cursor() as cur:
                cur.executemany(sql, [(sid, *row[:6], row[5], row[6]) for row in rows])
            # Read back original scale and row order, independent of PostgreSQL numeric rendering.
            query = ('SELECT record_index,ndc,description,effective,as_of,price_repr,unit '
                     'FROM rate WHERE source_id=%s ORDER BY record_index')
            copied = [tuple(iso(v) for v in r) for r in db.execute(query, (sid,)).fetchall()]
            if copied != rows:
                raise ValueError('backend import mismatch')


def iso(value):
    return value.isoformat() if isinstance(value, date) else value


def pg_sql(statement):
    # Only constant statements from core. Request values stay in bound parameters.
    return re.sub(r':([a-z_]+)', r'%(\1)s', statement)


def select(connection, request):
    connection.execute(READ_ONLY)
    params = dict(service=core.day(request['effective_date']), known=core.day(request['knowledge_date']),
                  ndc=request['ndc'])

    def fetch(statement, params):
        rows = connection.execute(pg_sql(statement), params).fetchall()
        return [{k: iso(v) for k, v in row.items()} for row in rows]

    heads = fetch(core.HEADS, params)
    statement = core.ROWS.replace(',price,', ',price_repr AS price,')
    return core.decide(request, heads, lambda sid: fetch(statement, dict(params, source_id=sid)))


def lookup(db, request):
    core.validate_request(request)
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(db, row_factory=dict_row) as conn:
        return select(conn, request)
