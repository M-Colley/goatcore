#!/usr/bin/env python3
"""ops/validation/generate-values.py reads a list key in either YAML form.

inter_site_spock_peers names a site's federation peers. A vars file may write it
as a block list (`- zagros` on the lines below the key) or as a flow list on the
key's own line (`inter_site_spock_peers: [zagros]`); Ansible reads both the same.
The values read only the block form, so a joining site whose vars hold the flow
form got no spock_peers, goat_context_peer, spock_peer_node, spock_inbound_sub or
spock_peer_dsn_host, and its cross-site rows reported their parameters unresolved.
As with every other key here, the last definition in the group's files wins.

Run: python3 -m pytest tests/test_generate_values_reads_flow_lists.py -v
"""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("generate_values", ROOT / "ops/validation/generate-values.py")
gv = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gv
spec.loader.exec_module(gv)

JOINER = "site_id: beta\nsite_dns_zone: zagros.lan\ngoatnet_founder: false\nparticipates_in_spock: true\n"


class ReadsAListInEitherForm(unittest.TestCase):
    def test_flow_and_block_forms_give_the_same_list(self):
        self.assertEqual(gv._yaml_list("inter_site_spock_peers: [zagros, gamma]\n", "inter_site_spock_peers"),
                         ["zagros", "gamma"])
        self.assertEqual(gv._yaml_list("inter_site_spock_peers:\n  - zagros\n  # c\n  - \"gamma\"\nnext: 1\n",
                                       "inter_site_spock_peers"), ["zagros", "gamma"])
        self.assertEqual(gv._yaml_list("inter_site_spock_peers: ['zagros']  # the founder\n",
                                       "inter_site_spock_peers"), ["zagros"])

    def test_absent_and_empty_give_nothing(self):
        self.assertEqual(gv._yaml_list("other: [a]\n", "inter_site_spock_peers"), [])
        self.assertEqual(gv._yaml_list("inter_site_spock_peers: []\n", "inter_site_spock_peers"), [])

    def test_the_last_definition_wins(self):
        text = "inter_site_spock_peers:\n  - old\n\ninter_site_spock_peers: [zagros]\n"
        self.assertEqual(gv._yaml_list(text, "inter_site_spock_peers"), ["zagros"])
        text = "inter_site_spock_peers: [old]\ninter_site_spock_peers:\n  - zagros\n"
        self.assertEqual(gv._yaml_list(text, "inter_site_spock_peers"), ["zagros"])


class AJoinerWithAFlowListGetsItsPeerValues(unittest.TestCase):
    def values(self, peers_line):
        d = Path(tempfile.mkdtemp())
        for group, text in (("beta_hosts", JOINER + peers_line),
                            ("zagros_hosts", "site_id: zagros\nmesh_ip_a: 100.127.0.10\n")):
            g = d / "group_vars" / group
            g.mkdir(parents=True)
            (g / "vars.yml").write_text(text)
        inv = d / "inventory/mgmt-hosts.ini"
        inv.parent.mkdir(parents=True)
        inv.write_text("[beta_hosts]\nmgmt-beta-01 ansible_host=192.0.2.20\n")
        return gv.generate("beta", gv_dir=d / "group_vars/beta_hosts", inv_path=inv)

    def test_flow_list(self):
        v = self.values("inter_site_spock_peers: [zagros]\n")
        self.assertIs(v["spock_joiner"], True)
        self.assertEqual(v["spock_peers"], ["zagros"])
        self.assertEqual(v["goat_context_peer"], "zagros")
        self.assertEqual(v["spock_peer_dsn_host"], "100.127.0.10")
        self.assertEqual(v["spock_inbound_sub"], f"sub_{v['spock_peer_node']}_to_{v['spock_local_node']}")

    def test_block_list_still(self):
        v = self.values("inter_site_spock_peers:\n  - zagros\n")
        self.assertEqual(v["goat_context_peer"], "zagros")


if __name__ == "__main__":
    unittest.main()
