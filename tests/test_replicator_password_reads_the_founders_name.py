#!/usr/bin/env python3
"""The Spock roles read the goatnet's one replicator password under the founder's name.

The replicator password is one value for the whole goatnet (class `cluster` in
ops/scripts/newsite-secrets.sh). spock-mesh-peering and ory-narrow-repset run on
every site, often from a machine that never ran that site's join and so holds the
value only under the founder's name, <FOUNDER>_REPLICATOR_PASS. Each role reads
the founder's name first (join_founder_site, or the site's own id at the founder)
and the site's own name second, and refuses only when both are empty, naming both.

The test lifts each role's real resolve and refuse tasks out of tasks/main.yml and
runs them under ansible-playbook on localhost.

Run: python3 -m unittest tests/test_replicator_password_reads_the_founders_name.py
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
ROLES = REPO / "ops" / "ansible" / "roles"

# role -> (fact the role sets, task-name prefix of the resolve and refuse tasks)
CASES = {
    "spock-mesh-peering": (
        "spock_mesh_replicator_password",
        ("spock-mesh | resolve cluster-shared replicator password", "spock-mesh | refuse to start without"),
    ),
    "ory-narrow-repset": (
        "ory_spock_replicator_password",
        ("ory-narrow-repset | resolve cluster-shared replicator password", "ory-narrow-repset | refuse to start without"),
    ),
}

PASSWORD_VARS = ("ZAGROS_REPLICATOR_PASS", "ZAGROS_B_REPLICATOR_PASS")


def password_tasks(role):
    tasks = yaml.safe_load((ROLES / role / "tasks" / "main.yml").read_text())
    prefixes = CASES[role][1]
    picked = [t for t in tasks if any(str(t.get("name", "")).startswith(p) for p in prefixes)]
    if len(picked) != 2:
        raise AssertionError(f"{role}: expected the resolve and refuse tasks, found {[t.get('name') for t in picked]}")
    for t in picked:
        t.pop("no_log", None)
    return picked


class ReplicatorPasswordName(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ansible = shutil.which("ansible-playbook")
        if not cls.ansible:
            raise unittest.SkipTest("ansible-playbook is not installed")

    def run_role(self, role, site_vars, env_values):
        fact = CASES[role][0]
        play = [{
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": site_vars,
            "tasks": password_tasks(role) + [
                {"name": "show", "ansible.builtin.debug": {"msg": "RESOLVED={{ " + fact + " }}"}},
            ],
        }]
        env = {k: v for k, v in os.environ.items() if k not in PASSWORD_VARS}
        env.update(env_values)
        env["ANSIBLE_NOCOLOR"] = "1"
        with tempfile.TemporaryDirectory() as d:
            pb = Path(d) / "play.yml"
            pb.write_text(yaml.safe_dump(play, sort_keys=False))
            return subprocess.run(
                [self.ansible, "-i", "localhost,", str(pb)],
                env=env, text=True, capture_output=True, check=False,
            )

    def test_a_joiner_reads_the_founders_name(self):
        joiner = {"site_id": "zagros-b", "join_founder_site": "zagros", "goatnet_founder": False}
        for role in CASES:
            with self.subTest(role=role):
                r = self.run_role(role, joiner, {"ZAGROS_REPLICATOR_PASS": "shared-value"})
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("RESOLVED=shared-value", r.stdout)

    def test_a_joiner_with_only_its_own_name_still_runs(self):
        joiner = {"site_id": "zagros-b", "join_founder_site": "zagros", "goatnet_founder": False}
        for role in CASES:
            with self.subTest(role=role):
                r = self.run_role(role, joiner, {"ZAGROS_B_REPLICATOR_PASS": "own-alias"})
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("RESOLVED=own-alias", r.stdout)

    def test_the_founder_reads_its_own_name(self):
        founder = {"site_id": "zagros", "goatnet_founder": True}
        for role in CASES:
            with self.subTest(role=role):
                r = self.run_role(role, founder, {"ZAGROS_REPLICATOR_PASS": "shared-value"})
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("RESOLVED=shared-value", r.stdout)

    def test_neither_name_set_refuses_naming_both(self):
        joiner = {"site_id": "zagros-b", "join_founder_site": "zagros", "goatnet_founder": False}
        for role in CASES:
            with self.subTest(role=role):
                r = self.run_role(role, joiner, {})
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("ZAGROS_REPLICATOR_PASS", r.stdout)
                self.assertIn("ZAGROS_B_REPLICATOR_PASS", r.stdout)


if __name__ == "__main__":
    unittest.main()
