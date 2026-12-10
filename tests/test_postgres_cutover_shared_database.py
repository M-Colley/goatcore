#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The SQLite-to-Postgres cutover and rollback plays work on each admin store's
own database only, the layout while admin_stores_shared_database is false. With
it true (ADR 1296) each play refuses at its gate, before anything else runs, and
says how to proceed; with it false the gate passes.

Each play runs for real against localhost, its `always` tasks only (the store
facts and this gate). Skips without ansible-playbook, unless
GOAT_TEST_REQUIRE_ANSIBLE=1."""
import os
import shutil
import subprocess
import tempfile
import unittest

REPO = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
ANSIBLE = os.path.join(REPO, "ops", "ansible")
PLAYS = ["portal-postgres-cutover.yml", "portal-postgres-rollback.yml",
         "id-console-postgres-cutover.yml", "id-console-postgres-rollback.yml"]
GATE = "gate | the stores are in their own databases (admin_stores_shared_database false)"


def run(tmp, play, flag):
    inv = os.path.join(tmp, "inv.ini")
    with open(inv, "w") as f:
        f.write("[zagros_hosts]\nlocalhost ansible_connection=local\n")
    env = dict(os.environ, ANSIBLE_ROLES_PATH=os.environ.get("GOAT_TEST_ROLES_PATH", os.path.join(ANSIBLE, "roles")),
               ANSIBLE_LOCAL_TEMP=os.path.join(tmp, "ansible-tmp"), ANSIBLE_NOCOLOR="1",
               ANSIBLE_RETRY_FILES_ENABLED="0")
    r = subprocess.run(
        ["ansible-playbook", "-i", inv, os.path.join(ANSIBLE, play), "--tags", "always",
         "-e", "target=zagros_hosts", "-e", "ansible_become=false", "-e", "site_id=zagros",
         "-e", f"admin_stores_shared_database={flag}"],
        cwd=ANSIBLE, env=env, capture_output=True, text=True, timeout=300)
    return r.returncode, " ".join((r.stdout + r.stderr).split())


class Gate(unittest.TestCase):
    def setUp(self):
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                self.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
            self.skipTest("ansible-playbook is required")
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_flag_true_refuses_at_the_gate(self):
        for play in PLAYS:
            with self.subTest(play=play):
                rc, out = run(self.tmp, play, "true")
                self.assertNotEqual(rc, 0, out)
                self.assertIn("REFUSING: admin_stores_shared_database is true for zagros_hosts", out)
                self.assertIn("goat_admin", out)
                self.assertIn("ops/postgres/admin-stores-merge/", out)

    def test_flag_false_passes_the_gate(self):
        for play in PLAYS:
            with self.subTest(play=play):
                rc, out = run(self.tmp, play, "false")
                self.assertIn(GATE, out)
                self.assertNotIn("REFUSING: admin_stores_shared_database", out)


if __name__ == "__main__":
    unittest.main()
