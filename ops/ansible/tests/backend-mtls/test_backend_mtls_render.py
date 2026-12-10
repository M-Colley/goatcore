#!/usr/bin/env python3
"""Front door to backends over mutual TLS: what the templates render.

ADR 1302 decision 2; validated-encryption-every-hop.md section 1 row 7. Two
switches decide each backend's hop: traefik_backend_mtls (Traefik takes its
SVID from the SPIRE Workload API) and the backend's own listener switch
(id_admin_console_frontdoor_tls_enabled for goat-id-console,
relay_metrics_ingest_frontdoor_tls_enabled for relay-metrics-ingest,
ory_backend_mtls for Kratos's and Hydra's public listeners). With both
on, the backend's service dials it over a SPIFFE serversTransport; with either
off it stays plain.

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
RELAY_DEFAULTS = ANSIBLE / "roles/relay-health/defaults/main.yml"
RELAY_TASKS = ANSIBLE / "roles/relay-health/tasks/main.yml"
RELAY_HELPER_CONF = ANSIBLE / "roles/relay-health/files/relay-metrics-ingest-spiffe-helper.conf"
RELAY_MTLS_OVERLAY = ANSIBLE / "roles/relay-health/templates/docker-compose.relay-health-mtls.yml.j2"
INGEST_OPENSSL_CNF = ANSIBLE.parent / "relay/health/relay-metrics-ingest-openssl.cnf"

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


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class IngestRoute(unittest.TestCase):
    def dynamic(self, traefik, ingest, console=False):
        return yaml.safe_load(render(DYNAMIC, {
            "traefik_backend_mtls": traefik, "relay_health_enabled": True,
            "relay_metrics_ingest_frontdoor_tls_enabled": ingest,
            "id_admin_console_frontdoor_tls_enabled": console}))["http"]

    def test_both_switches_on_dial_the_ingest_over_spiffe_mtls(self):
        http = self.dynamic(True, True)
        lb = http["services"]["relay-metrics-ingest"]["loadBalancer"]
        self.assertEqual(lb["servers"], [{"url": "https://relay-metrics-ingest:8443"}])
        self.assertEqual(lb["serversTransport"], "spiffe-relay-metrics-ingest")
        self.assertEqual(http["serversTransports"],
                         {"spiffe-relay-metrics-ingest": {"spiffe": {"ids": [TD + "/relay-metrics-ingest"]}}})

    def test_every_ingest_router_uses_the_one_service(self):
        routers = self.dynamic(True, True)["routers"]
        for name in ("relay-metrics-ingest", "host-net-ingest", "zenoh-health-ingest"):
            with self.subTest(router=name):
                self.assertEqual(routers[name]["service"], "relay-metrics-ingest")

    def test_either_switch_off_keeps_the_plain_route(self):
        for traefik, ingest in ((False, False), (True, False), (False, True)):
            with self.subTest(traefik=traefik, ingest=ingest):
                http = self.dynamic(traefik, ingest)
                lb = http["services"]["relay-metrics-ingest"]["loadBalancer"]
                self.assertEqual(lb["servers"], [{"url": "http://relay-metrics-ingest:8090"}])
                self.assertNotIn("serversTransport", lb)
                self.assertNotIn("serversTransports", http)

    def test_one_transport_per_backend_on(self):
        http = self.dynamic(True, True, console=True)
        self.assertEqual(http["serversTransports"], {
            "spiffe-goat-id-console": {"spiffe": {"ids": [TD + "/goat-id-console"]}},
            "spiffe-relay-metrics-ingest": {"spiffe": {"ids": [TD + "/relay-metrics-ingest"]}}})
        self.assertEqual(http["services"]["id-admin-console-onboard"]["loadBalancer"]["serversTransport"],
                         "spiffe-goat-id-console")


PLAY = ANSIBLE / "traefik-acme.yml"


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class OryRoutes(unittest.TestCase):
    def dynamic(self, traefik, ory):
        return yaml.safe_load(render(DYNAMIC, {"traefik_backend_mtls": traefik, "ory_backend_mtls": ory}))["http"]

    def test_both_switches_on_dial_kratos_and_hydra_over_spiffe_mtls(self):
        http = self.dynamic(True, True)
        for service, row, port in (("kratos-api", "kratos", 4433), ("hydra", "hydra", 4444)):
            with self.subTest(service=service):
                lb = http["services"][service]["loadBalancer"]
                self.assertEqual(lb["servers"], [{"url": "https://%s:%d" % (row, port)}])
                self.assertEqual(lb["serversTransport"], "spiffe-" + row)
        self.assertEqual(http["serversTransports"], {
            "spiffe-kratos": {"spiffe": {"ids": [TD + "/kratos"]}},
            "spiffe-hydra": {"spiffe": {"ids": [TD + "/hydra"]}}})

    def test_either_switch_off_keeps_the_plain_routes(self):
        for traefik, ory in ((False, False), (True, False), (False, True)):
            with self.subTest(traefik=traefik, ory=ory):
                http = self.dynamic(traefik, ory)
                for service, url in (("kratos-api", "http://kratos:4433"), ("hydra", "http://hydra:4444")):
                    lb = http["services"][service]["loadBalancer"]
                    self.assertEqual(lb["servers"], [{"url": url}])
                    self.assertNotIn("serversTransport", lb)
                self.assertNotIn("serversTransports", http)

    def test_the_selfservice_ui_stays_plain(self):
        lb = self.dynamic(True, True)["services"]["selfservice"]["loadBalancer"]
        self.assertEqual(lb["servers"], [{"url": "http://selfservice-ui:3000"}])
        self.assertNotIn("serversTransport", lb)

    def test_every_router_to_kratos_or_hydra_uses_the_mtls_service(self):
        http = self.dynamic(True, True)
        names = {name for name, svc in http["services"].items()
                 for server in svc.get("loadBalancer", {}).get("servers", [])
                 if server.get("url", "").split("//")[-1].split(":")[0] in ("kratos", "hydra")}
        self.assertEqual(names, {"kratos-api", "hydra"})

    def test_the_play_refuses_ory_backend_mtls_without_traefik_backend_mtls(self):
        tasks = [t for play in yaml.safe_load(PLAY.read_text())
                 for section in ("pre_tasks", "tasks") for t in play.get(section, [])]
        task = next(t for t in tasks if t.get("name") == "Pre-flight | ory_backend_mtls needs traefik_backend_mtls")
        self.assertEqual(task["ansible.builtin.assert"]["that"], ["traefik_backend_mtls | default(false) | bool"])
        self.assertEqual(task["when"], "ory_backend_mtls | default(false) | bool")
        template_index = next(i for i, t in enumerate(tasks)
                              if "traefik-acme/mgmt-dynamic.yml.j2" in str(t.get("ansible.builtin.template", "")))
        self.assertLess(tasks.index(task), template_index)


def render_expr(expr, extra, vars_files=()):
    with tempfile.TemporaryDirectory() as tmp:
        template = Path(tmp) / "expr.j2"
        template.write_text("{{ %s }}" % expr)
        return render(template, extra, vars_files).strip()


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class IngestRole(unittest.TestCase):
    def compose_args(self, on):
        return render_expr("relay_health_compose_args",
                           {"relay_metrics_ingest_frontdoor_tls_enabled": on}, [RELAY_DEFAULTS])

    def test_on_adds_the_mtls_overlay_last(self):
        self.assertTrue(self.compose_args(True).endswith(
            "-f /opt/mgmt-host/docker-compose.relay-health.yml"
            " -f /opt/mgmt-host/docker-compose.relay-health-mtls.yml"))

    def test_off_leaves_the_overlay_out(self):
        self.assertNotIn("relay-health-mtls", self.compose_args(False))

    def test_the_ingest_admits_traefik_by_default(self):
        self.assertEqual(render_expr("relay_metrics_ingest_frontdoor_tls_allowed_client_ids", {},
                                     [RELAY_DEFAULTS]), TD + "/traefik")


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class IngestOverlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.overlay = yaml.safe_load(render(RELAY_MTLS_OVERLAY, {"relay_metrics_ingest_frontdoor_tls_enabled": True},
                                            [RELAY_DEFAULTS]))["services"]

    def test_the_listener_admits_traefik_on_8443(self):
        ingest = self.overlay["relay-metrics-ingest"]
        self.assertEqual(ingest["environment"]["RELAY_METRICS_FRONTDOOR_TLS_ADDR"], ":8443")
        self.assertEqual(ingest["environment"]["RELAY_METRICS_FRONTDOOR_TLS_ALLOWED_CLIENT_IDS"], TD + "/traefik")
        self.assertEqual(ingest["expose"], ["8443"])

    def test_the_helper_has_a_memory_ceiling_and_no_network(self):
        helper = self.overlay["relay-metrics-ingest-spiffe-helper"]
        self.assertEqual(helper["deploy"]["resources"]["limits"]["memory"], "512M")
        self.assertEqual(helper["network_mode"], "none")
        self.assertIn("@sha256:", helper["image"])

    def test_the_ingest_reads_what_the_helper_writes(self):
        helper, ingest = self.overlay["relay-metrics-ingest-spiffe-helper"], self.overlay["relay-metrics-ingest"]
        self.assertIn("/opt/relay-health/svid:/svid", helper["volumes"])
        self.assertIn("/opt/relay-health/svid:/svid:ro", ingest["volumes"])
        conf = RELAY_HELPER_CONF.read_text()
        for line in ('cert_dir              = "/svid"', 'svid_file_name        = "svid.pem"',
                     'svid_key_file_name    = "svid-key.pem"', 'svid_bundle_file_name = "bundle.pem"'):
            self.assertIn(line, conf)

    def test_the_ingest_reads_the_aes_gcm_openssl_config(self):
        ingest = self.overlay["relay-metrics-ingest"]
        target = ingest["environment"]["OPENSSL_CONF"]
        self.assertIn("/opt/relay-health/relay-metrics-ingest-openssl.cnf:%s:ro" % target, ingest["volumes"])
        cnf = INGEST_OPENSSL_CNF.read_text()
        self.assertIn("Ciphersuites = TLS_AES_256_GCM_SHA384:TLS_AES_128_GCM_SHA256", cnf)
        self.assertIn("Groups = SecP256r1MLKEM768:P-256:P-384", cnf)
        self.assertNotIn("X25519", cnf.split("Groups = ")[1].splitlines()[0])
        self.assertNotIn("CHACHA", cnf)


class IngestDeclarations(unittest.TestCase):
    def test_switch_defaults_off(self):
        defaults = yaml.safe_load(RELAY_DEFAULTS.read_text())
        self.assertIs(defaults["relay_metrics_ingest_frontdoor_tls_enabled"], False)
        self.assertEqual(defaults["relay_metrics_ingest_frontdoor_tls_port"], 8443)

    def test_spire_entry_selects_the_overlay_helper(self):
        tasks = yaml.safe_load(RELAY_TASKS.read_text())
        entry = [t for t in tasks if "spire/tasks/entry.yml" in str(t.get("ansible.builtin.include_tasks", ""))]
        self.assertEqual(len(entry), 1)
        self.assertEqual(entry[0]["vars"]["spire_entry_spiffe_id"], "relay-metrics-ingest")
        self.assertEqual(entry[0]["vars"]["spire_entry_selector"],
                         "docker:label:com.docker.compose.service:relay-metrics-ingest-spiffe-helper")
        self.assertIn("relay-metrics-ingest-spiffe-helper:", RELAY_MTLS_OVERLAY.read_text())

    def test_switch_off_removes_the_entry_where_spire_answers(self):
        from jinja2 import Environment
        tasks = yaml.safe_load(RELAY_TASKS.read_text())
        entry = [t for t in tasks if "spire/tasks/entry.yml" in str(t.get("ansible.builtin.include_tasks", ""))][0]
        env = Environment()
        env.filters["bool"] = bool
        state = env.from_string(entry["vars"]["spire_entry_state"])
        when = env.compile_expression(entry["when"].strip())
        for on, rc, runs, want in ((True, None, True, "present"), (False, 0, True, "absent"), (False, 1, False, None)):
            with self.subTest(on=on, rc=rc):
                ctx = {"relay_metrics_ingest_frontdoor_tls_enabled": on,
                       "relay_metrics_ingest_spire_server": {} if rc is None else {"rc": rc}}
                self.assertEqual(bool(when(**ctx)), runs)
                if runs:
                    self.assertEqual(state.render(**ctx), want)


if __name__ == "__main__":
    unittest.main()
