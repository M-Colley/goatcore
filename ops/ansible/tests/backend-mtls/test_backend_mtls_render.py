#!/usr/bin/env python3
"""Front door to goat-id-console over mutual TLS: what the templates render.

ADR 1302 decision 2; validated-encryption-every-hop.md section 1 row 7. Two
switches decide the hop: traefik_backend_mtls (Traefik takes its SVID from the
SPIRE Workload API) and id_admin_console_frontdoor_tls_enabled (the console's
front-door listener). With both on, the onboard route dials the console over a
SPIFFE serversTransport; with either off it stays on :8080.

Run: python3 ops/ansible/tests/backend-mtls/test_backend_mtls_render.py
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ANSIBLE = Path(__file__).resolve().parents[2]
DYNAMIC = ANSIBLE / "templates/traefik-acme/mgmt-dynamic.yml.j2"
COMPOSE = ANSIBLE / "templates/traefik-acme/docker-compose.acme.yml.j2"
CONSOLE_ENV = ANSIBLE / "roles/id-admin-console/templates/id-admin-console.env.j2"
CONSOLE_DEFAULTS = ANSIBLE / "roles/id-admin-console/defaults/main.yml"
CONSOLE_TASKS = ANSIBLE / "roles/id-admin-console/tasks/main.yml"
SPIRE_DEFAULTS = ANSIBLE / "roles/spire/defaults/main.yml"

SITE_VARS = {
    "site_id": "zagros-b",
    "site_dns_zone": "zagros.example.org",
    "public_mgmt_fqdn": "mgmt.zagros.example.org",
    "tls_root": "/etc/traefik/tls",
    "id_admin_console_enabled": True,
    "spire_trust_domain": "zagros-b.zagros.example.org",
    "le_dir": "/opt/mgmt-host/letsencrypt",
    "dynamic_dir": "/etc/traefik/dynamic",
    "acme_email": "acme@example.org",
}
TD = "spiffe://zagros-b.zagros.example.org"


def render(template, extra, vars_files=()):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        play = Path(tmp) / "render.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False, "connection": "local",
            "vars_files": [str(v) for v in vars_files],
            "vars": SITE_VARS,
            "tasks": [{"ansible.builtin.copy": {
                "content": "{{ lookup('ansible.builtin.template', '%s') }}" % template,
                "dest": str(out), "mode": "0644"}}],
        }]))
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False",
                   ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
        # The switches go in as extra vars: a role defaults file in vars_files
        # would outrank play vars.
        extra_vars = Path(tmp) / "extra.json"
        extra_vars.write_text(json.dumps(extra))
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", "-e", "@%s" % extra_vars, str(play)],
                           capture_output=True, text=True, env=env, cwd=ANSIBLE)
        if p.returncode != 0:
            raise AssertionError(p.stdout + p.stderr)
        return out.read_text()


def switches(traefik, console):
    return {"traefik_backend_mtls": traefik, "id_admin_console_frontdoor_tls_enabled": console}


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class OnboardRoute(unittest.TestCase):
    def dynamic(self, traefik, console):
        return yaml.safe_load(render(DYNAMIC, switches(traefik, console)))["http"]

    def test_both_switches_on_dial_the_console_over_spiffe_mtls(self):
        http = self.dynamic(True, True)
        lb = http["services"]["id-admin-console-onboard"]["loadBalancer"]
        self.assertEqual(lb["servers"], [{"url": "https://goat-id-console:8443"}])
        self.assertEqual(lb["serversTransport"], "spiffe-goat-id-console")
        self.assertEqual(http["serversTransports"]["spiffe-goat-id-console"],
                         {"spiffe": {"ids": [TD + "/goat-id-console"]}})

    def test_either_switch_off_keeps_the_plain_route(self):
        for traefik, console in ((False, False), (True, False), (False, True)):
            with self.subTest(traefik=traefik, console=console):
                http = self.dynamic(traefik, console)
                lb = http["services"]["id-admin-console-onboard"]["loadBalancer"]
                self.assertEqual(lb["servers"], [{"url": "http://goat-id-console:8080"}])
                self.assertNotIn("serversTransport", lb)
                self.assertNotIn("serversTransports", http)

    def test_the_admin_route_is_unchanged(self):
        lb = self.dynamic(True, True)["services"]["id-admin-console"]["loadBalancer"]
        self.assertEqual(lb["servers"], [{"url": "http://oauth2-proxy-id-console:4180"}])


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class TraefikOverlay(unittest.TestCase):
    def traefik(self, on):
        return yaml.safe_load(render(COMPOSE, {"traefik_backend_mtls": on}))["services"]["traefik"]

    def test_on_mounts_the_workload_socket_and_sets_the_spiffe_address(self):
        svc = self.traefik(True)
        self.assertIn("--spiffe.workloadAPIAddr=unix:///run/spire/sockets/agent.sock", svc["command"])
        self.assertIn("/run/spire/sockets:/run/spire/sockets:ro", svc["volumes"])

    def test_off_renders_neither(self):
        svc = self.traefik(False)
        self.assertFalse([c for c in svc["command"] if c.startswith("--spiffe")])
        self.assertFalse([v for v in svc["volumes"] if "spire" in v])


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class ConsoleEnv(unittest.TestCase):
    def env(self, frontdoor):
        text = render(CONSOLE_ENV, {"id_admin_console_mtls_onboard_enabled": True,
                                    "id_admin_console_frontdoor_tls_enabled": frontdoor,
                                    "id_admin_console_store": "postgres",
                                    "id_admin_console_onboard_db_dsn": "postgres://onboard@db/onboard",
                                    "id_admin_console_org_db_dsn": "postgres://org@db/org"},
                      vars_files=[CONSOLE_DEFAULTS])
        return dict(line.split("=", 1) for line in text.splitlines()
                    if line and not line.startswith("#") and "=" in line)

    def test_on_admits_only_traefik(self):
        env = self.env(True)
        self.assertEqual(env["FRONTDOOR_TLS_ENABLED"], "true")
        self.assertEqual(env["FRONTDOOR_TLS_ADDR"], ":8443")
        self.assertEqual(env["FRONTDOOR_TLS_ALLOWED_CLIENT_IDS"], TD + "/traefik")

    def test_off_is_explicit_and_carries_no_listener_settings(self):
        env = self.env(False)
        self.assertEqual(env["FRONTDOOR_TLS_ENABLED"], "false")
        self.assertNotIn("FRONTDOOR_TLS_ADDR", env)
        self.assertNotIn("FRONTDOOR_TLS_ALLOWED_CLIENT_IDS", env)


class Declarations(unittest.TestCase):
    def test_spire_issues_traefik_its_svid_by_its_compose_service(self):
        entries = yaml.safe_load(SPIRE_DEFAULTS.read_text())["spire_registration_entries"]
        traefik = [e for e in entries if e["spiffe_id"] == "traefik"]
        self.assertEqual(len(traefik), 1)
        self.assertEqual(traefik[0]["selector"], "docker:label:com.docker.compose.service:traefik")

    def test_console_role_refuses_the_listener_without_its_svid_wiring(self):
        tasks = yaml.safe_load(CONSOLE_TASKS.read_text())
        guard = [t for t in tasks if "id_admin_console_frontdoor_tls_enabled" in str(t.get("ansible.builtin.assert", ""))]
        self.assertEqual(len(guard), 1)
        self.assertIn("id_admin_console_mtls_onboard_enabled", str(guard[0]["ansible.builtin.assert"]["that"]))

    def test_switches_default_off(self):
        self.assertIs(yaml.safe_load(CONSOLE_DEFAULTS.read_text())["id_admin_console_frontdoor_tls_enabled"], False)


if __name__ == "__main__":
    unittest.main()
