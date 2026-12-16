#!/usr/bin/env python3
"""Front door to backends over mutual TLS: what the templates render.

ADR 1302 decision 2; validated-encryption-every-hop.md section 1 row 7. Two
switches decide each backend's hop: traefik_backend_mtls (Traefik takes its
SVID from the SPIRE Workload API) and the backend's own listener switch
(id_admin_console_frontdoor_tls_enabled for goat-id-console,
relay_metrics_ingest_frontdoor_tls_enabled for relay-metrics-ingest,
ory_backend_mtls for Kratos's and Hydra's public listeners,
relay_health_oauth2_proxy_listener_mtls for the relay-health oauth2-proxy
gate). With both
on, the backend's service dials it over a SPIFFE serversTransport; with either
off it stays plain.

Run: python3 ops/ansible/tests/backend-mtls/test_backend_mtls_render.py
"""
import base64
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
GATE_ENV = ANSIBLE / "roles/relay-health/templates/oauth2-proxy-relay-health.env.j2"
GATE_OVERLAY = ANSIBLE / "roles/relay-health/templates/docker-compose.relay-health-o2p-mtls.yml.j2"
GATE_HELPER_CONF = ANSIBLE / "roles/relay-health/files/oauth2-proxy-relay-health-spiffe-helper.conf"
RELAY_META = ANSIBLE / "roles/relay-health/meta/main.yml"
REPO = ANSIBLE.parents[1]
FLEET_PINS = REPO / "ops/pins/fleet-pins.yaml"
INGEST_OPENSSL_CNF = ANSIBLE.parent / "relay/health/relay-metrics-ingest-openssl.cnf"
LAN_DYNAMIC = ANSIBLE / "templates/lan-traefik/lan-mgmt-dynamic.yml.j2"
LAN_COMPOSE = ANSIBLE / "templates/lan-traefik/docker-compose.lan-tls.yml.j2"
LAN_PLAY = ANSIBLE / "lan-traefik-routes.yml"
BASE_COMPOSE = ANSIBLE.parent / "compose/mgmt-host/docker-compose.yml"
LAN_VARS = {"lan_allowlist_cidr": "100.64.0.0/10", "mgmt_docker_network_subnet": "172.30.0.0/24"}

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


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class LanOryRoutes(unittest.TestCase):
    """The LAN front door (lan-traefik-routes.yml) to Kratos and Hydra."""

    def lan(self, traefik, ory):
        return yaml.safe_load(render(LAN_DYNAMIC, dict(LAN_VARS, traefik_backend_mtls=traefik,
                                                       ory_backend_mtls=ory)))["http"]

    def test_both_switches_on_dial_kratos_and_hydra_over_spiffe_mtls(self):
        http = self.lan(True, True)
        for service, row, port in (("lan-kratos-api", "kratos", 4433), ("lan-hydra", "hydra", 4444)):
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
                http = self.lan(traefik, ory)
                for service, url in (("lan-kratos-api", "http://kratos:4433"), ("lan-hydra", "http://hydra:4444")):
                    lb = http["services"][service]["loadBalancer"]
                    self.assertEqual(lb["servers"], [{"url": url}])
                    self.assertNotIn("serversTransport", lb)
                self.assertNotIn("serversTransports", http)

    def test_no_plain_service_to_kratos_or_hydra_public_listeners_when_on(self):
        http = self.lan(True, True)
        plain = [name for name, svc in http["services"].items()
                 for server in svc.get("loadBalancer", {}).get("servers", [])
                 if server.get("url", "").split("://")[-1] in ("kratos:4433", "hydra:4444")
                 and not server["url"].startswith("https://")]
        self.assertEqual(plain, [])

    def test_the_lan_and_acme_files_render_the_two_transports_identically(self):
        # Traefik's file provider keeps the first of two same-named transports
        # in a directory and skips the other whatever it says, so the files must
        # agree.
        on = {"traefik_backend_mtls": True, "ory_backend_mtls": True}
        acme = yaml.safe_load(render(DYNAMIC, on))["http"]["serversTransports"]
        lan = self.lan(True, True)["serversTransports"]
        for name in ("spiffe-kratos", "spiffe-hydra"):
            with self.subTest(name=name):
                self.assertEqual(lan[name], acme[name])

    def test_the_play_refuses_ory_backend_mtls_without_traefik_backend_mtls(self):
        tasks = [t for play in yaml.safe_load(LAN_PLAY.read_text()) for t in play.get("tasks", [])]
        task = next(t for t in tasks if t.get("name") == "lan-routes | ory_backend_mtls needs traefik_backend_mtls")
        self.assertEqual(task["ansible.builtin.assert"]["that"], ["traefik_backend_mtls | default(false) | bool"])
        self.assertEqual(task["when"], "ory_backend_mtls | default(false) | bool")
        template_index = next(i for i, t in enumerate(tasks)
                              if "lan-mgmt-dynamic.yml.j2" in str(t.get("ansible.builtin.template", "")))
        self.assertLess(tasks.index(task), template_index)


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class LanOverlay(unittest.TestCase):
    """docker-compose.lan-tls.yml: Traefik's Workload API flag on a LAN-only host."""

    BASE = yaml.safe_load(BASE_COMPOSE.read_text())["services"]["traefik"]["command"]
    FLAG = "--spiffe.workloadAPIAddr=unix:///run/spire/sockets/agent.sock"
    SOCKET = "/run/spire/sockets:/run/spire/sockets:ro"

    def traefik(self, on, acme_overlay):
        return yaml.safe_load(render(LAN_COMPOSE, {
            "traefik_backend_mtls": on, "lan_acme_overlay": {"stat": {"exists": acme_overlay}},
            "lan_traefik_base_command": self.BASE}))["services"]["traefik"]

    def test_no_acme_overlay_sets_the_base_command_plus_the_flag(self):
        svc = self.traefik(True, False)
        self.assertEqual(svc["command"], self.BASE + [self.FLAG])
        self.assertIn(self.SOCKET, svc["volumes"])

    def test_with_the_acme_overlay_it_sets_no_command(self):
        svc = self.traefik(True, True)
        self.assertNotIn("command", svc)
        self.assertIn(self.SOCKET, svc["volumes"])

    def test_off_sets_no_command_and_no_socket(self):
        for acme_overlay in (False, True):
            with self.subTest(acme_overlay=acme_overlay):
                svc = self.traefik(False, acme_overlay)
                self.assertNotIn("command", svc)
                self.assertFalse([v for v in svc["volumes"] if "spire" in v])

    def test_the_play_reads_the_base_command_from_the_base_compose_file(self):
        play = yaml.safe_load(LAN_PLAY.read_text())[0]
        self.assertIn("'../compose/mgmt-host/docker-compose.yml'", play["vars"]["lan_traefik_base_command"])
        self.assertIn(".services.traefik.command", play["vars"]["lan_traefik_base_command"])

    def test_the_play_stats_the_acme_overlay_before_the_render_and_names_it_on_re_up(self):
        tasks = yaml.safe_load(LAN_PLAY.read_text())[0]["tasks"]
        names = [t.get("name", "") for t in tasks]
        stat = names.index("lan-routes | stat the ACME overlay for the COMPOSE_FILE pin")
        render_index = names.index("lan-routes | render docker-compose.lan-tls.yml override")
        self.assertLess(stat, render_index)
        up = tasks[names.index("lan-routes | re-up traefik + management-a with the lan-tls override")]
        self.assertIn("-f docker-compose.acme.yml' if lan_acme_overlay.stat.exists", up["ansible.builtin.command"]["cmd"])

    def lan_tasks(self):
        return yaml.safe_load(LAN_PLAY.read_text())[0]["tasks"]

    def test_the_play_refuses_an_acme_overlay_without_the_workload_api_flag(self):
        tasks = self.lan_tasks()
        names = [t.get("name", "") for t in tasks]
        read = names.index("lan-routes | read the ACME overlay's command")
        check = names.index("lan-routes | the ACME overlay gives Traefik its Workload API")
        self.assertLess(names.index("lan-routes | stat the ACME overlay for the COMPOSE_FILE pin"), read)
        self.assertLess(read, check)
        self.assertLess(check, names.index("lan-routes | render docker-compose.lan-tls.yml override"))
        self.assertEqual(tasks[read]["ansible.builtin.slurp"]["src"], "/opt/mgmt-host/docker-compose.acme.yml")
        cond = tasks[check]["ansible.builtin.assert"]["that"][0]
        for on, want in ((True, "True"), (False, "False")):
            overlay = render(COMPOSE, {"traefik_backend_mtls": on})
            with self.subTest(acme_rendered_with_mtls=on):
                got = render_expr(cond, {"lan_acme_overlay_text": {"content": base64.b64encode(overlay.encode()).decode()}})
                self.assertEqual(got, want)

    def test_traefik_acme_removes_a_lan_override_command_and_keeps_the_rest(self):
        task = next(t for t in yaml.safe_load(PLAY.read_text())[0]["tasks"]
                    if t.get("name") == "Remove the Traefik command a LAN override rendered before this overlay")
        stale = render(LAN_COMPOSE, {"traefik_backend_mtls": True, "lan_acme_overlay": {"stat": {"exists": False}},
                                     "lan_traefik_base_command": self.BASE})
        fresh = yaml.safe_load(render(LAN_COMPOSE, {"traefik_backend_mtls": True, "lan_acme_overlay": {"stat": {"exists": True}},
                                                    "lan_traefik_base_command": self.BASE}))
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "docker-compose.lan-tls.yml").write_text(stale)
            play = Path(tmp) / "play.yml"
            play.write_text(yaml.safe_dump([{"hosts": "localhost", "gather_facts": False, "connection": "local",
                                             "vars": {"compose_dir": tmp, "_lan_override": {"stat": {"exists": True}}},
                                             "tasks": [task]}]))
            env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False",
                       ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
            p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)], capture_output=True, text=True, env=env)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            stripped = yaml.safe_load(Path(tmp, "docker-compose.lan-tls.yml").read_text())
        self.assertNotIn("command", stripped["services"]["traefik"])
        self.assertEqual(stripped, fresh)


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


