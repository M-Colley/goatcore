#!/usr/bin/env python3
"""The SPIRE mesh attestation path's conditions (c) and (d) (ADR 1164), in the
spire role.

(c) The server publishes the attestation port on the mesh address alone, never
    0.0.0.0, and only while spire_server_bind_on_mesh is set; with the switch
    off the next run publishes it on the declared LAN address or loopback. (The
    switch is checked against the address in tasks/server-bind.yml, whose cases
    are in test_spire_agent_only_site.py; that the NetBird rule is gone once the
    switch is off is checked live by spire-mesh-rule-check.py --absent, whose
    cases are in test_spire_mesh_rule_check.py.)
(d) Node attestation is no weaker on the mesh path than on the LAN path: the
    agent's configuration is the same on both but for the server's address, with
    the one join_token attestor; the token is minted on the CA holder only for a
    node holding no SVID, with SPIRE's default lifetime, and never logged.

Run: python3 -m pytest -q tests/test_spire_mesh_path_conditions.py
"""
import re
import unittest
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/spire"
COMPOSE = ROOT / "ops/compose/mgmt-host/docker-compose.spire.yml"
MESH, LAN = "100.127.0.4", "192.0.2.20"


def render(template, **v):
    env = Environment(loader=FileSystemLoader(str(ROLE / "templates")), undefined=StrictUndefined,
                      keep_trailing_newline=True)
    env.filters["bool"] = lambda x: x if isinstance(x, bool) else str(x).strip().lower() in ("true", "yes", "1", "on")
    base = {"ansible_managed": "managed", "spire_log_level": "INFO", "spire_trust_domain": "zagros-b.zagros.example.org"}
    base.update(v)
    return env.get_template(template).render(**base)


class MeshBind(unittest.TestCase):
    """(c)"""

    def bind_of(self, address, on_mesh):
        text = render("env.spire.j2", spire_db_password="x", spire_server_bind_address=address,
                      spire_server_bind_on_mesh=on_mesh, spire_server_host_port="8081")
        return re.search(r"^SPIRE_SERVER_BIND=(.*)$", text, re.M).group(1)

    def test_the_port_is_published_on_the_declared_address_alone(self):
        self.assertEqual(self.bind_of(MESH, True), MESH)
        # The switch turned off: the next run publishes on the LAN address or loopback.
        self.assertEqual(self.bind_of(LAN, False), LAN)
        self.assertEqual(self.bind_of("127.0.0.1", False), "127.0.0.1")

    def test_compose_publishes_on_that_address_never_every_interface(self):
        ports = [ln.strip() for ln in COMPOSE.read_text().splitlines() if ":8081" in ln and ln.strip().startswith("- ")]
        self.assertEqual(ports, ['- "${SPIRE_SERVER_BIND:-127.0.0.1}:${SPIRE_SERVER_HOST_PORT:-8081}:8081"'], ports)

    def test_server_bind_refuses_every_interface_and_a_switch_without_the_mesh_address(self):
        tasks = yaml.safe_load((ROLE / "tasks/server-bind.yml").read_text())
        that = " ".join(tasks[0]["ansible.builtin.assert"]["that"])
        self.assertIn("!= '0.0.0.0'", that)
        self.assertIn("spire_server_bind_on_mesh", that)
        self.assertIn("mesh_ip_a", that)


class SameAttestation(unittest.TestCase):
    """(d)"""

    def agent_conf(self, server_address):
        return render("agent.conf.j2", spire_agent_only=True, spire_agent_server_address=server_address,
                      spire_agent_server_port="8081", spire_agent_trust_bundle_path="/opt/spire/conf/bundle.pem")

    def test_the_agent_attests_the_same_way_on_both_paths(self):
        on_lan, on_mesh = self.agent_conf(LAN), self.agent_conf(MESH)
        self.assertEqual(on_lan.replace(LAN, "<server>"), on_mesh.replace(MESH, "<server>"))
        for conf in (on_lan, on_mesh):
            self.assertEqual(re.findall(r'NodeAttestor "([^"]+)"', conf), ["join_token"])
            self.assertIn('trust_bundle_path = "/opt/spire/conf/bundle.pem"', conf)
            self.assertNotRegex(conf, r"(?m)^\s*insecure_bootstrap\s*=")

    def test_the_join_token_is_one_time_minted_only_without_an_svid_and_never_logged(self):
        tasks = {t.get("name", ""): t for t in yaml.safe_load((ROLE / "tasks/agent-only.yml").read_text())}
        mint = tasks["spire agent-only | mint a join token on the CA holder"]
        cmd = mint["ansible.builtin.command"]["cmd"]
        self.assertIn("token generate", cmd)
        self.assertNotIn("-ttl", cmd)
        self.assertEqual(mint["delegate_to"], "{{ spire_ca_holder }}")
        self.assertIs(mint["no_log"], True)
        self.assertEqual(mint["when"], "not spire_agent_svid_remote.stat.exists")
        parse = tasks["spire agent-only | parse the token"]
        self.assertIs(parse["no_log"], True)
        self.assertEqual(parse["when"], "not spire_agent_svid_remote.stat.exists")
        env = tasks["spire agent-only | render the overlay env"]
        self.assertIs(env["no_log"], True)
        self.assertEqual(env["ansible.builtin.template"]["mode"], "0600")
        # Nothing in the role switches the path's attestor or the token's use.
        for f in ("agent-only.yml", "server-bind.yml", "agent-ca-holder.yml"):
            text = (ROLE / "tasks" / f).read_text()
            self.assertNotIn("-ttl", text, f)


if __name__ == "__main__":
    unittest.main()
