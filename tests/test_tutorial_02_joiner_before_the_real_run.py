#!/usr/bin/env python3
"""Tutorial 2's "Before the real run" names what join-node refuses without.

A reader who finished tutorial 1 has one goatlite founder and nothing else.
join-node checks four things that reader's files do not have yet, and refuses
the plan or the node without each. The section names each one, with the values
and the file:

  * the joiner's group_vars: nothing writes them (the goatlite renderer and
    example-site.py write a founder), so the section says where to start;
  * the founder turns on replication: a goatlite renders participates_in_spock
    false and topology none, and the GB-417 gate
    (ops/ansible/spock-join-replication-declared.yml) asks both sides for
    participates_in_spock, a topology, ory_spock_enabled and the netbird_mgmt
    replication set;
  * INFRA reaches INFRA: a goatlite's first ACL has no such rule, and join-node
    refuses with GB-442 until the founder's rule intents have one, regenerated
    and applied (crates/goatbuilder/src/joinnode.rs, founder_infra_reach_missing);
  * mesh_enrollment_url: phase 8 refuses a site without it, and a LAN goatlite
    renders none; the port follows where the name resolves
    (ops/ansible/mesh-enroll-host.yml).
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs/tutorials/02-first-federated-node.md"


def section(text, heading):
    """The body of `## <heading>`, up to the next `## ` heading."""
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return m.group(1) if m else ""


class BeforeTheRealRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = section(PAGE.read_text(), "Before the real run")
        assert cls.s, "tutorial 2 has no section 'Before the real run'"

    def test_the_joiner_group_vars_have_a_starting_point(self):
        self.assertRegex(self.s, r"cp ops/ansible/group_vars/<founder node>_hosts/vars\.yml\s+"
                                 r"ops/ansible/group_vars/<joiner node>_hosts/vars\.yml",
                         "the section does not say which file a joiner's group_vars start from")
        for needed in ("goatlite-render.py", "example-site.py", "goatnet_founder: false",
                       "join_founder_site", "zenoh_stack", "goatnet_site", "GB-361"):
            self.assertIn(needed, self.s, f"the joiner's starting point does not name {needed}")

    def test_the_founder_turns_on_replication(self):
        for needed in ("participates_in_spock: true", "inter_site_spock_topology: explicit",
                       "inter_site_spock_peers", "ory_spock_enabled: true", "spock_mesh_databases",
                       "netbird_mgmt", "spock_mesh_netbird_mgmt_tables", "GB-417",
                       "goatlite-growth.md#5-the-database-one-site-to-two"):
            self.assertIn(needed, self.s, f"the founder's replication step does not name {needed}")

    def test_infra_reaches_infra_before_the_core_joiner(self):
        for needed in ("INFRA", "ops/warrant/rule-intents/netbird-acl.yaml", "python3 ops/warrant/generate.py",
                       "--from 12 --to 12", "GB-442"):
            self.assertIn(needed, self.s, f"the INFRA-to-INFRA step does not name {needed}")
        self.assertRegex(self.s, r"sources: \[INFRA\]\s+destinations: \[INFRA\]",
                         "the INFRA-to-INFRA step does not show the rule")

    def test_the_joiner_declares_where_it_enrols(self):
        self.assertIn("mesh_enrollment_url", self.s, "the section does not name mesh_enrollment_url")
        self.assertRegex(self.s, r"mesh_enrollment_url: \"https://netbird\.<founder zone>:443\"",
                         "the section does not give the LAN joiner's enrolment URL")
        self.assertIn(":8443", self.s, "the section does not say when the port is :8443")

    def test_a_goatlite_pair_gets_its_hub_values_written_out(self):
        # A goatlite renders no hub, site name or slot ranges; a one-host
        # site's Spock node is its site_id with no `_a`
        # (roles/spock-mesh-peering/tasks/main.yml), and the joiner runs no
        # portal, so the founder reruns nothing for them.
        for needed in ("goatnet_hub_site: meadow", "goatnet_site: meadow_b",
                       'goatnet_slot_ranges: "meadow:0-499,meadow_b:500-999"'):
            self.assertIn(needed, self.s, f"the hub item does not write out {needed} for a goatlite pair")
        self.assertRegex(self.s, r"(?i)founder reruns nothing",
                         "the hub item does not say whether the founder reruns anything")

    def test_a_lan_pair_declares_signal_federation_off_with_its_line(self):
        # Signal federation needs the founder's relays, public A records and a
        # DNS-01 certificate; a LAN goatlite pair has none, and checkpoint 3's
        # row reads SKIP only on a declared reason.
        self.assertRegex(self.s, r'signal_federation_absent_reason: "[^"]+"',
                         "the signal federation item does not give the line a LAN pair writes")
        self.assertRegex(self.s, r"(?i)LAN", "the signal federation item does not say the LAN pair is the off case")



    def test_a_group_name_is_the_site_id_with_underscores(self):
        # goatbuilder reads site.replace('-', '_') + '_hosts' (joinnode.rs).
        self.assertNotIn("<joiner-site>_hosts", self.s)
        self.assertIn("zagros_b_hosts", self.s)

    def test_the_copied_vars_rethread_the_machine_addresses(self):
        self.assertRegex(self.s, r"`lan_bind_ip` and `mesh_ip_a`")

    def test_the_numbered_items_do_not_repeat(self):
        nums = [int(n) for n in re.findall(r"^(\d+)\. \*\*", self.s, re.M)]
        self.assertEqual(nums, list(range(1, len(nums) + 1)))

    def test_the_joiner_has_an_inventory_host_and_a_door_entry(self):
        self.assertRegex(self.s, r"\[zagros_b_hosts\]\n\s*mgmt-zagros-b-01 ansible_host=")
        self.assertRegex(self.s, r"name: mgmt-zagros-b-01, .*group: zagros_door_hosts, gv_group: zagros_b_hosts")

    def test_each_site_names_its_publisher_host(self):
        # GB-441: two sites sharing a signal_uri default to one publisher host.
        self.assertIn("spock_mesh_publisher_host", self.s)
        self.assertIn("GB-441", self.s)


    def test_the_joiner_mesh_address_starts_as_the_placeholder(self):
        # join-readiness GB-503 checks a declared mesh_ip_a against the router
        # leaf; join-node records the real address in phase 8.
        self.assertIn('"TBD_<JOINER>_MESH_IP_A"', self.s)
        self.assertNotIn("set both to the joiner's machine address", self.s)

    def test_the_joiner_fabric_health_reads_a_static_identity(self):
        self.assertIn('fabric_health_identity_source: "static"', self.s)
        self.assertIn("GB-509", self.s)

    def test_a_lan_founder_is_enrolled_on_its_mesh_before_the_run(self):
        self.assertRegex(self.s, r"standup <goatnet> --site <founder-site> --from 12 --to 12")


if __name__ == "__main__":
    unittest.main()