def spire_entries(tasks, spiffe_id):
    return [t for t in tasks if "spire/tasks/entry.yml" in str(t.get("ansible.builtin.include_tasks", ""))
            and t["vars"]["spire_entry_spiffe_id"] == spiffe_id]


def ingest_entries(tasks):
    return spire_entries(tasks, "relay-metrics-ingest")


class IngestDeclarations(unittest.TestCase):
    def test_switch_defaults_off(self):
        defaults = yaml.safe_load(RELAY_DEFAULTS.read_text())
        self.assertIs(defaults["relay_metrics_ingest_frontdoor_tls_enabled"], False)
        self.assertEqual(defaults["relay_metrics_ingest_frontdoor_tls_port"], 8443)

    def test_spire_entry_selects_the_overlay_helper(self):
        tasks = yaml.safe_load(RELAY_TASKS.read_text())
        entry = ingest_entries(tasks)
        self.assertEqual(len(entry), 1)
        self.assertEqual(entry[0]["vars"]["spire_entry_spiffe_id"], "relay-metrics-ingest")
        self.assertEqual(entry[0]["vars"]["spire_entry_selector"],
                         "docker:label:com.docker.compose.service:relay-metrics-ingest-spiffe-helper")
        self.assertIn("relay-metrics-ingest-spiffe-helper:", RELAY_MTLS_OVERLAY.read_text())

    def test_switch_off_removes_the_entry_where_spire_answers(self):
        from jinja2 import Environment
        tasks = yaml.safe_load(RELAY_TASKS.read_text())
        entry = ingest_entries(tasks)[0]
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


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class GateRoute(unittest.TestCase):
    def dynamic(self, traefik, gate):
        return yaml.safe_load(render(DYNAMIC, {
            "traefik_backend_mtls": traefik, "relay_health_enabled": True,
            "relay_health_oauth2_proxy_listener_mtls": gate}))["http"]

    def test_both_switches_on_dial_the_gate_over_spiffe_mtls(self):
        http = self.dynamic(True, True)
        lb = http["services"]["relay-health"]["loadBalancer"]
        self.assertEqual(lb["servers"], [{"url": "https://oauth2-proxy-relay-health:4443"}])
        self.assertEqual(lb["serversTransport"], "spiffe-oauth2-proxy-relay-health")
        self.assertEqual(http["serversTransports"],
                         {"spiffe-oauth2-proxy-relay-health": {"spiffe": {"ids": [TD + "/oauth2-proxy-relay-health"]}}})
        self.assertEqual(http["routers"]["relay-health"]["service"], "relay-health")

    def test_either_switch_off_keeps_the_plain_route(self):
        for traefik, gate in ((False, False), (True, False), (False, True)):
            with self.subTest(traefik=traefik, gate=gate):
                http = self.dynamic(traefik, gate)
                lb = http["services"]["relay-health"]["loadBalancer"]
                self.assertEqual(lb["servers"], [{"url": "http://oauth2-proxy-relay-health:4180"}])
                self.assertNotIn("serversTransport", lb)
                self.assertNotIn("serversTransports", http)


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class GateRole(unittest.TestCase):
    def expr(self, expr, gate, ingest=False):
        return render_expr(expr, {"relay_health_oauth2_proxy_listener_mtls": gate,
                                  "relay_metrics_ingest_frontdoor_tls_enabled": ingest}, [RELAY_DEFAULTS])

    def test_on_adds_the_gate_overlay_last(self):
        for ingest in (False, True):
            with self.subTest(ingest=ingest):
                self.assertTrue(self.expr("relay_health_compose_args", True, ingest).endswith(
                    " -f /opt/mgmt-host/docker-compose.relay-health-o2p-mtls.yml"))

    def test_off_leaves_the_gate_overlay_out(self):
        self.assertNotIn("o2p-mtls", self.expr("relay_health_compose_args", False, True))

    def test_the_running_image_follows_the_switch(self):
        defaults = yaml.safe_load(RELAY_DEFAULTS.read_text())
        self.assertEqual(self.expr("_relay_health_oauth2_proxy_running_image", True),
                         defaults["relay_health_oauth2_proxy_mtls_image"])
        self.assertEqual(self.expr("_relay_health_oauth2_proxy_running_image", False),
                         self.expr("relay_health_oauth2_proxy_image", False))

    def test_each_pin_has_its_own_ledger(self):
        # The run writes the ledger of the pin whose image it runs, so the plain
        # relay-health ledger never names the fips build.
        pins = yaml.safe_load(FLEET_PINS.read_text())["components"]
        self.assertEqual(self.expr("_relay_health_ledger_component", True),
                         pins["relay-health-oauth2-proxy-listener-mtls"]["ledger_component"])
        self.assertEqual(self.expr("_relay_health_ledger_component", False),
                         pins["relay-health"]["ledger_component"])
        meta = yaml.safe_load(RELAY_META.read_text())
        dep = [d["vars"] for d in meta["dependencies"] if d.get("role") == "rollback-ledger"][0]
        self.assertEqual(dep["rollback_component"], "{{ _relay_health_ledger_component }}")
        self.assertIn('rollback_component: "{{ _relay_health_ledger_component }}"', RELAY_TASKS.read_text())
        self.assertNotIn('rollback_component: "relay-health"', RELAY_TASKS.read_text())

    def test_the_listener_pin_rolls_back_through_the_deploy_play(self):
        # roles/<pin name> does not exist, so a role-path rollback has nothing to
        # run; the play rollback sets this var to the row's prior_ref.
        pin = yaml.safe_load(FLEET_PINS.read_text())["components"]["relay-health-oauth2-proxy-listener-mtls"]
        self.assertEqual(pin["rollback_via"], "play")
        self.assertEqual(pin["var"], "relay_health_oauth2_proxy_mtls_image")
        self.assertTrue((ANSIBLE / pin["deploy_playbook"]).is_file())
        self.assertFalse((ANSIBLE / "roles/relay-health-oauth2-proxy-listener-mtls").exists())

    def test_env_file_ledger_and_rollback_name_the_running_image(self):
        meta = yaml.safe_load(RELAY_META.read_text())
        refs = [d["vars"]["rollback_ref"] for d in meta["dependencies"] if d.get("role") == "rollback-ledger"]
        self.assertIn("{{ _relay_health_oauth2_proxy_running_image }}", refs)
        tasks = RELAY_TASKS.read_text()
        self.assertNotIn('rollback_ref: "{{ relay_health_oauth2_proxy_image }}"', tasks)
        self.assertIn('{ k: "OAUTH2_PROXY_RELAY_HEALTH_IMAGE", v: "{{ _relay_health_oauth2_proxy_running_image }}" }',
                      tasks)


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class GateEnv(unittest.TestCase):
    SECRETS = {"relay_health_oauth2_proxy_client_secret": "test-client-secret",
               "relay_health_oauth2_proxy_cookie_secret": "0123456789abcdef0123456789abcdef",
               "relay_health_oauth2_proxy_oidc_issuer_url": "https://oauth2.zagros-b.mgmt.zagros.example.org/",
               "relay_health_oauth2_proxy_oidc_client_id": "relay-health"}

    def env(self, gate, plain=True):
        text = render(GATE_ENV, dict(self.SECRETS, relay_health_oauth2_proxy_listener_mtls=gate,
                                     relay_health_oauth2_proxy_listener_plain=plain),
                      vars_files=[RELAY_DEFAULTS])
        return dict(line.split("=", 1) for line in text.splitlines()
                    if line and not line.startswith("#") and "=" in line)

    def test_on_serves_4443_and_admits_only_traefik(self):
        env = self.env(True)
        self.assertEqual(env["OAUTH2_PROXY_HTTPS_ADDRESS"], "0.0.0.0:4443")
        self.assertEqual(env["OAUTH2_PROXY_TLS_CERT_FILE"], "/svid/svid.pem")
        self.assertEqual(env["OAUTH2_PROXY_TLS_KEY_FILE"], "/svid/svid-key.pem")
        self.assertEqual(env["OAUTH2_PROXY_TLS_CLIENT_CA_FILE"], "/svid/bundle.pem")
        self.assertEqual(env["OAUTH2_PROXY_TLS_CLIENT_SPIFFE_IDS"], TD + "/traefik")
        self.assertEqual(env["OAUTH2_PROXY_HTTP_ADDRESS"], "0.0.0.0:4180")

    def test_plain_off_closes_4180(self):
        self.assertEqual(self.env(True, plain=False)["OAUTH2_PROXY_HTTP_ADDRESS"], "-")

    def test_off_carries_no_listener_settings(self):
        env = self.env(False)
        self.assertEqual(env["OAUTH2_PROXY_HTTP_ADDRESS"], "0.0.0.0:4180")
        for key in ("OAUTH2_PROXY_HTTPS_ADDRESS", "OAUTH2_PROXY_TLS_CLIENT_CA_FILE",
                    "OAUTH2_PROXY_TLS_CLIENT_SPIFFE_IDS", "OAUTH2_PROXY_TLS_CERT_FILE"):
            self.assertNotIn(key, env)


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class GateOverlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.overlay = yaml.safe_load(render(GATE_OVERLAY, {"relay_health_oauth2_proxy_listener_mtls": True},
                                            [RELAY_DEFAULTS]))["services"]

    def test_the_gate_exposes_4443_and_waits_for_its_helper(self):
        gate = self.overlay["oauth2-proxy-relay-health"]
        self.assertEqual(gate["expose"], ["4443"])
        self.assertEqual(gate["depends_on"], ["oauth2-proxy-relay-health-spiffe-helper"])

    def test_the_helper_runs_as_the_gate_uid_with_no_network(self):
        helper = self.overlay["oauth2-proxy-relay-health-spiffe-helper"]
        self.assertEqual(helper["user"], "65532:65532")
        self.assertEqual(helper["network_mode"], "none")
        self.assertEqual(helper["cap_drop"], ["ALL"])
        self.assertEqual(helper["deploy"]["resources"]["limits"]["memory"], "512M")
        self.assertIn("@sha256:", helper["image"])

    def test_the_gate_reads_what_the_helper_writes(self):
        helper, gate = self.overlay["oauth2-proxy-relay-health-spiffe-helper"], self.overlay["oauth2-proxy-relay-health"]
        self.assertIn("/opt/relay-health/oauth2-proxy-svid:/svid", helper["volumes"])
        self.assertIn("/opt/relay-health/oauth2-proxy-svid:/svid:ro", gate["volumes"])
        conf = GATE_HELPER_CONF.read_text()
        for line in ('cert_dir              = "/svid"', 'svid_file_name        = "svid.pem"',
                     'svid_key_file_name    = "svid-key.pem"', 'svid_bundle_file_name = "bundle.pem"'):
            self.assertIn(line, conf)


