"""mutants.py makes a temporary directory that holds links to the repository and,
while cargo-mutants runs, its copies of crates/. The directory is removed however
the run ends: an error, SIGTERM (a cancelled job) or SIGINT. Each test runs the
script against stand-in cargo and cargo-mutants with TMPDIR set to a directory
of its own, and finds no goat-mutants-* directory left in it."""
import argparse
import contextlib
import io
import json
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/quality/rust/mutants.py"
BASELINE = json.loads((ROOT / "ops/quality/rust/baseline.json").read_text())

# `cargo mutants --version` answers with the version baseline.json names.
CARGO = '#!/bin/sh\necho "cargo-mutants $WANT"\n'
# cargo-mutants copies crates/ under TMPDIR, says it is running, then works on;
# on SIGTERM it notes the signal and stops, as cargo-mutants stops its builds.
CARGO_MUTANTS = ('#!/bin/sh\ntrap \'kill $w; touch "$TERMED"; exit 143\' TERM\n'
                 'mkdir -p "$TMPDIR/cargo-mutants-copy/crates"\nsleep 600 >/dev/null 2>&1 &\nw=$!\n'
                 'touch "$READY"\nwait $w\n')


def scope_without_test_filter() -> str:
    return next(n for n, s in BASELINE["mutants"]["scopes"].items() if not s.get("test_filter"))


class TempDirRemoved(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="mutants-tempdir-test-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.dir)])
        self.bin = self.dir / "bin"
        self.tmp = self.dir / "tmp"
        self.bin.mkdir()
        self.tmp.mkdir()
        self.ready = self.dir / "ready"
        self.termed = self.dir / "termed"

    def tool(self, name, text):
        p = self.bin / name
        p.write_text(text)
        p.chmod(0o755)

    def start(self):
        env = dict(os.environ, PATH=f"{self.bin}:/usr/bin:/bin", TMPDIR=str(self.tmp),
                   WANT=BASELINE["tools"]["cargo-mutants"], READY=str(self.ready), TERMED=str(self.termed),
                   MUTANTS_JOBS="1")
        env.pop("MUTANTS_SHARD", None)
        # SIGINT at its default, as at a terminal, whatever the test runner
        # inherited; exec keeps the pid, so the signals below reach the script
        start = "import os, signal, sys; signal.signal(signal.SIGINT, signal.SIG_DFL); os.execv(sys.argv[1], sys.argv[1:])"
        proc = subprocess.Popen(
            [sys.executable, "-c", start, sys.executable, str(SCRIPT),
             "scope", scope_without_test_filter(), "--out", str(self.dir / "out")],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, start_new_session=True)
        # nothing the run started outlives the test, whatever it asserts
        self.addCleanup(lambda: subprocess.run(["pkill", "-KILL", "-s", str(proc.pid)]))
        return proc

    def left(self):
        return sorted(p.name for p in self.tmp.iterdir() if p.name.startswith("goat-mutants-"))

    def wait_ready(self, proc):
        deadline = time.monotonic() + 60
        while not self.ready.exists():
            self.assertIsNone(proc.poll(), proc.stderr.read() if proc.poll() is not None else "")
            self.assertLess(time.monotonic(), deadline, "cargo-mutants stand-in never started")
            time.sleep(0.05)
        self.assertEqual(len(self.left()), 1, "the run's directory exists while cargo-mutants runs")

    def test_an_error_removes_it(self):
        # cargo-mutants missing from PATH: the script fails starting it
        self.tool("cargo", CARGO)
        proc = self.start()
        _, err = proc.communicate(timeout=60)
        self.assertNotEqual(proc.returncode, 0, err)
        self.assertEqual(self.left(), [], err)

    def stopped_by(self, signum):
        self.tool("cargo", CARGO)
        self.tool("cargo-mutants", CARGO_MUTANTS)
        proc = self.start()
        self.wait_ready(proc)
        sent = time.monotonic()
        proc.send_signal(signum)
        _, err = proc.communicate(timeout=75)
        self.assertEqual(proc.returncode, 128 + signum, err)
        self.assertEqual(self.left(), [], err)
        # cargo-mutants is asked to stop with SIGTERM, not killed 60 s later
        self.assertTrue(self.termed.exists(), err)
        self.assertLess(time.monotonic() - sent, 30, err)

    def test_sigterm_removes_it_with_the_crate_copy(self):
        self.stopped_by(signal.SIGTERM)

    def test_sigint_removes_it_with_the_crate_copy(self):
        self.stopped_by(signal.SIGINT)

    def test_a_normal_end_removes_it(self):
        self.tool("cargo", CARGO)
        self.tool("cargo-mutants", '#!/bin/sh\nmkdir -p "$TMPDIR/cargo-mutants-copy/crates"\nexit 0\n')
        proc = self.start()
        _, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(self.left(), [], err)


class DiffFileRemoved(unittest.TestCase):
    """`mutants.py diff` writes each package's diff to a temporary file for
    --in-diff and removes it after that package's run, also when the run fails."""

    def test_the_diff_file_is_gone_after_the_run_and_after_an_error(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("quality_mutants_tempdir", SCRIPT)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        pkg = next(p.name for p in m.CRATES.iterdir() if (p / "Cargo.toml").exists())
        real_run = m.subprocess.run

        def git_diff(args, **kw):
            if args[:1] == ["git"] and "diff" in args:
                return subprocess.CompletedProcess(args, 0, stdout="diff\n" if f"crates/{pkg}/" in args[-1] else "")
            return real_run(args, **kw)
        # m.subprocess is the process's one subprocess module: put run back for the tests after this one.
        self.addCleanup(setattr, m.subprocess, "run", real_run)
        m.subprocess.run = git_diff
        seen = []

        def run_ok(extra, out, shard=True):
            seen.append(extra[extra.index("--in-diff") + 1])
            self.assertTrue(os.path.exists(seen[-1]))
            return 0

        def run_fails(extra, out, shard=True):
            seen.append(extra[extra.index("--in-diff") + 1])
            raise OSError("cargo-mutants failed to start")

        with tempfile.TemporaryDirectory() as d:
            for run, raises in ((run_ok, False), (run_fails, True)):
                m.run_mutants = run
                with contextlib.redirect_stdout(io.StringIO()):
                    if raises:
                        with self.assertRaises(OSError):
                            m.cmd_diff(argparse.Namespace(base="origin/main", out=d))
                    else:
                        self.assertEqual(m.cmd_diff(argparse.Namespace(base="origin/main", out=d)), 0)
        self.assertEqual(len(seen), 2)
        self.assertFalse(any(os.path.exists(p) for p in seen), seen)


if __name__ == "__main__":
    unittest.main()
