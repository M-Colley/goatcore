"""crap.py check, the nightly Rust CRAP check: a function over its limit is red only
under 80% line coverage, whether the baseline lists it or not; at 80% or more it is
printed by name. No function over its limit passes unnamed, also when no line of it
changed: a rename or a lost test."""
import argparse
import contextlib
import importlib.util
import io
import json
import pathlib
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load_crap():
    spec = importlib.util.spec_from_file_location("quality_crap", ROOT / "ops/quality/rust/crap.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def fn(name, crap, coverage, start=1):
    return {"file": "a/src/lib.rs", "function": name, "start": start, "end": start + 8,
            "complexity": 40, "coverage": coverage, "crap": crap}


class Check(unittest.TestCase):
    def check(self, functions, listed=(), base=None, changed=()):
        m = load_crap()
        m.measure = lambda lcov: functions
        m.changed_lines = lambda ref: {"a/src/lib.rs": set(changed)}
        with tempfile.TemporaryDirectory() as t:
            baseline = pathlib.Path(t) / "baseline.json"
            baseline.write_text(json.dumps({"crap": {"threshold": 30, "functions": [
                {"file": "a/src/lib.rs", "function": n, "crap": c} for n, c in listed]}}))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                rc = m.cmd_check(argparse.Namespace(lcov="unused", base=base, baseline=str(baseline)))
        return rc, out.getvalue()

    def test_a_listed_function_that_rose_is_red_only_under_80_percent(self):
        rc, out = self.check([fn("f", 50.0, 0.7999)], listed=[("f", 40.0)])
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL: a/src/lib.rs:f CRAP 50.0 rose above its baseline 40.0 (complexity 40, coverage 79.99%)", out)
        rc, out = self.check([fn("f", 50.0, 0.80)], listed=[("f", 40.0)])
        self.assertEqual(rc, 0, out)
        self.assertIn("COVERED: a/src/lib.rs:f CRAP 50.0 rose above its baseline 40.0", out)
        self.assertNotIn("FAIL:", out)

    def test_an_unlisted_function_is_red_only_under_80_percent(self):
        rc, out = self.check([fn("f", 31.0, 0.5)])
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL: a/src/lib.rs:f (not in the baseline) CRAP 31.0 > 30 (complexity 40, coverage 50.00%)", out)
        rc, out = self.check([fn("f", 31.0, 0.9)])
        self.assertEqual(rc, 0, out)
        self.assertIn("COVERED: a/src/lib.rs:f (not in the baseline) CRAP 31.0 > 30", out)

    def test_a_renamed_file_or_type_makes_its_function_red(self):
        moved = dict(fn("T::f", 90.0, 0.0), file="a/src/new.rs")
        for now in (moved, fn("U::f", 90.0, 0.0)):
            rc, out = self.check([now], listed=[("T::f", 90.0)])
            self.assertEqual(rc, 1, out)
            self.assertIn(f"FAIL: {now['file']}:{now['function']} (not in the baseline) CRAP 90.0 > 30", out)

    def test_a_function_that_lost_its_tests_is_red(self):
        self.assertEqual(self.check([fn("f", 20.0, 1.0)])[0], 0)
        rc, out = self.check([fn("f", 420.0, 0.0)])
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL: a/src/lib.rs:f ", out)

    def test_a_covered_function_does_not_hide_a_red_one(self):
        rc, out = self.check([fn("f", 50.0, 0.9), fn("g", 50.0, 0.1, start=20)], listed=[("f", 40.0), ("g", 40.0)])
        self.assertEqual(rc, 1, out)
        self.assertIn("COVERED: a/src/lib.rs:f ", out)
        self.assertIn("FAIL: a/src/lib.rs:g ", out)

    def test_a_function_within_its_limit_is_not_named(self):
        rc, out = self.check([fn("same", 40.0, 0.1), fn("small", 30.0, 0.0)], listed=[("same", 40.0)])
        self.assertEqual(rc, 0, out)
        self.assertNotIn("FAIL:", out)
        self.assertNotIn("COVERED:", out)

    def test_a_new_baseline_keeps_the_reason_of_a_row(self):
        m = load_crap()
        m.measure = lambda lcov: [fn("f", 60.0, 0.0), fn("g", 50.0, 0.0), fn("h", 10.0, 1.0)]
        with tempfile.TemporaryDirectory() as t:
            baseline = pathlib.Path(t) / "baseline.json"
            baseline.write_text(json.dumps({"crap": {"threshold": 30, "functions": [
                {"file": "a/src/lib.rs", "function": "f", "crap": 40.0, "reason": "needs root"},
                {"file": "a/src/lib.rs", "function": "g", "crap": 40.0},
                {"file": "a/src/lib.rs", "function": "h", "crap": 40.0, "reason": "needs root"}]}}))
            with contextlib.redirect_stdout(io.StringIO()):
                m.cmd_baseline(argparse.Namespace(lcov="unused", baseline=str(baseline)))
            rows = json.loads(baseline.read_text())["crap"]["functions"]
        self.assertEqual([(r["function"], r["crap"], r.get("reason")) for r in rows],
                         [("f", 60.0, "needs root"), ("g", 50.0, None)])

    def test_with_a_base_an_unlisted_function_counts_only_when_its_lines_changed(self):
        unlisted = [fn("f", 90.0, 0.0), fn("g", 90.0, 0.0, start=20)]
        rc, out = self.check(unlisted, base="REF", changed=[3])
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL: a/src/lib.rs:f ", out)
        self.assertNotIn("FAIL: a/src/lib.rs:g ", out)


class Nightly(unittest.TestCase):
    def test_the_nightly_check_gives_no_base(self):
        steps = yaml.safe_load((ROOT / ".github/workflows/quality-rust.yml").read_text())["jobs"]["crap"]["steps"]
        runs = [s["run"] for s in steps if "crap.py check" in s.get("run", "")]
        self.assertEqual(len(runs), 1)
        self.assertNotIn("--base", runs[0])


class ChangedLines(unittest.TestCase):
    def test_it_reads_a_diff_that_holds_bytes_that_are_not_utf8(self):
        m = load_crap()
        with tempfile.TemporaryDirectory() as t:
            def git(*args):
                return subprocess.run(["git", "-C", t, "-c", "user.name=t", "-c", "user.email=t@example.org",
                                       "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                                      check=True, capture_output=True, text=True).stdout.strip()
            git("init", "-q")
            git("commit", "-q", "--allow-empty", "-m", "base")
            base = git("rev-parse", "HEAD")
            src = pathlib.Path(t) / "crates/a/src"
            src.mkdir(parents=True)
            (src / "fixture.txt").write_bytes(b"caf\xab\n")
            (src / "lib.rs").write_text("fn f() {}\nfn g() {}\n")
            git("add", "-A")
            git("commit", "-q", "-m", "change")
            m.ROOT = pathlib.Path(t)
            self.assertEqual(m.changed_lines(base)["a/src/lib.rs"], {1, 2})


if __name__ == "__main__":
    unittest.main()
