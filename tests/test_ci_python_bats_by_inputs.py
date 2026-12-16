"""ci.yml's changes job starts python-tests-shards and bats-bash32 from their input lists.

Runs the `classify` step of ci.yml's `changes` job, as the workflow writes it,
in a scratch repository holding the input lists (the harness of
test_ci_rust_by_inputs.py), for one changed file at a time, and reads the
`python`, `bats` and `code` outputs. Also checks that each job is gated on its
output and that ops-ci-guards checks both lists.
"""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github/workflows/ci.yml"
JOBS = {"python": "python-tests-shards", "bats": "bats-bash32"}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


RUST = load("test_ci_rust_by_inputs_harness", ROOT / "tests/test_ci_rust_by_inputs.py")
CP, DOCS, git = RUST.CP, RUST.DOCS, RUST.git


class ByInputs(unittest.TestCase):
    # the Rust test's scratch-repository run of the classify step
    run_classify = RUST.RustByInputs.run_classify

    @classmethod
    def setUpClass(cls):
        cls.tracked = git(ROOT, "ls-files").split("\n")
        md = [f for f in cls.tracked if f.endswith(".md")]
        kind = DOCS.classify(DOCS.is_doc_function(CI.read_text()), md)
        cls.docs = {f for f in md if kind[f] == "yes"}
        cls.patterns = {k: CP.globs((ROOT / f"ops/ci/{k}-job-inputs.txt").read_text()) for k in JOBS}

    def listed(self, k, f):
        return bool(CP.matches([f], self.patterns[k]))

    def pick(self, k, pred, what):
        f = next((f for f in self.tracked if pred(f)), None)
        self.assertIsNotNone(f, f"{k}: no tracked file is {what}")
        return f

    # Picked by list membership only: a directory this file named in a literal
    # would be, to python-inputs.py, a directory this test reads whole.
    def code_listed(self, k):
        return self.pick(k, lambda f: f.endswith((".py", ".sh")) and f not in self.docs and self.listed(k, f),
                         "code on the list")

    def code_not_listed(self, k):
        return self.pick(k, lambda f: f not in self.docs and not f.endswith(".md") and not self.listed(k, f),
                         "code off the list")

    def doc_listed(self, k):
        return self.pick(k, lambda f: f in self.docs and self.listed(k, f), "a document on the list")

    def doc_not_listed(self, k):
        return self.pick(k, lambda f: f in self.docs and not self.listed(k, f), "a document off the list")

    def check(self, k, changed, event, code, want, lists=None):
        o = self.run_classify(changed, event, lists)
        self.assertEqual((o["code"], o[k]), (code, want), f"{k} {event} {changed}")

    def test_pull_request_code_on_the_list_starts_the_job(self):
        for k in JOBS:
            with self.subTest(k):
                self.check(k, self.code_listed(k), "pull_request", "true", "true")

    def test_pull_request_code_off_the_list_skips_the_job(self):
        for k in JOBS:
            with self.subTest(k):
                self.check(k, self.code_not_listed(k), "pull_request", "true", "false")

    def test_pull_request_a_document_the_job_reads_starts_it(self):
        for k in JOBS:
            with self.subTest(k):
                self.check(k, self.doc_listed(k), "pull_request", "false", "true")

    def test_pull_request_another_document_skips_the_job(self):
        for k in JOBS:
            with self.subTest(k):
                self.check(k, self.doc_not_listed(k), "pull_request", "false", "false")

    def test_queue_code_on_the_list_starts_the_job(self):
        for k in JOBS:
            with self.subTest(k):
                self.check(k, self.code_listed(k), "merge_group", "true", "true")

    def test_queue_code_off_the_list_skips_the_job(self):
        # The merge queue runs the input-filtered set, as a pull request does.
        for k in JOBS:
            with self.subTest(k):
                self.check(k, self.code_not_listed(k), "merge_group", "true", "false")

    def test_push_to_main_runs_the_job(self):
        for k in JOBS:
            with self.subTest(k):
                self.check(k, self.code_not_listed(k), "push", "true", "true")

    def test_queue_a_document_the_job_reads_starts_it(self):
        for k in JOBS:
            with self.subTest(k):
                self.check(k, self.doc_listed(k), "merge_group", "false", "true")

    def test_queue_another_document_skips_the_job(self):
        for k in JOBS:
            with self.subTest(k):
                self.check(k, self.doc_not_listed(k), "merge_group", "false", "false")

    def test_an_empty_list_runs_the_job(self):
        # A list that cannot be read must start the job, never skip it.
        for k in JOBS:
            with self.subTest(k):
                self.check(k, self.code_not_listed(k), "pull_request", "true", "true",
                           {f"{k}-job-inputs.txt": ""})


class Wiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.jobs = yaml.safe_load(CI.read_text())["jobs"]

    def test_each_job_is_gated_on_its_output(self):
        self.assertEqual(self.jobs["changes"]["outputs"]["python"], "${{ steps.classify.outputs.python }}")
        self.assertEqual(self.jobs["python-tests-shards"]["if"], "needs.changes.outputs.python == 'true'")
        self.assertEqual(self.jobs["bats-bash32"]["if"], "needs.changes.outputs.bats == 'true'")

    def test_ops_ci_guards_checks_both_lists(self):
        runs = [s.get("run", "") for s in self.jobs["ops-ci-guards"]["steps"]]
        for k in JOBS:
            with self.subTest(k):
                self.assertIn(f"python3 ops/ci/{k}-inputs.py --check", runs)


if __name__ == "__main__":
    unittest.main()
