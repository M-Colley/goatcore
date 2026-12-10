"""The SPIRE role's one-entry task (roles/spire/tasks/entry.yml) reconciles a single
registration entry: created when missing, updated when its selector, DNS name or
SVID lifetime differ, deleted on absent, and left alone when it already matches.

Each case runs the task on localhost with a stand-in docker first on PATH. The
stand-in keeps the server's entries in a JSON file, answers `entry show -output
json` for the parent and SPIFFE ID given, and applies `entry create`, `update` and
`delete`, logging each. Nothing outside the test's directory is written.

Run: python3 -m pytest tests/test_spire_entry_one.py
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
TASKS = ROOT / "ops/ansible/roles/spire/tasks/entry.yml"
TD = "zagros-b.zagros.example"
OWN = f"spiffe://{TD}/agent/mgmt-zagros-b-01"
OTHER = f"spiffe://{TD}/agent/mgmt-zagros-b-02"
ID = "oauth2-proxy-ext-wiki"
SID = f"spiffe://{TD}/{ID}"
SELECTOR = f"docker:label:com.docker.compose.service:{ID}-spiffe-helper"

STAND_IN = textwrap.dedent("""\
    #!/usr/bin/env python3
    # Stand-in for `docker exec spire-server .../spire-server entry show|create|update|delete ...`.
    import json, os, sys
    state = os.environ["FAKE_SPIRE_STATE"]
    args = sys.argv[1:]
    def flag(name):
        return args[args.index(name) + 1] if name in args else None
    def spiffe(uri):
        td, _, path = uri[len("spiffe://"):].partition("/")
        return {"trust_domain": td, "path": "/" + path}
    def log(line):
        with open(os.environ["FAKE_SPIRE_LOG"], "a") as f:
            f.write(line + "\\n")
    entries = json.load(open(state))
    def as_json(e):
        sel_type, _, sel_value = e["selector"].partition(":")
        return {"id": e["id"], "spiffe_id": spiffe(e["spiffe_id"]), "parent_id": spiffe(e["parent"]),
                "selectors": [{"type": sel_type, "value": sel_value}],
                "dns_names": e.get("dns", []), "x509_svid_ttl": e["ttl"]}
    def from_flags(entry_id):
        return {"id": entry_id, "parent": flag("-parentID"), "spiffe_id": flag("-spiffeID"),
                "selector": flag("-selector"), "dns": [flag("-dns")] if flag("-dns") else [],
                "ttl": int(flag("-x509SVIDTTL"))}
    if "show" in args:
        assert flag("-output") == "json", args
        parent, sid = flag("-parentID"), flag("-spiffeID")
        found = [as_json(e) for e in entries if e["parent"] == parent and e["spiffe_id"] == sid]
        print(json.dumps({"entries": found} if found else {}))
    elif "create" in args:
        e = from_flags("new-%d" % len(entries))
        entries.append(e)
        log("create " + json.dumps(e, sort_keys=True))
    elif "update" in args:
        i = [n for n, e in enumerate(entries) if e["id"] == flag("-entryID")][0]
        entries[i] = from_flags(flag("-entryID"))
        log("update " + json.dumps(entries[i], sort_keys=True))
    elif "delete" in args:
        entries = [e for e in entries if e["id"] != flag("-entryID")]
        log("delete " + flag("-entryID"))
    else:
        sys.exit("stand-in docker: unexpected call " + " ".join(args))
    json.dump(entries, open(state, "w"))
    """)


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


def held(entry_id="e1", parent=OWN, selector=SELECTOR, dns=(ID,), ttl=3600):
    return {"id": entry_id, "parent": parent, "spiffe_id": SID, "selector": selector,
            "dns": list(dns), "ttl": ttl}


class OneEntry(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "bin").mkdir()
        docker = self.tmp / "bin/docker"
        docker.write_text(STAND_IN)
        docker.chmod(0o755)

    def run_task(self, server, **entry_vars):
        """Run entry.yml against `server` (a list of held entries); return (rc, log lines, entries after, output)."""
        state, log = self.tmp / "state.json", self.tmp / "calls.log"
        if server is not None:
            state.write_text(json.dumps(server))
        log.write_text("")
        vars_ = {"spire_trust_domain": TD, "spire_agent_node_path": "agent/mgmt-zagros-b-01",
                 "spire_bin_dir": "/opt/spire/bin", "spire_default_svid_ttl_seconds": 3600,
                 "spire_entry_spiffe_id": ID, "spire_entry_selector": SELECTOR,
                 "spire_entry_dns_name": ID}
        vars_.update(entry_vars)
        vars_ = {k: v for k, v in vars_.items() if v is not None}
        (self.tmp / "play.yml").write_text(textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars: {json.dumps(vars_)}
              tasks:
                - ansible.builtin.include_tasks: {TASKS}
            """))
        env = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}",
                   FAKE_SPIRE_STATE=str(state), FAKE_SPIRE_LOG=str(log), ANSIBLE_NOCOLOR="1")
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", str(self.tmp / "play.yml")],
                           env=env, capture_output=True, text=True)
        return r.returncode, log.read_text().splitlines(), json.loads(state.read_text()), r.stdout + r.stderr

    def test_a_missing_entry_is_created_under_this_agent_and_a_second_run_changes_nothing(self):
        rc, calls, after, out = self.run_task([])
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(calls), 1, calls)
        self.assertTrue(calls[0].startswith("create "), calls)
        self.assertEqual(json.loads(calls[0][len("create "):]),
                         {"id": "new-0", "parent": OWN, "spiffe_id": SID, "selector": SELECTOR,
                          "dns": [ID], "ttl": 3600})
        rc, calls, _, out = self.run_task(None)
        self.assertEqual(rc, 0, out)
        self.assertEqual(calls, [])

    def test_a_matching_entry_is_left_alone(self):
        rc, calls, _, out = self.run_task([held()])
        self.assertEqual(rc, 0, out)
        self.assertEqual(calls, [])

    def test_a_changed_selector_dns_name_or_lifetime_updates_the_entry_in_place(self):
        for before in (held(selector="docker:label:com.docker.compose.service:old"),
                       held(dns=()), held(dns=("other",)), held(ttl=600)):
            with self.subTest(before=before):
                rc, calls, after, out = self.run_task([before])
                self.assertEqual(rc, 0, out)
                self.assertEqual([c.split(" ", 1)[0] for c in calls], ["update"])
                self.assertEqual(after, [held()])

    def test_without_a_dns_name_the_entry_carries_none(self):
        rc, calls, after, out = self.run_task([], spire_entry_dns_name=None)
        self.assertEqual(rc, 0, out)
        self.assertEqual(after[0]["dns"], [])
        rc, calls, _, out = self.run_task(None, spire_entry_dns_name=None)
        self.assertEqual(calls, [])

    def test_an_entry_with_the_same_id_under_another_agent_is_not_this_agents(self):
        other = held(entry_id="o1", parent=OTHER)
        rc, calls, after, out = self.run_task([other])
        self.assertEqual(rc, 0, out)
        self.assertEqual([c.split(" ", 1)[0] for c in calls], ["create"])
        self.assertIn(other, after)
        rc, calls, after, out = self.run_task([other], spire_entry_state="absent")
        self.assertEqual(calls, [])
        self.assertEqual(after, [other])

    def test_absent_deletes_the_entry_and_is_quiet_when_there_is_none(self):
        rc, calls, after, out = self.run_task([held()], spire_entry_state="absent", spire_entry_selector=None)
        self.assertEqual(rc, 0, out)
        self.assertEqual(calls, ["delete e1"])
        self.assertEqual(after, [])
        rc, calls, _, out = self.run_task([], spire_entry_state="absent", spire_entry_selector=None)
        self.assertEqual(rc, 0, out)
        self.assertEqual(calls, [])

    def test_two_entries_for_the_same_parent_and_id_stop_the_run(self):
        rc, calls, _, out = self.run_task([held(entry_id="e1"), held(entry_id="e2")])
        self.assertNotEqual(rc, 0)
        self.assertEqual(calls, [])
        self.assertIn("e1, e2", out)

    def test_incomplete_inputs_stop_the_run_before_the_server_is_asked(self):
        for bad in ({"spire_entry_selector": None}, {"spire_entry_selector": "no-type"},
                    {"spire_entry_spiffe_id": "/leading-slash"}, {"spire_entry_state": "gone"},
                    {"spire_entry_x509_svid_ttl_seconds": 0}):
            with self.subTest(bad=bad):
                (self.tmp / "state.json").unlink(missing_ok=True)
                rc, calls, _, out = self.run_task([], **bad)
                self.assertNotEqual(rc, 0)
                self.assertEqual(calls, [])
                self.assertIn("spire entry:", out)


if __name__ == "__main__":
    unittest.main()
