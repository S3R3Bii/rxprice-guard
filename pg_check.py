"""Run the opt-in database suite on a fresh disposable Windows PostgreSQL cluster.

Use a dedicated Python environment with psycopg 3 and a verified PostgreSQL bin
directory. This program never accepts a server address, connection URL or secret.
"""
import argparse
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
ADDRESS = '127.0.0.1'


def utility(binaries, name, *args, data=None, check=True):
    # pg_ctl starts persistent child processes. Captured pipes held by a
    # Windows descendant would block the controller until that child exited.
    dest = subprocess.DEVNULL if name == 'pg_ctl' else subprocess.PIPE
    result = subprocess.run([binaries / (name + '.exe'), *args], input=data, stdout=dest, stderr=dest,
                            timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)
    # Tool output from the bootstrap path must never become a credential log.
    if check and result.returncode:
        raise RuntimeError(f'{name} failed with status {result.returncode}')
    return result


def initialise(binaries, cluster):
    utility(binaries, 'initdb', '--no-locale', '--encoding=UTF8', '--auth=reject',
            '--username=rx_owner', '-D', cluster)
    owner, reader = secrets.token_hex(32), secrets.token_hex(32)
    # Start without a listener. Bootstrap passwords only enter postgres via a
    # private stdin pipe. The disposable catalog stores the SCRAM verifiers.
    sql = (
        "SET password_encryption='scram-sha-256';\n"
        f"ALTER ROLE rx_owner PASSWORD '{owner}';\n"
        f"CREATE ROLE rx_reader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '{reader}';\n"
        "REVOKE ALL ON DATABASE postgres FROM PUBLIC;\n"
        "REVOKE ALL ON SCHEMA public FROM PUBLIC;\n"
        "GRANT CONNECT ON DATABASE postgres TO rx_reader;\n"
    )
    result = utility(binaries, 'postgres', '--single', '-D', cluster, 'postgres', data=sql.encode('ascii'))
    if b'ERROR:' in result.stderr:
        raise RuntimeError('disposable initialization failed')
    (cluster / 'pg_hba.conf').write_text(
        'host postgres rx_owner,rx_reader 127.0.0.1/32 scram-sha-256\n', encoding='ascii')
    return owner, reader


