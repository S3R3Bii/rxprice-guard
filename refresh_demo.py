"""Generate fictional CSV releases in an operator-selected folder, never in the repository."""
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import annual

ROOT = Path(__file__).resolve().parent


def write_example(inbox, number):
    if number not in (1, 2, 3):
        raise ValueError('choose example 1, 2 or 3')
    inbox = Path(inbox).absolute()
    if ROOT in [inbox.resolve(), *inbox.resolve().parents]:
        raise ValueError('keep example files outside the source folder')
    marker = inbox / '.fictional-inbox'
    if not inbox.exists():
        inbox.mkdir(parents=True)
        marker.write_bytes(b'RxPrice synthetic only')
    if inbox.is_symlink() or not marker.is_file() or marker.read_bytes() != b'RxPrice synthetic only':
        raise ValueError('choose a fresh synthetic inbox')
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(annual.HEADER)
    days = ['07', '14', '21'][:number]
    for index, day in enumerate(days):
        as_of = f'01/{day}/2026'
        for code, unit, amount in [(1, 'EA', ('2.10', '2.40', '2.50')[index]), (2, 'ML', '1.60'),
                                   (3, 'GM', '3.12'), (4, 'EA', '4.50')]:
            effective = as_of if code != 4 else f'01/{int(day)+1:02}/2026'
            writer.writerow(['Fictional reference', f'{code:011}', amount, effective, unit,
                             '', '', '', '', '', '', as_of])
    raw = output.getvalue().encode()
    spec = dict(kind='synthetic', sha256=sha256(raw).hexdigest(), bytes=len(raw),
                rows=4 * number, weeks={f'2026-01-{day}': 4 for day in days},
                observed_on=f'2026-01-{days[-1]}', published_on=None, uri=None, resource_id=None)
    # A reader encountering the transition will reject mismatched hashes and keep its old version.
    for name, content in (('release.csv', raw), ('manifest.json', json.dumps(spec, indent=2).encode())):
        destination = inbox / name
        tmp = inbox / (name + '.new')
        with tmp.open('xb') as f:
            f.write(content)
        tmp.replace(destination)
    return inbox / 'manifest.json'


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit('Usage: python -I -B -S refresh_demo.py NEW_DEMO_INBOX 1|2|3')
    print(write_example(Path(sys.argv[1]), int(sys.argv[2])))
