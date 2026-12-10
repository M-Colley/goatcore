"""The SPIRE bundle seam between goat-peering-spire and roles/spire.

The partner fetches our trust bundle through two forwards: theirs, then our edge's
inbound forward (goat-peering-spire, phase 13), which carries the fetch to our SPIRE
server's host. roles/spire publishes the server's bundle endpoint (container port
spire_federation_bundle_endpoint_port) on the host at
spire_federation_bundle_host_bind:spire_federation_bundle_host_port. The inbound forward
must target that host port; a forward to any other port reaches no SPIRE server, and the
partner's fetch ends in EOF.

These tests render both roles' defaults and templates with the values a founder site
sets (founder.sh: publish the endpoint, bind it on mesh_ip_a) and check that the inbound
forward's target is one of the addresses spire-server publishes its bundle endpoint on.
"""
import re
import unittest
from pathlib import Path

import jinja2
import yaml

REPO = Path(__file__).resolve().parents[1]
ROLES = REPO / "ops/ansible/roles"
PEERING = ROLES / "goat-peering-spire"
SPIRE = ROLES / "spire"
CORE = "10.88.0.2"


def env():
    e = jinja2.Environment(undefined=jinja2.StrictUndefined)
    e.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")
    return e


def resolve(values):
    """Render values that reference other values, as Ansible does when they are read."""
    e = env()
    v = dict(values)
    for _ in range(6):
        for k, val in list(v.items()):
            if isinstance(val, str) and "{{" in val:
                try:
                    v[k] = e.from_string(val).render(**v)
                except jinja2.TemplateError:
                    pass
    return v


def defaults(role):
    return yaml.safe_load((role / "defaults/main.yml").read_text()) or {}


def founder_site(**extra):
    """Both roles' defaults with what a founder site sets: the edge is the core host."""
    v = {**defaults(SPIRE), **defaults(PEERING)}
    v.update(ansible_managed="Ansible managed", spire_federation_enabled=True,
             spire_federation_publish_bundle_endpoint=True,
             spire_federation_bundle_host_bind="{{ mesh_ip_a }}", mesh_ip_a=CORE,
             peering_spire_server_addr=CORE, peering_spire_partner_id="partner")
    v.update(extra)
    return resolve(v)


def inbound_target(v):
    tasks = (PEERING / "tasks/main.yml").read_text()
    m = re.search(r'name: "goat-peering-bundle-in-[^"]*\.service", target: "([^"]+)"', tasks)
    assert m, "goat-peering-spire tasks/main.yml has no inbound forward service target"
    return env().from_string(m.group(1)).render(**v).strip()


def published(v):
    """Every host address:port where spire-server publishes its bundle endpoint."""
    text = env().from_string((SPIRE / "templates/docker-compose.spire-bundle.yml.j2").read_text()).render(**v)
    svc = (yaml.safe_load(text).get("services") or {}).get("spire-server") or {}
    out = []
    for p in svc.get("ports") or []:
        host, hport, cport = str(p).rsplit(":", 2)
        if cport.split("/")[0] == str(v["spire_federation_bundle_endpoint_port"]):
            out.append(f"{host.strip()}:{hport.strip()}")
    return out


class SpireBundleSeam(unittest.TestCase):
    def test_the_inbound_forward_targets_the_published_bundle_endpoint(self):
        v = founder_site()
        self.assertIn(inbound_target(v), published(v))

    def test_a_site_that_moves_the_bundle_host_port_moves_the_inbound_target(self):
        v = founder_site(spire_federation_bundle_host_port="9444")
        self.assertEqual(inbound_target(v), f"{CORE}:9444")
        self.assertIn(inbound_target(v), published(v))

    def test_without_roles_spire_in_the_play_the_default_is_roles_spires_port(self):
        # An edge host that does not run roles/spire reads goat-peering-spire's own
        # fallback, which must equal roles/spire's default host port.
        v = resolve({**defaults(PEERING), "peering_spire_server_addr": CORE})
        self.assertEqual(str(v["peering_spire_server_bundle_port"]),
                         str(defaults(SPIRE)["spire_federation_bundle_host_port"]))

    def test_the_link_bundle_port_is_not_the_server_port(self):
        # The link side (listen and outbound target) keeps peering_spire_bundle_port.
        v = founder_site()
        self.assertNotEqual(str(v["peering_spire_bundle_port"]), str(v["peering_spire_server_bundle_port"]))

    def test_every_reader_of_the_inbound_target_uses_the_server_bundle_port(self):
        # The forward unit, phase 13's values answer and its edge result must agree.
        for rel in ("tasks/main.yml", "tasks/values.yml", "tasks/edge-result.yml"):
            text = (PEERING / rel).read_text()
            self.assertNotRegex(text, r"peering_spire_server_addr\s*\}?\}?\s*(~\s*)?['\"]?:['\"]?\s*(~\s*)?\{?\{?\s*peering_spire_bundle_port",
                                f"{rel} sends the inbound forward to the link's bundle port")
            self.assertIn("peering_spire_server_bundle_port", text, rel)


if __name__ == "__main__":
    unittest.main()
