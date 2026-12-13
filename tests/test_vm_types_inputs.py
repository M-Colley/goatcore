"""vm-types' pull-request filter names every file its runs read.

ops/ci/vm-types-inputs.py derives those files from the runs' code; every path
it prints must start .github/workflows/vm-types.yml under GitHub's paths rule
(globs in order, `!` excludes, the last match wins), as ops/ci/changed-paths.py
applies it.
"""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/ci/vm-types-inputs.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class VmTypesInputs(unittest.TestCase):
    def test_every_input_starts_the_workflow(self):
        out = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, check=True).stdout.split()
        self.assertGreater(len(out), 100)
        wf = yaml.safe_load((ROOT / ".github/workflows/vm-types.yml").read_text())
        paths = (wf[True] if True in wf else wf["on"])["pull_request"]["paths"]
        cp = load("changed_paths", ROOT / "ops/ci/changed-paths.py")
        missing = [p for p in out if not cp.matches([p], paths)]
        self.assertEqual(missing, [], "add these to vm-types.yml pull_request.paths")

    def test_the_known_inputs_are_derived(self):
        out = set(subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, check=True).stdout.split())
        for p in (
            "ops/scripts/join-node-reach.sh",            # join-node phase 1, every type
            "ops/ansible/wireguard-kmod.yml",            # join-node phase 6
            "ops/ansible/network-tap-machine.yml",       # phase 13 of the network-tap target
            "ops/ansible/peering-prepare.yml",           # federate, fed-peering
            "ops/federation-e2e/overlay.py",             # live-host.sh
            "ops/e2e/bench/tap-feed.py",                 # types/network-tap.sh
            "ops/scripts/ansible-preflight.sh",          # every join-node play
            "ops/consistency/stamp.py",                  # the rollback-ledger role
            "ops/federation/standup/preflight.py",       # federate phase 1
            "ops/federation/standup/mint-peering-leaves.sh",  # federate phase 8
            "ops/federation/standup/acceptance.sh",      # federate phase 14
            "ops/federation/standup/edge-trace.sh",      # federate phase 14
            "ops/federation/standup/edge_trace_filter.py",  # federate phase 14
            "ops/scripts/spire-mesh-rule-check.py",      # network-jump's site-spire-agent step
            "ops/scripts/with-secrets",                  # the same step's spire gate (spire_agent.rs)
            "crates/goatbuilder/src/federate/deploy.rs",  # federate's own source, fed-peering phase 14
            "ops/validation/acceptance-tests.yaml",      # run-acceptance.py's default manifest (HERE / ...)
        ):
            self.assertIn(p, out)
        for p in (
            "ops/ansible/site-cache-client.yml",         # NodeLuks::Entries only
            "ops/scripts/peering-standup.sh",            # live-host.sh's script avenue
            "ops/scripts/mint-site-certs.sh",            # core.yaml's site-leaves step
            "ops/dns/generate-mesh-hosts.py",            # core.yaml's mesh-dns step
            "ops/scripts/join-site-secrets.py",          # a phase 3 row
            "ops/federation-e2e/env",                    # live.sh's `sudo env`, a command
            "ops/federation-e2e/lib/engine.sh",          # the Docker federation e2e, not fed-peering
            "crates/goatbuilder/src/federate/backout.rs",  # the backout, which fed-peering does not run
        ):
            self.assertNotIn(p, out)

    def test_follows_scripts_plays_and_roles(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            for rel, text in {
                ".github/workflows/vm-types.yml": "jobs:\n  a:\n    steps:\n      - run: ops/e2e/vm/run.sh x\n",
                "ops/e2e/vm/run.sh": "#!/bin/sh\necho ops/scripts/said.sh\npython3 \"$HERE/../../scripts/go.py\"\n",
                "ops/e2e/vm/types/x.sh": "#!/bin/sh\n",
                "ops/scripts/go.py": "import subprocess\nsubprocess.run(['ansible-playbook', 'ops/ansible/p.yml'])\n",
                "ops/scripts/said.sh": "",
                "ops/ansible/p.yml": "- hosts: all\n  roles:\n    - web\n",
                "ops/ansible/roles/web/tasks/main.yml": "- include_tasks: extra.yml\n",
                "ops/ansible/roles/web/tasks/extra.yml": "- ansible.builtin.debug: {}\n",
                "ops/ansible/group_vars/all.yml": "a: 1\n",
                "crates/goatbuilder/src/joinnode/plan.rs": "",
                "crates/goatbuilder/src/federate/mod.rs": "",
            }.items():
                (r / rel).parent.mkdir(parents=True, exist_ok=True)
                (r / rel).write_text(text)
            (r / "ops/goatbuilder/targets").mkdir(parents=True)
            out = set(load("vti", SCRIPT).derive(r))
            self.assertIn("ops/scripts/go.py", out)
            self.assertIn("ops/ansible/p.yml", out)
            self.assertIn("ops/ansible/roles/web/tasks/extra.yml", out)
            self.assertIn("ops/ansible/group_vars/all.yml", out)
            self.assertNotIn("ops/scripts/said.sh", out)  # named only in a message

    def test_a_bare_word_is_a_command_not_a_file_beside_the_script(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            for rel, text in {
                ".github/workflows/vm-types.yml": "jobs:\n  a:\n    steps:\n      - run: bash ops/e2e/vm/drive.sh\n",
                "ops/e2e/vm/run.sh": "#!/bin/sh\n",
                "ops/e2e/vm/types/x.sh": "#!/bin/sh\n",
                # `env` here is the command; a file named env beside the script is not run.
                "ops/e2e/vm/drive.sh": "#!/bin/sh\nsudo env A=1 bash ./step.sh\n",
                "ops/e2e/vm/env": "#!/bin/sh\n",
                "ops/e2e/vm/step.sh": "#!/bin/sh\n",
                "crates/goatbuilder/src/joinnode/plan.rs": "",
                "crates/goatbuilder/src/federate/mod.rs": "",
            }.items():
                (r / rel).parent.mkdir(parents=True, exist_ok=True)
                (r / rel).write_text(text)
            (r / "ops/goatbuilder/targets").mkdir(parents=True)
            out = set(load("vti_bare", SCRIPT).derive(r))
            self.assertIn("ops/e2e/vm/step.sh", out)
            self.assertNotIn("ops/e2e/vm/env", out)

    def test_not_run_leaves_a_path_out_only_where_its_file_names_it(self):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            for rel, text in {
                ".github/workflows/vm-types.yml": "jobs:\n  a:\n    steps:\n      - run: |\n"
                "          bash ops/scripts/both.sh\n          bash ops/scripts/b.sh\n          bash ops/scripts/only.sh\n",
                "ops/e2e/vm/run.sh": "#!/bin/sh\n",
                "ops/e2e/vm/types/x.sh": "#!/bin/sh\n",
                "ops/scripts/b.sh": "#!/bin/sh\nbash ops/scripts/both.sh\n",
                "ops/scripts/both.sh": "#!/bin/sh\n",
                "ops/scripts/only.sh": "#!/bin/sh\n",
                "crates/goatbuilder/src/joinnode/plan.rs": "",
                "crates/goatbuilder/src/federate/mod.rs": "",
            }.items():
                (r / rel).parent.mkdir(parents=True, exist_ok=True)
                (r / rel).write_text(text)
            (r / "ops/goatbuilder/targets").mkdir(parents=True)
            vti = load("vti_site", SCRIPT)
            vti.NOT_RUN = {
                ("ops/scripts/both.sh", ".github/workflows/vm-types.yml"): "a branch the workflow does not take",
                ("ops/scripts/only.sh", ".github/workflows/vm-types.yml"): "a branch the workflow does not take",
            }
            out = set(vti.derive(r))
            self.assertIn("ops/scripts/both.sh", out)     # b.sh names it too, and b.sh runs
            self.assertNotIn("ops/scripts/only.sh", out)  # named only where it does not run


if __name__ == "__main__":
    unittest.main()
