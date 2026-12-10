#!/usr/bin/env python3
"""rollback-ledger finds the applied-intent stamp from the role, not from the play.

Every deploying role pulls in rollback-ledger, which writes the ledger row verify
reads and, on a goatnet that is governed (`consistency_goatnet` set), computes the
applied-intent stamp with ops/consistency/stamp.py on the deploying checkout. A
play from a source repository (a component's or a type's `source:`) runs from the
copy kept at its commit, with goatcore's roles first on the roles path, so the
play's own directory holds no ops/consistency. The role took the script from
`playbook_dir/..`, and such a play failed at that task. It now takes it from the
role's own tree.

The real role runs here through ansible-playbook on localhost, with no privilege,
from a play in a directory outside ops/ansible, as a kept copy's play runs. The
goatnet is a name no checkout governs, so stamp.py, once found, answers with its
own refusal: that it is that refusal, not a missing file, is what shows the
script was found.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "ops/ansible/roles"
TASKS = ROLES / "rollback-ledger/tasks/main.yml"


class StampFromTheRole(unittest.TestCase):
    def test_the_stamp_script_is_named_from_the_role(self):
        tasks = yaml.safe_load(TASKS.read_text())
        stamp = [t for t in tasks if t.get("name") == "rollback-ledger | compute the applied-intent stamp on the deploying checkout"]
        self.assertEqual(len(stamp), 1)
        argv = stamp[0]["ansible.builtin.command"]["argv"]
        self.assertEqual(argv[1], "{{ role_path }}/../../../consistency/stamp.py")
        # That path, from the role's directory, is the checkout's own script.
        self.assertTrue((ROLES / "rollback-ledger" / "../../../consistency/stamp.py").resolve().samefile(ROOT / "ops/consistency/stamp.py"))

    @unittest.skipUnless(shutil.which("ansible-playbook") or os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1",
                         "ansible-playbook is not installed (CI sets GOAT_TEST_REQUIRE_ANSIBLE=1)")
    def test_a_play_from_a_source_repository_reaches_the_stamp(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            # Where a kept copy's play lives: no ops/ beside it.
            play = t / "goat-sources/example/0123456789abcdef0123456789abcdef01234567/deploy/example.yml"
            play.parent.mkdir(parents=True)
            play.write_text(yaml.safe_dump([{
                "name": "a play from a source repository",
                "hosts": "localhost",
                "gather_facts": False,
                "vars": {
                    "rollback_component": "example",
                    "rollback_artifact_type": "image",
                    "rollback_ref": "ghcr.io/example-org/example@sha256:" + "0" * 64,
                    "rollback_assembled_marker": str(t / "no-marker"),
                    "rollback_ledger_dir": str(t / "ledger"),
                    "rollback_ledger_owner": subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip(),
                    "rollback_ledger_group": subprocess.run(["id", "-gn"], capture_output=True, text=True).stdout.strip(),
                    "consistency_goatnet": "example-ungoverned",
                    "consistency_member_group": "example_hosts",
                },
                "roles": ["rollback-ledger"],
            }]))
            env = {k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_")}
            env.update({"ANSIBLE_ROLES_PATH": str(ROLES), "ANSIBLE_CONFIG": str(t / "none.cfg"),
                        "ANSIBLE_LOCAL_TEMP": str(t / "tmp"), "ANSIBLE_HOME": str(t / "home"),
                        "ANSIBLE_NOCOLOR": "1", "ANSIBLE_LOCALHOST_WARNING": "False",
                        "ANSIBLE_INVENTORY_UNPARSED_WARNING": "False"})
            env.pop("GOAT_DEPLOY_SOURCE_TREE", None)
            r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(play),
                                "-e", "ansible_become=false", "-e", "ansible_python_interpreter={{ ansible_playbook_python }}"],
                               cwd=t, env=env, capture_output=True, text=True, timeout=300)
            out = r.stdout + r.stderr
            self.assertIn("compute the applied-intent stamp on the deploying checkout", out)
            self.assertNotIn("can't open file", out, out[-3000:])
            self.assertIn("no intent artifact for goatnet 'example-ungoverned'", out, out[-3000:])
            self.assertIn(str(ROOT / "ops/consistency/intent/example-ungoverned"), out, "stamp.py read goatcore's checkout")


if __name__ == "__main__":
    unittest.main()
