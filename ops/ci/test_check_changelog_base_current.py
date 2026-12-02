#!/usr/bin/env python3
"""ops/ci/check-changelog-base-current.py on a git history of its own.

A pull request that changes goatbuilder's CHANGELOG.md (a release, release notes)
is refused while its base has a release its own CHANGELOG.md lacks: it is rebased
first. One that only adds an entry file passes at any base: the Unreleased section
is a fixed pointer line, so nothing of the entry is in CHANGELOG.md to mix into a
release, and its file goes into the next release."""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECK = HERE / "check-changelog-base-current.py"
CL = "crates/goatbuilder/CHANGELOG.md"
ENTRY = "crates/goatbuilder/changelog.d/an-entry.md"

UNRELEASED = ("# Changelog\n\n## Unreleased\n\n<!-- BEGIN generated -->\n{body}<!-- END generated -->\n\n"
              "{released}## 1.0.0 — 2099-01-01\n\n### For someone deploying\n\nNothing.\n")
RELEASE_2 = "## 2.0.0 — 2099-02-01\n\n### For someone deploying\n\n#### Fixed: a thing\n\nIt was fixed.\n\n"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org",
                           "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True).stdout.strip()


def write(repo, path, text):
    p = Path(repo) / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


class BaseCurrent(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.r = Path(self._tmp.name) / "repo"
        git(self._tmp.name, "init", "-q", "-b", "main", str(self.r))
        write(self.r, CL, UNRELEASED.format(body="", released=""))
        write(self.r, "README.md", "a repository\n")
        git(self.r, "add", "-A")
        git(self.r, "commit", "-q", "-m", "chore(release): goatbuilder 1.0.0")
        self.cut = git(self.r, "rev-parse", "HEAD")
        # main then releases 2.0.0.
        write(self.r, CL, UNRELEASED.format(body="", released=RELEASE_2))
        git(self.r, "commit", "-q", "-am", "chore(release): goatbuilder 2.0.0")

    def tearDown(self):
        self._tmp.cleanup()

    def branch(self, name, start, files):
        git(self.r, "checkout", "-q", "-b", name, start)
        for path, text in files.items():
            write(self.r, path, text)
        git(self.r, "add", "-A")
        git(self.r, "commit", "-q", "-m", f"a change on {name}")
        head = git(self.r, "rev-parse", "HEAD")
        git(self.r, "checkout", "-q", "main")
        return head

    def run_check(self, head, *extra):
        return subprocess.run([sys.executable, str(CHECK), "--repo", str(self.r), "--base", "main", "--head", head, *extra],
                              capture_output=True, text=True)

    def test_a_branch_cut_before_a_release_that_touches_the_changelog_is_refused(self):
        head = self.branch("stale", self.cut, {ENTRY: "---\nheading: For someone deploying\ntitle: Added: x\n---\n\nx\n",
                                               CL: UNRELEASED.format(body="\n#### Added: x\n\nx\n\n", released="")})
        r = self.run_check(head)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("2.0.0", r.stderr)
        self.assertIn("rebase", r.stderr)
        self.assertIn("changelog.d", r.stderr)

    def test_a_new_entry_file_alone_on_a_stale_branch_passes(self):
        head = self.branch("stale-entry", self.cut, {ENTRY: "---\nheading: For someone deploying\ntitle: Added: x\n---\n\nx\n"})
        r = self.run_check(head)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("entry files alone", r.stdout)

    def test_a_stale_branch_that_does_not_touch_the_changelog_passes(self):
        head = self.branch("stale-other", self.cut, {"README.md": "a repository, edited\n"})
        r = self.run_check(head)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("does not change", r.stdout)

    def test_a_stale_branch_that_edits_only_the_entries_readme_passes(self):
        # The entries directory's README is not an entry (changelog.py NOT_ENTRIES): a
        # release keeps it and `write` never renders it, so editing it alone cannot put
        # an entry inside a release.
        head = self.branch("stale-readme", self.cut, {"crates/goatbuilder/changelog.d/README.md": "how to write one\n"})
        r = self.run_check(head)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("does not change", r.stdout)

    def test_a_stale_branch_that_adds_an_entry_and_changes_the_changelog_is_refused(self):
        head = self.branch("stale-entry-and-changelog", self.cut,
                           {ENTRY: "---\nheading: For someone deploying\ntitle: Added: x\n---\n\nx\n",
                            CL: UNRELEASED.format(body="a hand line\n", released="")})
        r = self.run_check(head)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("CHANGELOG.md", r.stderr)
        self.assertNotIn("an-entry.md", r.stderr)

    def test_a_branch_on_the_current_base_that_touches_the_changelog_passes(self):
        head = self.branch("current", "main", {ENTRY: "---\nheading: For someone deploying\ntitle: Added: x\n---\n\nx\n"})
        r = self.run_check(head)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_withdrawn_section_renamed_on_the_current_base_passes_only_when_listed(self):
        # main folded 2.0.0-rc.1, never tagged; the release is renamed 1.5.0.
        write(self.r, CL, UNRELEASED.format(body="", released="## 2.0.0-rc.1 — 2099-03-01\n\nNothing.\n\n" + RELEASE_2))
        git(self.r, "commit", "-q", "-am", "chore(release): goatbuilder 2.0.0-rc.1")
        renamed = {CL: UNRELEASED.format(body="", released="## 1.5.0 — 2099-03-01\n\nNothing.\n\n" + RELEASE_2)}
        r = self.run_check(self.branch("renamed", "main", renamed))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("2.0.0-rc.1", r.stderr)
        listed = dict(renamed, **{"ops/release/changelog-withdrawn.txt": "# withdrawn\n2.0.0-rc.1 replaced by 1.5.0\n"})
        r = self.run_check(self.branch("renamed-listed", "main", listed))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_the_withdrawn_list_does_not_excuse_another_release(self):
        head = self.branch("stale-listed", self.cut,
                           {CL: UNRELEASED.format(body="a hand line\n", released=""),
                            "ops/release/changelog-withdrawn.txt": "2.0.0-rc.1 replaced by 1.5.0\n"})
        r = self.run_check(head)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("2.0.0", r.stderr)

    def test_without_a_merge_base_it_fails_and_says_why_never_a_silent_pass(self):
        orphan_repo = Path(self._tmp.name) / "other"
        git(self._tmp.name, "init", "-q", "-b", "main", str(orphan_repo))
        write(orphan_repo, CL, "x\n")
        git(orphan_repo, "add", "-A")
        git(orphan_repo, "commit", "-q", "-m", "unrelated")
        git(self.r, "fetch", "-q", str(orphan_repo), "main:unrelated")
        r = self.run_check("unrelated")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("merge base", r.stderr)


class EntryOnlyMergedAfterARelease(unittest.TestCase):
    """An entry-only pull request cut before a release and merged after it, through the
    real ops/release/changelog.py: the base check passes, the merge has no conflict, and
    the merged tree passes `changelog.py check` with the entry still unreleased. The
    merged tree is read as a merge queue reads it: `git merge-tree --write-tree`, then
    CHANGELOG.md, changelog.d/ and changelog.py archived from that tree alone."""

    CHANGELOG_PY = HERE.parent / "release" / "changelog.py"
    START = ("# goatbuilder changelog\n\n## Unreleased\n\n{begin}\n{end}\n\n## 1.0.0 — 2099-01-01\n\n"
             "### For someone deploying\n\nNothing.\n\n### For someone contributing\n\nNothing.\n\n"
             "### To be removed\n\nNothing.\n")

    def cl(self, repo, *args):
        return subprocess.run([sys.executable, str(Path(repo) / "ops/release/changelog.py"), "--repo", str(repo), *args],
                              capture_output=True, text=True)

    def entry(self, repo, slug, title):
        write(repo, f"crates/goatbuilder/changelog.d/{slug}.md",
              f"---\nheading: For someone contributing\ntitle: {title}\n---\n\n{title}, the body.\n")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.r = Path(self._tmp.name) / "repo"
        git(self._tmp.name, "init", "-q", "-b", "main", str(self.r))
        text = self.CHANGELOG_PY.read_text(encoding="utf-8")
        write(self.r, "ops/release/changelog.py", text)
        spec = importlib.util.spec_from_file_location("changelog", self.CHANGELOG_PY)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        write(self.r, CL, self.START.format(begin=mod.BEGIN, end=mod.END))
        write(self.r, "crates/goatbuilder/changelog.d/README.md", "how to write one\n")
        self.assertEqual(self.cl(self.r, "write").returncode, 0)
        git(self.r, "add", "-A")
        git(self.r, "commit", "-q", "-m", "chore(release): goatbuilder 1.0.0")
        self.cut = git(self.r, "rev-parse", "HEAD")
        # main: a pull request with an entry merges, then 2.0.0 is released.
        self.entry(self.r, "main-entry", "Added: merged before the release")
        self.cl(self.r, "write")
        git(self.r, "add", "-A")
        git(self.r, "commit", "-q", "-m", "feat: merged before the release")
        r = self.cl(self.r, "release", "2.0.0", "2099-02-01")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        git(self.r, "add", "-A")
        git(self.r, "commit", "-q", "-m", "chore(release): goatbuilder 2.0.0")
        # the pull request: cut before the release, its entry file only.
        git(self.r, "checkout", "-q", "-b", "entry-only", self.cut)
        self.entry(self.r, "pr-entry", "Added: cut before the release")
        git(self.r, "add", "-A")
        git(self.r, "commit", "-q", "-m", "feat: cut before the release")
        self.head = git(self.r, "rev-parse", "HEAD")
        git(self.r, "checkout", "-q", "main")

    def tearDown(self):
        self._tmp.cleanup()

    def test_the_base_check_passes(self):
        r = subprocess.run([sys.executable, str(CHECK), "--repo", str(self.r), "--base", "main", "--head", self.head],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_the_merged_tree_passes_the_check_and_keeps_the_entry_unreleased(self):
        m = subprocess.run(["git", "-C", str(self.r), "merge-tree", "--write-tree", "main", self.head],
                           capture_output=True, text=True)
        self.assertEqual(m.returncode, 0, "the merge conflicts: " + m.stdout)
        tree = m.stdout.split("\n", 1)[0]
        d = Path(self._tmp.name) / "merged"
        d.mkdir()
        tar = Path(self._tmp.name) / "merged.tar"
        git(self.r, "archive", "-o", str(tar), tree, CL, "crates/goatbuilder/changelog.d", "ops/release/changelog.py")
        subprocess.run(["tar", "-x", "-C", str(d), "-f", str(tar)], check=True)
        r = self.cl(d, "check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(any(l.startswith("changelog: ok,") for l in r.stdout.split("\n")), r.stdout)
        self.assertTrue((d / "crates/goatbuilder/changelog.d/pr-entry.md").is_file())
        released = (d / CL).read_text(encoding="utf-8").split("## 2.0.0", 1)[1]
        self.assertIn("Added: merged before the release", released)
        self.assertNotIn("Added: cut before the release", released)


if __name__ == "__main__":
    unittest.main()
