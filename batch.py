"""Operate the optional batch store. No implicit refresh or timer."""
import argparse
import json
from pathlib import Path
import sys

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from batch_refresh import Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('store', type=Path, help='private state directory outside this checkout')
    parser.add_argument('manifest', type=Path, help='operator-approved JSON next to release.csv')
    parser.add_argument('--cms', action='store_true', help='separate CMS store, local files by default')
    commands = parser.add_subparsers(dest='action', required=True)
    for name in ('refresh', 'tick'):
        p = commands.add_parser(name)
        p.add_argument('--fetch-approved', action='store_true',
                       help='explicitly fetch the approved CMS digest instead of reading release.csv')
    commands.add_parser('status')
    commands.add_parser('rollback').add_argument('sha256')
    c = commands.add_parser('configure')
    c.add_argument('mode', choices=('on', 'off'))
    c.add_argument('--hours', type=int, default=24)
    commands.add_parser('serve').add_argument('--open', action='store_true')
    args = parser.parse_args()
    store = Store(args.store, args.manifest, 'cms' if args.cms else 'synthetic',
                  allow_network=getattr(args, 'fetch_approved', False))
    if args.action == 'serve':
        from batch_admin import make_server
        with make_server(store) as http:
            url = f'http://127.0.0.1:{http.server_port}/admin'
            print('Local operator only. Press Ctrl+C to stop.', url, flush=True)
            if args.open:
                import webbrowser
                webbrowser.open(url)
            try:
                http.serve_forever()
            except KeyboardInterrupt:
                pass
        return
    if args.action == 'configure':
        store.configure(args.mode == 'on', args.hours)
    elif args.action == 'rollback':
        store.rollback(args.sha256)
    elif args.action == 'refresh':
        print(store.refresh())
    elif args.action == 'tick':
        print(store.tick())
    print(json.dumps(store.status(), indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(f'Operation stopped ({type(exc).__name__}). Check local status and the intake record.')
