"""The nightly Rust mutation run mutates only the scopes that are due: never
scored, changed since their last score, or scored 7 days ago. The others are
judged by their last score, so a scope under its floor stays red while nothing
changes, and a due scope that did not finish is red and due again."""
import argparse
import contextlib
import datetime
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
TODAY = datetime.date.today()


def load_mutants():
    spec = importlib.util.spec_from_file_location("quality_mutants", ROOT / "ops/quality/rust/mutants.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Plan(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = pathlib.Path(d.name)
        self.m = load_mutants()
        self.m.ROOT = self.dir
        self.scopes = {"a": {"files": ["pkg/src/a/**"], "shards": 2, "score": 0.5},
                       "b": {"files": ["pkg/src/b.rs"], "shards": 1, "score": 0.5}}
        self.test_args = {"pkg": ["--lib"]}
        self.tools = {"rust": "1.0.0", "cargo-mutants": "2.0.0", "cargo-llvm-cov": "3.0.0"}
        self.m.load = lambda: {"tools": self.tools, "test_args": self.test_args,
                               "mutants": {"diff_floor": 0.5, "scopes": self.scopes}}
        self.git("init", "-q")
        self.commit("crates/pkg/src/a/one.rs", "fn a() {}\n")
        self.sha = self.commit("crates/pkg/src/b.rs", "fn b() {}\n")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.dir), "-c", "user.name=t", "-c", "user.email=t@example.org",
                               "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, path, text):
        p = self.dir / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        self.git("add", path)
        self.git("commit", "-q", "-m", path)
        return self.git("rev-parse", "HEAD")

    def last(self, days=1, **scores):
        """The last scores, all from the first commit, `days` ago."""
        f = self.dir / "last.json"
        f.write_text(json.dumps({n: {"sha": self.sha, "on": (TODAY - datetime.timedelta(days=days)).isoformat(),
                                     "definition": self.m.definition(self.scopes[n]), "score": s}
                                 for n, s in scores.items()}))
        return str(f)

    def due(self, last=None, every=False):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.m.cmd_due(argparse.Namespace(last=last, all=every)), 0)
        return [(r["scope"], r["shard"], r["of"]) for r in json.loads(out.getvalue())["include"]]

    def score(self, due, last=None):
        save = self.dir / "saved.json"
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            rc = self.m.cmd_score(argparse.Namespace(due=due, last=last, save=str(save), dir=str(self.dir / "shards")))
        return rc, out.getvalue(), json.loads(save.read_text())

    def shard(self, scope, k, n, caught, missed, finished=True):
        out = self.dir / f"shards/mutants-{scope}-{k}"
        out.mkdir(parents=True)
        (out / "outcomes.json").write_text(json.dumps(
            {"total_mutants": caught + missed, "caught": caught, "missed": missed}))
        if finished:
            (out / "finished.json").write_text(json.dumps({"scope": scope, "shard": f"{k}/{n}"}))

    def test_a_scope_never_scored_is_due_with_every_shard(self):
        self.assertEqual(self.due(), [("a", 0, 2), ("a", 1, 2), ("b", 0, 1)])
        self.assertEqual(self.due(self.last(a=0.9)), [("b", 0, 1)])

    def test_every_scope_is_due_when_the_last_scores_are_missing_or_expired(self):
        self.assertEqual(len(self.due(str(self.dir / "not-there.json"))), 3)

    def test_an_unchanged_scope_is_due_after_7_days(self):
        self.assertEqual(self.due(self.last(days=6, a=0.9, b=0.9)), [])
        self.assertEqual(len(self.due(self.last(days=7, a=0.9, b=0.9))), 3)

    def test_a_change_to_a_file_or_the_definition_makes_only_that_scope_due(self):
        last = self.last(a=0.9, b=0.9)
        self.commit("crates/pkg/src/a/deep/two.rs", "fn c() {}\n")
        self.assertEqual({s for s, _, _ in self.due(last)}, {"a"})
        self.scopes["b"]["test_filter"] = ["b::"]
        self.assertEqual({s for s, _, _ in self.due(last)}, {"a", "b"})

    def test_other_test_arguments_of_its_package_or_another_rust_or_cargo_mutants_make_a_scope_due(self):
        last = self.last(a=0.9, b=0.9)
        self.test_args["other"] = ["--bins"]
        self.tools["cargo-llvm-cov"] = "3.0.1"
        self.assertEqual(self.due(last), [])
        for changed, key, value in ((self.test_args, "pkg", ["--bins"]), (self.tools, "rust", "1.0.1"),
                                    (self.tools, "cargo-mutants", "2.0.1")):
            was, changed[key] = changed[key], value
            self.assertEqual({s for s, _, _ in self.due(last)}, {"a", "b"}, key)
            changed[key] = was
        self.assertEqual(self.due(last), [])

    def test_a_new_floor_or_shard_count_does_not_make_a_scope_due(self):
        last = self.last(a=0.9, b=0.9)
        self.scopes["a"].update(shards=4, score=0.8, measured_at="x")
        self.assertEqual(self.due(last), [])

    def test_a_last_commit_git_does_not_know_makes_the_scope_due(self):
        self.sha = "0" * 40
        self.assertEqual(len(self.due(self.last(a=0.9, b=0.9))), 3)

    def test_a_run_on_demand_mutates_every_scope(self):
        self.assertEqual(len(self.due(self.last(a=0.9, b=0.9), every=True)), 3)

    def test_a_due_scope_is_scored_and_saved_and_the_other_keeps_its_last_score(self):
        self.shard("a", 0, 2, 8, 2)
        self.shard("a", 1, 2, 10, 0)
        rc, out, saved = self.score("a", self.last(b=0.7))
        self.assertEqual(rc, 0, out)
        self.assertEqual((saved["a"]["score"], saved["a"]["on"]), (0.9, TODAY.isoformat()))
        self.assertIn(f"scored on {TODAY - datetime.timedelta(days=1)}, score 70.00%", out)
        self.assertEqual(saved["b"]["on"], (TODAY - datetime.timedelta(days=1)).isoformat())
        self.assertEqual(self.due(str(self.dir / "saved.json")), [])

    def test_a_scope_under_its_floor_stays_red_while_it_is_not_due(self):
        rc, out, _ = self.score("", self.last(a=0.4, b=0.9))
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL: a: score 40.00% is under the floor 50.00%", out)

    def test_a_due_scope_that_did_not_finish_is_red_and_due_again(self):
        self.shard("a", 0, 2, 10, 0)
        self.shard("a", 1, 2, 1, 0, finished=False)
        last = self.last(days=7, a=0.9, b=0.9)
        rc, out, saved = self.score("a", last)
        self.assertEqual(rc, 1, out)
        self.assertIn("NOT SCORED: a: unfinished shards: 1/2", out)
        self.assertNotIn("a", saved)
        self.assertIn(("a", 0, 2), self.due(str(self.dir / "saved.json")))

    def test_a_scope_that_did_not_finish_on_demand_is_due_though_its_last_score_is_new(self):
        self.shard("a", 0, 2, 10, 0)
        self.score("a", self.last(days=1, a=0.9, b=0.9))
        self.assertEqual(self.due(str(self.dir / "saved.json")), [("a", 0, 2), ("a", 1, 2)])

    def test_the_only_artifact_of_a_night_is_scored_though_it_has_no_folder_of_its_own(self):
        self.shard("b", 0, 1, 9, 1)
        (self.dir / "shards/mutants-b-0").rename(self.dir / "flat")
        (self.dir / "shards").rmdir()
        (self.dir / "flat").rename(self.dir / "shards")
        rc, out, saved = self.score("b", self.last(a=0.9))
        self.assertEqual(rc, 0, out)
        self.assertEqual(saved["b"]["score"], 0.9)

    def test_the_only_artifact_is_not_taken_for_another_scope(self):
        self.shard("b", 0, 1, 9, 1)
        (self.dir / "shards/mutants-b-0").rename(self.dir / "flat")
        (self.dir / "shards").rmdir()
        (self.dir / "flat").rename(self.dir / "shards")
        rc, out, saved = self.score("a b")
        self.assertEqual(rc, 1, out)
        self.assertIn("NOT SCORED: a: no shard finished", out)
        self.assertEqual(set(saved), {"b"})

    def test_a_scope_neither_run_nor_scored_before_is_red(self):
        rc, out, saved = self.score("")
        self.assertEqual(rc, 1, out)
        self.assertIn("NOT SCORED: a: it was not run and has no last score", out)
        self.assertEqual(saved, {})


