"""Exact local text comparison only. No AWS SDK, YAML loader, translator or credentials."""
import difflib
import hashlib
from pathlib import Path
import sys

TEMPLATE_SHA = 'f7f7fbc767e6c8b3cefb005a823b255790381db311ddb23078e61317e211ef63'
CANDIDATE_SHA = '56769b813d4ab5a66b12b4e0c702df9b43719049240ab7ddd8b5b6da689a36ef'
# Use the original manifest hash to detect drift before inferring anything about these two drafts.
BASE = Path(__file__).with_name('template.yaml')


def compare(candidate):
    base, other = BASE.read_bytes(), Path(candidate).read_bytes()
    if hashlib.sha256(base).hexdigest() != TEMPLATE_SHA or hashlib.sha256(other).hexdigest() != CANDIDATE_SHA:
        raise ValueError('unreviewed file revision')
    original, proposed = base.decode('utf-8-sig').splitlines(), other.decode('utf-8-sig').splitlines()
    auth = ['      Auth:', '        DefaultAuthorizer: AWS_IAM', '        InvokeRole: NONE',
            '        ResourcePolicy:']
    start = proposed.index(auth[0])
    if proposed[start:start+4] != auth or sum('InvokeRole:' in line for line in proposed) != 1:
        raise ValueError('expected one textual API auth change')
    # Remove the submitter's packaging and concurrency differences *in memory*.
    normalized = proposed[:]
    normalized[2] = original[2]
    normalized.remove(auth[2])
    pos = normalized.index('      CodeUri:')
    if normalized[pos+1:pos+3] != ['        Bucket: !Ref SnapshotBucket', '        Key: artifacts/lookup.zip']:
        raise ValueError('unexpected artifact reference')
    normalized[pos:pos+3] = ['      CodeUri: cloud/']
    normalized.insert(normalized.index('      Environment:'), '      ReservedConcurrentExecutions: 1')
    if normalized != original:
        raise ValueError('unaccounted differences')
    print('Local text comparison only. UTF-8 BOM in proposed:', other.startswith(b'\xef\xbb\xbf'))
    print('\n'.join(difflib.unified_diff(original, proposed, 'snapshot', 'console-draft', n=2, lineterm='')))
    print('Changes accounted for. No transformed API definition, stack events or cloud result.')


if __name__ == '__main__':
    compare(sys.argv[1])
