"""spire-agent-deploy.yml finds the agent's own site's SPIRE server when the caller names none.

goatbuilder deploy --component spire-agent runs the play with -e target=<group> alone;
join-node passes spire_agent_ca_holder and spire_agent_server_address itself. Each case
runs the play's own pre_tasks (all but the last, which makes a directory) on an inventory
of synthetic hosts on localhost and reads the values the role would get.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAY = ROOT / "ops/ansible/spire-agent-deploy.yml"

LOCAL = {"ansible_connection": "local", "ansible_python_interpreter": "auto_silent"}
# The server as the overlays write it (goatlite-render.py, ops/bootstrap/examples): a host of
# <site>_hosts with router_role A, and no spire_enabled anywhere in the inventory.
SERVER = {"site_id": "zagros", "router_role": "A", "spire_server_bind_address": "192.0.2.10",
          "spire_server_host_port": "8083"}


def inventory(site_groups, **hosts):
    """hosts by name; site_groups maps <site>_hosts to its member names."""
    children = {"zagros_network_jump_hosts": {"hosts": {"nj-1": None}}}
    for g, members in site_groups.items():
        children[g] = {"hosts": {m: None for m in members}}
    return {"all": {"hosts": {name: {**LOCAL, **v} for name, v in hosts.items()}, "children": children}}


class SpireAgentDeployDerivesTheServer(unittest.TestCase):
    def setUp(self):
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                self.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
            self.skipTest("ansible-playbook is required")

    def run_play(self, inv, extra=None):
        """(returncode, {holder, address, port}, output) for host nj-1."""
        play = yaml.safe_load(PLAY.read_text())[0]
        pre = play["pre_tasks"]
        self.assertEqual(pre[-1]["name"], "The compose directory the agent's overlay is written to")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "values.json"
            book = [{
                "hosts": "zagros_network_jump_hosts", "gather_facts": False,
                "vars": {**play.get("vars", {}), "spire_agent_ca_holder": "", "spire_agent_site_id": "",
                         "spire_agent_server_address": "", "spire_agent_server_port": 8081},
                "tasks": pre[:-1] + [{"ansible.builtin.copy": {"dest": str(out), "content": (
                    '{"holder": "{{ spire_agent_ca_holder }}", "address": "{{ spire_agent_server_address }}",'
                    ' "port": "{{ spire_agent_server_port }}"}')}}],
            }]
            (Path(d) / "play.yml").write_text(yaml.safe_dump(book))
            (Path(d) / "inv.yml").write_text(yaml.safe_dump(inv))
            argv = ["ansible-playbook", "-i", str(Path(d) / "inv.yml"), str(Path(d) / "play.yml")]
            for e in extra or []:
                argv += ["-e", e]
            r = subprocess.run(argv, capture_output=True, text=True)
            got = json.loads(out.read_text()) if out.exists() else {}
            return r.returncode, got, r.stdout + r.stderr

    def test_the_sites_router_role_a_host_its_address_and_host_port(self):
        rc, got, log = self.run_play(inventory(
            {"zagros_hosts": ["core-a", "core-b"], "beta_hosts": ["core-c"]},
            **{"nj-1": {"site_id": "zagros"}, "core-a": SERVER,
               "core-b": {**SERVER, "router_role": "B", "spire_server_bind_address": "192.0.2.11"},
               "core-c": {**SERVER, "site_id": "beta", "spire_server_bind_address": "192.0.2.20"}}))
        self.assertEqual(rc, 0, log)
        self.assertEqual(got, {"holder": "core-a", "address": "192.0.2.10", "port": "8083"})

    def test_a_site_of_one_host_with_no_router_role_is_its_server(self):
        one = {k: v for k, v in SERVER.items() if k != "router_role"}
        rc, got, log = self.run_play(inventory({"zagros_hosts": ["core-a"]}, **{"nj-1": {"site_id": "zagros"}, "core-a": one}))
        self.assertEqual(rc, 0, log)
        self.assertEqual(got["holder"], "core-a")

    def test_the_callers_values_are_kept(self):
        rc, got, log = self.run_play(inventory({"zagros_hosts": ["core-a"]}, **{"nj-1": {"site_id": "zagros"}, "core-a": SERVER}),
                                     ["spire_agent_ca_holder=core-a", "spire_agent_server_address=198.51.100.7",
                                      "spire_agent_server_port=9081"])
        self.assertEqual(rc, 0, log)
        self.assertEqual(got, {"holder": "core-a", "address": "198.51.100.7", "port": "9081"})

    def test_two_router_role_a_hosts_are_refused(self):
        rc, _, log = self.run_play(inventory({"zagros_hosts": ["core-a", "core-c"]},
                                             **{"nj-1": {"site_id": "zagros"}, "core-a": SERVER, "core-c": SERVER}))
        self.assertNotEqual(rc, 0)
        self.assertIn("GB-483", log)
        self.assertIn("core-a (router_role A), core-c (router_role A)", log)

    def test_a_site_with_no_host_is_refused(self):
        rc, _, log = self.run_play(inventory({"beta_hosts": ["core-b"]},
                                             **{"nj-1": {"site_id": "zagros"}, "core-b": {**SERVER, "site_id": "beta"}}))
        self.assertNotEqual(rc, 0)
        self.assertIn("zagros_hosts holds no host", log)

    def test_an_address_server_bind_refuses_is_refused(self):
        for bind in ("127.0.0.1", "0.0.0.0", "::1", "[::1]", "::", "localhost", "core-a.example.org", ""):
            with self.subTest(bind=bind):
                rc, _, log = self.run_play(inventory({"zagros_hosts": ["core-a"]}, **{
                    "nj-1": {"site_id": "zagros"}, "core-a": {**SERVER, "spire_server_bind_address": bind}}))
                self.assertNotEqual(rc, 0, log)
                self.assertIn("GB-490", log)

    def test_the_servers_mesh_address_needs_its_switch(self):
        site = {"zagros_hosts": ["core-a"]}
        on_mesh = {**SERVER, "spire_server_bind_address": "100.70.0.5", "mesh_ip_a": "100.70.0.5"}
        with self.subTest("NetBird mesh address, no switch: refused"):
            rc, _, log = self.run_play(inventory(site, **{"nj-1": {"site_id": "zagros"}, "core-a": on_mesh}))
            self.assertNotEqual(rc, 0, log)
            self.assertIn("GB-490", log)
        with self.subTest("NetBird mesh address with spire_server_bind_on_mesh: taken"):
            rc, got, log = self.run_play(inventory(site, **{"nj-1": {"site_id": "zagros"},
                                                            "core-a": {**on_mesh, "spire_server_bind_on_mesh": True}}))
            self.assertEqual(rc, 0, log)
            self.assertEqual(got, {"holder": "core-a", "address": "100.70.0.5", "port": "8083"})
        with self.subTest("the switch with another address: refused"):
            rc, _, log = self.run_play(inventory(site, **{"nj-1": {"site_id": "zagros"},
                                                          "core-a": {**SERVER, "mesh_ip_a": "100.70.0.5",
                                                                     "spire_server_bind_on_mesh": True}}))
            self.assertNotEqual(rc, 0, log)
            self.assertIn("GB-490", log)
        with self.subTest("a goatlite's mesh_ip_a is its LAN address: taken without the switch"):
            rc, got, log = self.run_play(inventory(site, **{"nj-1": {"site_id": "zagros"},
                                                            "core-a": {**SERVER, "spire_server_bind_address": "10.88.0.2",
                                                                       "mesh_ip_a": "10.88.0.2"}}))
            self.assertEqual(rc, 0, log)
            self.assertEqual(got["address"], "10.88.0.2")


if __name__ == "__main__":
    unittest.main()
