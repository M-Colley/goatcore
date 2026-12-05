#!/usr/bin/env python3
"""The seed waits, for a bounded time, for the joining site's migrated NetBird schema.

The schema at a joining site is made by its management server's AutoMigrate.
With the site's own issuer, the server reads its issuer's discovery document at
boot and exits until that issuer answers, and join-node deploys the site's Ory
after the management stack. So when the seed starts, the server may still be
restarting and the schema may not be there yet. The seed waits until the
management container runs and netbird.accounts can be read, within
seed_schema_wait_retries x seed_schema_wait_delay seconds; if that never
happens, the seed stops naming the container's state, its last log lines and
psql's error, so the failure reads without the node.

Runs site-seed-from-peer.yml's own tasks, from its start through its refusal of a
populated account, through a real ansible-playbook, against the stand-in `docker`
of tests/test_spock_seed_current_check.py. Here the joiner's accounts table can
be read only from a given probe on.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from test_seed_from_peer_resume import REFUSE, SEED_PLAY, STAND, TABLES, require_ansible_playbook  # noqa: E402

# The joiner's accounts table can be read from the Nth probe on (a file counts the probes),
# and `docker inspect` answers the management container's state.
LATE = r'''
if a[0] == "pg-joiner" and "count(*) FROM accounts" in sql:
    n = int(open(os.path.join(d, "probes")).read() or 0) + 1 if os.path.exists(os.path.join(d, "probes")) else 1
    open(os.path.join(d, "probes"), "w").write(str(n))
    if n < int(os.environ["SCHEMA_FROM_PROBE"]):
        print('ERROR:  relation "accounts" does not exist', file=sys.stderr)
        sys.exit(1)
'''
INSPECT = r'''
if sys.argv[1:2] == ["inspect"]:
    st = os.environ["MGMT_STATE"]
    print(f"{st} restarts=7 exit=1" if "RestartCount" in " ".join(sys.argv) else st)
    sys.exit(0)
if sys.argv[1:2] == ["logs"]:
    print('level=fatal msg="failed to fetch the OIDC configuration from its issuer"')
    sys.exit(0)
'''
LATE_STAND = STAND.replace("a = sys.argv[1:]\n", INSPECT.strip("\n") + "\na = sys.argv[1:]\n", 1)
LATE_STAND = LATE_STAND.replace('if "count(*) FROM accounts" in sql:', LATE.strip("\n") + '\nif "count(*) FROM accounts" in sql:', 1)
assert LATE_STAND.count("SCHEMA_FROM_PROBE") == 1 and LATE_STAND.count("MGMT_STATE") == 1


class SeedWaitsForTheSchema(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)

    def run_seed(self, schema_from_probe, retries=4, mgmt_state="running"):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            for side in ("founder", "joiner"):
                (t / side).mkdir()
                for db, tabs in TABLES.items():
                    for tab in tabs:
                        (t / side / f"{db}.{tab}").write_text("")
            (t / "state.json").write_text("{}")
            (t / "bin").mkdir()
            (t / "bin/docker").write_text(LATE_STAND)
            (t / "bin/docker").chmod(0o755)
            (t / "hosts.ini").write_text("[gamma_hosts]\njoiner ansible_connection=local\n[zagros_hosts]\nfounder ansible_connection=local\n")
            gv = t / "group_vars/gamma_hosts"
            gv.mkdir(parents=True)
            (gv / "vars.yml").write_text("join_founder_site: zagros\n")
            doc = yaml.safe_load(SEED_PLAY.read_text())
            play = doc[0]
            play["become"] = False
            play.pop("vars_files", None)
            play["vars"]["seed_databases"] = [{"db": db, "tables": tabs} for db, tabs in TABLES.items()]
            play["vars"]["postgres_container"] = "pg-joiner"
            self.assertEqual(play["vars"].get("management_container"), "management-a")
            tasks = play["tasks"]
            end = next(i for i, x in enumerate(tasks) if x.get("name") == REFUSE)
            play["tasks"] = tasks[: end + 1] + [{"name": "seed | REACHED THE LOAD", "ansible.builtin.debug": {"msg": "would load"}}]
            for task in play["tasks"]:
                if "ansible.builtin.include_tasks" in task:
                    task["ansible.builtin.include_tasks"] = str(ROOT / "ops/ansible" / task["ansible.builtin.include_tasks"])
                    task.setdefault("vars", {})["peer_postgres_container"] = "pg-founder"
            (t / "play.yml").write_text(yaml.safe_dump(doc))
            env = {k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_")}
            env.update({"PATH": f"{t / 'bin'}:{env['PATH']}", "SEED_STANDIN": str(t), "ANSIBLE_BECOME": "False",
                        "ANSIBLE_CONFIG": str(t / "none.cfg"), "ANSIBLE_LOCAL_TEMP": str(t / "tmp"),
                        "ANSIBLE_HOME": str(t / "home"), "ANSIBLE_NOCOLOR": "1",
                        "SCHEMA_FROM_PROBE": str(schema_from_probe), "MGMT_STATE": mgmt_state})
            r = subprocess.run(["ansible-playbook", "-i", str(t / "hosts.ini"), str(t / "play.yml"),
                                "-e", "site_id=gamma", "-e", f"seed_schema_wait_retries={retries}",
                                "-e", "seed_schema_wait_delay=1"],
                               cwd=t, env=env, capture_output=True, text=True, timeout=300)
            probes = int((t / "probes").read_text()) if (t / "probes").exists() else 0
            return r, probes

    def test_a_schema_that_appears_while_the_seed_waits_is_seeded(self):
        r, probes = self.run_seed(schema_from_probe=3)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("REACHED THE LOAD", r.stdout)
        self.assertGreaterEqual(probes, 3)

    def test_a_schema_already_there_is_probed_once(self):
        r, probes = self.run_seed(schema_from_probe=1)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("REACHED THE LOAD", r.stdout)
        self.assertEqual(probes, 1)

    def test_a_schema_that_never_appears_stops_the_seed_naming_what_it_waited_for(self):
        r, probes = self.run_seed(schema_from_probe=99, retries=3)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("REACHED THE LOAD", r.stdout)
        self.assertIn("The schema is not present yet", r.stdout)
        self.assertIn('relation \\"accounts\\" does not exist', r.stdout, "psql's own error")
        self.assertGreaterEqual(probes, 3)

    def test_a_management_server_that_never_runs_stops_the_seed_with_its_state_and_log(self):
        r, probes = self.run_seed(schema_from_probe=1, retries=3, mgmt_state="restarting")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("REACHED THE LOAD", r.stdout)
        self.assertIn("management-a", r.stdout)
        self.assertIn("restarting restarts=7 exit=1", r.stdout)
        self.assertIn("failed to fetch the OIDC configuration", r.stdout)

    def test_the_wait_is_bounded_near_three_minutes_by_default(self):
        play = yaml.safe_load(SEED_PLAY.read_text())[0]["vars"]
        total = int(play["seed_schema_wait_retries"]) * int(play["seed_schema_wait_delay"])
        self.assertTrue(150 <= total <= 240, total)

if __name__ == "__main__":
    unittest.main()