class GateDeclarations(unittest.TestCase):
    def test_switches_default_off_and_plain_on(self):
        defaults = yaml.safe_load(RELAY_DEFAULTS.read_text())
        self.assertIs(defaults["relay_health_oauth2_proxy_listener_mtls"], False)
        self.assertIs(defaults["relay_health_oauth2_proxy_listener_plain"], True)
        self.assertEqual(defaults["relay_health_oauth2_proxy_listener_client_spiffe_ids"], ["traefik"])
        self.assertRegex(defaults["relay_health_oauth2_proxy_mtls_image"], r"@sha256:[0-9a-f]{64}$")

    def test_spire_entry_selects_the_overlay_helper(self):
        entry = spire_entries(yaml.safe_load(RELAY_TASKS.read_text()), "oauth2-proxy-relay-health")
        self.assertEqual(len(entry), 1)
        self.assertEqual(entry[0]["vars"]["spire_entry_selector"],
                         "docker:label:com.docker.compose.service:oauth2-proxy-relay-health-spiffe-helper")
        self.assertIn("oauth2-proxy-relay-health-spiffe-helper:", GATE_OVERLAY.read_text())

    def test_switch_off_removes_the_entry_where_spire_answers(self):
        from jinja2 import Environment
        entry = spire_entries(yaml.safe_load(RELAY_TASKS.read_text()), "oauth2-proxy-relay-health")[0]
        env = Environment()
        env.filters["bool"] = bool
        state = env.from_string(entry["vars"]["spire_entry_state"])
        when = env.compile_expression(entry["when"].strip())
        for on, rc, runs, want in ((True, None, True, "present"), (False, 0, True, "absent"), (False, 1, False, None)):
            with self.subTest(on=on, rc=rc):
                ctx = {"relay_health_oauth2_proxy_listener_mtls": on,
                       "relay_health_oauth2_proxy_spire_server": {} if rc is None else {"rc": rc}}
                self.assertEqual(bool(when(**ctx)), runs)
                if runs:
                    self.assertEqual(state.render(**ctx), want)

    def test_the_sunset_path_removes_the_helper(self):
        self.assertIn("- oauth2-proxy-relay-health-spiffe-helper  #", RELAY_TASKS.read_text())


if __name__ == "__main__":
    unittest.main()
