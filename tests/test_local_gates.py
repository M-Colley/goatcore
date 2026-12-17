"""ops/ci/local-gates-plan.py: a change selects the gates CI would run for it.

Each case hands the planner a file list (--files) in place of git's diff, so
the selection is tested against the workflows in this tree as they are. The
--only cases run ops/ci/local-gates.sh in a small repository of their own.

Run: python3 -m pytest -q tests/test_local_gates.py
"""
import importlib.util
import os
import shutil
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


class Only(unittest.TestCase):
    """--only plans every step of the gates it names, and refuses a name that selects no gate.

    A gate it does select may still have nothing to run here: its ci-only steps, and its slow
    ones with --fast, are listed as such and the exit is 0.
    """

    WORKFLOWS = {
        "docs.yml": ("docs/**", {"check": "echo checked", "again": "echo checked"}),
        "code.yml": ("src/**", {"build": "echo built"}),
    }

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = tmp.name
        for d in ("ops/ci", ".github/workflows", "docs"):
            os.makedirs(os.path.join(self.repo, d))
        for f in ("local-gates.sh", "local-gates-plan.py"):
            shutil.copy(os.path.join(REPO, "ops/ci", f), os.path.join(self.repo, "ops/ci", f))
        for name, (paths, jobs) in self.WORKFLOWS.items():
            with open(os.path.join(self.repo, ".github/workflows", name), "w") as fh:
                fh.write(f"on:\n  pull_request:\n    paths: ['{paths}']\njobs:\n")
                for job, run in jobs.items():
                    fh.write(f"  {job}:\n    runs-on: ubuntu-24.04\n    steps:\n      - name: say so\n        run: {run}\n")
        for args in (["init", "-q"], ["add", "-A"],
                     ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false",
                      "commit", "-q", "-m", "base"]):
            subprocess.run(["git", *args], cwd=self.repo, check=True)
        with open(os.path.join(self.repo, "docs/a.md"), "w") as fh:
            fh.write("a change that selects docs.yml alone\n")

    def gates(self, *args):
        return subprocess.run(["bash", "ops/ci/local-gates.sh", "--base", "HEAD", *args],
                              cwd=self.repo, capture_output=True, text=True)

    def refused(self, name, says):
        for mode in ([], ["--list"]):
            with self.subTest(name=name, mode=mode):
                r = self.gates(*mode, "--only", name)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(name, r.stderr)
                self.assertIn(says, r.stderr)

    def test_a_selected_gate_runs_by_name_and_by_workflow(self):
        for name in ("docs.yml/check", "docs.yml"):
            r = self.gates("--only", name)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertRegex(r.stdout, r"docs\.yml/check +pass")
            self.assertEqual(self.gates("--list", "--only", name).returncode, 0)

    def test_an_unknown_name_is_refused(self):
        self.refused("docs.yml/chekc", "no gate is named")

    def test_a_step_name_is_refused(self):
        self.refused("say so", "no gate is named")

    def test_a_known_gate_the_change_does_not_select_is_refused_as_that(self):
        for name in ("code.yml/build", "code.yml", "rust-clippy"):
            self.refused(name, "this change does not select")

    def test_a_step_shared_with_another_gate_runs_under_the_gate_asked_for(self):
        r = self.gates("--only", "docs.yml/again")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"docs\.yml/again +pass +1 ")
        self.assertIn("say so", self.gates("--list", "--only", "docs.yml/again").stdout)

    def test_a_step_shared_by_two_gates_of_one_workflow_runs_once(self):
        r = self.gates("--only", "docs.yml")
        self.assertEqual(r.stdout.count("say so ... pass"), 1, r.stdout + r.stderr)

    def test_a_ci_only_job_whose_outputs_others_read_is_a_known_gate(self):
        # The planner lists such a job when a change selects it, so its name is a gate's.
        known = set()
        m = load_planner()
        for fn in os.listdir(m.WORKFLOWS):
            if fn.endswith(".yml") and not fn.startswith("_"):
                with open(os.path.join(m.WORKFLOWS, fn)) as fh:
                    known.update(m.gate_names(fn, m.yaml.safe_load(fh)))
        for gate in ("postgres-spock.yml/build", "signal-server.yml/build", "netbird-mgmt.yml/merge",
                     "ory-consent-image.yml/merge", "zenoh-pqc-image.yml/merge", "zenoh-pqc-fips-image.yml/merge"):
            with self.subTest(gate=gate):
                self.assertIn(gate, known)
        self.assertNotIn("ci.yml/changes", known)
        self.assertNotIn("ci.yml/ci-result", known)

    def test_every_local_gate_name_is_known(self):
        g = plan("crates/goat-errors/src/lib.rs", "ops/admit-audit/main.go", "tests/test_local_gates.py",
                 ".github/workflows/ci.yml")
        self.assertEqual({n for n in g if "/" not in n} - set(load_planner().LOCAL_GATES), set())


if __name__ == "__main__":
    unittest.main()
