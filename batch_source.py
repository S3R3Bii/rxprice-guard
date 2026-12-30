"""Stage one operator-approved NADAC release. No discovery, implicit fetch or promotion."""
from contextlib import closing
from datetime import timedelta
from hashlib import sha256
from http.client import HTTPSConnection
from pathlib import Path
import re
import stat
import time

import annual
import core
import snapshot


HOST = 'download.medicaid.gov'
PREFIX = '/data/nadac-national-average-drug-acquisition-cost-'
KEYS = {'kind', 'sha256', 'bytes', 'rows', 'weeks', 'observed_on', 'published_on',
        'uri', 'resource_id'}
MAX_SPEC = 64 * 1024
MAX_CSV = 512 * 1024 * 1024
MAX_ROWS = 5_000_000
MAX_WEEK = 200_000
BLOCK = 1024 * 1024
TIMEOUT_SECONDS = 30
TRANSFER_SECONDS = 300


def _plain_path(path, *, directory=False):
    # A local operator controls both folders. Refuse links, including Windows junctions.
    path = path.absolute()
    if '..' in path.parts:
        raise ValueError('use a normalized intake path')
    for item in (*reversed(path.parents), path):
        info = item.lstat()
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError('linked intake paths are unsupported')
    if not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode):
        raise ValueError('unexpected intake file type')


def _positive(value, maximum):
    return type(value) is int and 0 < value <= maximum


def load_spec(manifest: Path, today: str) -> dict:
    """Validate the independent intake record. Do not infer expectations from CSV rows."""
    manifest = Path(manifest)
    _plain_path(manifest)
    with manifest.open('rb') as stream:
        raw = stream.read(MAX_SPEC + 1)
    if len(raw) > MAX_SPEC:
        raise ValueError('intake record exceeds limit')
    spec = core.loads(raw)
    if type(spec) is not dict or set(spec) != KEYS or spec['kind'] not in ('cms', 'synthetic'):
        raise ValueError('unexpected intake record fields or source kind')
    digest = spec['sha256']
    if not isinstance(digest, str) or not core.HASH.fullmatch(digest) or digest == snapshot.SAMPLE:
        raise ValueError('expected a pinned release digest, not a partial API page')
    if not _positive(spec['bytes'], MAX_CSV) or not _positive(spec['rows'], MAX_ROWS):
        raise ValueError('release size or raw count outside intake limits')
    weeks = spec['weeks']
    if (type(weeks) is not dict or not 1 <= len(weeks) <= 53
            or not all(_positive(n, MAX_WEEK) for n in weeks.values())
            or sum(weeks.values()) != spec['rows']):
        raise ValueError('expected raw weekly counts do not reconcile')
    dates = sorted(core.day(day) for day in weeks)
    if any(b - a != timedelta(days=7) for a, b in zip(dates, dates[1:])):
        raise ValueError('weekly inventory has a gap or irregular interval')
    latest, observed = dates[-1], core.day(spec['observed_on'])
    if not latest <= observed <= core.day(today):
        raise ValueError('invalid observation date')
    if spec['published_on'] is not None and not latest <= core.day(spec['published_on']) <= observed:
        raise ValueError('invalid release publication date')
    # The existing lookup has special provenance fields tied to this exact CSV.
    if digest == core.ANNUAL_SHA or spec['uri'] == core.ANNUAL_URL:
        if (spec['kind'] != 'cms' or digest != core.ANNUAL_SHA or spec['uri'] != core.ANNUAL_URL
                or spec['resource_id'] != core.ANNUAL_ID or spec['bytes'] != annual.SIZE
                or spec['rows'] != annual.TOTAL or sorted(weeks) != annual.WEEKS
                or spec['published_on'] is not None or spec['observed_on'] != annual.OBSERVED):
            raise ValueError('frozen annual edition identity mismatch')
    if spec['kind'] == 'cms':
        expected = f'https://{HOST}{PREFIX}{latest:%m-%d-%Y}.csv'
        resource = spec['resource_id']
        if (spec['uri'] != expected or not isinstance(resource, str)
                or not re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', resource)
                or resource == snapshot.RESOURCE):
            raise ValueError('expected a dated CMS release and its catalog identifier')
    elif spec['uri'] is not None or spec['resource_id'] is not None:
        raise ValueError('synthetic fixtures must omit CMS identity')
    return spec


def _copy(read, out, spec, deadline=None):
    digest = sha256()
    remaining = spec['bytes']
    while True:
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError('release transfer exceeded time limit')
        block = read(min(BLOCK, remaining + 1))
        if not block:
            break
        remaining -= len(block)
        if remaining < 0:
            raise ValueError('release exceeds approved byte count')
        digest.update(block)
        out.write(block)
    if remaining or digest.hexdigest() != spec['sha256']:
        raise ValueError('release byte count or digest mismatch')


def _fetch(spec, out):
    # Direct TLS to the fixed origin. No redirect handler, proxy, cookies or credentials.
    deadline = time.monotonic() + TRANSFER_SECONDS
    with closing(HTTPSConnection(HOST, timeout=TIMEOUT_SECONDS)) as conn:
        path = spec['uri'].removeprefix('https://' + HOST)
        conn.request('GET', path, headers={'Accept-Encoding': 'identity'})
        with conn.getresponse() as response:
            length = response.getheader('Content-Length')
            if (response.status != 200 or response.getheader('Content-Range') is not None
                    or response.getheader('Content-Encoding', 'identity').lower() != 'identity'
                    or (length is not None and length != str(spec['bytes']))):
                raise ValueError('unexpected response to full CSV request')
            _copy(response.read1, out, spec, deadline)


def stage(spec: dict, manifest: Path, destination: Path, allow_network: bool = False) -> None:
    """Write source.csv in private staging. Leave promotion to the verified builder."""
    manifest, destination = Path(manifest), Path(destination)
    if type(allow_network) is not bool or (allow_network and spec['kind'] != 'cms'):
        raise ValueError('a network request requires explicit approval for CMS data')
    # The operator may have switched releases since load_spec checked the cutoff.
    if load_spec(manifest, spec['observed_on']) != spec:
        raise ValueError('intake record changed before staging')
    _plain_path(destination.parent, directory=True)
    source = manifest.with_name('release.csv')
    if not allow_network:
        _plain_path(source)
    output = destination.open('xb')
    try:
        with output:
            if allow_network:
                _fetch(spec, output)
            else:
                with source.open('rb') as stream:
                    _copy(stream.read, output, spec)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
