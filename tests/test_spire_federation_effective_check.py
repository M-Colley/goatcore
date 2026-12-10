#!/usr/bin/env python3
"""ops/scripts/spire-federation-effective-check.py: a joining site's SPIRE
federation judged on the node's effective values (ADR 1164 D2; GB-482, GB-468).

join-node runs it as a gate in phase 13, before the joining site's own
spire-deploy.yml, on the values Ansible resolves for the node
(`ansible-inventory --host <node>`): host_vars, the inventory line, the site's
group, every parent group and all. It refuses:
  - GB-482: a spire_federates_with entry for any trust domain but the founder's
    (every entry when the founder's trust domain could not be read), or a list
    of federated edges, live or retired, that is not empty; a templated value
    is counted;
  - GB-467: the founder's entry carrying bundle_b64, or naming no
    bootstrap_from (its bundle is read on the founder's own server);
  - GB-468: federation switched on (spire_federation_enabled, as Ansible's bool
    reads it, or templated) when a site's trust domain could not be read;
  - and stops, undecided, when the node's values cannot be read.

Each case writes a small inventory tree and runs the script, which runs the real
ansible-inventory.

Run: python3 -m pytest -q tests/test_spire_federation_effective_check.py
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/scripts/spire-federation-effective-check.py"
FOUNDER_TD = "zagros.zagros.example.org"
PARTNER = "spire_federates_with:\n  - trust_domain: partner.example.org\n    bundle_b64: \"AAAA\"\n"
FOUNDER = f"spire_federates_with:\n  - trust_domain: spiffe://{FOUNDER_TD}\n    bootstrap_from: mgmt-zagros-01\n"


def require_ansible_inventory(case):
    if shutil.which("ansible-inventory"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-inventory is not on PATH")
    case.skipTest("ansible-inventory is required")


class EffectiveValues(unittest.TestCase):
    def setUp(self):
        require_ansible_inventory(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.ans = self.tmp / "ops/ansible"
        (self.ans / "inventory").mkdir(parents=True)
        self.write_inventory("node-x")

    def write_inventory(self, line):
        (self.ans / "inventory/mgmt-hosts.ini").write_text(
            f"[zagros_sites:children]\nzagros_b_hosts\n\n[zagros_b_hosts]\n{line}\n")

    def put(self, rel, text):
        p = self.ans / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def run_check(self, *mode):
        mode = mode or ("--founder-td", FOUNDER_TD)
        return subprocess.run(["python3", str(SCRIPT), "zagros-b", "node-x", *mode, "-i", "inventory/mgmt-hosts.ini"],
                              cwd=self.ans, env=dict(os.environ, ANSIBLE_NOCOLOR="1"), capture_output=True, text=True)

    def refused(self, code, *words, mode=()):
        r = self.run_check(*mode)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"{code}: ", r.stderr)
        for w in words:
            self.assertIn(w, r.stderr)

    def test_nothing_declared_and_the_founder_entry_alone_pass(self):
        self.assertEqual(self.run_check().returncode, 0)
        self.put("group_vars/zagros_b_hosts/spire.yml", FOUNDER + "spire_federation_enabled: true\n")
        r = self.run_check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_partner_entry_is_refused_from_every_source(self):
        for rel in ("host_vars/node-x.yml", "group_vars/zagros_b_hosts/spire.yml", "group_vars/zagros_sites.yml",
                    "group_vars/all.yml"):
            self.put(rel, PARTNER)
            self.refused("GB-482", "partner.example.org", mode=())
            (self.ans / rel).unlink()

    def test_a_founder_entry_with_a_pasted_bundle_or_no_source_is_refused_from_every_source(self):
        pasted = f"spire_federates_with:\n  - trust_domain: {FOUNDER_TD}\n    bundle_b64: \"AAAA\"\n"
        bare = f"spire_federates_with:\n  - trust_domain: {FOUNDER_TD}\n"
        for text, words in ((pasted, "bundle_b64"), (bare, "bootstrap_from")):
            for rel in ("host_vars/node-x.yml", "group_vars/zagros_b_hosts/spire.yml", "group_vars/zagros_sites.yml",
                        "group_vars/all.yml"):
                self.put(rel, text)
                self.refused("GB-467", words, FOUNDER_TD)
                (self.ans / rel).unlink()
        self.write_inventory(f"node-x spire_federates_with='[{{\"trust_domain\": \"{FOUNDER_TD}\", "
                             "\"bootstrap_from\": \"mgmt-zagros-01\", \"bundle_b64\": \"AAAA\"}]'")
        self.refused("GB-467", "bundle_b64")

    def test_a_partner_entry_on_the_inventory_line_is_refused(self):
        self.write_inventory("node-x spire_trust_sync_federated_edges='[\"edge-1\"]'")
        self.refused("GB-482", "spire_trust_sync_federated_edges")

    def test_federated_edges_live_or_retired_are_refused(self):
        for k in ("spire_trust_sync_federated_edges", "spire_trust_sync_federated_edges_retired"):
            self.put("group_vars/zagros_sites.yml", f"{k}: [edge-1]\n")
            self.refused("GB-482", k)

    def test_a_templated_list_is_counted(self):
        self.put("host_vars/node-x.yml", "spire_federates_with: \"{{ partners }}\"\n")
        self.refused("GB-482", "spire_federates_with")

    def test_with_a_trust_domain_unread_every_entry_and_the_switch_are_refused(self):
        unread = ("--unread", "zagros")
        self.put("group_vars/zagros_sites.yml", FOUNDER)
        self.refused("GB-482", "cannot be shown to be the founder's", mode=unread)
        for rel, on in (("host_vars/node-x.yml", "true"), ("group_vars/zagros_sites.yml", "\"yes\""),
                        ("group_vars/all.yml", "\"{{ federate }}\""), ("host_vars/node-x.yml", "\"y\""),
                        ("host_vars/node-x.yml", "\"t\""), ("host_vars/node-x.yml", "1")):
            for f in self.ans.rglob("*.yml"):
                f.unlink()
            self.put(rel, f"spire_federation_enabled: {on}\n")
            self.refused("GB-468", "zagros", mode=unread)
        for f in self.ans.rglob("*.yml"):
            f.unlink()
        self.put("group_vars/all.yml", "spire_federation_enabled: true\n")
        self.put("host_vars/node-x.yml", "spire_federation_enabled: false\n")
        self.assertEqual(self.run_check(*unread).returncode, 0, "the node's own false wins, as Ansible resolves it")
        # Ansible's bool reads these as false, and the role renders no federation for them.
        for off in ("\"enabled\"", "\"n\"", "\"off\"", "0"):
            self.put("host_vars/node-x.yml", f"spire_federation_enabled: {off}\n")
            self.assertEqual(self.run_check(*unread).returncode, 0, off)

    def test_a_node_the_inventory_does_not_hold_is_undecided_and_stops(self):
        self.write_inventory("node-y")
        r = self.run_check()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("node-x", r.stderr)


if __name__ == "__main__":
    unittest.main()
