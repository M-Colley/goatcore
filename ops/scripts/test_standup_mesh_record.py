#!/usr/bin/env python3
"""Tests for standup-mesh-record.py (standup phase 8, second step).

Run: python3 ops/scripts/test_standup_mesh_record.py
"""
import importlib.util
import json
import stat
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("smr", HERE / "standup-mesh-record.py")
smr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smr)

GV = """site_id: demo
site_enrollment_dns: "netbird.demo.example"
mesh_ip_a: "100.127.0.41"   # old
"""
INV = """[other_hosts]
mgmt-demo-01 ansible_host=10.0.0.9

[demo_hosts]
mgmt-demo-01 ansible_host=TBD_DEMO_A_MESH_IP ansible_connection=ssh
"""
MANIFEST = """site_id: demo
out_dir: {out}
leaves:
  - name: router
    cn: goat-zenoh-router
    sans:
      - goat-zenoh-router
      - 100.127.0.41        # mesh IP
      - TBD_DEMO_MESH_IP_B
      - 127.0.0.1
  - name: portal
    sans:
      - 100.127.0.41
"""
MINT = """#!/bin/sh
# stands in for mint-site-certs.sh: records its arguments, writes the pair
echo "$@" > "{log}"
touch "{out}/router-cert.pem" "{out}/router-key.pem"
"""


class Pure(unittest.TestCase):
    def test_set_gv_replaces_then_appends(self):
        t, prev = smr.set_gv(GV, "mesh_ip_a", "100.127.0.50", "n")
        self.assertEqual(prev, "100.127.0.41")
        self.assertIn('mesh_ip_a: "100.127.0.50"   # n', t)
        self.assertNotIn("100.127.0.41", t)
        t, prev = smr.set_gv(t, "mesh_ip_b", "100.127.0.54", "n")
        self.assertEqual(prev, "")
        self.assertTrue(t.endswith('mesh_ip_b: "100.127.0.54"   # n\n'))

    def test_inventory_only_touches_the_site_section(self):
        t, st = smr.set_mesh_inventory(INV, "demo_hosts", "mgmt-demo-01", "100.127.0.50")
        self.assertEqual(st, "set")
        self.assertIn("mgmt-demo-01 ansible_host=10.0.0.9", t)
        self.assertIn("mgmt-demo-01 ansible_host=100.127.0.50 ansible_connection=ssh", t)
        self.assertEqual(smr.set_mesh_inventory(t, "demo_hosts", "mgmt-demo-01", "100.127.0.50")[1], "same")
        self.assertEqual(smr.set_mesh_inventory(t, "demo_hosts", "mgmt-demo-02", "100.127.0.51")[1], "absent")

    def test_only_the_router_leaf_moves(self):
        t, n = smr.replace_router_sans(MANIFEST, {"100.127.0.41": "100.127.0.50", "": "100.127.0.63"})
        self.assertEqual(n, 1)
        self.assertIn("      - 100.127.0.50        # mesh IP", t)
        self.assertIn("  - name: portal\n    sans:\n      - 100.127.0.41", t)


