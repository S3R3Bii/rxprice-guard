"""Use only local SQLite and a random loopback port. No connection string or browser profile needed."""
import argparse
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import sqlite3
from contextlib import closing
import sys
import tempfile
import webbrowser

ROOT = Path(__file__).resolve().parent
if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(ROOT))

import annual
import core
import server


def configure(temp, directory=None):
    page = (ROOT / 'index.html').read_text(encoding='utf-8')
    if directory:
        directory = directory.resolve(strict=True)
        database = directory / 'snapshot.sqlite'
        record = json.loads((directory / 'receipt.json').read_bytes())
        if (record['raw_sha256'] != core.ANNUAL_SHA or record['scope'] != 'all'
                or record['sha256']['snapshot.sqlite'] != annual.sha(database)):
            raise ValueError('expected a verified full-year build')
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as conn:
            sources = conn.execute('SELECT snapshot_date,kind,complete,uri FROM source ORDER BY snapshot_date')
            if sources.fetchall() != [(d, 'cms', 0, core.ANNUAL_URL) for d in annual.WEEKS]:
                raise ValueError('unexpected source inventory')
        page = page.replace('value="00000000001"', 'value="24385005452"', 1)
        page = page.replace('The default example uses fictional data. A partial file can show an unverified candidate only.',
                            'CMS 2026 annual file · 52 weekly snapshots. Amounts are unverified candidates.')
        page = page.replace('On January 7, 2026, use 00000000002 for a duplicate or 00000000003 for conflicting values in the synthetic demo. The optional partial CMS file uses 24385005452.',
                            'Compare January 7 with January 8 to see why the prior week cannot confirm the next day. '
                            'Set the knowledge date to December 29 to exclude this file, first verified December 30.')
    else:
        database = temp / 'synthetic.sqlite'
        core.ingest(database, ROOT / 'demo.json', '2026-01-07', True, kind='synthetic')
    (temp / 'index.html').write_text(page, encoding='utf-8')
    server.ROOT = temp
    server.DB = database
    server.LOOKUP = core.lookup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--annual-dir', type=Path, help='verified output directory of annual.py')
    parser.add_argument('--open', action='store_true', help='open the local URL in the default browser')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        configure(Path(folder), args.annual_dir)
        with ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as http:
            url = f'http://127.0.0.1:{http.server_port}/'
            print('RxPrice Guard |', 'CMS public reference' if args.annual_dir else 'Synthetic demonstration')
            print(url, '\nPress Ctrl+C to stop. This session discards its temporary status log.', flush=True)
            if args.open:
                webbrowser.open(url)
            try:
                http.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == '__main__':
    main()
