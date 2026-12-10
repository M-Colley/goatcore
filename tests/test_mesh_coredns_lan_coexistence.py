#!/usr/bin/env python3
"""Mesh CoreDNS beside a LAN name server on one host (roles/mesh-coredns, roles/lan-coredns).

A core node of a site on a LAN goatnet runs both: lan-coredns answers the site's LAN zone
on 127.0.0.1 and the LAN address, port lan_coredns_port, and forwards nothing; mesh-coredns
answers the mesh zone and forwards every other name (mesh_coredns_forwarders). On such a
site mesh_coredns_port is the LAN server's port (goatlite-render.py), so the two used to
bind 127.0.0.1 on one port: the second one crash-looped on "address already in use".

1. Where lan-coredns runs on mesh-coredns's port, mesh-coredns does not bind 127.0.0.1;
   anywhere else it still does.
2. The role refuses (GB-581) before it deploys when an address it would bind is one
   lan-coredns binds on the same port.
3. goat-coredns.yml, the mesh DNS replica's play, listens on 5353 whatever the site's
   group_vars say: the netbird daemon answers DNS on the mesh IP at port 53, and a LAN
   render's mesh_coredns_port (53, the founder's nameserver seed) would put mesh-dns there.
   GB-581 also refuses port 53 at the mesh IP where the netbird daemon runs.
4. The resolved drop-in names mesh-dns's own address, never 127.0.0.1. A DNS= in the
   global [Resolve] section is a server for every name, not only for Domains=~<zone>:
   pointed at 127.0.0.1 it reached the LAN server, which answers an outside name NXDOMAIN
   as final, and the host could not resolve a registry.

Run: python3 -m pytest tests/test_mesh_coredns_lan_coexistence.py -v
"""
import re
import unittest
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/mesh-coredns"
TEMPLATE = ROLE / "templates/Corefile.j2"
DEFAULTS = ROLE / "defaults/main.yml"
TASKS = ROLE / "tasks/main.yml"
CATALOG = ROOT / "ops/errors/catalog.d/GB-581.yaml"
PLAY = ROOT / "ops/ansible/goat-coredns.yml"


def env():
    e = jinja2.Environment(keep_trailing_newline=True, trim_blocks=True, undefined=jinja2.StrictUndefined)
    e.filters["regex_escape"] = re.escape
    e.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).strip().lower() in ("true", "yes", "1", "on")
    return e


def binds(**over):
    v = {"mesh_coredns_port": 53, "mesh_coredns_bind_ip": "100.127.0.3", "mesh_coredns_wg_cp0_bind_ip": "",
         "mesh_coredns_decoy_zone": "", "mesh_coredns_forwarders": ["1.1.1.1"]}
    v.update(over)
    text = env().from_string(TEMPLATE.read_text()).render(**v)
    lines = [l.split("#", 1)[0].strip() for l in text.splitlines()]
    return [l.split()[1:] for l in lines if l.startswith("bind ")]


def loopback(**hostvars):
    """mesh_coredns_bind_loopback as the role's defaults compute it for a host."""
    expr = yaml.safe_load(DEFAULTS.read_text())["mesh_coredns_bind_loopback"]
    v = {"mesh_coredns_port": 53}
    v.update(hostvars)
    e = env()
    e.undefined = jinja2.Undefined  # the role's default() filters handle an unset LAN variable
    return e.from_string(expr).render(**v).strip()


def tasks():
    return yaml.safe_load(TASKS.read_text())


class Loopback(unittest.TestCase):
    def test_the_corefile_binds_loopback_by_default_and_not_when_told(self):
        self.assertEqual(binds(), [["127.0.0.1", "100.127.0.3"]])
        self.assertEqual(binds(mesh_coredns_bind_loopback=True), [["127.0.0.1", "100.127.0.3"]])
        self.assertEqual(binds(mesh_coredns_bind_loopback=False), [["100.127.0.3"]])

    def test_loopback_is_left_to_a_lan_server_on_the_same_port_only(self):
        self.assertEqual(loopback(), "True", "no LAN server: mesh-dns keeps 127.0.0.1")
        self.assertEqual(loopback(lan_coredns_enabled=True, lan_coredns_port=53), "False")
        self.assertEqual(loopback(lan_coredns_enabled=True), "False", "lan_coredns_port defaults to 53")
        self.assertEqual(loopback(lan_coredns_enabled=True, lan_coredns_port=53, mesh_coredns_port=5353), "True")
        self.assertEqual(loopback(lan_coredns_enabled=False, lan_coredns_port=53), "True")


class Refusal(unittest.TestCase):
    def test_the_role_refuses_an_address_both_servers_would_bind_before_it_deploys(self):
        t = tasks()
        names = [x.get("name", "") for x in t]
        at = [i for i, x in enumerate(t) if "GB-581" in str(x.get("ansible.builtin.assert", {}).get("fail_msg", ""))]
        self.assertEqual(len(at), 1, "one assert refuses with GB-581")
        a = t[at[0]]["ansible.builtin.assert"]
        that = " ".join(a["that"]) if isinstance(a["that"], list) else a["that"]
        for var in ("lan_coredns_enabled", "lan_coredns_port", "mesh_coredns_port", "lan_coredns_bind_ip", "mesh_coredns_bind_loopback"):
            self.assertIn(var, that + str(t[at[0]].get("vars", {})), var)
        first_compose = min(i for i, n in enumerate(names) if "compose" in n.lower() or "corefile" in n.lower())
        self.assertLess(at[0], first_compose, "it refuses before the Corefile or the container is written")

    def test_gb_581_is_in_the_catalog(self):
        e = yaml.safe_load(CATALOG.read_text())
        self.assertEqual(e["code"], "GB-581")
        self.assertTrue(any(re.search(m, "mesh-coredns refuses (GB-581)") for m in e["matches"]))


class ReplicaPort(unittest.TestCase):
    def test_the_replica_play_listens_on_5353_over_the_sites_group_vars(self):
        play = yaml.safe_load(PLAY.read_text())[0]
        self.assertEqual(int(play["vars"]["mesh_coredns_port"]), 5353, "a play var, which a site's group_vars cannot override")

    def test_the_role_refuses_port_53_at_the_mesh_ip_where_netbird_runs(self):
        t = [x for x in tasks() if "GB-581" in str(x.get("ansible.builtin.assert", {}).get("fail_msg", ""))][0]
        text = str(t)
        self.assertIn("install_netbird_daemon", text)
        self.assertIn("netbird daemon", t["ansible.builtin.assert"]["fail_msg"])


class ResolvedDropIn(unittest.TestCase):
    def dropin(self):
        t = [x for x in tasks() if x.get("ansible.builtin.copy", {}).get("dest") == "/etc/systemd/resolved.conf.d/50-goat-mesh-zone.conf"]
        self.assertEqual(len(t), 1)
        return t[0]["ansible.builtin.copy"]["content"]

    def test_the_drop_in_names_mesh_dns_own_address_never_loopback(self):
        c = self.dropin()
        self.assertNotIn("127.0.0.1", c)
        self.assertIn("DNS={{ mesh_coredns_smoke_bind }}:{{ mesh_coredns_port }}", c)

    def test_the_drop_in_says_what_a_global_server_does(self):
        self.assertIn("every name", self.dropin())
        self.assertNotIn("Routes ONLY the mesh zone", self.dropin())


if __name__ == "__main__":
    unittest.main()