class Workflow(unittest.TestCase):
    def step(self, job, command):
        steps = yaml.safe_load((ROOT / ".github/workflows/quality-rust.yml").read_text())["jobs"][job]["steps"]
        return next(s["run"] for s in steps if f"mutants.py {command} " in s.get("run", ""))

    def run_step(self, script, **env):
        """A step's own script, in a directory where only ops/ is the checkout's."""
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        cwd = pathlib.Path(d.name)
        (cwd / "ops").symlink_to(ROOT / "ops")
        r = subprocess.run(["bash", "-eo", "pipefail", "-c", script], cwd=cwd, capture_output=True, text=True,
                           env={**os.environ, "GITHUB_OUTPUT": str(cwd / "output"), **env})
        return r, cwd

    def test_the_jobs_install_the_rust_version_of_the_definition(self):
        jobs = yaml.safe_load((ROOT / ".github/workflows/quality-rust.yml").read_text())["jobs"]
        used = {s["with"]["toolchain"] for j in jobs.values() for s in j["steps"]
                if s.get("uses", "").startswith("dtolnay/rust-toolchain@")}
        self.assertEqual(used, {load_mutants().load()["tools"]["rust"]})

    def test_the_plan_step_runs_and_a_first_run_has_every_shard_of_every_scope(self):
        scopes = load_mutants().load()["mutants"]["scopes"]
        for every in ("", "yes"):
            r, cwd = self.run_step(self.step("plan", "due"), ALL=every)
            self.assertEqual(r.returncode, 0, r.stderr)
            out = dict(line.split("=", 1) for line in (cwd / "output").read_text().splitlines())
            self.assertEqual(len(json.loads(out["shards"])["include"]), sum(s["shards"] for s in scopes.values()))
            self.assertEqual(set(out["due"].split()), set(scopes))

    def test_the_score_step_runs_and_is_red_when_nothing_was_ever_scored(self):
        r, cwd = self.run_step(self.step("mutants-scope-score", "score"), DUE="")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        for name in load_mutants().load()["mutants"]["scopes"]:
            self.assertIn(f"NOT SCORED: {name}: it was not run and has no last score", r.stdout)
        self.assertEqual(json.loads((cwd / "last-scores.json").read_text()), {})

    def test_the_last_scores_are_saved_under_the_name_the_plan_reads_and_from_main_only(self):
        jobs = yaml.safe_load((ROOT / ".github/workflows/quality-rust.yml").read_text())["jobs"]
        save = next(s for s in jobs["mutants-scope-score"]["steps"] if s.get("with", {}).get("name") == "last-scores")
        self.assertEqual(save["if"], "always() && github.ref == 'refs/heads/main'")
        self.assertEqual(save["with"]["path"], "last-scores.json")
        fetch = next(s["run"] for s in jobs["plan"]["steps"] if "gh api" in s.get("run", ""))
        self.assertIn("name=last-scores&", fetch)
        self.assertIn('.workflow_run.head_branch == "main"', fetch)


if __name__ == "__main__":
    unittest.main()
