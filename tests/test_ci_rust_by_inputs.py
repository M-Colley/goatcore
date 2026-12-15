"""ci.yml's changes job starts the Rust jobs from their input list.

Runs the `classify` step of ci.yml's `changes` job, as the workflow writes it,
in a scratch repository holding the input lists, for one changed file at a
time, and reads the `rust` and `code` outputs.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github/workflows/ci.yml"
LIST = ROOT / "ops/ci/rust-job-inputs.txt"
GBPR_LIST = ROOT / "ops/ci/goatbuilder-pr-tests.txt"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


CP = load("changed_paths", ROOT / "ops/ci/changed-paths.py")
DOCS = load("check_doc_test_inputs", ROOT / "ops/ci/check-doc-test-inputs.py")


def classify_script() -> str:
    steps = yaml.safe_load(CI.read_text())["jobs"]["changes"]["steps"]
    return next(s["run"] for s in steps if s.get("id") == "classify")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


class RustByInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patterns = CP.globs(LIST.read_text())
        tracked = git(ROOT, "ls-files").split("\n")
        def pick(pred):
            return next(f for f in tracked if pred(f))
        listed = lambda f: bool(CP.matches([f], cls.patterns))
        cls.rust_source = pick(lambda f: f.startswith("crates/goatbuilder/src/") and f.endswith(".rs"))
        cls.code_not_listed = pick(lambda f: f.startswith("ops/") and f.endswith(".py") and "/tests/" not in f
                                   and not f.startswith("ops/ci/") and not listed(f))
        # Documents as ci.yml's own is_doc classes them.
        md = [f for f in tracked if f.endswith(".md")]
        kind = DOCS.classify(DOCS.is_doc_function(CI.read_text()), md)
        docs = [f for f in md if kind[f] == "yes"]
        cls.doc_listed = next(f for f in docs if listed(f))
        cls.doc_not_listed = next(f for f in docs if f.startswith("docs/design/") and not listed(f))
        # A Rust source goatbuilder-pr.yml does not match: rust-test keeps every test.
        gbpr = CP.globs("\n".join(l[5:] for l in GBPR_LIST.read_text().splitlines() if l.startswith("path ")))
        cls.rust_source_not_goatbuilder = pick(lambda f: f.startswith("goat-relay/src/") and f.endswith(".rs")
                                               and listed(f) and not CP.matches([f], gbpr))
        # A document both lists match that goatbuilder-pr-scope.sh calls docs-only: goatbuilder-pr
        # then runs only tests/doc_configs.rs, so rust-test keeps every test.
        cls.doc_goatbuilder_docs_only = pick(
            lambda f: f.startswith("docs/") and f.endswith(".md") and listed(f) and CP.matches([f], gbpr)
            and not f.startswith(("docs/tutorials/", "docs/reference/goatbuilder/")))

    def run_classify(self, changed: str, event: str, lists: dict[str, str] | None = None) -> dict[str, str]:
        """lists: an ops/ci file name and the text it holds in the scratch repository."""
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t) / "r"
            (repo / "ops/ci").mkdir(parents=True)
            for f in ("doc-test-inputs.txt", "ansible-play-inputs.txt", "federation-job-inputs.txt",
                      "peering-job-inputs.txt", "firewall-job-inputs.txt", "go-job-inputs.txt",
                      "rust-job-inputs.txt", "python-job-inputs.txt", "bats-job-inputs.txt",
                      "changed-paths.py", "goatbuilder-pr-tests.py",
                      "goatbuilder-pr-tests.txt", "goatbuilder-pr-scope.sh"):
                shutil.copy(ROOT / "ops/ci" / f, repo / "ops/ci" / f)
            for f, text in (lists or {}).items():
                (repo / "ops/ci" / f).write_text(text)
            git(repo, "init", "-q")
            git(repo, "-c", "user.name=t", "-c", "user.email=t@example.org", "add", "-A")
            git(repo, "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "--no-gpg-sign", "-m", "base")
            base = git(repo, "rev-parse", "HEAD")
            (repo / changed).parent.mkdir(parents=True, exist_ok=True)
            (repo / changed).write_text("changed\n")
            git(repo, "add", "-A")
            git(repo, "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "--no-gpg-sign", "-m", "change")
            out = Path(t) / "out"
            env = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}
            env.update(EVENT=event, MERGE_GROUP_BASE=base if event == "merge_group" else "",
                       PUSH_BEFORE="", SHA=git(repo, "rev-parse", "HEAD"), REPO="", GITHUB_OUTPUT=str(out))
            r = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", classify_script()], cwd=repo, env=env,
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            return dict(l.split("=", 1) for l in out.read_text().split() if "=" in l)

    def test_pull_request_a_rust_source_starts_rust(self):
        o = self.run_classify(self.rust_source, "pull_request")
        self.assertEqual((o["code"], o["rust"]), ("true", "full"), self.rust_source)

    def test_pull_request_code_outside_the_list_skips_rust(self):
        o = self.run_classify(self.code_not_listed, "pull_request")
        self.assertEqual((o["code"], o["rust"]), ("true", "none"), self.code_not_listed)

    def test_pull_request_a_document_the_rust_jobs_read_starts_rust(self):
        o = self.run_classify(self.doc_listed, "pull_request")
        self.assertEqual((o["code"], o["rust"]), ("false", "full"), self.doc_listed)

    def test_pull_request_another_document_skips_rust(self):
        o = self.run_classify(self.doc_not_listed, "pull_request")
        self.assertEqual((o["code"], o["rust"]), ("false", "none"), self.doc_not_listed)

    def test_pull_request_goatbuilder_pr_runs_its_tests_so_rust_test_leaves_them_out(self):
        o = self.run_classify(self.rust_source, "pull_request")
        self.assertEqual(o["goatbuilder_pr"], "true", self.rust_source)

    def test_pull_request_goatbuilder_pr_not_running_keeps_every_test(self):
        o = self.run_classify(self.rust_source_not_goatbuilder, "pull_request")
        self.assertEqual((o["rust"], o["goatbuilder_pr"]), ("full", "false"), self.rust_source_not_goatbuilder)

    def test_pull_request_goatbuilder_pr_documents_only_keeps_every_test(self):
        o = self.run_classify(self.doc_goatbuilder_docs_only, "pull_request")
        self.assertEqual((o["rust"], o["goatbuilder_pr"]), ("full", "false"), self.doc_goatbuilder_docs_only)

    def test_queue_keeps_every_test(self):
        o = self.run_classify(self.rust_source, "merge_group")
        self.assertEqual((o["rust"], o["goatbuilder_pr"]), ("full", "false"))

    def test_queue_code_outside_the_list_runs_everything(self):
        o = self.run_classify(self.code_not_listed, "merge_group")
        self.assertEqual(o["rust"], "full")

    def test_queue_a_document_the_rust_jobs_read_starts_rust(self):
        o = self.run_classify(self.doc_listed, "merge_group")
        self.assertEqual((o["code"], o["rust"]), ("false", "full"), self.doc_listed)

    def test_queue_another_document_skips_rust(self):
        o = self.run_classify(self.doc_not_listed, "merge_group")
        self.assertEqual((o["code"], o["rust"]), ("false", "none"), self.doc_not_listed)


class ListIsCurrent(unittest.TestCase):
    def test_the_committed_list_is_what_rust_inputs_derives(self):
        r = subprocess.run(["python3", str(ROOT / "ops/ci/rust-inputs.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
