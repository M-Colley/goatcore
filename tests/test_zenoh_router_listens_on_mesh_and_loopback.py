#!/usr/bin/env python3
"""The goat-zenoh data router listens on its NetBird address and on loopback.

Every connection between a goatnet's machines travels inside a NetBird tunnel,
so the site LAN does not reach the router; LAN devices go through an octo-pod or
a tactical pod (docs/design/zenoh-data-fabric.md, "Zenoh inside NetBird"). The
one LAN address the role publishes on is goat_zenoh_listen_lan_host, which only a
LAN goatlite sets. This renders the role's docker-compose template from its
defaults and evaluates the role's pre-flight assert on the published address.

Run: python3 -m pytest tests/test_zenoh_router_listens_on_mesh_and_loopback.py
"""
import pathlib
import unittest

import jinja2
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/goat-zenoh"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
TASKS = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
COMPOSE = (ROLE / "templates/docker-compose.yml.j2").read_text()
ASSERT = next(t for t in TASKS if t.get("name", "").startswith(
    "Pre-flight | the data router listens on its NetBird address"))["ansible.builtin.assert"]["that"]

MESH = "100.127.0.9"
LAN = "192.0.2.50"
NOT_AN_ADDRESS = ("0.0.0.0", "::", "[::]", "*", "")


def env():
    e = jinja2.Environment(undefined=jinja2.ChainableUndefined)
    # The two Ansible filters the compose template uses.
    e.filters["bool"] = lambda v: str(v).lower() in ("true", "1", "yes", "on")
    e.filters["ternary"] = lambda c, a, b: a if c else b
    return e


def role_vars(facts=None, **overrides):
    """The role's defaults as Ansible resolves the ones this test reads."""
    v = dict(DEFAULTS)
    v["ansible_facts"] = facts if facts is not None else {"wt0": {"ipv4": {"address": MESH}}}
    v.update(overrides)
    for k in ("goat_zenoh_listen_host",):
        if isinstance(v[k], str) and "{{" in v[k]:
            v[k] = env().from_string(v[k]).render(**v)
    v["zenoh_stack"] = "zagros-zenoh"
    return v


def published(v):
    doc = yaml.safe_load(env().from_string(COMPOSE).render(**v))
    ports = doc["services"][f"{v['zenoh_stack']}-router"]["ports"]
    fabric = {str(v["goat_zenoh_listen_port"]), str(v["goat_zenoh_quic_port"])}
    out = set()
    for p in ports:
        host, port, _ = p.split(":", 2)
        if port in fabric:
            out.add(host)
    return out


def admitted(v):
    e = env()
    return all(e.compile_expression(x)(**v) for x in ASSERT)


class DefaultsPublishOnMeshAndLoopback(unittest.TestCase):
    def test_the_default_listen_host_is_the_mesh_interface_address(self):
        self.assertEqual(role_vars()["goat_zenoh_listen_host"], MESH)

    def test_the_fabric_port_is_published_on_mesh_and_loopback_only(self):
        self.assertEqual(published(role_vars()), {MESH, "127.0.0.1"})

    def test_quic_follows_the_same_addresses(self):
        v = role_vars(goat_zenoh_quic_enabled=True)
        self.assertEqual(published(v), {MESH, "127.0.0.1"})

    def test_the_override_names_another_mesh_address(self):
        v = role_vars(zenoh_listen_host_override="100.127.4.2")
        self.assertEqual(published(v), {"100.127.4.2", "127.0.0.1"})

    def test_loopback_can_be_left_out(self):
        self.assertEqual(published(role_vars(goat_zenoh_listen_loopback=False)), {MESH})

    def test_the_defaults_pass_the_pre_flight(self):
        self.assertTrue(admitted(role_vars()))


class OnlyNetBirdAddresses(unittest.TestCase):
    def test_every_rendering_from_the_defaults_listens_on_mesh_or_loopback_only(self):
        for quic in (False, True):
            for loop in (False, True):
                v = role_vars(goat_zenoh_quic_enabled=quic, goat_zenoh_listen_loopback=loop)
                self.assertFalse(published(v) & set(NOT_AN_ADDRESS), published(v))

    def test_a_host_with_no_mesh_address_is_refused(self):
        v = role_vars(facts={"eth0": {"ipv4": {"address": LAN}}})
        self.assertEqual(v["goat_zenoh_listen_host"], "")
        self.assertFalse(admitted(v))

    def test_a_listen_host_that_is_not_an_address_is_refused(self):
        for w in NOT_AN_ADDRESS:
            self.assertFalse(admitted(role_vars(zenoh_listen_host_override=w)), w)

    def test_a_lan_host_that_is_not_an_address_is_refused(self):
        for w in ("0.0.0.0", "::", "[::]", "*"):
            self.assertFalse(admitted(role_vars(goat_zenoh_listen_lan_host=w)), w)


class LanGoatliteAddsItsLanAddress(unittest.TestCase):
    def test_the_lan_host_is_published_beside_mesh_and_loopback(self):
        v = role_vars(goat_zenoh_listen_lan_host=LAN, goat_zenoh_quic_enabled=True)
        self.assertTrue(admitted(v))
        self.assertEqual(published(v), {MESH, "127.0.0.1", LAN})

    def test_before_a_mesh_address_exists_the_lan_address_is_published_once(self):
        v = role_vars(zenoh_listen_host_override=LAN, goat_zenoh_listen_lan_host=LAN)
        doc = yaml.safe_load(env().from_string(COMPOSE).render(**v))
        ports = doc["services"]["zagros-zenoh-router"]["ports"]
        self.assertEqual(sum(p.startswith(f"{LAN}:7447:") for p in ports), 1, ports)


if __name__ == "__main__":
    unittest.main()
