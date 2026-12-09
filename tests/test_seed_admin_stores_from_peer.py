#!/usr/bin/env python3
"""site-seed-admin-stores-from-peer.yml copies the founder's goat_admin rows, the
tables goat_admin replicates in their stores' schemas, into a joiner's empty
tables, and refuses a node already wired to Spock, a table the node lacks and a
table that holds rows.

Runs the play itself through a real ansible-playbook, with the founder and the
joiner on this machine, each a postgres:16 container: a stand-in `docker` sends
`docker exec ... postgres-a` to the side's own container (each inventory host's
interpreter names its side).

Needs docker (it pulls postgres:16 when absent) and ansible-playbook; skips
without them unless GOAT_TEST_REQUIRE_ANSIBLE=1.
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
PLAY = ROOT / "ops/ansible/site-seed-admin-stores-from-peer.yml"
ROLES = ROOT / "ops/ansible/roles"
IMAGE = "postgres:16"

STAND_IN = """#!/usr/bin/env bash
# docker exec [opts] postgres-a ... -> docker exec [opts] <this side's container> ...
real="$REAL_DOCKER"
side="${SEED_SIDE:?}"
target="$(cat "$SEED_STANDIN/$side")"
out=()
for a in "$@"; do
  if [ "$a" = postgres-a ]; then out+=("$target"); else out+=("$a"); fi
