#!/usr/bin/env python3
"""ops/ci/zizmor-sweep.py: the issue plan, the finding lines, and a sweep over
local repositories with a stand-in zizmor (no network)."""
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("zizmor_sweep", HERE / "zizmor-sweep.py")
zs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(zs)

OK = {"status": "ok", "findings": [], "error": ""}
BAD = {"status": "findings", "findings": ["unpinned-uses (High): .github/workflows/a.yml:8: not pinned"], "error": ""}
ERR = {"status": "error", "findings": [], "error": "git clone: not found"}

FINDING = {
    "ident": "impostor-commit",
    "desc": "commit with no history in referenced repository",
    "determinations": {"severity": "High"},
    "locations": [{"symbolic": {"key": {"Local": {"verbatim_path": ".github/workflows/a.yml"}},
                                "annotation": "uses a commit that doesn't belong to the specified org/repo"},
                   "concrete": {"location": {"start_point": {"row": 7}}}}],
    "ignored": False,
}

# A stand-in zizmor: prints findings when the checkout holds a file named BAD.
FAKE = f"""#!/usr/bin/env python3
import json, os, sys
f = json.loads({json.dumps(json.dumps(FINDING))})
if os.path.exists(".github/workflows/BAD.yml"):
    print(json.dumps([f])); sys.exit(14)
if os.path.exists(".github/workflows/LINT.yml"):
    g = dict(f, ident="unpinned-uses")
    print(json.dumps([g, dict(g, ignored=True)])); sys.exit(13)
print("[]")
"""


def git(*a, cwd=None):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org",
                            GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.org"))


def make_repo(root: Path, files: dict) -> None:
    root.mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=root)
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    git("add", "-A", cwd=root)
    git("commit", "-q", "-m", "init", "--allow-empty", cwd=root)


class Plan(unittest.TestCase):
    def test_failing_repo_without_an_issue_opens_one(self):
        self.assertEqual(zs.plan({"o/a": BAD}, {}), [("create", "o/a")])

    def test_failing_repo_with_its_issue_open_comments_on_it(self):
        self.assertEqual(zs.plan({"o/a": BAD}, {zs.title("o/a"): 7}), [("comment", 7, "o/a")])

    def test_an_unauditable_repo_counts_as_failing(self):
        self.assertEqual(zs.plan({"o/a": ERR}, {}), [("create", "o/a")])

    def test_clean_repo_closes_its_open_issue_and_leaves_others(self):
        open_ = {zs.title("o/a"): 7, zs.title("o/b"): 9}
        self.assertEqual(zs.plan({"o/a": OK, "o/c": OK}, open_), [("close", 7, "o/a")])

    def test_titles_never_change_per_run(self):
        self.assertEqual(zs.title("USAREUR-AF/goatdocs"),
                         "zizmor's online audits fail on main: USAREUR-AF/goatdocs")


class Lines(unittest.TestCase):
    def test_line_names_rule_severity_place_and_reason(self):
        self.assertEqual(zs.line(FINDING),
                         "impostor-commit (High): .github/workflows/a.yml:8: "
                         "uses a commit that doesn't belong to the specified org/repo")

    def test_summary_counts_clean_repositories(self):
        s = zs.summary({"o/a": OK, "o/b": BAD})
        self.assertIn("1 of 2 repositories clean", s)
        self.assertIn("| o/b | 1 finding(s)", s)


class Sweep(unittest.TestCase):
    def test_sweep_over_local_repositories(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            src = t / "src"
            make_repo(src / "o__clean", {".github/workflows/a.yml": "name: a\n", "README.md": "x\n"})
            make_repo(src / "o__bad", {".github/workflows/BAD.yml": "name: b\n"})
            make_repo(src / "o__none", {"README.md": "no workflows\n"})
            make_repo(src / "o__lint", {".github/workflows/LINT.yml": "name: l\n"})
            make_repo(src / "o__action", {"action.yml": "name: x\n"})
            fake = t / "zizmor"
            fake.write_text(FAKE)
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            out = t / "result.json"
            env = dict(os.environ, ZIZMOR_SWEEP_URL=str(src) + "/{repo}")
            p = subprocess.run(
                [sys.executable, str(HERE / "zizmor-sweep.py"), "--org", "o", "--workdir", str(t / "work"),
                 "--repos", "o__clean,o__bad,o__none,o__action,o__lint,o__missing", "--zizmor", str(fake),
                 "--json", str(out)],
                capture_output=True, text=True, env=env)
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            r = json.loads(out.read_text())
            self.assertEqual(r["o__clean"]["status"], "ok", r)
            self.assertEqual(r["o__none"]["status"], "ok")
            self.assertEqual(r["o__action"]["status"], "ok")
            self.assertEqual(r["o__bad"]["status"], "findings")
            self.assertIn("impostor-commit (High)", r["o__bad"]["findings"][0])
            self.assertEqual(r["o__missing"]["status"], "error")
            # An offline-only finding is the repository's own lint's: counted, no issue.
            self.assertEqual(r["o__lint"]["status"], "ok")
            self.assertEqual(r["o__lint"]["other"], 1)
            self.assertIn("4 of 6 repositories clean", p.stdout)
            self.assertIn("o__lint 1", p.stdout)
            # The sparse checkout holds .github and action files only.
            self.assertFalse((t / "work" / "o__clean" / "README.md").exists())
            self.assertTrue((t / "work" / "o__action" / "action.yml").exists())


if __name__ == "__main__":
    unittest.main()
