"""ops/ci/changed-paths.py decides whether a pull request or merge group
touches a workflow's inputs, with GitHub's `paths` glob rules."""
import importlib.util
import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/ci/changed-paths.py"


def load():
    spec = importlib.util.spec_from_file_location("changed_paths", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Globs(unittest.TestCase):
    def test_single_star_stays_in_a_segment_and_double_star_crosses(self):
        m = load()
        self.assertEqual(m.matches(["crates/a.rs", "crates/x/a.rs"], ["crates/*.rs"]), ["crates/a.rs"])
        self.assertEqual(m.matches(["crates/x/y/a.rs"], ["crates/**"]), ["crates/x/y/a.rs"])
        self.assertEqual(m.matches(["ops/ci/x.py"], ["crates/**"]), [])

    def test_a_negated_pattern_excludes_and_the_last_match_wins(self):
        m = load()
        pats = ["tools/e2e/**", "guide/**", "!**/*.md", "guide/kept.md"]
        files = ["tools/e2e/run.sh", "tools/e2e/notes.md", "guide/other.md", "guide/kept.md", "top.md"]
        self.assertEqual(m.matches(files, pats), ["tools/e2e/run.sh", "guide/kept.md"])

    def test_double_star_slash_also_matches_zero_directories(self):
        m = load()
        self.assertEqual(m.matches(["guide/top.md", "guide/a/b.md", "other/c.md"], ["guide/**/*.md"]),
                         ["guide/top.md", "guide/a/b.md"])
        self.assertEqual(m.matches(["NOTES.md", "a/b/NOTES.md", "a/NOTES.txt"], ["**/NOTES.md"]),
                         ["NOTES.md", "a/b/NOTES.md"])

    def test_a_comment_after_the_glob_and_comment_lines_are_ignored(self):
        m = load()
        self.assertEqual(m.globs("crates/**   # the workspace\n# a note\n\n  ops/x.sh\n"), ["crates/**", "ops/x.sh"])


class Run(unittest.TestCase):
    def repo(self, d):
        def git(*a):
            subprocess.run(["git", "-C", d, *a], check=True, capture_output=True)
        git("init", "-q")
        git("config", "user.email", "t@example.org")
        git("config", "user.name", "t")
        pathlib.Path(d, "base.txt").write_text("x\n")
        git("add", ".")
        git("commit", "-qm", "base")
        return git

    def run_script(self, d, event, paths, base=""):
        out = os.path.join(d, "out")
        if os.path.exists(out):
            os.remove(out)  # $GITHUB_OUTPUT is appended to; each call reads only its own line
        env = dict(os.environ, PATHS=paths, EVENT=event, MERGE_GROUP_BASE=base, GITHUB_OUTPUT=out)
        r = subprocess.run(["python3", str(SCRIPT)], cwd=d, env=env, capture_output=True, text=True)
        return r.returncode, (open(out).read() if os.path.exists(out) else ""), r.stderr

    def test_a_pull_request_runs_only_when_it_touches_an_input(self):
        with tempfile.TemporaryDirectory() as d:
            git = self.repo(d)
            pathlib.Path(d, "docs").mkdir()
            pathlib.Path(d, "docs/a.md").write_text("doc\n")
            git("add", ".")
            git("commit", "-qm", "doc")
            self.assertEqual(self.run_script(d, "pull_request", "crates/**")[1], "run=false\n")
            self.assertEqual(self.run_script(d, "pull_request", "crates/**\ndocs/*.md")[1], "run=true\n")

    def test_a_merge_group_diffs_against_its_base(self):
        with tempfile.TemporaryDirectory() as d:
            git = self.repo(d)
            base = subprocess.run(["git", "-C", d, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
            for f in ("crates/a.rs", "docs/b.md"):
                p = pathlib.Path(d, f)
                p.parent.mkdir(exist_ok=True)
                p.write_text("x\n")
                git("add", ".")
                git("commit", "-qm", f)
            # HEAD^1 alone would see only docs/b.md; the group's base sees both commits.
            self.assertEqual(self.run_script(d, "merge_group", "crates/**", base)[1], "run=true\n")

    def test_other_events_run_everything_and_empty_paths_is_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            self.repo(d)
            for event in ("push", "schedule", "workflow_dispatch"):
                self.assertEqual(self.run_script(d, event, "nothing/**")[1], "run=true\n")
            rc, _, err = self.run_script(d, "pull_request", "")
            self.assertEqual(rc, 2, err)


class ResultJobsCoverEveryJob(unittest.TestCase):
    """In each workflow whose changes job runs changed-paths.py, every other job
    needs `changes` and is in the result job's needs. A job added later (a build
    job, say) that misses either is skipped or ignored, and the result passes."""

    def test_every_job_is_gated_and_reported(self):
        import yaml

        families = []
        for wf in sorted((ROOT / ".github/workflows").glob("*.yml")):
            jobs = (yaml.safe_load(wf.read_text()) or {}).get("jobs") or {}
            changes = jobs.get("changes", {})
            if "ops/ci/changed-paths.py" not in str(changes.get("steps", "")):
                continue
            # ci.yml's changes job runs changed-paths.py for the Rust jobs' input
            # list, but ci.yml is not one of these families: some of its jobs stay
            # outside ci-result on purpose, and ops/ci/check-ci-result-needs.py
            # guards its result job, naming each such job with its reason.
            if wf.name == "ci.yml":
                continue
            results = [j for j in jobs if j.endswith("-result")]
            self.assertEqual(len(results), 1, f"{wf.name}: one result job")
            result_needs = jobs[results[0]].get("needs") or []
            families.append(wf.name)
            for name, job in jobs.items():
                if name in ("changes", results[0]):
                    continue
                needs = job.get("needs") or []
                needs = [needs] if isinstance(needs, str) else needs
                with self.subTest(workflow=wf.name, job=name):
                    self.assertIn("changes", needs)
                    self.assertIn(name, result_needs)
        self.assertGreaterEqual(len(families), 5, families)


if __name__ == "__main__":
    unittest.main()
