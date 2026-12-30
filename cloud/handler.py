"""Draft API Gateway REST proxy. Event identity is meaningful only behind trusted IAM routing."""
import hashlib
import json
import os
import re
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

import core

OUTCOMES = {'ok', 'partial_evidence', 'duplicate', 'conflict', 'stale', 'unavailable',
            'unit_mismatch', 'unmatched_or_uncovered'}
MAX_BYTES = 50 * 1024 * 1024
CACHE = Path('/tmp/rxprice.sqlite')
# Deliberately narrow allow-list of principal shapes. A role ARN is not a session ARN.
NAME = r'[a-zA-Z0-9_+=,.@-]+'
PRINCIPAL = re.compile(
    rf'arn:(?:aws|aws-us-gov|aws-cn):(?:'
    rf'iam::[0-9]{{12}}:(?:role|user)/{NAME}(?:/{NAME})*|'
    rf'sts::[0-9]{{12}}:assumed-role/{NAME}/{NAME})'
)


def stream_digest(source, target=None):
    digest = hashlib.sha256()
    total = 0
    while True:
        chunk = source.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_BYTES:
            raise ValueError('snapshot too large')
        digest.update(chunk)
        if target is not None:
            target.write(chunk)
    if not total:
        raise ValueError('snapshot empty')
    return digest.hexdigest()


def snapshot_path():
    bucket = os.environ['SNAPSHOT_BUCKET']
    key = os.environ['SNAPSHOT_KEY']
    version = os.environ['SNAPSHOT_VERSION']
    expected = os.environ['SNAPSHOT_SHA256']
    if (not bucket.strip() or not key.strip() or not version.strip()
            or version != version.strip() or version.lower() == 'null'
            or not re.fullmatch('[0-9a-f]{64}', expected)):
        raise ValueError('invalid snapshot pin')

    # Namespace each warm cache file by the entire pin, including the version.
    pin = hashlib.sha256(json.dumps([bucket, key, version, expected]).encode()).hexdigest()
    dest = CACHE.with_name(f'rxprice-{pin}.sqlite')
    if dest.is_file() and 0 < dest.stat().st_size <= MAX_BYTES:
        with dest.open('rb') as existing:
            if stream_digest(existing) == expected:
                return dest

    import boto3
    response = boto3.client('s3').get_object(Bucket=bucket, Key=key, VersionId=version)
    temp = None
    try:
        with closing(response['Body']) as body:
            if response.get('VersionId') != version:
                raise ValueError('snapshot version mismatch')
            with NamedTemporaryFile(dir=dest.parent, suffix='.partial', delete=False) as f:
                temp = Path(f.name)
                if stream_digest(body, f) != expected:
                    raise ValueError('snapshot hash mismatch')
        temp.replace(dest)
        return dest
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def reply(code, payload):
    print(json.dumps({'event': 'lookup', 'status': payload['status'], 'http_code': code}))
    return {'statusCode': code, 'headers': {
        'Content-Type': 'application/json; charset=utf-8',
        'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
    }, 'body': json.dumps(payload)}


def json_headers(event):
    # REST proxy events may include both representations of the same header.
    types = []
    for field in ('headers', 'multiValueHeaders'):
        headers = event.get(field)
        if headers is None:
            continue
        if not isinstance(headers, dict):
            return False
        found = [v for k, v in headers.items() if isinstance(k, str) and k.lower() == 'content-type']
        if not found:
            continue
        if len(found) != 1:
            return False
        value = found[0]
        if field == 'multiValueHeaders':
            if not isinstance(value, list) or len(value) != 1:
                return False
            value = value[0]
        if not isinstance(value, str):
            return False
        types.append(value.strip().lower())
    return bool(types) and all(re.fullmatch(r'application/json(?:; *charset=utf-8)?', t) for t in types)


def handler(event, context):
    if not isinstance(event, dict):
        return reply(400, {'status': 'bad_request'})
    rc = event.get('requestContext')
    identity = rc.get('identity') if isinstance(rc, dict) else None
    arn = identity.get('userArn') if isinstance(identity, dict) else None
    allowed = os.environ.get('ALLOWED_PRINCIPAL', '')
    if not PRINCIPAL.fullmatch(allowed) or arn != allowed:
        return reply(403, {'status': 'denied'})
    if event.get('httpMethod') != 'POST' or event.get('path') != '/lookup':
        return reply(404, {'status': 'not_found'})
    body = event.get('body')
    try:
        if (event.get('isBase64Encoded', False) is not False or not json_headers(event)
                or event.get('queryStringParameters') or event.get('multiValueQueryStringParameters')
                or not isinstance(body, str) or not 0 < len(body) <= 4096
                or len(body.encode('utf-8')) > 4096):
            raise ValueError('request envelope')
        request = core.loads(body)
        core.validate_request(request)
    except (ValueError, TypeError, ArithmeticError, RecursionError):
        return reply(400, {'status': 'bad_request'})
    try:
        db = snapshot_path()
    except Exception:
        return reply(503, {'status': 'snapshot_unavailable'})
    try:
        result = core.lookup(db, request)
        if result['status'] not in OUTCOMES:
            raise ValueError('unexpected backend result')
    except Exception:
        return reply(503, {'status': 'lookup_unavailable'})
    return reply(200, result)