done
exec "$real" "${out[@]}"
"""


def defaults(role):
    return yaml.safe_load((ROLES / role / "defaults/main.yml").read_text())


def seed_tables():
    """schema.table, every table of goat_admin's repsets, read from the roles' defaults."""
    peering = defaults("spock-mesh-peering")
    portal = defaults("goat-zenoh-portal-store")
    console = defaults("id-admin-console-store")
    return ([f"{portal['portal_db_schema']}.{t}" for t in peering["spock_mesh_portal_registry_tables"]]
            + [f"{console['id_admin_console_onboard_db_schema']}.{t}" for t in peering["spock_mesh_id_console_onboard_tables"]]
            + [f"{console['id_admin_console_org_db_schema']}.{t}" for t in peering["spock_mesh_id_console_orgs_tables"]])


def have_image():
    """The postgres:16 image, pulled when it is not here yet."""
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode == 0:
        return True
    return subprocess.run(["docker", "pull", "-q", IMAGE], capture_output=True, timeout=600).returncode == 0


def require(case):
    missing = [n for n in ("docker", "ansible-playbook") if not shutil.which(n)]
    if not missing and have_image():
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail(f"GOAT_TEST_REQUIRE_ANSIBLE=1 but {missing or IMAGE} is missing")
    case.skipTest(f"needs {missing or IMAGE}")


class SeedAdminStores(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = seed_tables()

    def setUp(self):
        require(self)
        self.tag = uuid.uuid4().hex[:8]
        self.names = {side: f"seed-admin-{side}-{self.tag}" for side in ("founder", "joiner")}
        for name in self.names.values():
            subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=x", IMAGE],
                           check=True, capture_output=True)
        self.addCleanup(lambda: [subprocess.run(["docker", "rm", "-f", n], capture_output=True) for n in self.names.values()])
        for name in self.names.values():
            # Over TCP: the image's entrypoint first runs a temporary server on the socket alone, then
            # stops it and starts the real one, which also listens on TCP.
            for _ in range(60):
                if subprocess.run(["docker", "exec", "-u", "postgres", name, "pg_isready", "-q", "-h", "127.0.0.1"]).returncode == 0 and \
                        subprocess.run(["docker", "exec", "-u", "postgres", name, "psql", "-h", "127.0.0.1", "-tAc", "SELECT 1"],
                                       capture_output=True).returncode == 0:
                    break
                time.sleep(1)
            else:
                self.fail(f"{name}: postgres was not ready within 60 s")
            self.sql(name, "postgres", "CREATE DATABASE goat_admin")

    def sql(self, name, db, text):
        r = subprocess.run(["docker", "exec", "-u", "postgres", name, "psql", "-X", "-v", "ON_ERROR_STOP=1", "-tA", "-d", db, "-c", text],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def make_tables(self, side, skip=()):
        name = self.names[side]
        for schema in sorted({t.split(".")[0] for t in self.tables}):
            self.sql(name, "goat_admin", f'CREATE SCHEMA "{schema}"')
        for t in self.tables:
            if t not in skip:
                self.sql(name, "goat_admin", f"CREATE TABLE {t} (id int PRIMARY KEY, v text)")

    def run_seed(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "bin").mkdir()
            (t / "bin/docker").write_text(STAND_IN)
            (t / "bin/docker").chmod(0o755)
            for side, name in self.names.items():
                (t / side).write_text(name)
                py = t / f"python-{side}"
                py.write_text(f"#!/usr/bin/env bash\nexport SEED_SIDE={side}\nexec {shutil.which('python3')} \"$@\"\n")
                py.chmod(0o755)
            (t / "hosts.ini").write_text(
                f"[gamma_hosts]\njoiner ansible_connection=local ansible_python_interpreter={t / 'python-joiner'}\n"
                f"[zagros_hosts]\nfounder ansible_connection=local ansible_python_interpreter={t / 'python-founder'}\n")
            gv = t / "group_vars/gamma_hosts"
            gv.mkdir(parents=True)
            (gv / "vars.yml").write_text("join_founder_site: zagros\n")
            env = {k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_")}
            env.update({"PATH": f"{t / 'bin'}:{env['PATH']}", "REAL_DOCKER": shutil.which("docker"), "SEED_STANDIN": str(t),
                        "ANSIBLE_CONFIG": str(t / "none.cfg"), "ANSIBLE_LOCAL_TEMP": str(t / "tmp"),
                        "ANSIBLE_HOME": str(t / "home"), "ANSIBLE_NOCOLOR": "1", "ANSIBLE_ROLES_PATH": str(ROLES)})
            return subprocess.run(["ansible-playbook", "-i", str(t / "hosts.ini"), str(PLAY),
                                   "-e", "site_id=gamma", "-e", "ansible_become=false"],
                                  cwd=t, env=env, capture_output=True, text=True, timeout=600)

    def counts(self, side):
        return {t: int(self.sql(self.names[side], "goat_admin", f"SELECT count(*) FROM {t}")) for t in self.tables}

    def test_the_founders_rows_reach_the_joiners_empty_tables_with_their_triggers_kept(self):
        self.make_tables("founder")
        self.make_tables("joiner")
        f = self.names["founder"]
        first, second = self.tables[0], self.tables[-1]
        self.sql(f, "goat_admin", f"INSERT INTO {first} VALUES (1, 'a'), (2, 'b')")
        self.sql(f, "goat_admin", f"INSERT INTO {second} VALUES (7, 'org')")
        # An ALWAYS trigger at the joiner that refuses every insert: the load
        # disables it and puts it back as it was.
        j = self.names["joiner"]
        self.sql(j, "goat_admin", "CREATE FUNCTION public.no_insert() RETURNS trigger LANGUAGE plpgsql AS $$BEGIN RAISE EXCEPTION 'insert refused'; END$$")
        self.sql(j, "goat_admin", f"CREATE TRIGGER no_insert BEFORE INSERT ON {first} FOR EACH ROW EXECUTE FUNCTION public.no_insert()")
        self.sql(j, "goat_admin", f"ALTER TABLE {first} ENABLE ALWAYS TRIGGER no_insert")
        r = self.run_seed()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.counts("joiner"), self.counts("founder"))
        self.assertEqual(self.sql(j, "goat_admin", f"SELECT string_agg(v, ',' ORDER BY id) FROM {first}"), "a,b")
        self.assertEqual(self.sql(j, "goat_admin", "SELECT tgenabled FROM pg_trigger WHERE tgname = 'no_insert'"), "A")
        self.assertIn(f"{len(self.tables)} tables of goat_admin seeded from founder", r.stdout)

        # A second run refuses: the tables hold rows now.
        r = self.run_seed()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("already holds rows in", r.stdout)
        self.assertIn(first, r.stdout)

    def test_a_table_the_node_lacks_is_refused_before_anything_loads(self):
        self.make_tables("founder")
        self.make_tables("joiner", skip=(self.tables[3],))
        self.sql(self.names["founder"], "goat_admin", f"INSERT INTO {self.tables[0]} VALUES (1, 'a')")
        r = self.run_seed()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(f"lacks {self.tables[3]}", r.stdout)
        self.assertEqual(self.counts_present("joiner", skip=(self.tables[3],)), 0)

    def counts_present(self, side, skip):
        return sum(int(self.sql(self.names[side], "goat_admin", f"SELECT count(*) FROM {t}")) for t in self.tables if t not in skip)

    def test_a_node_already_wired_to_spock_is_refused(self):
        self.make_tables("founder")
        self.make_tables("joiner")
        # postgres:16 has no spock: a stand-in spock.local_node with a row is
        # what the seed reads.
        j = self.names["joiner"]
        self.sql(j, "goat_admin", "CREATE SCHEMA spock; CREATE TABLE spock.local_node (node_id oid); INSERT INTO spock.local_node VALUES (1)")
        r = self.run_seed()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("is already a Spock node", r.stdout)


if __name__ == "__main__":
    unittest.main()
