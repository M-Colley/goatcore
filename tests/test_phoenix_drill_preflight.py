"""ops/e2e/phoenix-drill.py preflight: the phoenix drill's step 1 (docs/design/phoenix-drill.md §3).

A stand-in ssh plays the hub and the site from a state file: it answers the
Spock node and the subscriptions in netbird and goat_hub_name() in kratos, as
the two Postgres containers would, and records every command and its SQL, so
each case can check that preflight only reads.
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "ops/e2e/phoenix-drill.py"
HUB, SITE = "ops@192.0.2.10", "ops@192.0.2.20"

FAKE_SSH = textwrap.dedent(r'''
    import json, os, sys
    path = os.environ["FAKE_STATE"]
    st = json.load(open(path))
    host, cmd, sql = sys.argv[1], sys.argv[2], sys.stdin.read()
    st["calls"].append([host, cmd, sql])
    json.dump(st, open(path, "w"))
    if st.get("lost") == host:
        sys.exit(255)
    if st.get("garbage") == host:
        print("a|b|c|d"); sys.exit(0)
    if "spock.local_node" in sql:
        print(st["nodes"][host])
    elif "goat_hub_name()" in sql:
        assert "-d kratos" in cmd, cmd
        print(st["hub_names"][host])
    elif "spock.subscription" in sql:
        assert "-d netbird" in cmd, cmd
        for name, on, status in st["subs"]:
            print(f"{name}|{'t' if on else 'f'}|{status}")
    else:
        sys.exit(3)
    ''')


def drill_file(**over):
    doc = {"goatnet": "zagros", "mode": "hygiene", "ssh": None, "ssh_timeout_s": 10,
           "hub": {"site": "zagros", "node": "zagros", "host": HUB, "container": "postgres-a"},
           "site": {"site": "beta", "node": "beta", "host": SITE, "container": "postgres-a"},
           "approvers": [{"handle": "alice", "key": "/nonexistent/a.pub"}, {"handle": "bob", "key": "/nonexistent/b.pub"}]}
    doc.update(over)
    return doc


class Preflight(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "ssh.py").write_text(FAKE_SSH)
        self.state = {"calls": [], "nodes": {HUB: "zagros", SITE: "beta"},
                      "hub_names": {HUB: "zagros", SITE: "zagros"},
                      "subs": [["sub_beta_zagros", True, "replicating"]]}
        self.vars = {"goatnet_rebuild_approvers": [{"handle": "alice", "ssh_key": "sk-ssh-ed25519@openssh.com AAAA"},
                                                   {"handle": "bob", "ssh_key": "sk-ssh-ed25519@openssh.com BBBB"}]}

    def tearDown(self):
        self.tmp.cleanup()

    def run_preflight(self, drill=None):
        doc = drill or drill_file()
        if doc.get("ssh") is None:
            doc["ssh"] = [sys.executable, str(self.d / "ssh.py")]
        (self.d / "drill.yaml").write_text(yaml.safe_dump(doc))
        (self.d / "vars.yml").write_text(yaml.safe_dump(self.vars))
        (self.d / "state.json").write_text(json.dumps(self.state))
        p = subprocess.run([sys.executable, str(TOOL), "preflight", "--drill", str(self.d / "drill.yaml"),
                            "--record", str(self.d / "rec"), "--vars", str(self.d / "vars.yml")],
                           capture_output=True, text=True, timeout=60,
                           env={**os.environ, "FAKE_STATE": str(self.d / "state.json")})
        rec = self.d / "rec/preflight.json"
        self.calls = json.loads((self.d / "state.json").read_text())["calls"]
        return p, (json.loads(rec.read_text()) if rec.exists() else None)

    def test_a_ready_goatnet_passes_and_preflight_only_reads(self):
        p, rec = self.run_preflight()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(rec["result"], "ok")
        self.assertEqual((rec["hub_names_hub"], rec["site_names_hub"]), ("zagros", "zagros"))
        self.assertEqual(rec["hub_subscriptions"], [{"name": "sub_beta_zagros", "enabled": True, "status": "replicating"}])
        sql = " ".join(c[2] for c in self.calls).upper()
        for verb in ("INSERT", "UPDATE", "DELETE", "ALTER", "DROP", "SPOCK.SUB_DISABLE"):
            self.assertNotIn(verb, sql, "preflight writes nothing to either site")
        self.assertEqual({c[0] for c in self.calls}, {HUB, SITE})

    def test_a_site_that_names_another_hub_stops(self):
        self.state["hub_names"][SITE] = "beta"
        p, rec = self.run_preflight()
        self.assertEqual(p.returncode, 3)
        self.assertIn("goat_hub_name() in kratos reads beta", rec["why"])

    def test_a_container_that_is_another_node_stops(self):
        self.state["nodes"][SITE] = "gamma"
        p, rec = self.run_preflight()
        self.assertEqual(p.returncode, 3)
        self.assertIn("is gamma, not beta", rec["why"])

    def test_a_site_already_severed_stops(self):
        self.state["subs"] = [["sub_beta_zagros", False, "disabled"]]
        p, rec = self.run_preflight()
        self.assertEqual(p.returncode, 3)
        self.assertIn("already severed, or down", rec["why"])

    def test_a_hub_with_no_subscription_from_the_site_stops(self):
        self.state["subs"] = []
        p, rec = self.run_preflight()
        self.assertEqual(p.returncode, 3)
        self.assertIn("no subscription from beta", rec["why"])

    def test_an_approver_not_on_the_list_stops_before_any_host_is_reached(self):
        self.vars["goatnet_rebuild_approvers"].pop()
        p, rec = self.run_preflight()
        self.assertEqual(p.returncode, 3)
        self.assertIn("does not list bob", rec["why"])
        self.assertEqual(self.calls, [])

    def test_a_lost_host_is_a_failure_never_a_result(self):
        self.state["lost"] = SITE
        p, rec = self.run_preflight()
        self.assertEqual(p.returncode, 1)
        self.assertEqual(rec["result"], "failed")
        self.assertIn("ssh exit 255", rec["why"])

    def test_an_answer_that_does_not_parse_is_a_failure(self):
        self.state["garbage"] = HUB
        p, rec = self.run_preflight()
        self.assertEqual(p.returncode, 1)
        self.assertEqual(rec["result"], "failed")
        self.assertIn("does not parse", rec["why"])

    def test_a_drill_file_without_its_hosts_or_ssh_is_not_usable_and_reaches_no_host(self):
        no_host = drill_file()
        del no_host["site"]["host"]
        for why, doc in (("no ssh", drill_file(ssh=[])), ("no site host", no_host)):
            p, rec = self.run_preflight(doc)
            self.assertEqual(p.returncode, 2, why)
            self.assertIsNone(rec, why)
            self.assertEqual(self.calls, [], why)

    def test_vars_without_the_approvers_list_is_not_usable(self):
        self.vars = {"something_else": 1}
        p, rec = self.run_preflight()
        self.assertEqual(p.returncode, 2)
        self.assertIn("goatnet_rebuild_approvers", p.stderr)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
