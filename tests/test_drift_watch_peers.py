#!/usr/bin/env python3
"""spock-drift-watch reads every site of a goatnet that replicates: at each
site, itself and every peer site its Spock node wires, from spock-mesh-peering's
own inventory walk (tasks/peer-sites.yml), as the replicator login. And the
replicator may read the platform-admin guard's log, goat_ceiling_refused, which
SpockCeilingRefused counts (ADR 1205 D10).

The render runs the roles' own task files through a real ansible-playbook on a
two-site inventory (zagros the founder, beta the joiner), as
spock-drift-watch.yml does, and renders the role's env file. The grants run
tasks/peer-grants.yml against a postgres:16 container; they need docker and
skip without it unless GOAT_TEST_REQUIRE_ANSIBLE=1.
"""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "ops/ansible/roles"
IMAGE = "postgres:16"

PLAY = """
- hosts: all
  gather_facts: false
  tasks:
    - ansible.builtin.include_role:
        name: spock-mesh-peering
        tasks_from: peer-sites.yml
      when: (inter_site_spock_topology | default('none')) != 'none'
    - ansible.builtin.include_role:
        name: spock-drift-watch
        tasks_from: peers.yml
        public: true
    - ansible.builtin.template:
        src: "{{ roles_dir }}/spock-drift-watch/templates/spock-drift-watch.env.j2"
        dest: "{{ out_dir }}/{{ inventory_hostname }}.env"
        mode: "0600"
      delegate_to: localhost
"""


def require(case, docker=False):
    missing = [n for n in ("ansible-playbook",) + (("docker",) if docker else ()) if not shutil.which(n)]
    if docker and not missing:
        ok = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode == 0 or \
            subprocess.run(["docker", "pull", "-q", IMAGE], capture_output=True, timeout=600).returncode == 0
        if not ok:
            missing = [IMAGE]
    if not missing:
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail(f"GOAT_TEST_REQUIRE_ANSIBLE=1 but {missing} is missing")
    case.skipTest(f"needs {missing}")


def env(t):
    e = {k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_")}
    e.update({"ANSIBLE_CONFIG": str(t / "none.cfg"), "ANSIBLE_LOCAL_TEMP": str(t / "tmp"), "ANSIBLE_HOME": str(t / "home"),
              "ANSIBLE_NOCOLOR": "1", "ANSIBLE_ROLES_PATH": str(ROLES), "ANSIBLE_LOCALHOST_WARNING": "False"})
    return e


class Peers(unittest.TestCase):
    def render(self, zagros_vars, beta_vars, extra=()):
        """The rendered env of each host: {host: {VAR: value}}."""
        require(self)
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "play.yml").write_text(PLAY)
            inv = {"all": {"children": {"mgmt_hosts": {"hosts": {
                "mgmt-zagros-01": dict({"ansible_connection": "local", "ansible_host": "192.0.2.10", "site_id": "zagros"}, **zagros_vars),
                "beta-core-1": dict({"ansible_connection": "local", "ansible_host": "192.0.2.20", "site_id": "beta",
                                     "join_founder_site": "zagros"}, **beta_vars)}}}}}
            (t / "inv.yml").write_text(json.dumps(inv))
            e = env(t)
            e["ZAGROS_REPLICATOR_PASS"] = "cluster-wide-value"
            r = subprocess.run(["ansible-playbook", "-i", str(t / "inv.yml"), str(t / "play.yml"),
                                "-e", f"roles_dir={ROLES}", "-e", f"out_dir={t}", *extra],
                               capture_output=True, text=True, env=e, timeout=300)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            out = {}
            for h in ("mgmt-zagros-01", "beta-core-1"):
                vals = {}
                for line in (t / f"{h}.env").read_text().splitlines():
                    if "=" in line and not line.startswith("#"):
                        k, v = line.split("=", 1)
                        vals[k] = shlex.split(v)[0] if v else ""
                out[h] = vals
            return out

    TWO_SITES = ({"participates_in_spock": True, "inter_site_spock_topology": "explicit", "inter_site_spock_peers": ["beta"],
                  "spock_mesh_publisher_host": "100.127.0.1"},
                 {"participates_in_spock": True, "inter_site_spock_topology": "explicit", "inter_site_spock_peers": ["zagros"],
                  "spock_mesh_publisher_host": "100.127.0.2"})

    def test_each_site_of_a_two_site_goatnet_reads_itself_and_its_peer_as_the_replicator(self):
        out = self.render(*self.TWO_SITES)
        for host, own, other in (("mgmt-zagros-01", ("zagros", "100.127.0.1"), ("beta", "100.127.0.2")),
                                 ("beta-core-1", ("beta", "100.127.0.2"), ("zagros", "100.127.0.1"))):
            peers = json.loads(out[host]["SPOCK_DRIFT_PEERS"])
            self.assertEqual([(p["name"], p["host"]) for p in peers], [own, other], host)
            for p in peers:
                self.assertEqual((p["port"], p["user"], p["password_env"]), (5432, "replicator", "ZAGROS_REPLICATOR_PASS"), host)
            # The password is written once, from the environment of the play.
            self.assertEqual(out[host]["ZAGROS_REPLICATOR_PASS"], "cluster-wide-value", host)

    def test_a_site_that_replicates_with_no_one_stays_dormant(self):
        out = self.render({"participates_in_spock": True, "inter_site_spock_topology": "none"},
                          {"participates_in_spock": True, "inter_site_spock_topology": "none"})
        for host in out:
            self.assertEqual(json.loads(out[host]["SPOCK_DRIFT_PEERS"]), [], host)

    def test_a_list_the_site_sets_is_used_as_it_stands(self):
        own = [{"name": "x", "host": "192.0.2.99", "port": 5432, "dbname": "postgres", "user": "watcher", "password_env": "X_PASS"}]
        out = self.render(*self.TWO_SITES, extra=("-e", json.dumps({"spock_drift_watch_peers": own})))
        for host in out:
            self.assertEqual(json.loads(out[host]["SPOCK_DRIFT_PEERS"]), own, host)


