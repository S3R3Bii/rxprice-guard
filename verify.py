"""Run from the source root with python -I -B -S verify.py."""
import os
import sys
from pathlib import Path


def offline(event, args):
    if event.startswith("socket.") or event == "subprocess.Popen":
        raise RuntimeError("Offline verification blocked " + event)


def main():
    sys.addaudithook(offline)
    # Hide ambient configuration from application code and test mocks.
    os.environ = {}
    root = Path(__file__).resolve().parent
    os.chdir(root)
    sys.path.insert(0, str(root))

    import runpy
    import tempfile
    import unittest

    import sqlite3
    import release

    print('CPython', sys.version.split()[0], 'SQLite', sqlite3.sqlite_version)
    contents = release.read_tree(root)
    print('Verified manifest entries:', len(contents))
    with tempfile.TemporaryDirectory(dir=root) as work:
        tempfile.tempdir = work
        for name in ("core.py", "handler.py"):
            if Path(name).read_bytes() != (Path("cloud") / name).read_bytes():
                raise ValueError("Cloud copy differs from " + name)
        for path in sorted(root.rglob("*.py")):
            compile(path.read_bytes(), path.name, "exec")
        suite = unittest.defaultTestLoader.discover(".")
        result = unittest.TextTestRunner(verbosity=2, stream=sys.stdout).run(suite)
        if len(result.skipped) != 9 or any('test_postgres' not in t.id() for t, _ in result.skipped):
            raise RuntimeError('unexpected offline skips')
        if not result.wasSuccessful():
            return 1
        for script in ("evaluation.py", "holdout.py", "challenge.py"):
            print("\n" + script)
            values = runpy.run_path(script, run_name="__main__")
            expected = {
                "evaluation.py": {"naive": [7, 6, 1], "guard": [2, 0, 6]},
                "holdout.py": {"naive": [8, 6, 1], "guard": [3, 0, 6]},
            }
            if script in expected and values.get("totals") != expected[script]:
                raise RuntimeError("comparison changed: " + script)
    return 0


if __name__ == "__main__":
    sys.exit(main())
