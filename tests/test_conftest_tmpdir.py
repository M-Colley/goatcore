"""conftest.py at the repository root: one temp folder per pytest run.

Each test runs pytest in a subprocess, in an empty TMPDIR, with the root
conftest.py loaded as a plugin, on a small test file that records the
TMPDIR it sees. Under xdist (`-n 2`) every worker must work in the main
process's folder: a folder of its own inside it would lengthen TMPDIR, and a
unix socket ansible-core opens below TMPDIR would pass the path limit on a
Mac. The run's folder is removed at the end.
"""

import importlib.util
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

RECORDER = textwrap.dedent(
    """\
    import os
    import tempfile
    from pathlib import Path

    import pytest


    @pytest.mark.parametrize("n", range(4))
    def test_record(n):
        tempfile.mkdtemp()
        out = Path(os.environ["RECORD_TO"])
        name = os.environ.get("PYTEST_XDIST_WORKER", "main") + f"-{n}"
        (out / name).write_text(os.environ["TMPDIR"] + "\\n" + tempfile.gettempdir())
    """
)


class ConftestTmpdir(unittest.TestCase):
    def run_pytest(self, *args):
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            outer, record, tests = work / "tmp", work / "record", work / "tests"
            for d in (outer, record, tests):
                d.mkdir()
            (tests / "test_recorder.py").write_text(RECORDER)
            env = dict(os.environ, TMPDIR=str(outer), RECORD_TO=str(record),
                       PYTHONPATH=str(ROOT))
            env.pop("PYTEST_XDIST_WORKER", None)
            run = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                 "-p", "conftest", "--rootdir", str(tests), *args, str(tests)],
                cwd=tests, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            seen = {p.name: p.read_text().splitlines() for p in record.iterdir()}
            left = sorted(p.name for p in outer.iterdir())
            return outer, seen, left

    def check(self, outer, seen, left):
        self.assertEqual(len(seen), 4, seen)
        folders = {tmpdir for tmpdir, _ in seen.values()}
        self.assertEqual(len(folders), 1, f"each test should see the run's one folder: {seen}")
        folder = Path(folders.pop())
        self.assertEqual(folder.parent, outer, f"{folder} is not a folder of its own directly in TMPDIR")
        self.assertTrue(folder.name.startswith("pytest-run-"), folder)
        for tmpdir, gettempdir in seen.values():
            self.assertEqual(gettempdir, tmpdir)
        self.assertEqual(left, [], "the run's folder is removed at the end")

    def test_one_process_works_in_one_folder_and_removes_it(self):
        self.check(*self.run_pytest())

    @unittest.skipUnless(importlib.util.find_spec("xdist"), "pytest-xdist is not installed")
    def test_an_xdist_worker_keeps_the_main_process_folder(self):
        outer, seen, left = self.run_pytest("-n", "2")
        self.assertTrue(any(name.startswith("gw") for name in seen), f"no xdist worker ran: {seen}")
        self.check(outer, seen, left)


if __name__ == "__main__":
    unittest.main()
