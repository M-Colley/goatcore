"""Run the leak-gate workflow's shell steps against synthetic Git history.

Run: python3 -m unittest discover -s tests -p test_leak_gate_workflow.py -v
"""
import base64
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
SCANNER = Path(".github/leak-gate/scan-diff.py")
NEEDLE = "synthetic-blocked-name"


class LeakGateWorkflow(unittest.TestCase):
    def git(self, repo, *args, check=True):
        return subprocess.run(
            ["git", "-C", str(repo), *args], check=check,
            capture_output=True, text=True, env=self.env,
        )

    def commit(self, repo, message):
        self.git(repo, "add", ".")
        self.git(repo, "-c", "commit.gpgsign=false", "commit", "-qm", message)
        return self.git(repo, "rev-parse", "HEAD").stdout.strip()

    def run_workflow(self, source=None, needles=True, merge_group=False, author=None, trailer=None):
        with tempfile.TemporaryDirectory(prefix="leak-workflow-") as temporary:
            folder = Path(temporary)
            # Isolate Git configuration and use only local repositories.
            self.env = {
                **os.environ,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_AUTHOR_NAME": "Synthetic contributor",
                "GIT_AUTHOR_EMAIL": "contributor@example.org",
                "GIT_COMMITTER_NAME": "Synthetic contributor",
                "GIT_COMMITTER_EMAIL": "contributor@example.org",
            }
            seed = folder / "seed"
            seed.mkdir()
            self.git(seed, "init", "-q")
            self.git(seed, "checkout", "-qb", "main")
            scanner = seed / SCANNER
            scanner.parent.mkdir(parents=True)
            # A historical scanner that predates metadata-scanning options.
            scanner.write_text(
                "import argparse\n"
                "parser = argparse.ArgumentParser()\n"
                "parser.add_argument('--base')\n"
                "parser.add_argument('--head')\n"
                "parser.parse_args()\n",
                encoding="utf-8",
            )
            base = self.commit(seed, "Synthetic historical base")
            self.git(seed, "checkout", "-qb", "candidate")
            scanner.write_text(
                "from pathlib import Path\n"
                "Path('PR_SCANNER_RAN').write_text('unexpected execution')\n"
                "raise SystemExit(99)\n",
                encoding="utf-8",
            )
            (seed / "input.txt").write_text(
                NEEDLE if source == "diff" else "Synthetic input\n",
                encoding="utf-8",
            )
            message = NEEDLE if source == "message" else "Synthetic change"
            if trailer:
                message += f"\n\n{trailer}"
            if author:
                self.env.update({"GIT_AUTHOR_NAME": author, "GIT_AUTHOR_EMAIL": "someone@example.org"})
            head = self.commit(seed, message)
            self.env.update({"GIT_AUTHOR_NAME": "Synthetic contributor", "GIT_AUTHOR_EMAIL": "contributor@example.org"})
            self.git(seed, "checkout", "-q", "main")
            scanner.write_bytes((ROOT / SCANNER).read_bytes())
            trusted = self.commit(seed, "Synthetic trusted scanner update")
            remote = folder / "remote.git"
            self.git(seed, "init", "--bare", "-q", str(remote))
            self.git(seed, "remote", "add", "origin", str(remote))
            self.git(seed, "push", "-q", "origin", "main", f"{head}:refs/pull/7/head")

            # Model the trusted checkout, with old inputs absent to exercise
            # the fetch fallback as well as the metadata-only edit path.
            runner = folder / "runner"
            self.git(seed, "clone", "-q", "--depth=1", "--single-branch",
                     "--branch", "main", remote.as_uri(), str(runner))
            self.assertNotEqual(self.git(runner, "cat-file", "-e", base, check=False).returncode, 0)
            # A merge group carries no pull request number, title, body or
            # branch: its head is fetched by commit id.
            self.env.update({
                "BASE_SHA": base,
                "HEAD_SHA": head,
                "PR_NUMBER": "" if merge_group else "7",
                "PR_TITLE": "" if merge_group else NEEDLE if source == "title" else "Synthetic cleanup",
                "PR_BODY": "" if merge_group else NEEDLE if source == "body" else "Closes #7.",
                "PR_BRANCH": "" if merge_group else NEEDLE if source == "branch" else "fix/synthetic-cleanup",
                "GOAT_LEAK_NEEDLES": base64.b64encode(NEEDLE.encode()).decode() if needles else "",
                "GITHUB_STEP_SUMMARY": str(folder / "summary.md"),
            })
            with (ROOT / ".github/workflows/leak-gate.yml").open(encoding="utf-8") as stream:
                workflow = yaml.safe_load(stream)
            output = ""
            for step in workflow["jobs"]["leak-gate"]["steps"]:
                if "run" not in step:
                    continue
                result = subprocess.run(
                    ["bash", "-e", "-o", "pipefail", "-c", step["run"]],
                    cwd=runner, env=self.env, capture_output=True, text=True,
                )
                output += result.stdout + result.stderr
                if result.returncode:
                    break
            self.assertFalse((runner / "PR_SCANNER_RAN").exists(), output)
            self.assertEqual(self.git(runner, "rev-parse", "HEAD").stdout.strip(), trusted, output)
            return result.returncode, output

    def test_closing_reference_with_historical_base_passes(self):
        code, output = self.run_workflow()
        self.assertEqual(code, 0, output)
        self.assertIn("hits=0", output)

    def test_diff_messages_and_metadata_still_refuse_matches(self):
        for source in ("diff", "message", "title", "body", "branch"):
            with self.subTest(source=source):
                code, output = self.run_workflow(source=source)
                self.assertEqual(code, 1, output)
                self.assertIn("hits=1", output)
                self.assertNotIn(NEEDLE, output)

    def test_merge_group_scans_its_diff_and_messages(self):
        code, output = self.run_workflow(merge_group=True)
        self.assertEqual(code, 0, output)
        self.assertIn("hits=0", output)
        for source in ("diff", "message"):
            with self.subTest(source=source):
                code, output = self.run_workflow(source=source, merge_group=True)
                self.assertEqual(code, 1, output)
                self.assertIn("hits=1", output)
                self.assertNotIn(NEEDLE, output)

    def test_commit_identities_and_person_trailers_are_scanned(self):
        cases = {"author": dict(author=f"A {NEEDLE}"),
                 "sign-off": dict(trailer=f"Signed-off-by: A {NEEDLE} <a@example.org>"),
                 "co-author": dict(trailer=f"Co-authored-by: {NEEDLE} <b@example.org>")}
        for name, kw in cases.items():
            for merge_group in (False, True):
                with self.subTest(case=name, merge_group=merge_group):
                    code, output = self.run_workflow(merge_group=merge_group, **kw)
                    self.assertEqual(code, 1, output)
                    self.assertIn("hits=1", output)
                    self.assertNotIn(NEEDLE, output)

    def test_an_identity_main_already_shows_is_not_scanned_again(self):
        # The base commit's author is "Synthetic contributor"; a sign-off by the same
        # person is in main's history already, so it passes even were it on the list.
        code, output = self.run_workflow(trailer="Signed-off-by: Synthetic contributor <contributor@example.org>")
        self.assertEqual(code, 0, output)
        self.assertIn("hits=0", output)

    def test_missing_needle_list_still_fails_closed(self):
        code, output = self.run_workflow(needles=False)
        self.assertEqual(code, 2, output)
        self.assertIn("no needle list", output)


if __name__ == "__main__":
    unittest.main()
