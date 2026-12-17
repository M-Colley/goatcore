"""The pull-request mutation check compares the diff's score with
mutants.diff_floor in ops/quality/rust/baseline.json. A baseline without that
floor must fail the check, not let every diff pass, and the committed baseline
carries the floor `mutants.py record` would write: the lowest recorded scope score
at or over it."""
import argparse
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load_mutants():
    spec = importlib.util.spec_from_file_location("quality_mutants", ROOT / "ops/quality/rust/mutants.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class DiffFloor(unittest.TestCase):
    def check(self, diff_floor, score):
        m = load_mutants()
        m.load = lambda: {"mutants": {"diff_floor": diff_floor, "scopes": {}}}
        m.tally = lambda outs: {"total": 4, "caught": 3, "missed": 1, "timeout": 0, "unviable": 0,
                                "score": score, "missed_mutants": []}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = m.cmd_check(argparse.Namespace(diff=True, scope=None, out=["unused"]))
        return rc, out.getvalue()

    def test_a_baseline_without_a_diff_floor_fails_the_diff_check(self):
        rc, out = self.check(None, 0.75)
        self.assertEqual(rc, 1, out)
        self.assertIn("no mutants.diff_floor", out)

    def test_a_diff_score_under_the_floor_fails_and_one_at_or_over_it_passes(self):
        self.assertEqual(self.check(0.8, 0.75)[0], 1)
        self.assertEqual(self.check(0.75, 0.75)[0], 0)
        self.assertEqual(self.check(0.5, 0.75)[0], 0)

    def test_the_committed_diff_floor_is_the_lowest_recorded_scope_score_at_or_over_it(self):
        m = json.loads((ROOT / "ops/quality/rust/baseline.json").read_text())["mutants"]
        scores = [s["score"] for s in m["scopes"].values() if s.get("score") is not None]
        self.assertTrue(scores)
        self.assertIn(m["diff_floor"], scores)
        self.assertEqual(m["diff_floor"], load_mutants().next_floor(m["diff_floor"], scores))


class Record(unittest.TestCase):
    """`mutants.py record` writes a scope's measured numbers and the diff floor.
    A scope first measured under the floor keeps its own score as its floor and
    does not lower the floor every diff is held to."""

    def record(self, scopes, diff_floor, scope, score):
        import tempfile
        m = load_mutants()
        m.unfinished = lambda scope, outs: None
        m.tally = lambda outs: {"total": 10, "caught": 5, "missed": 5, "timeout": 0, "unviable": 0,
                                "score": score, "missed_mutants": []}
        with tempfile.TemporaryDirectory() as d:
            m.BASELINE = pathlib.Path(d) / "baseline.json"
            m.BASELINE.write_text(json.dumps({"mutants": {"diff_floor": diff_floor, "scopes": {
                name: {"files": [f"pkg/src/{name}.rs"], "shards": 1, "score": s} for name, s in scopes.items()}}}))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                rc = m.cmd_record(argparse.Namespace(scope=scope, out=["unused"]))
            return rc, json.loads(m.BASELINE.read_text())["mutants"], out.getvalue()

    def test_a_new_scope_under_the_floor_keeps_its_own_score_and_leaves_the_floor(self):
        rc, b, _ = self.record({"pins": 0.5494, "plan": 0.66, "new": None}, 0.5494, "new", 0.527)
        self.assertEqual(rc, 0)
        self.assertEqual(b["diff_floor"], 0.5494)
        self.assertEqual(b["scopes"]["new"]["score"], 0.527)

    def test_a_scope_under_the_floor_does_not_hold_it_down_when_the_lowest_one_rises(self):
        rc, b, _ = self.record({"pins": 0.5494, "plan": 0.66, "low": 0.527}, 0.5494, "pins", 0.70)
        self.assertEqual(rc, 0)
        self.assertEqual(b["diff_floor"], 0.66)

    def test_a_new_scope_over_the_floor_and_a_first_floor(self):
        self.assertEqual(self.record({"pins": 0.5494, "new": None}, 0.5494, "new", 0.9)[1]["diff_floor"], 0.5494)
        self.assertEqual(self.record({"a": None, "b": 0.7}, None, "a", 0.6)[1]["diff_floor"], 0.6)

    def test_every_scope_under_the_floor_leaves_the_floor(self):
        rc, b, _ = self.record({"new": None}, 0.5494, "new", 0.527)
        self.assertEqual(rc, 0)
        self.assertEqual(b["diff_floor"], 0.5494)
        self.assertEqual(b["scopes"]["new"]["score"], 0.527)

    def test_an_existing_scope_measured_lower_is_refused_and_fails_its_check(self):
        rc, b, out = self.record({"pins": 0.5494, "plan": 0.66}, 0.5494, "plan", 0.60)
        self.assertEqual(rc, 1)
        self.assertIn("lower than the recorded", out)
        self.assertEqual(b["scopes"]["plan"]["score"], 0.66)
        self.assertEqual(b["diff_floor"], 0.5494)
        m = load_mutants()
        m.load = lambda: {"mutants": {"diff_floor": 0.5494, "scopes": {"plan": {"score": 0.66}}}}
        m.unfinished = lambda scope, outs: None
        m.tally = lambda outs: {"total": 10, "caught": 6, "missed": 4, "timeout": 0, "unviable": 0,
                                "score": 0.60, "missed_mutants": []}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(m.cmd_check(argparse.Namespace(diff=False, scope="plan", out=["unused"])), 1)
        self.assertIn("FAIL: plan: score 60.00% is under the floor 66.00%", out.getvalue())


class Shards(unittest.TestCase):
    """`mutants.py check --scope` scores a scope only when every shard ran to its
    end: the outcomes a stopped shard leaves read like a whole shard's."""

    def setUp(self):
        import tempfile
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = pathlib.Path(d.name)
        self.m = load_mutants()
        self.m.load = lambda: {"mutants": {"diff_floor": 0.5, "scopes": {
            "s": {"files": ["pkg/src/s.rs"], "shards": 2, "score": 0.5}}}}

    def shard(self, k, n, caught=8, missed=2, rc=0):
        """Shard k of n as `mutants.py scope` leaves it: outcomes, then its exit."""
        out = self.dir / f"mutants-s-{k}"

        def run(a, scopes):
            (out / "mutants.out").mkdir(parents=True, exist_ok=True)
            (out / "mutants.out/outcomes.json").write_text(json.dumps(
                {"total_mutants": caught + missed, "caught": caught, "missed": missed}))
            return rc
        self.m.run_scope = run
        with mock.patch.dict(os.environ, {"MUTANTS_SHARD": f"{k}/{n}"}):
            self.assertEqual(self.m.cmd_scope(argparse.Namespace(name="s", out=str(out))), rc)
        return str(out)

    def check(self, *outs):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            rc = self.m.cmd_check(argparse.Namespace(diff=False, scope="s", out=list(outs)))
        return rc, out.getvalue()

    def test_every_shard_finished_is_scored(self):
        rc, out = self.check(self.shard(0, 2), self.shard(1, 2))
        self.assertEqual(rc, 0, out)
        self.assertNotIn("NOT SCORED", out)
        rc, out = self.check(self.shard(0, 2, caught=1, missed=9), self.shard(1, 2, caught=1, missed=9))
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL: s: score 10.00%", out)

    def test_a_stopped_or_missing_shard_is_not_scored(self):
        for other in (self.shard(1, 2, rc=143), str(self.dir / "mutants-s-[0-9]*")):
            rc, out = self.check(self.shard(0, 2), other)
            self.assertEqual(rc, 1, out)
            self.assertIn("NOT SCORED: s: unfinished shards: 1/2", out)

    def test_no_finished_shard_is_not_scored(self):
        rc, out = self.check(str(self.dir / "mutants-s-[0-9]*"))
        self.assertEqual(rc, 1, out)
        self.assertIn("NOT SCORED: s: no shard finished", out)

    def test_a_shard_stopped_on_a_second_run_loses_its_finish(self):
        self.shard(0, 1)
        rc, out = self.check(self.shard(0, 1, rc=143))
        self.assertEqual(rc, 1, out)
        self.assertIn("no shard finished", out)

    def test_shards_of_two_splits_are_not_scored(self):
        rc, out = self.check(self.shard(0, 2), self.shard(1, 3))
        self.assertEqual(rc, 1, out)
        self.assertIn("different splits", out)

    def test_a_recorded_scope_that_tested_nothing_is_not_scored(self):
        rc, out = self.check(self.shard(0, 1, caught=0, missed=0))
        self.assertEqual(rc, 1, out)
        self.assertIn("NOT SCORED: s: no mutant was caught or missed", out)

    def test_record_refuses_what_check_does_not_score(self):
        baseline = self.dir / "baseline.json"
        baseline.write_text(json.dumps(self.m.load()))
        before = baseline.read_text()
        for why, shard in (("unfinished shards: 1/2", lambda: self.shard(0, 2, caught=10, missed=0)),
                          ("no mutant was caught or missed", lambda: self.shard(0, 1, caught=0, missed=0)),
                          ("no shard finished", lambda: str(self.dir / "none"))):
            outs = [shard()]
            with mock.patch.object(self.m, "BASELINE", baseline), \
                    contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                rc = self.m.cmd_record(argparse.Namespace(scope="s", out=outs))
            self.assertEqual(rc, 1, out.getvalue())
            self.assertIn(f"refused: s is not scored: {why}", out.getvalue())
            self.assertEqual(baseline.read_text(), before)


class Ratchet(unittest.TestCase):
    """A pull request's baseline.json may only improve on the one at its merge
    base: `mutants.py ratchet` compares the two, since every other check reads
    the pull request's own copy."""

    BASE = {
        "mutants": {"diff_floor": 0.5, "scopes": {"s": {"files": ["pkg/src/a.rs"], "shards": 2, "score": 0.6}}},
        "crap": {"threshold": 30, "functions": [{"file": "pkg/src/a.rs", "function": "T::f", "crap": 100.0}]},
    }

    def found(self, head, src="fn f() {}\n", touched=frozenset()):
        import tempfile
        m = load_mutants()
        with tempfile.TemporaryDirectory() as d:
            repo = pathlib.Path(d)
            (repo / "crates/pkg/src").mkdir(parents=True)
            (repo / "crates/pkg/src/a.rs").write_text(src)
            return m.ratchet(json.loads(json.dumps(self.BASE)), head, repo, touched)

    def head(self, **change):
        h = json.loads(json.dumps(self.BASE))
        for path, value in change.items():
            node = h
            keys = path.split("__")
            for k in keys[:-1]:
                node = node[k]
            node[keys[-1]] = value
        return h

    def test_the_base_itself_and_a_better_baseline_pass(self):
        self.assertEqual(self.found(self.head()), [])
        better = self.head(mutants__diff_floor=0.55)
        better["mutants"]["scopes"]["s"]["score"] = 0.7
        better["crap"]["functions"][0]["crap"] = 90.0
        self.assertEqual(self.found(better), [])

    def test_a_lower_score_or_floor_or_a_missing_scope_fails(self):
        self.assertTrue(self.found(self.head(mutants__diff_floor=0.4)))
        low = self.head()
        low["mutants"]["scopes"]["s"]["score"] = 0.5
        self.assertTrue(self.found(low))
        gone = self.head()
        gone["mutants"]["scopes"] = {}
        self.assertTrue(self.found(gone))

    def test_a_higher_crap_fails(self):
        up = self.head()
        up["crap"]["functions"][0]["crap"] = 101.0
        self.assertTrue(self.found(up))

    def test_a_dropped_function_fails_while_its_fn_is_in_the_file(self):
        dropped = self.head()
        dropped["crap"]["functions"] = []
        self.assertTrue(self.found(dropped, src="fn f() {}\n"))
        self.assertEqual(self.found(dropped, src="fn g() {}\n"), [])

    def test_a_higher_threshold_or_a_changed_scope_fails(self):
        self.assertTrue(self.found(self.head(crap__threshold=40)))
        narrower = self.head()
        narrower["mutants"]["scopes"]["s"]["files"] = []
        self.assertTrue(self.found(narrower))
        remeasured = self.head()
        remeasured["mutants"]["scopes"]["s"].update(score=0.7, total=10, measured_at="abc")
        self.assertEqual(self.found(remeasured), [])

    def test_a_row_added_for_a_file_the_change_edits_fails_and_for_another_passes(self):
        added = self.head()
        added["crap"]["functions"].append({"file": "pkg/src/b.rs", "function": "g", "crap": 50.0})
        self.assertTrue(self.found(added, touched=frozenset({"crates/pkg/src/b.rs"})))
        self.assertEqual(self.found(added, touched=frozenset({"crates/pkg/src/c.rs"})), [])


if __name__ == "__main__":
    unittest.main()
