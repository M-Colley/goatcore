"""The pull-request mutation check compares the diff's score with
mutants.diff_floor in ops/quality/rust/baseline.json. A baseline without that
floor must fail the check, not let every diff pass, and the committed baseline
carries the floor `mutants.py record` would write: the lowest recorded scope score."""
import argparse
import contextlib
import importlib.util
import io
import json
import pathlib
import unittest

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

    def test_the_committed_diff_floor_is_the_lowest_recorded_scope_score(self):
        m = json.loads((ROOT / "ops/quality/rust/baseline.json").read_text())["mutants"]
        scores = [s["score"] for s in m["scopes"].values() if s.get("score") is not None]
        self.assertTrue(scores)
        self.assertEqual(m["diff_floor"], min(scores))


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
