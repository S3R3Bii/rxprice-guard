"""Build private test artifacts outside a verified checkout. No AWS requests."""
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parent
if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(ROOT))

import release
import snapshot


def build(destination):
    out = destination.resolve()
    if out == ROOT or ROOT in out.parents:
        raise ValueError('Use a new directory outside the source tree')
    source = release.read_tree(ROOT)
    out.mkdir(exist_ok=False)
    db = out / 'trial.sqlite'
    snapshot.ingest(db, ROOT / 'demo.json', '2026-01-07', True, kind='synthetic')
    with zipfile.ZipFile(out / 'lookup.zip', 'x') as archive:
        for file in ('core.py', 'handler.py'):
            archive.writestr(zipfile.ZipInfo(file), source['cloud/' + file],
                             compress_type=zipfile.ZIP_DEFLATED)
    # Pin the actual output. SQLite file bytes can vary between library versions.
    template = json.loads(source['private-trial.json'])
    variables = template['Resources']['Lookup']['Properties']['Environment']['Variables']
    variables['SNAPSHOT_SHA256'] = release.checksum(db.read_bytes())
    (out / 'private.json').write_bytes(json.dumps(template, indent=2).encode())
    for file in sorted(out.iterdir()):
        print(hashlib.sha256(file.read_bytes()).hexdigest(), file.name)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('Usage: python -I -B -S build_trial.py NEW_DIRECTORY')
    build(Path(sys.argv[1]))
