#!/usr/bin/env python3
"""Traefik to oauth2-proxy-surface over mutual TLS: what the role and Traefik render.

ADR 1302 decision 2; validated-encryption-every-hop.md section 1 row 7. With
oauth2_proxy_surface_listener_mtls on, the door serves a second listener on
4443 with the SPIFFE certificate its spiffe-helper sidecar fetches and admits
only the listed client IDs (Traefik's). The admit door (external-service.yml)
turns it on with the goatnet's admit_door_listener_mtls, and with
traefik_backend_mtls also on Traefik routes the admit door to 4443 through the
SPIFFE serversTransport spiffe-oauth2-proxy-ext-<name>.

Run: python3 ops/ansible/tests/oauth2-proxy-listener-mtls/test_listener_mtls_render.py
"""
import importlib.util
from pathlib import Path
import shutil
import unittest

import yaml

ANSIBLE = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


O2P = load("o2p_upstream_render", ANSIBLE / "tests/oauth2-proxy-upstream-mtls/test_upstream_mtls_render.py")
FRONT = load("backend_mtls_render", ANSIBLE / "tests/backend-mtls/test_backend_mtls_render.py")
TD = O2P.TD
TRAEFIK_TD = FRONT.TD

WIKI = {"name": "wiki", "door": "admit", "backend_url": "http://192.0.2.10:8080"}
BOARD = {"name": "board", "backend_url": "http://192.0.2.11:8080"}


def door(listener, upstream=False, **extra):
    return dict(O2P.DOOR, oauth2_proxy_surface_listener_mtls=listener,
                oauth2_proxy_surface_upstream_mtls=upstream, **extra)


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class DoorEnv(unittest.TestCase):
    def env(self, **kw):
        return O2P.env_lines(O2P.render(O2P.ENV, door(**kw)))

    def test_on_serves_4443_with_the_svid_and_admits_only_traefik(self):
        env = self.env(listener=True)
        self.assertEqual(env["OAUTH2_PROXY_HTTPS_ADDRESS"], "0.0.0.0:4443")
        self.assertEqual(env["OAUTH2_PROXY_TLS_CERT_FILE"], "/svid/svid.pem")
        self.assertEqual(env["OAUTH2_PROXY_TLS_KEY_FILE"], "/svid/svid-key.pem")
        self.assertEqual(env["OAUTH2_PROXY_TLS_CLIENT_CA_FILE"], "/svid/bundle.pem")
        self.assertEqual(env["OAUTH2_PROXY_TLS_CLIENT_SPIFFE_IDS"], "spiffe://%s/traefik" % TD)

    def test_on_keeps_the_plain_listener_by_default(self):
        self.assertEqual(self.env(listener=True)["OAUTH2_PROXY_HTTP_ADDRESS"], "0.0.0.0:4180")

    def test_plain_off_turns_4180_off(self):
        env = self.env(listener=True, oauth2_proxy_surface_listener_plain=False)
        self.assertEqual(env["OAUTH2_PROXY_HTTP_ADDRESS"], "-")

    def test_several_clients_are_one_comma_list(self):
        env = self.env(listener=True, oauth2_proxy_surface_listener_client_spiffe_ids=["traefik", "lan/traefik"])
        self.assertEqual(env["OAUTH2_PROXY_TLS_CLIENT_SPIFFE_IDS"],
                         "spiffe://%s/traefik,spiffe://%s/lan/traefik" % (TD, TD))

    def test_off_names_no_listener_tls_setting(self):
        env = self.env(listener=False)
        self.assertEqual(env["OAUTH2_PROXY_HTTP_ADDRESS"], "0.0.0.0:4180")
        self.assertEqual([k for k in env if k.startswith("OAUTH2_PROXY_TLS_") or k == "OAUTH2_PROXY_HTTPS_ADDRESS"], [])

    def test_upstream_and_listener_together_share_the_svid_files(self):
        env = self.env(listener=True, upstream=True)
        self.assertEqual(env["OAUTH2_PROXY_UPSTREAM_TLS_CERT_FILE"], env["OAUTH2_PROXY_TLS_CERT_FILE"])
        self.assertEqual(env["OAUTH2_PROXY_UPSTREAM_CA_FILE"], env["OAUTH2_PROXY_TLS_CLIENT_CA_FILE"])


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class DoorCompose(unittest.TestCase):
    def services(self, **kw):
        return yaml.safe_load(O2P.render(O2P.COMPOSE, door(**kw)))["services"]

    def test_listener_alone_runs_the_fips_build_with_its_helper_and_exposes_4443(self):
        services = self.services(listener=True)
        d = services["oauth2-proxy-ext-wiki"]
        self.assertEqual(d["image"], O2P.FIPS_IMAGE)
        self.assertEqual(d["expose"], ["4180", "4443"])
        self.assertIn("/opt/oauth2-proxy-svid/ext-wiki:/svid:ro", d["volumes"])
        self.assertIn("oauth2-proxy-ext-wiki-spiffe-helper", services)

    def test_plain_off_exposes_only_4443(self):
        d = self.services(listener=True, oauth2_proxy_surface_listener_plain=False)["oauth2-proxy-ext-wiki"]
        self.assertEqual(d["expose"], ["4443"])

    def test_both_off_is_the_upstream_image_on_4180_alone(self):
        services = self.services(listener=False)
        self.assertEqual(list(services), ["oauth2-proxy-ext-wiki"])
        self.assertEqual(services["oauth2-proxy-ext-wiki"]["expose"], ["4180"])
        self.assertTrue(services["oauth2-proxy-ext-wiki"]["image"].startswith("quay.io/oauth2-proxy/oauth2-proxy:"))


