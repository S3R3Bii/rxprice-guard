"""Reconcile the frozen 2026 batch with the existing independent CSV reader."""
from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import annual_check
import core
from batch_refresh import Store, load


def check(directory):
    store = Store(directory, Path(__file__).with_name('edition-2026.json'), 'cms')
    with closing(store._connection()) as conn:
        row = load(conn, store._control(conn)['active'])
    if not row or row['sha'] != core.ANNUAL_SHA:
        raise ValueError('expected the frozen edition')
    folder = store._verify(row, full=True).parent
    # The existing checker consumes a receipt beside the read-only artifacts.
    # Stage links to avoid modifying the edition or copying another full database.
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        target = Path(tmp)
        for filename in ('snapshot.sqlite', 'weeks.csv', 'held.csv'):
            (target / filename).hardlink_to(folder / filename)
        (target / 'receipt.json').write_text(json.dumps({'sha256': json.loads(row['hashes'])}))
        return annual_check.validate(folder / 'source.csv', target)


if __name__ == '__main__':
    print(json.dumps(check(Path(sys.argv[1])), indent=2))
