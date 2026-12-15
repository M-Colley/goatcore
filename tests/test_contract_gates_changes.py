"""The changes job of .github/workflows/contract-gates.yml: which changes run the gates.

Runs the job's own decide step (taken from the workflow file) against a
throwaway git repository per case.

Run: python3 -m unittest tests/test_contract_gates_changes.py -v
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOW = os.path.join(REPO, ".github/workflows/contract-gates.yml")


def decide_step():
    with open(WORKFLOW) as f:
        wf = yaml.safe_load(f)
    for step in wf["jobs"]["changes"]["steps"]:
        if step.get("id") == "decide":
            return step
    raise AssertionError("contract-gates.yml: changes job has no step with id decide")


class ChangesJob(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.step = decide_step()

    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="contract-gates-changes-")
        self.repo = os.path.join(self.t, "repo")
        self.runner_temp = os.path.join(self.t, "runner")
        os.makedirs(self.repo)
        os.makedirs(self.runner_temp)
        self.script = os.path.join(self.t, "decide.sh")
        with open(self.script, "w") as f:
            f.write(self.step["run"])
        self.git("init", "-q", "-b", "main")
        for path in ("ops/pins/fleet-pins.yaml", "README.md", "crates/goatbuilder/tests/other.rs"):
            self.write(path, "base\n")
        self.commit("base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def tearDown(self):
        shutil.rmtree(self.t)

    def git(self, *args):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        return subprocess.run(["git", *args], cwd=self.repo, env=env, check=True,
                              capture_output=True, text=True).stdout

    def write(self, path, text):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)

    def commit(self, msg):
        self.git("add", "-A")
        self.git("commit", "-q", "--no-gpg-sign", "-m", msg)

    def decide(self, event, merge_group_base="", ref="refs/heads/main"):
        out = os.path.join(self.runner_temp, "output")
        open(out, "w").close()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(self.step["env"])
        env.update(EVENT=event, MERGE_GROUP_BASE=merge_group_base, REF=ref,
                   GITHUB_OUTPUT=out, RUNNER_TEMP=self.runner_temp)
        r = subprocess.run(["bash", "-e", self.script], cwd=self.repo, env=env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [l for l in open(out).read().splitlines() if l.startswith("run=")]
        self.assertEqual(len(lines), 1, open(out).read())
        return lines[0]

    def change(self, path):
        self.write(path, "changed\n")
        self.commit(f"change {path}")

    def test_gate_input_runs_the_gates(self):
        self.change("ops/pins/fleet-pins.yaml")
        self.assertEqual(self.decide("pull_request"), "run=true")

    def test_docs_change_skips_the_gates(self):
        self.change("README.md")
        self.assertEqual(self.decide("pull_request"), "run=false")

    def test_other_file_beside_a_gate_test_skips_the_gates(self):
        self.change("crates/goatbuilder/tests/other.rs")
        self.assertEqual(self.decide("pull_request"), "run=false")

    def test_file_moved_out_of_a_gate_path_runs_the_gates(self):
        os.makedirs(os.path.join(self.repo, "elsewhere"))
        self.git("mv", "ops/pins/fleet-pins.yaml", "elsewhere/fleet-pins.yaml")
        self.commit("move the pin table out of ops/pins")
        self.assertEqual(self.decide("pull_request"), "run=true")

    def test_merge_group_diffs_against_its_base(self):
        # The gate input is in the first entry, so a diff of the last
        # commit alone (HEAD^1) misses it.
        self.change("ops/pins/fleet-pins.yaml")
        self.change("README.md")
        self.assertEqual(self.decide("merge_group", self.base), "run=true")

    def test_merge_group_docs_only_skips_the_gates(self):
        self.change("README.md")
        self.change("crates/goatbuilder/tests/other.rs")
        self.assertEqual(self.decide("merge_group", self.base), "run=false")

    def queue_built_green(self, code):
        # Stands in for ops/ci/queue-built-green.py: exit 0 when the merge
        # queue built this commit green, 1 when it did not.
        self.write("ops/ci/queue-built-green.py",
                   f"import sys\nprint('stub')\nsys.exit({code})\n")

    def test_push_to_main_the_queue_built_green_skips_the_gates(self):
        self.change("ops/pins/fleet-pins.yaml")
        self.queue_built_green(0)
        self.assertEqual(self.decide("push"), "run=false")

    def test_push_to_main_the_queue_did_not_build_green_runs_every_gate(self):
        self.change("README.md")
        self.queue_built_green(1)
        self.assertEqual(self.decide("push"), "run=true")

    def test_tag_push_runs_every_gate(self):
        # The queue's answer is not asked: a release is checked before it is published.
        self.change("README.md")
        self.queue_built_green(0)
        self.assertEqual(self.decide("push", ref="refs/tags/goatbuilder/v1"), "run=true")


def glob_rx(glob):
    # The same translation as the decide step's: ** any path, * one segment.
    out = ""
    for part in re.split(r"(\*\*|\*)", glob):
        out += ".*" if part == "**" else "[^/]*" if part == "*" else re.escape(part)
    return re.compile(out + "$")


def compiled_in_paths():
    """Every repository path compiled into goatbuilder or a path dependency of
    it: each include_str!/include_bytes! argument (relative to its source
    file), each rust-embed #[folder = ...] and each directory a build.rs joins
    onto the crate's directory (relative to the crate). Test-only includes are
    counted too: the scan does not read #[cfg(test)]."""
    include = re.compile(r'include_(?:str|bytes)!\(\s*"([^"]+)"')
    folder = re.compile(r'#\[folder\s*=\s*"([^"]+)"')
    dep = re.compile(r'path\s*=\s*"(\.\./[^"]+)"')
    todo, seen, found = ["crates/goatbuilder"], set(), {}
    while todo:
        crate = todo.pop()
        if crate in seen:
            continue
        seen.add(crate)
        with open(os.path.join(REPO, crate, "Cargo.toml")) as f:
            for d in dep.findall(f.read()):
                todo.append(os.path.normpath(os.path.join(crate, d)))
        for root, _, files in os.walk(os.path.join(REPO, crate, "src")):
            for name in files:
                if not name.endswith(".rs"):
                    continue
                src = os.path.join(root, name)
                with open(src) as f:
                    text = f.read()
                rel_src = os.path.relpath(src, REPO)
                for arg in include.findall(text):
                    found[os.path.normpath(os.path.join(os.path.dirname(rel_src), arg))] = rel_src
                for arg in folder.findall(text):
                    # a file inside the folder stands for the folder
                    found[os.path.join(os.path.normpath(os.path.join(crate, arg)), "x")] = rel_src
        build = os.path.join(REPO, crate, "build.rs")
        if os.path.exists(build):
            with open(build) as f:
                # build.rs reads paths joined onto CARGO_MANIFEST_DIR
                for arg in re.findall(r'join\("([^"]+)"\)', f.read()):
                    found[os.path.join(os.path.normpath(os.path.join(crate, arg)), "x")] = os.path.join(crate, "build.rs")
    return found


class GateInputsCoverCompiledFiles(unittest.TestCase):
    """The pin-table gate runs this build's goatbuilder binary, so a change to
    any file compiled into it must run the gate."""

    def test_every_file_compiled_into_goatbuilder_is_a_gate_input(self):
        globs = [l.split()[0] for l in decide_step()["env"]["PATHS"].splitlines() if l.strip()]
        pats = [glob_rx(g) for g in globs]
        found = compiled_in_paths()
        self.assertGreater(len(found), 20, "the scan found too few compiled-in files to be reading the sources")
        missing = sorted(f"{p} (from {src})" for p, src in found.items() if not any(r.match(p) for r in pats))
        self.assertEqual(missing, [], "add these to PATHS in contract-gates.yml's changes job")


if __name__ == "__main__":
    unittest.main()
