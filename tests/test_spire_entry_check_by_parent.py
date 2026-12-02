"""The SPIRE role creates a registration entry under its own agent even when another
agent already parents an entry with the same SPIFFE id.

The role's existence check read `entry show -spiffeID <id>` and created the entry
only on "Found 0 entries". The create parents the entry to this host's agent
(`spire_agent_node_path`), so an entry with the same id under another agent (a
second server sharing a datastore, a migration's old entry) passed the check: the
role created nothing, this agent's workload got no SVID, and the deploy reported
clean (ADR 1164, Consequences). The check now filters by parent and id, the same
pair the create writes.

Each case runs the role's tasks/entries.yml on localhost with a stand-in docker
first on PATH. The stand-in keeps the server's entries in a JSON file, answers
`entry show` with the SPIRE CLI's "Found N entries" line for the filters given,
and records each `entry create`. Nothing outside the test's directory is written.

Checked:
  - an entry with the same id under another agent: created under this agent;
  - every entry already under this agent: nothing created;
  - an empty server: every declared entry created, each under this agent.

Run: python3 -m pytest tests/test_spire_entry_check_by_parent.py
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/spire/tasks/entries.yml"
TD = "zagros-b.zagros.example"
OWN = f"spiffe://{TD}/agent/mgmt-zagros-b-01"
OTHER = f"spiffe://{TD}/agent/mgmt-zagros-b-02"
ENTRIES = ["fabric-health", "grant-keyd"]

STAND_IN = textwrap.dedent("""\
    #!/usr/bin/env python3
    # Stand-in for `docker exec spire-server .../spire-server entry show|create ...`.
    import json, os, sys
    state = os.environ["FAKE_SPIRE_STATE"]
    args = sys.argv[1:]
    def flag(name):
        return args[args.index(name) + 1] if name in args else None
    entries = json.load(open(state))
    if "show" in args:
        parent, sid = flag("-parentID"), flag("-spiffeID")
        n = sum(1 for e in entries
                if (parent is None or e["parent"] == parent) and (sid is None or e["spiffe_id"] == sid))
        print(f"Found {n} entries" if n != 1 else "Found 1 entry")
    elif "create" in args:
        entries.append({"parent": flag("-parentID"), "spiffe_id": flag("-spiffeID")})
        json.dump(entries, open(state, "w"))
        with open(os.environ["FAKE_SPIRE_LOG"], "a") as log:
            log.write(flag("-parentID") + " " + flag("-spiffeID") + "\\n")
        print("Entry ID : x")
    else:
        sys.exit("stand-in docker: unexpected call " + " ".join(args))
    """)


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class EntryCheckByParent(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "bin").mkdir()
        docker = self.tmp / "bin/docker"
        docker.write_text(STAND_IN)
        docker.chmod(0o755)
        entries = [
            {"spiffe_id": e, "cn_dns_name": f"{e}-trial-peer",
             "selector": f"docker:label:com.docker.compose.service:{e}-spiffe-helper",
             "x509_svid_ttl_seconds": 3600}
            for e in ENTRIES
        ]
        (self.tmp / "play.yml").write_text(textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars:
                spire_bin_dir: /opt/spire/bin
                spire_compose_dir: {self.tmp}
                spire_trust_domain: {TD}
                spire_agent_node_path: agent/mgmt-zagros-b-01
                spire_default_svid_ttl_seconds: 3600
                spire_registration_entries: {json.dumps(entries)}
              tasks:
                - ansible.builtin.import_tasks: {TASKS}
            """))

    def run_with(self, held):
        state, log = self.tmp / "state.json", self.tmp / "created.log"
        state.write_text(json.dumps(held))
        log.write_text("")
        env = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}",
                   FAKE_SPIRE_STATE=str(state), FAKE_SPIRE_LOG=str(log), ANSIBLE_NOCOLOR="1")
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", str(self.tmp / "play.yml")],
                           env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return log.read_text().splitlines()

    def test_an_entry_under_another_agent_is_created_under_this_one(self):
        held = [{"parent": OTHER, "spiffe_id": f"spiffe://{TD}/grant-keyd"},
                {"parent": OWN, "spiffe_id": f"spiffe://{TD}/fabric-health"}]
        self.assertEqual(self.run_with(held), [f"{OWN} spiffe://{TD}/grant-keyd"])

    def test_entries_already_under_this_agent_are_left_alone(self):
        held = [{"parent": OWN, "spiffe_id": f"spiffe://{TD}/{e}"} for e in ENTRIES]
        self.assertEqual(self.run_with(held), [])

    def test_an_empty_server_gets_every_entry_under_this_agent(self):
        self.assertEqual(self.run_with([]), [f"{OWN} spiffe://{TD}/{e}" for e in ENTRIES])


if __name__ == "__main__":
    unittest.main()
