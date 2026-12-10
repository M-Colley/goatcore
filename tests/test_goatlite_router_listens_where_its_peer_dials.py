#!/usr/bin/env python3
"""A LAN site's data router is reachable both where its goat contexts dial it
and where another site's router dials it.

On a LAN goatlite the goat contexts dial the router on `goatlite_host`
(ops/scripts/create-founder-identity.sh), while a peer site's router dials its
`mesh_ip_a` (docs/tutorials/02-first-federated-node.md, item 1). A joining site
starts from a copy of the founder's vars.yml, so it takes the founder's rule for
the router's published addresses: `zenoh_listen_host_override` (the mesh
address) and `goat_zenoh_listen_lan_host` (goatlite_host). Bound to
`goatlite_host` alone, the router refuses the founder's dial, and
`goat-xsite-roundtrip` fails.

Run: python3 -m pytest tests/test_goatlite_router_listens_where_its_peer_dials.py
"""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("goatlite_render", ROOT / "ops/scripts/goatlite-render.py")
render = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = render
spec.loader.exec_module(render)

LAN = "192.0.2.50"
MESH = "100.127.0.9"
PEER = ["tls/100.127.0.10:7447"]


def rendered_vars(internet=None):
    pub = tempfile.NamedTemporaryFile("w", suffix=".pub", delete=False)
    pub.write("placeholder\n")
    pub.close()
    lite = {"name": "fixture", "host": LAN, "ssh_user": "ubuntu",
            "admin": "admin@example.org", "ssh_pubkey": pub.name}
    if internet is not None:
        lite["internet"] = internet
    doc = {"schema": "goatbuilder/v1", "preset": "lite", "lite": lite}
    cfg = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False)
    yaml.safe_dump(doc, cfg)
    cfg.close()
    return yaml.safe_load(render.vars_yml(render.facts(render.load_config(Path(cfg.name), "fixture"))))


def published_addresses(gv, **hostvars):
    """The addresses zenoh-deploy.yml publishes the router's port on, for these vars."""
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    out = {env.from_string(gv["zenoh_listen_host_override"]).render(**hostvars)}
    lan = gv.get("goat_zenoh_listen_lan_host", "")
    if lan:
        out.add(env.from_string(lan).render(**hostvars))
    return out


class LanSite(unittest.TestCase):
    gv = rendered_vars()

    def test_a_router_with_no_mesh_address_yet_stays_on_the_lan_address(self):
        published = published_addresses(self.gv, goatlite_host=LAN, mesh_ip_a=LAN, goat_zenoh_connect_endpoints=[])
        self.assertEqual(published, {LAN})

    def test_a_router_that_peers_is_reached_on_its_mesh_address_and_its_lan_address(self):
        published = published_addresses(self.gv, goatlite_host=LAN, mesh_ip_a=MESH, goat_zenoh_connect_endpoints=PEER)
        self.assertEqual(published, {MESH, LAN})

    def test_it_publishes_only_its_mesh_and_lan_addresses(self):
        for mesh in (LAN, MESH):
            self.assertNotIn("0.0.0.0", published_addresses(self.gv, goatlite_host=LAN, mesh_ip_a=mesh,
                                                              goat_zenoh_connect_endpoints=PEER))


class InternetSite(unittest.TestCase):
    def test_an_internet_goatlite_keeps_its_mesh_address(self):
        gv = rendered_vars({"zone": "fixture.example.org"})
        self.assertEqual(gv["zenoh_listen_host_override"], "{{ mesh_ip_a }}")
        self.assertNotIn("goat_zenoh_listen_lan_host", gv)


if __name__ == "__main__":
    unittest.main()
