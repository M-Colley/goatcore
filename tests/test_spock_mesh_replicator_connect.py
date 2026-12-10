#!/usr/bin/env python3
"""spock-mesh-peering lets the replicator login connect to each database it
wires, at this site and at every peer, before any subscription dials in.

goat_admin is closed to PUBLIC from its creation
(ops/postgres/spock/init/01-databases.sql, ADR 1296). The replicator, a
REPLICATION LOGIN with no database grants, cannot connect to it, so a peer's
spock.sub_create against it stopped with "permission denied for database
goat_admin, User does not have CONNECT privilege" at join-node phase 13, in the
founder-side mirror's subscription from the joining site.

Order: per-database.yml includes tasks/replicator-connect.yml for this site and
for each peer, before the first subscription. Grant: the task file, run through
a real ansible-playbook against a postgres:16 container, needs docker and skips
without it unless GOAT_TEST_REQUIRE_ANSIBLE=1.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "ops/ansible/roles"
TASKS = ROLES / "spock-mesh-peering/tasks"
IMAGE = "postgres:16"


class Order(unittest.TestCase):
    def test_each_side_grants_connect_before_the_first_subscription(self):
        tasks = yaml.safe_load((TASKS / "per-database.yml").read_text())
        names = [t.get("name", "") for t in tasks]
        first_sub = next(i for i, n in enumerate(names) if "ensure subscription pulling FROM" in n)
        includes = [(i, t) for i, t in enumerate(tasks) if t.get("ansible.builtin.include_tasks") == "replicator-connect.yml"]
        self.assertEqual(len(includes), 2, "replicator-connect.yml is included once for this site and once for the peers")
        local = [t for _, t in includes if "loop" not in t]
        peers = [t for _, t in includes if "loop" in t]
        self.assertEqual(len(local), 1)
        self.assertEqual(len(peers), 1)
        self.assertEqual(local[0]["vars"]["smrc_host"], "{{ inventory_hostname }}")
        self.assertEqual(peers[0]["loop"], "{{ spock_mesh_target_peers }}")
        self.assertIn("smrc_peer.inventory_hostname", peers[0]["vars"]["smrc_host"])
        for i, _ in includes:
            self.assertLess(i, first_sub, f"task {i} grants CONNECT after the first subscription (task {first_sub})")


class Grant(unittest.TestCase):
    def setUp(self):
        missing = [n for n in ("ansible-playbook", "docker") if not shutil.which(n)]
        if not missing and subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode != 0 \
                and subprocess.run(["docker", "pull", "-q", IMAGE], capture_output=True, timeout=600).returncode != 0:
            missing = [IMAGE]
        if missing:
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                self.fail(f"GOAT_TEST_REQUIRE_ANSIBLE=1 but {missing} is missing")
            self.skipTest(f"needs {missing}")
        self.name = f"smrc-{uuid.uuid4().hex[:8]}"
        subprocess.run(["docker", "run", "-d", "--rm", "--name", self.name, "-e", "POSTGRES_PASSWORD=x", IMAGE],
                       check=True, capture_output=True)
        self.addCleanup(lambda: subprocess.run(["docker", "rm", "-f", self.name], capture_output=True))
        for _ in range(60):
            if subprocess.run(["docker", "exec", "-u", "postgres", self.name, "psql", "-tAc", "SELECT 1"],
                              capture_output=True).returncode == 0:
                break
            time.sleep(1)
        time.sleep(1)

    def sql(self, text, db="postgres"):
        r = subprocess.run(["docker", "exec", "-u", "postgres", self.name, "psql", "-X", "-v", "ON_ERROR_STOP=1",
                            "-tA", "-d", db, "-c", text], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def connect_as_replicator(self, db):
        """The replicator's own connection to db, over the local socket (trust): CONNECT is still checked."""
        return subprocess.run(["docker", "exec", "-u", "postgres", self.name, "psql", "-X", "-U", "replicator", "-d", db,
                               "-tAc", "SELECT 1"], capture_output=True, text=True)

    def wire(self, db):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "play.yml").write_text(
                "- hosts: localhost\n  connection: local\n  gather_facts: false\n  tasks:\n"
                "    - ansible.builtin.include_role:\n        name: spock-mesh-peering\n        tasks_from: replicator-connect.yml\n")
            env = {k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_")}
            env.update({"ANSIBLE_ROLES_PATH": str(ROLES), "ANSIBLE_LOCAL_TEMP": str(t / "tmp"), "ANSIBLE_HOME": str(t / "home"),
                        "ANSIBLE_CONFIG": str(t / "none.cfg"), "ANSIBLE_NOCOLOR": "1", "ANSIBLE_LOCALHOST_WARNING": "False"})
            r = subprocess.run(["ansible-playbook", "-i", "localhost,", str(t / "play.yml"),
                                "-e", f"smrc_container={self.name}", "-e", "smrc_host=localhost",
                                "-e", "spock_mesh_replicator_user=replicator", "-e", f'{{"spock_db": {{"name": "{db}"}}}}'],
                               capture_output=True, text=True, env=env, timeout=300)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return r.stdout

    def test_the_replicator_may_connect_to_a_database_closed_to_public(self):
        self.sql("CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD 'x'")
        self.sql("CREATE DATABASE goat_admin TEMPLATE template0")
        self.sql("REVOKE ALL ON DATABASE goat_admin FROM PUBLIC")
        before = self.connect_as_replicator("goat_admin")
        self.assertNotEqual(before.returncode, 0)
        self.assertIn("does not have CONNECT privilege", before.stderr)
        self.assertIn("changed=1", self.wire("goat_admin"))
        after = self.connect_as_replicator("goat_admin")
        self.assertEqual((after.returncode, after.stdout.strip()), (0, "1"), after.stderr)
        # CONNECT only: PUBLIC stays shut out, and a second run changes nothing.
        self.assertEqual(self.sql("SELECT has_database_privilege('public', 'goat_admin', 'CONNECT')"), "f")
        self.assertEqual(self.sql("SELECT has_database_privilege('replicator', 'goat_admin', 'TEMPORARY')"), "f")
        self.assertIn("changed=0", self.wire("goat_admin"))

    def test_a_database_open_to_public_is_left_as_it_is(self):
        self.sql("CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD 'x'")
        self.sql("CREATE DATABASE kratos")
        self.assertIn("changed=0", self.wire("kratos"))
        self.assertEqual(self.sql("SELECT count(*) FROM pg_database, aclexplode(datacl) a "
                                  "WHERE datname = 'kratos' AND a.grantee = 'replicator'::regrole"), "0")

    def test_a_site_without_the_login_yet_is_left_alone(self):
        self.sql("CREATE DATABASE goat_admin TEMPLATE template0")
        self.sql("REVOKE ALL ON DATABASE goat_admin FROM PUBLIC")
        self.assertIn("changed=0", self.wire("goat_admin"))


if __name__ == "__main__":
    unittest.main()
