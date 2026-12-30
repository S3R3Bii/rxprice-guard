"""Build and read back an allowlisted source archive without publishing it."""
import argparse
import hashlib
from pathlib import Path
import re
from xml.etree import ElementTree
import zipfile

ROOT = Path(__file__).resolve().parent
MANIFEST = 'MANIFEST.sha256'
SHIP = set("""
.gitattributes .github/workflows/ci.yml .gitignore LICENSE
private-trial.json test_trial.py build_trial.py AWS-TRIAL.md
batch.py batch_admin.py batch_csv.py batch_refresh.py batch_source.py check_batch_admin.py demo_refresh.py BATCH-REFRESH.md
check_batch_annual.py check_refresh_browser.py edition-2026.json refresh.html refresh_demo.py
test_batch_csv.py test_batch_refresh.py test_batch_source.py
followup.py test_followup.py sam_compare.py SAM-COMPARISON.md
ARCHITECTURE.md CLOUD-REVIEW.md DATA.md LABELS.md README.md RELEASE-PLAN.md REVIEW.md
annual.py annual_check.py blind_review.py browser_check.py desk.py model_check.py model-results.json
pg_check.py test_extension.py REPRODUCE.md FINDINGS.md
architecture.svg challenge.py cloud/core.py cloud/handler.py cloud_review.py core.py
dashboard_test.js demo.json evaluation.py handler.py holdout.py independent_cases.json index.html
pg_backend.py queries.sql release.py schema.sql server.py snapshot.py storage.yaml template.yaml
test_api.py test_challenge.py test_core.py test_dashboard.py test_handler.py test_pg_contract.py
test_postgres.py test_release.py test_versions.py verify.py
""".split())
LOCAL = {'test_sample.py', 'nadac-sample.json', 'comparison.jpeg'}
SENSITIVE = re.compile(
    rb'(?:AKIA|ASIA)[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    rb'gh[pousr]_[a-zA-Z0-9]{24,}|github_pat_[A-Za-z0-9_]{25,}|'
    rb'(?:postgres(?:ql)?|https?)://[^ /\n]+:[^/\n ]+@|'
    rb'(?i:(?:aws_secret_access_key|password|api[_-]?key)\s*[:=]\s*[\x22\x27][\w/+.-]{8,})|'
    rb'(?i:[a-z]:[\\/]users[\\/]|/(?:home|Users)/[a-zA-Z0-9._-]+/)|'
    rb'arn:aws(?:-us-gov|-cn)?:[a-z0-9-]+:[a-z0-9-]*:[0-9]{12}:'
)


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def manifest(content):
    return ''.join(f'{checksum(content[name])}  {name}\n' for name in sorted(content)).encode()


def audit(content):
    names = set(content)
    if names != SHIP and names != SHIP | LOCAL:
        raise ValueError('unexpected or missing file in source inventory')
    for name, raw in content.items():
        if SENSITIVE.search(raw):
            raise ValueError('potentially sensitive data in ' + name)
        if name.endswith('.jpeg'):
            continue
        text = raw.decode('utf-8')
        if b'\r' in raw or b'\x00' in raw:
            raise ValueError('unexpected line ending or binary bytes in ' + name)
        if name.endswith('.md'):
            for target in re.findall(r'\]\(([^ )]+)\)', text):
                if not target.startswith(('https://', '#')) and target.split('#')[0] not in names:
                    raise ValueError('unknown local document target in ' + name)
    for file in ('core.py', 'handler.py'):
        if content[file] != content['cloud/' + file]:
            raise ValueError('cloud package drift')
    svg = ElementTree.fromstring(content['architecture.svg'])
    ids = {v.get('id') for v in svg.iter() if v.get('id')}
    if not {'title', 'desc'} <= ids or any(t.decode() not in ids for t in
                                           re.findall(rb'url\(#([^)]+)\)', content['architecture.svg'])):
        raise ValueError('diagram references')
    for element in svg.iter():
        if element.tag.endswith('script') or any(k.endswith('href') for k in element.attrib):
            raise ValueError('diagram contains active or external content')


def read_tree(root, refresh=False):
    files = set()
    for path in root.rglob('*'):
        rel = path.relative_to(root)
        if rel.parts[0] == '.git':
            continue
        if path.is_symlink() or path.resolve() != path.absolute():
            raise ValueError('linked paths are not accepted')
        if path.is_file():
            files.add(rel.as_posix())
    files.discard(MANIFEST)
    # Reject unknown filenames before reading any of their bytes.
    if files not in (SHIP, SHIP | LOCAL):
        raise ValueError('use a clean source copy with exactly the reviewed inventory')
    content = {name: (root / name).read_bytes() for name in files}
    audit(content)
    if refresh:
        (root / MANIFEST).write_bytes(manifest(content))
    if (root / MANIFEST).read_bytes() != manifest(content):
        raise ValueError('manifest mismatch')
    return content


def archive(content, path):
    selected = {name: content[name] for name in SHIP}
    audit(selected)
    selected[MANIFEST] = manifest(selected)
    with zipfile.ZipFile(path, 'x') as z:
        for name in sorted(selected):
            info = zipfile.ZipInfo('rxprice-guard/' + name, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, selected[name], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(path) as z:
        if z.testzip() is not None or z.namelist() != ['rxprice-guard/' + name for name in sorted(selected)]:
            raise ValueError('archive integrity or file inventory failure')
        for name, expected in selected.items():
            if z.read('rxprice-guard/' + name) != expected:
                raise ValueError('archive readback mismatch')
    print('Synthetic archive:', len(selected), 'files, SHA-256', checksum(path.read_bytes()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument('--refresh', action='store_true', help='recompute manifest after reviewing changes')
    options.add_argument('--pack', type=Path, help='write a new ZIP outside the source directory')
    args = parser.parse_args()
    content = read_tree(ROOT, args.refresh)
    print('Verified manifest entries:', len(content))
    if args.pack:
        if ROOT in args.pack.resolve().parents:
            raise ValueError('write the ZIP outside the source directory')
        archive(content, args.pack)
