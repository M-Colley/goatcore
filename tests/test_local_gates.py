"""ops/ci/local-gates-plan.py: a change selects the gates CI would run for it.

Each case hands the planner a file list (--files) in place of git's diff, so
the selection is tested against the workflows in this tree as they are.

Run: python3 -m pytest -q tests/test_local_gates.py
"""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLANNER = os.path.join(REPO, "ops/ci/local-gates-plan.py")


def load_planner():
    spec = importlib.util.spec_from_file_location("local_gates_plan", PLANNER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def plan(*files):
    """{gate: [(status, step name)]} for a change of these files."""
    with tempfile.TemporaryDirectory() as out:
        listing = os.path.join(out, "files.txt")
        with open(listing, "w") as fh:
            fh.write("".join(f + "\n" for f in files))
        subprocess.run([sys.executable, PLANNER, "--out", out, "--base", "HEAD", "--files", listing],
                       cwd=REPO, check=True)
        gates = {}
        with open(os.path.join(out, "plan.tsv")) as fh:
            for line in fh:
                _id, gate, _job, status, _speed, name, _why, _sel = line.rstrip("\n").split("\t")
                gates.setdefault(gate, []).append((status, name))
        return gates


def runs(gates, gate):
    return any(status == "run" for status, _ in gates.get(gate, []))


class Selection(unittest.TestCase):
    def test_a_documents_only_change_selects_the_docs_gates_and_no_build(self):
        g = plan("docs/design/a-new-design.md")
        self.assertTrue(runs(g, "docs-guards.yml/docs"))
        for build in ("rust-fmt", "rust-clippy", "rust-test", "python-tests", "bats-bash32", "go",
                      "actionlint", "workflow-lint.yml/zizmor", "ci.yml/python-and-ansible"):
            self.assertFalse(runs(g, build), f"{build} runs for a documents-only change")
        # Every change: the identifier and live-secret scans.
        self.assertTrue(runs(g, "identity-spillage"))
        self.assertTrue(runs(g, "live-secret"))

    def test_a_crate_change_selects_fmt_clippy_and_tests_of_that_crate(self):
        g = plan("crates/goat-errors/src/lib.rs")
        for gate in ("rust-fmt", "rust-clippy", "rust-test"):
            self.assertTrue(runs(g, gate), gate)
            self.assertIn("goat-errors", " ".join(n for _, n in g[gate]))
        self.assertFalse(runs(g, "actionlint"))
        self.assertFalse(runs(g, "docs-guards.yml/docs"))

    def test_a_workflow_change_selects_actionlint_and_zizmor(self):
        g = plan(".github/workflows/time-hygiene.yml")
        self.assertTrue(runs(g, "actionlint"))
        self.assertTrue(runs(g, "workflow-lint.yml/zizmor"))
        self.assertFalse(runs(g, "rust-clippy"))


    def test_pull_request_target_workflows_are_gates_of_a_pull_request(self):
        g = plan("docs/design/a-new-design.md")
        self.assertIn("agent-references.yml/agent-references", g)

    def test_a_workflow_for_another_target_branch_is_not_a_gate(self):
        g = plan("docs/design/a-new-design.md")
        self.assertNotIn("stable-guard.yml/close", g)

    def test_a_go_change_keeps_its_golangci_lint_step(self):
        g = plan("ops/admit-audit/main.go")
        names = " ".join(n for steps in g.values() for _, n in steps)
        self.assertIn("golangci-lint", names)


class Steps(unittest.TestCase):
    def setUp(self):
        self.m = load_planner()

    def test_a_deciding_step_that_needs_the_runner_is_not_run(self):
        ctx = self.m.Ctx("pull_request", "HEAD")
        for script in ("docker compose up -d", "docker buildx create --use", "curl -fsSL https://example.org/key"):
            st = self.m.plan_step("g", "j", {"id": "d", "run": script}, ctx, ".", decider=True)
            self.assertEqual(st.status, "ci-only", script)

    def test_a_step_that_installs_with_sudo_is_ci_only(self):
        ctx = self.m.Ctx("pull_request", "HEAD")
        st = self.m.plan_step("g", "j", {"name": "tools", "run": "if ! command -v x; then\n  sudo apt-get install -y x\nfi\nx --version"}, ctx, ".")
        self.assertEqual(st.status, "ci-only")

    def test_an_install_inside_an_if_leaves_the_if_valid(self):
        out = self.m.strip_installs("if ! command -v x; then\n  sudo apt-get install -y x\nfi\nx --version")
        self.assertIn("then\n  :", out)


class PathsFilter(unittest.TestCase):
    def setUp(self):
        self.m = load_planner()

    def test_github_glob_semantics(self):
        hits = self.m.filter_hits
        self.assertEqual(hits(["docs/a.md", "docs/x/y.md"], ["docs/*"]), ["docs/a.md"])
        self.assertEqual(hits(["docs/a.md", "docs/x/y.md"], ["docs/**"]), ["docs/a.md", "docs/x/y.md"])
        self.assertEqual(hits(["README.md", "a/b/README.md"], ["**/README.md"]), ["README.md", "a/b/README.md"])
        # The last matching pattern wins.
        self.assertEqual(hits(["ops/a.md", "ops/a.py"], ["ops/**", "!ops/**/*.md"]), ["ops/a.py"])
        self.assertEqual(hits(["ops/a.md"], ["!ops/**", "ops/a.md"]), ["ops/a.md"])

    def test_expressions(self):
        ctx = self.m.Ctx("pull_request", "HEAD")
        ctx.needs["changes"] = {"rust": "none", "code": "true"}
        ev = self.m.evaluate
        self.assertFalse(ev("needs.changes.outputs.rust != 'none'", ctx))
        self.assertTrue(ev("${{ needs.changes.outputs.code == 'true' && github.event_name != 'merge_group' }}", ctx))
        self.assertTrue(ev("!cancelled() && github.event_name == 'pull_request'", ctx))
        self.assertIs(ev("matrix.module == 'x'", ctx), self.m.UNKNOWN)


if __name__ == "__main__":
    unittest.main()