class RoleTasksAndPlay(unittest.TestCase):
    def setUp(self):
        self.tasks = yaml.safe_load(O2P.TASKS.read_text())

    def task(self, fragment):
        return next(t for t in self.tasks if fragment in t.get("name", ""))

    def test_defaults_are_off_traefik_and_plain_kept(self):
        d = yaml.safe_load(O2P.DEFAULTS.read_text())
        self.assertIs(d["oauth2_proxy_surface_listener_mtls"], False)
        self.assertEqual(d["oauth2_proxy_surface_listener_client_spiffe_ids"], ["traefik"])
        self.assertIs(d["oauth2_proxy_surface_listener_plain"], True)

    def test_the_svid_wiring_follows_either_switch(self):
        for fragment in ("SVID directory", "spiffe-helper config", "SPIRE entry for the door's sidecar",
                         "bring the spiffe-helper up first", "the door's certificate is on disk", "the trust domain"):
            with self.subTest(task=fragment):
                self.assertEqual(self.task(fragment)["when"], "_oauth2_proxy_surface_mtls | bool")

    def test_on_needs_its_clients_and_the_fips_build_by_digest(self):
        t = self.task("the mutual-TLS listener needs")
        self.assertEqual(t["when"], "oauth2_proxy_surface_listener_mtls | bool")
        that = t["ansible.builtin.assert"]["that"]
        self.assertTrue(any("listener_client_spiffe_ids" in c for c in that))
        self.assertTrue(any("@sha256:" in c for c in that))

    def test_plain_off_needs_the_listener(self):
        t = self.task("the plain listener goes only when")
        self.assertEqual(t["when"], "not (oauth2_proxy_surface_listener_plain | bool)")
        self.assertEqual(t["ansible.builtin.assert"]["that"], ["oauth2_proxy_surface_listener_mtls | bool"])

    def test_the_admit_door_reads_admit_door_listener_mtls(self):
        play = yaml.safe_load(O2P.PLAY.read_text())
        tasks = [t for p in play for t in p.get("tasks", [])]
        signin = next(t for t in tasks if t.get("name", "").startswith("The sign-in (oauth2-proxy-surface"))
        self.assertEqual(signin["vars"]["oauth2_proxy_surface_listener_mtls"],
                         "{{ admit_door_listener_mtls | default(false) | bool }}")
        gone = next(t for t in tasks if t.get("name", "") == "Remove the sign-in's SPIRE entry (absent)")
        self.assertIn("admit_door_listener_mtls", gone["when"])
        self.assertIn("door_admit_mtls", gone["when"])


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class TraefikRoute(unittest.TestCase):
    def http(self, traefik, listener):
        return yaml.safe_load(FRONT.render(FRONT.DYNAMIC, {
            "traefik_backend_mtls": traefik, "admit_door_listener_mtls": listener,
            "external_service_wiki": WIKI, "external_service_board": BOARD}))["http"]

    def test_both_switches_on_route_the_admit_door_to_4443_over_spiffe_mtls(self):
        http = self.http(True, True)
        lb = http["services"]["ext-wiki"]["loadBalancer"]
        self.assertEqual(lb["servers"], [{"url": "https://oauth2-proxy-ext-wiki:4443"}])
        self.assertEqual(lb["serversTransport"], "spiffe-oauth2-proxy-ext-wiki")
        self.assertEqual(http["serversTransports"]["spiffe-oauth2-proxy-ext-wiki"],
                         {"spiffe": {"ids": [TRAEFIK_TD + "/oauth2-proxy-ext-wiki"]}})

    def test_a_service_without_an_admit_door_is_unchanged(self):
        lb = self.http(True, True)["services"]["ext-board"]["loadBalancer"]
        self.assertEqual(lb["servers"], [{"url": "http://192.0.2.11:8080"}])
        self.assertNotIn("serversTransport", lb)

    def test_either_switch_off_keeps_the_plain_route(self):
        for traefik, listener in ((False, False), (True, False), (False, True)):
            with self.subTest(traefik=traefik, listener=listener):
                http = self.http(traefik, listener)
                lb = http["services"]["ext-wiki"]["loadBalancer"]
                self.assertEqual(lb["servers"], [{"url": "http://oauth2-proxy-ext-wiki:4180"}])
                self.assertNotIn("serversTransport", lb)
                self.assertNotIn("spiffe-oauth2-proxy-ext-wiki", http.get("serversTransports", {}))


if __name__ == "__main__":
    unittest.main()