class Site(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = Path(self.tmp.name)
        self.repo, self.out = r / "repo", r / "leaves"
        self.out.mkdir()
        (self.repo / "ops/ansible/group_vars/demo_hosts").mkdir(parents=True)
        (self.repo / "ops/ansible/inventory").mkdir(parents=True)
        (self.repo / "ops/enrollment/manifests").mkdir(parents=True)
        (self.repo / "ops/scripts").mkdir(parents=True)
        (self.repo / "ops/ansible/group_vars/demo_hosts/vars.yml").write_text(GV)
        (self.repo / "ops/ansible/inventory/mgmt-hosts-mesh.ini").write_text(INV)
        (self.repo / "ops/enrollment/manifests/demo-certs.yaml").write_text(MANIFEST.format(out=self.out))
        self.log = r / "mint.log"
        mint = self.repo / "ops/scripts/mint-site-certs.sh"
        mint.write_text(MINT.format(log=self.log, out=self.out))
        mint.chmod(mint.stat().st_mode | stat.S_IEXEC)
        self.ips = r / "ips.json"
        self.ips.write_text(json.dumps({"mgmt-demo-01": "100.127.0.50", "mgmt-demo-02": "100.127.0.51"}))
        smr.site_hosts = lambda repo, group: ["mgmt-demo-01", "mgmt-demo-02"]

    def tearDown(self):
        self.tmp.cleanup()

    def run_it(self, *extra):
        return smr.main(["demo", "--ips", str(self.ips), "--repo", str(self.repo), *extra])


class Run(Site):

    def test_records_everything_and_remints_once(self):
        self.assertEqual(self.run_it(), 0)
        gv = (self.repo / "ops/ansible/group_vars/demo_hosts/vars.yml").read_text()
        self.assertIn('mesh_ip_a: "100.127.0.50"', gv)
        self.assertIn('mesh_ip_b: "100.127.0.51"', gv)
        self.assertIn("ansible_host=100.127.0.50", (self.repo / "ops/ansible/inventory/mgmt-hosts-mesh.ini").read_text())
        self.assertIn("- 100.127.0.50        # mesh IP", (self.repo / "ops/enrollment/manifests/demo-certs.yaml").read_text())
        self.assertEqual(self.log.read_text().split(), ["demo", "--only", "router"])
        self.log.unlink()
        self.assertEqual(self.run_it(), 0)
        self.assertFalse(self.log.exists(), "a second run with the same IPs mints nothing")

    def test_the_obs_group_gets_the_core_addresses_where_it_has_a_vars_file(self):
        obs = self.repo / "ops/ansible/group_vars/demo_obs_hosts"
        self.assertEqual(self.run_it(), 0)
        self.assertFalse(obs.exists(), "nothing is made for a site with no obs group")
        obs.mkdir()
        (obs / "vars.yml").write_text("site_id: demo\ncore_mesh_ip_a: TBD_CORE_A_MESH_IP\n")
        self.assertEqual(self.run_it(), 0)
        text = (obs / "vars.yml").read_text()
        self.assertIn('core_mesh_ip_a: "100.127.0.50"', text)
        self.assertIn('core_mesh_ip_b: "100.127.0.51"', text)
        self.assertNotIn("TBD_CORE_A_MESH_IP", text)

    def test_a_non_mesh_address_is_refused(self):
        self.ips.write_text(json.dumps({"mgmt-demo-01": "192.168.1.5"}))
        self.assertEqual(self.run_it(), 1)

    def test_an_ip_file_naming_no_site_host_is_refused(self):
        self.ips.write_text(json.dumps({"elsewhere-01": "100.127.0.50"}))
        self.assertEqual(self.run_it(), 1)

    def test_no_mint_leaves_the_certificate(self):
        self.assertEqual(self.run_it("--no-mint"), 0)
        self.assertFalse(self.log.exists())

    def test_a_second_node_joining_keeps_the_first_hosts_address(self):
        # join-node records only the node it enrolled: the second host of the
        # pair takes mesh_ip_b, and mesh_ip_a stays the first host's.
        self.ips.write_text(json.dumps({"mgmt-demo-02": "100.127.0.51"}))
        self.assertEqual(self.run_it("--no-mint"), 0)
        gv = (self.repo / "ops/ansible/group_vars/demo_hosts/vars.yml").read_text()
        self.assertIn('mesh_ip_a: "100.127.0.41"', gv)
        self.assertIn('mesh_ip_b: "100.127.0.51"', gv)

    def test_a_node_of_another_class_sets_only_its_inventory_line(self):
        (self.repo / "ops/ansible/inventory/mgmt-hosts-mesh.ini").write_text(INV + "\n[demo_obs_hosts]\nobs-demo-01 ansible_host=TBD_DEMO_OBS_MESH_IP\n")
        smr.site_hosts = lambda repo, group: ["obs-demo-01"] if group == "demo_obs_hosts" else ["mgmt-demo-01", "mgmt-demo-02"]
        self.ips.write_text(json.dumps({"obs-demo-01": "100.127.0.60"}))
        self.assertEqual(self.run_it("--group", "demo_obs_hosts"), 0)
        self.assertEqual((self.repo / "ops/ansible/group_vars/demo_hosts/vars.yml").read_text(), GV)
        self.assertIn("obs-demo-01 ansible_host=100.127.0.60", (self.repo / "ops/ansible/inventory/mgmt-hosts-mesh.ini").read_text())
        self.assertFalse(self.log.exists(), "nothing is minted for another class")

    def test_a_node_of_another_class_fills_the_mesh_ip_its_group_declares(self):
        # An obs group is scaffolded with mesh_ip_a: TBD_<SITE>_OBS_MESH_IP_A;
        # join-node phase 12 refuses any TBD_ value left in the node's group,
        # so phase 10 records it there. A key the group does not declare is not added.
        obs = self.repo / "ops/ansible/group_vars/demo_obs_hosts"
        obs.mkdir()
        (obs / "vars.yml").write_text("site_id: demo\nmesh_ip_a: TBD_DEMO_OBS_MESH_IP_A   # this host's wt0\ncore_mesh_ip_a: \"100.127.0.41\"\n")
        smr.site_hosts = lambda repo, group: ["obs-demo-01"] if group == "demo_obs_hosts" else ["mgmt-demo-01", "mgmt-demo-02"]
        self.ips.write_text(json.dumps({"obs-demo-01": "100.127.0.60"}))
        self.assertEqual(self.run_it("--group", "demo_obs_hosts", "--add-missing", "--no-mint"), 0)
        text = (obs / "vars.yml").read_text()
        self.assertIn('mesh_ip_a: "100.127.0.60"', text)
        self.assertNotIn("TBD_", text)
        self.assertNotIn("mesh_ip_b", text)
        self.assertIn('core_mesh_ip_a: "100.127.0.41"', text)
        self.assertEqual((self.repo / "ops/ansible/group_vars/demo_hosts/vars.yml").read_text(), GV)
        # A second run changes nothing; a group that declares no mesh_ip_a gains none.
        self.assertEqual(self.run_it("--group", "demo_obs_hosts", "--add-missing", "--no-mint"), 0)
        self.assertEqual((obs / "vars.yml").read_text(), text)
        bg = self.repo / "ops/ansible/group_vars/demo_breakglass_hosts"
        bg.mkdir()
        (bg / "vars.yml").write_text("site_id: demo\n")
        smr.site_hosts = lambda repo, group: ["bg-demo-1"]
        self.ips.write_text(json.dumps({"bg-demo-1": "100.127.0.70"}))
        self.assertEqual(self.run_it("--group", "demo_breakglass_hosts", "--add-missing", "--no-mint"), 0)
        self.assertEqual((bg / "vars.yml").read_text(), "site_id: demo\n")

    def test_a_node_with_no_mesh_line_gains_one_only_when_asked(self):
        # join-node reaches the node at its mesh address from phase 12, so it
        # asks for the line; without --add-missing nothing is added, as before.
        inv = self.repo / "ops/ansible/inventory/mgmt-hosts-mesh.ini"
        inv.write_text(INV)
        smr.site_hosts = lambda repo, group: ["bg-demo-1"] if group == "demo_breakglass_hosts" else ["mgmt-demo-01", "mgmt-demo-02"]
        self.ips.write_text(json.dumps({"bg-demo-1": "100.127.0.70"}))
        self.assertEqual(self.run_it("--group", "demo_breakglass_hosts", "--no-mint"), 0)
        self.assertEqual(inv.read_text(), INV)
        self.assertEqual(self.run_it("--group", "demo_breakglass_hosts", "--add-missing", "--no-mint"), 0)
        text = inv.read_text()
        self.assertTrue(text.startswith(INV), text)
        self.assertIn("[demo_breakglass_hosts]\nbg-demo-1 ansible_host=100.127.0.70\n", text)
        # A second run finds the line and changes nothing.
        self.assertEqual(self.run_it("--group", "demo_breakglass_hosts", "--add-missing", "--no-mint"), 0)
        self.assertEqual(inv.read_text(), text)
        # With no mesh inventory at all, it is made.
        inv.unlink()
        self.assertEqual(self.run_it("--group", "demo_breakglass_hosts", "--add-missing", "--no-mint"), 0)
        self.assertEqual(inv.read_text(), "[demo_breakglass_hosts]\nbg-demo-1 ansible_host=100.127.0.70\n")

    def test_a_missing_line_goes_at_the_end_of_its_groups_section(self):
        text = "[a_hosts]\nx ansible_host=100.127.0.1\n\n[b_hosts]\ny ansible_host=100.127.0.2\n\n[c_hosts]\nz\n"
        out = smr.add_mesh_line(text, "b_hosts", "w", "100.127.0.3")
        self.assertEqual(out, "[a_hosts]\nx ansible_host=100.127.0.1\n\n[b_hosts]\ny ansible_host=100.127.0.2\nw ansible_host=100.127.0.3\n\n[c_hosts]\nz\n")
        self.assertEqual(smr.add_mesh_line("[a_hosts]\nx", "b_hosts", "w", "100.127.0.3"), "[a_hosts]\nx\n\n[b_hosts]\nw ansible_host=100.127.0.3\n")
        self.assertEqual(smr.add_mesh_line("", "b_hosts", "w", "100.127.0.3"), "[b_hosts]\nw ansible_host=100.127.0.3\n")

    def test_no_mint_with_no_manifest_is_not_a_refusal(self):
        (self.repo / "ops/enrollment/manifests/demo-certs.yaml").unlink()
        self.assertEqual(self.run_it("--no-mint"), 0)
        self.assertEqual(self.run_it(), 1)


DOORS = """# How a laptop reaches each goatnet.
doors:
  alpha:
    type: ssm
    instance: i-0abc
    region: eu-central-1
    port: 12250
    user: ops
    mgmt:
      - {name: mgmt-alpha-01, mesh_ip: 100.127.0.1, group: alpha_door_hosts, gv_group: alpha_hosts, landed: true}
      - {name: mgmt-alpha-02, mesh_ip: 100.127.0.2, group: alpha_door_hosts, gv_group: alpha_hosts}
  other:
    type: direct
    host: 192.0.2.7
    user: ops
    mgmt:
      - {name: mgmt-other-01, router_role: A, group: other_door_hosts, gv_group: other_hosts, landed: true}
"""


class DoorRegistry(Site):
    """The door registry (inventory/doors.yaml) carries each management host's
    mesh address too; the standup's first phase renders the door inventories
    from it, so the step records the address there as well."""

    def setUp(self):
        super().setUp()
        self.doors = self.repo / "ops/ansible/inventory/doors.yaml"

    def test_a_listed_host_gets_its_new_address_and_nothing_else_changes(self):
        self.doors.write_text(DOORS.replace("alpha", "demo"))
        smr.site_hosts = lambda repo, group: ["mgmt-demo-01", "mgmt-demo-02"]
        self.ips.write_text(json.dumps({"mgmt-demo-02": "100.127.0.51"}))
        self.assertEqual(self.run_it("--no-mint"), 0)
        want = DOORS.replace("alpha", "demo").replace("mgmt-demo-02, mesh_ip: 100.127.0.2,", "mgmt-demo-02, mesh_ip: 100.127.0.51,")
        self.assertEqual(self.doors.read_text(), want)
        self.assertEqual(self.run_it("--no-mint"), 0)
        self.assertEqual(self.doors.read_text(), want, "a second run changes nothing")

    def test_a_joiners_node_is_listed_under_its_founders_door(self):
        self.doors.write_text(DOORS)
        gv = self.repo / "ops/ansible/group_vars/demo_hosts/vars.yml"
        gv.write_text(GV + "goatnet_founder: false\njoin_founder_site: alpha\n")
        self.ips.write_text(json.dumps({"mgmt-demo-01": "100.127.0.50"}))
        self.assertEqual(self.run_it("--add-missing", "--no-mint"), 0)
        text = self.doors.read_text()
        line = "      - {name: mgmt-demo-01, mesh_ip: 100.127.0.50, group: alpha_door_hosts, gv_group: demo_hosts}\n"
        self.assertEqual(text, DOORS.replace("  other:\n", line + "  other:\n"))
        # The door generator now finds the joiner's door (it had none before).
        spec = importlib.util.spec_from_file_location("gdi", HERE / "generate-door-inventory.py")
        gdi = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gdi)
        door = gdi._resolve_door("demo", gdi._load_registry(text))
        self.assertIsNotNone(door)
        self.assertIn("mgmt-demo-01", [h["name"] for h in door["mgmt"]])
        # Re-enrolment moves the address; the line stays one line.
        self.ips.write_text(json.dumps({"mgmt-demo-01": "100.127.0.52"}))
        self.assertEqual(self.run_it("--add-missing", "--no-mint"), 0)
        self.assertEqual(self.doors.read_text(), text.replace("100.127.0.50", "100.127.0.52"))

    def test_a_host_is_added_to_a_door_only_when_asked(self):
        self.doors.write_text(DOORS)
        gv = self.repo / "ops/ansible/group_vars/demo_hosts/vars.yml"
        gv.write_text(GV + "join_founder_site: alpha\n")
        self.assertEqual(self.run_it("--no-mint"), 0)
        self.assertEqual(self.doors.read_text(), DOORS)

    def test_no_registry_or_no_door_changes_nothing_and_is_not_a_refusal(self):
        self.assertEqual(self.run_it("--add-missing", "--no-mint"), 0)
        self.assertFalse(self.doors.exists(), "no registry is made")
        self.doors.write_text(DOORS)
        self.assertEqual(self.run_it("--add-missing", "--no-mint"), 0)
        self.assertEqual(self.doors.read_text(), DOORS, "a site with no door and no founder's door is left alone")


if __name__ == "__main__":
    unittest.main(verbosity=1)