class Grants(unittest.TestCase):
    def setUp(self):
        require(self, docker=True)
        self.name = f"drift-grants-{uuid.uuid4().hex[:8]}"
        subprocess.run(["docker", "run", "-d", "--rm", "--name", self.name, "-e", "POSTGRES_PASSWORD=x", IMAGE],
                       check=True, capture_output=True)
        self.addCleanup(lambda: subprocess.run(["docker", "rm", "-f", self.name], capture_output=True))
        for _ in range(60):
            if subprocess.run(["docker", "exec", "-u", "postgres", self.name, "psql", "-tAc", "SELECT 1"], capture_output=True).returncode == 0:
                break
            time.sleep(1)
        time.sleep(1)

    def sql(self, db, text):
        r = subprocess.run(["docker", "exec", "-u", "postgres", self.name, "psql", "-X", "-v", "ON_ERROR_STOP=1", "-tA", "-d", db, "-c", text],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def grant(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "play.yml").write_text(
                "- hosts: localhost\n  connection: local\n  gather_facts: false\n  tasks:\n"
                "    - ansible.builtin.include_role:\n        name: spock-drift-watch\n        tasks_from: peer-grants.yml\n")
            return subprocess.run(["ansible-playbook", "-i", "localhost,", str(t / "play.yml"),
                                   "-e", f"spock_drift_watch_postgres_container={self.name}", "-e", "site_id=zagros"],
                                  capture_output=True, text=True, env=env(t), timeout=300)

    def test_the_replicator_may_read_the_guards_log_and_the_watched_tables_and_write_nothing(self):
        self.sql("postgres", "CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD 'x'")
        self.sql("postgres", "CREATE DATABASE kratos")
        self.sql("postgres", "CREATE DATABASE netbird")
        self.sql("kratos", "CREATE TABLE public.identities (id int); CREATE TABLE public.goat_ceiling_refused (id int); CREATE TABLE public.sessions (id int)")
        self.sql("netbird", "CREATE TABLE public.accounts (id int)")
        r = self.grant()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        priv = "SELECT has_table_privilege('replicator', '{}', '{}')"
        self.assertEqual(self.sql("kratos", priv.format("public.goat_ceiling_refused", "SELECT")), "t")
        self.assertEqual(self.sql("kratos", priv.format("public.identities", "SELECT")), "t")
        self.assertEqual(self.sql("netbird", priv.format("public.accounts", "SELECT")), "t")
        # Nothing drift-watch does not read, and no write.
        self.assertEqual(self.sql("kratos", priv.format("public.sessions", "SELECT")), "f")
        self.assertEqual(self.sql("kratos", priv.format("public.goat_ceiling_refused", "UPDATE")), "f")
        # A second run changes nothing and does not fail.
        r = self.grant()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_site_without_the_login_yet_is_left_alone(self):
        self.sql("postgres", "CREATE DATABASE kratos")
        self.sql("kratos", "CREATE TABLE public.goat_ceiling_refused (id int)")
        r = self.grant()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("changed=0", r.stdout)


if __name__ == "__main__":
    unittest.main()
