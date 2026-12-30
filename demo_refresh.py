"""Guided offline walkthrough with an ephemeral inbox and a real loopback control panel."""
from pathlib import Path
import sys
import tempfile
from threading import Thread
import webbrowser

if __name__ == '__main__' and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from batch_admin import make_server
from batch_refresh import Store
from refresh_demo import write_example


def demo(prompt=input, launch=webbrowser.open):
    with tempfile.TemporaryDirectory() as temp:
        inbox = Path(temp) / 'fictional'
        spec = write_example(inbox, 1)
        store = Store(Path(temp) / 'state', spec)
        with make_server(store) as http:
            worker = Thread(target=http.serve_forever)
            worker.start()
            try:
                url = f'http://127.0.0.1:{http.server_port}/admin'
                print('Temporary demo with fictional records only. Scheduled refresh starts off.')
                print('Open', url, flush=True)
                launch(url)
                prompt('1. Select Refresh now, then Check reference for January 7 (2.10 per EA).\n'
                       '   Press Enter here to prepare the second file. ')
                write_example(inbox, 2)
                prompt('2. Refresh now. Set both dates to January 14, 2026. Check for 2.40 per EA.\n'
                       '   Press Enter here to stage a damaged file. ')
                write_example(inbox, 3)
                (inbox / 'release.csv').write_bytes(b'incomplete demo file')
                prompt('3. Refresh now. The import should fail. Check that 2.40 is still available.\n'
                       '   Restore the January 7 version. January 14 should now show stale evidence.\n'
                       '   Press Enter here to stop and discard this temporary exercise. ')
            finally:
                http.shutdown()
                worker.join()


if __name__ == '__main__':
    try:
        demo()
    except (KeyboardInterrupt, EOFError):
        print('Stopped.')