def verify_sample(path, admin, reader):
    """Optional one-day or multi-week CMS database. Compare every stored row and a selection of lookups."""
    from contextlib import closing
    import sqlite3
    import core
    import pg_backend
    import psycopg
    import test_postgres

    # The import verifies normalized hashes and reads back each inserted row before commit.
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        sources = db.execute('SELECT * FROM source ORDER BY snapshot_date').fetchall()
        if not sources or any(s['kind'] != 'cms' or s['complete'] or not s['record_count'] for s in sources):
            raise ValueError('choose an isolated CMS snapshot file')
        chosen = []
        for pos in sorted({0, len(sources) // 2, len(sources) - 1}):
            s = sources[pos]
            tests = db.execute('SELECT unit, MIN(ndc) FROM rate WHERE source_id=? GROUP BY unit ORDER BY unit',
                               (s['id'],)).fetchall()
            for unit, ndc in tests:
                chosen.append(dict(ndc=ndc, unit=unit, effective_date=s['snapshot_date'],
                                   knowledge_date=s['observed_on']))
    with test_postgres.empty_schema(admin, reader) as (owner_dsn, read_dsn):
        pg_backend.import_snapshot(owner_dsn, path)
        with psycopg.connect(read_dsn) as conn:
            copied = conn.execute('SELECT s.sha256,count(r.id) FROM source s LEFT JOIN rate r ON '
                                  's.id=r.source_id GROUP BY s.sha256').fetchall()
            if dict(copied) != {s['sha256']: s['record_count'] for s in sources}:
                raise RuntimeError('snapshot source counts differ')
        print('CMS normalized rows reconciled:', sum(r[1] for r in copied), 'snapshots:', len(copied))
        for query in chosen:
            expected = core.lookup(path, query)
            actual = pg_backend.lookup(read_dsn, query)
            if (actual != expected or actual['status'] not in ('partial_evidence', 'conflict', 'duplicate')
                    or 'nadac_per_unit' in actual):
                raise RuntimeError('CMS sample parity failure')
            print('CMS SQLite/PostgreSQL parity:', query['effective_date'], query['unit'], actual['status'])


def test_cluster(cluster, port, owner, reader, sample):
    import psycopg
    from psycopg.conninfo import make_conninfo

    def dsn(user, password):
        return make_conninfo(host=ADDRESS, hostaddr=ADDRESS, port=port, dbname='postgres',
                             user=user, password=password, connect_timeout=3,
                             passfile=str(cluster / 'no-passfile'), sslmode='disable',
                             gssencmode='disable', require_auth='scram-sha-256')

    admin = dsn('rx_owner', owner)
    with psycopg.connect(admin) as db:
        location, listeners, version = db.execute(
            "SELECT current_setting('data_directory'),current_setting('listen_addresses'),"
            "current_setting('server_version')").fetchone()
        if Path(location).resolve() != cluster or listeners != ADDRESS:
            raise RuntimeError('unexpected database identity')
        print('PostgreSQL', version, 'psycopg', psycopg.__version__, 'libpq', psycopg.pq.version())
    try:
        with psycopg.connect(dsn('rx_reader', secrets.token_hex(32))):
            raise RuntimeError('wrong reader password accepted')
    except psycopg.OperationalError as exc:
        if 'password authentication failed' not in str(exc):
            raise
    print('Loopback only, negative SCRAM authentication check passed')
    # Python mapping only. No DSNs in the process environment or on disk.
    read_dsn = dsn('rx_reader', reader)
    os.environ = {'RX_RUN_ISOLATED_PG': 'disposable', 'RX_TEST_PG_ADMIN': admin,
                  'RX_TEST_PG_READ': read_dsn}
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    try:
        suite = unittest.defaultTestLoader.loadTestsFromName('test_postgres')
        result = unittest.TextTestRunner(verbosity=2, stream=sys.stdout).run(suite)
    finally:
        os.environ = {}
    if sample and result.wasSuccessful():
        verify_sample(sample, admin, read_dsn)
    with psycopg.connect(admin) as db:
        schemas = db.execute("SELECT count(*) FROM pg_namespace WHERE left(nspname,8)='rx_test_'").fetchone()[0]
        if schemas:
            raise RuntimeError('test schema remained after cleanup')
    print('No test schemas remain')
    return int(not result.wasSuccessful() or result.testsRun < 9 or bool(result.skipped))


def worker(binaries, work, sample):
    if work.parent != Path.cwd().resolve() or not work.name.startswith('rxpg-'):
        raise ValueError('work must be the new temporary directory')
    cluster = work / 'cluster'
    if cluster.exists() or cluster.is_symlink():
        raise ValueError('refusing an existing cluster')
    credentials = initialise(binaries, cluster)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((ADDRESS, 0))
        port = probe.getsockname()[1]
    options = (f'-h {ADDRESS} -p {port} -c log_statement=none -c log_min_error_statement=panic '
               '-c log_connections=off -c log_disconnections=off -c shared_buffers=16MB')
    try:
        utility(binaries, 'pg_ctl', '-D', cluster, '-w', '-t', '45', '-l', work / 'server.log',
                '-o', options, 'start')
        return test_cluster(cluster, port, *credentials, sample)
    finally:
        if (cluster / 'postmaster.pid').exists():
            utility(binaries, 'pg_ctl', '-D', cluster, '-m', 'fast', '-w', '-t', '45', 'stop')
        if utility(binaries, 'pg_ctl', '-D', cluster, 'status', check=False).returncode != 3:
            raise RuntimeError('cluster termination not confirmed')
        with socket.socket() as probe:
            probe.settimeout(2)
            if probe.connect_ex((ADDRESS, port)) == 0:
                raise RuntimeError('loopback listener still present')
        print('Cluster stopped and former port closed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bin', type=Path, required=True, help='PostgreSQL binaries, e.g. pgsql/bin')
    parser.add_argument('--sample', type=Path, help='optional locally prepared partial CMS SQLite file')
    if sys.platform != 'win32':
        parser.error('this disposable harness targets Windows')
    args = parser.parse_args()
    binaries = args.bin.resolve(strict=True)
    sample = [str(args.sample.resolve(strict=True))] if args.sample else []
    for tool in ('postgres.exe', 'initdb.exe', 'pg_ctl.exe'):
        if not (binaries / tool).is_file():
            parser.error(f'missing {tool}')
    # Only explicit OS essentials are inherited. No existing PG configuration,
    # connection variables, user profiles or password files enter the child.
    windows = os.environ['SystemRoot']
    work = Path(tempfile.mkdtemp(prefix='rxpg-', dir=Path.cwd())).resolve()
    child_env = dict(SystemRoot=windows, WINDIR=windows, COMSPEC=windows + r'\System32\cmd.exe',
                     PATH=windows + r'\System32;' + windows, TEMP=str(work), TMP=str(work),
                     USERPROFILE=str(work), APPDATA=str(work), LOCALAPPDATA=str(work))
    try:
        child = subprocess.run([sys.executable, '-I', '-B', str(Path(__file__).resolve()),
                                '_disposable', str(binaries), str(work), *sample], env=child_env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
        print(child.stdout, end='')
        return child.returncode
    finally:
        # Never remove an uncertain or active cluster. The directory is exclusively
        # created above, under the caller-selected working directory.
        if (work.parent == Path.cwd().resolve() and work.name.startswith('rxpg-')
                and work.resolve() == work and not (work / 'cluster' / 'postmaster.pid').exists()):
            import shutil
            shutil.rmtree(work)
            print('Temporary directory removed:', not work.exists())
        else:
            raise RuntimeError('temporary cluster retained for inspection')


if __name__ == '__main__':
    if sys.argv[1:2] == ['_disposable']:
        try:
            sys.exit(worker(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]) if len(sys.argv) == 5 else None))
        except Exception as err:
            import traceback
            print('Disposable database check failed:', type(err).__name__, file=sys.stderr)
            for point in traceback.extract_tb(err.__traceback__):
                print(Path(point.filename).name, point.name, point.lineno, file=sys.stderr)
            raise SystemExit(1)
    sys.exit(main())
