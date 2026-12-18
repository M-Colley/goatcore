"""quality-rust.yml's report job: a red nightly run opens one issue that names the
functions and scopes, or comments on the open one; a green run closes it. The
step's own script runs here against a stand-in gh."""
import os
import pathlib
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
JOBS = yaml.safe_load((ROOT / ".github/workflows/quality-rust.yml").read_text())["jobs"]
REPORT = JOBS["report"]
STEP = next(s for s in REPORT["steps"] if s.get("name") == "open, update or close the issue")

GH = '''#!/bin/sh
if [ "$2" = list ]; then printf '%s' "$OPEN"; else printf '%s\\n' "$@" >> "$CALLS"; fi
'''
CRAP_LINE = "FAIL: goatbuilder/src/push.rs:deploy_graded CRAP 5045.62 rose above its baseline 3958.41"
SCOPE_LINE = "NOT SCORED: gb-plan: no shard finished"


class Report(unittest.TestCase):
    def run_step(self, results, open_issue="", files=None, due="gb-plan"):
        with tempfile.TemporaryDirectory() as t:
            d = pathlib.Path(t)
            (d / "gh").write_text(GH)
            (d / "gh").chmod(0o755)
            for name, text in (files or {}).items():
                (d / "found" / name).parent.mkdir(parents=True, exist_ok=True)
                (d / "found" / name).write_text(text)
            env = {"PATH": f"{d}:{os.environ['PATH']}", "CALLS": str(d / "calls"), "OPEN": open_issue,
                   "RESULTS": results, "CRAP": results.split()[1], "SCORES": results.split()[3],
                   "PLAN": results.split()[0], "DUE": due,
                   "RUN_URL": "https://example.org/run", "SHA": "abc123",
                   "TITLE": REPORT["env"]["TITLE"], "OWNERS": REPORT["env"]["OWNERS"]}
            r = subprocess.run(["bash", "-e", "-c", STEP["run"]], cwd=d, env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            calls = d / "calls"
            return calls.read_text() if calls.exists() else ""

    def test_a_red_run_opens_an_issue_that_names_functions_scopes_and_the_team(self):
        calls = self.run_step("success failure cancelled failure", files={
            "crap/crap-check.txt": f"functions changed against HEAD: 0\n{CRAP_LINE}\n",
            "scope-scores/scope-scores.txt": f"== gb-plan\n  missed: a mutant\n{SCOPE_LINE}\n"})
        self.assertTrue(calls.startswith("issue\ncreate\n"), calls)
        for want in (CRAP_LINE, SCOPE_LINE, "Owners: @USAREUR-AF/goat-platform", "https://example.org/run"):
            self.assertIn(want, calls)
        self.assertNotIn("missed: a mutant", calls)
        self.assertNotIn("--assignee", calls)

    def test_a_red_run_comments_on_the_open_issue(self):
        calls = self.run_step("success success cancelled failure", open_issue="7",
                              files={"scope-scores/scope-scores.txt": SCOPE_LINE + "\n"})
        self.assertTrue(calls.startswith("issue\ncomment\n7\n"), calls)

    def test_a_run_that_left_no_list_still_opens_the_issue(self):
        calls = self.run_step("failure skipped skipped skipped")
        self.assertTrue(calls.startswith("issue\ncreate\n"), calls)
        self.assertIn("none listed", calls)

    def test_a_green_run_closes_the_open_issue_and_is_silent_without_one(self):
        green = "success success success success"
        self.assertTrue(self.run_step(green, open_issue="7").startswith("issue\nclose\n7\n"))
        self.assertEqual(self.run_step(green), "")

    def test_a_night_with_no_scope_due_is_green_and_any_other_skipped_job_is_red(self):
        self.assertEqual(self.run_step("success success skipped success", due=""), "")
        self.assertIn("create", self.run_step("success success skipped success"))
        self.assertIn("create", self.run_step("success failure skipped success", due=""))
        self.assertIn("create", self.run_step("success success skipped failure", due=""))

    def test_the_jobs_run_after_a_shard_that_failed_or_was_cancelled(self):
        self.assertEqual(REPORT["needs"], ["plan", "crap", "mutants-scope", "mutants-scope-score"])
        for job in ("report", "mutants-scope-score"):
            self.assertTrue(JOBS[job]["if"].startswith("always() && "), job)


if __name__ == "__main__":
    unittest.main()
