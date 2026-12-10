#!/usr/bin/env python3
"""The LAN front door serves enrollment only (docs/design/lan-front-door.md).

lan-traefik-routes.yml renders templates/lan-traefik/lan-mgmt-dynamic.yml.j2. A
router is reachable from the site LAN when it carries no IP allowlist or one
that admits lan_allowlist_cidr. With lan_front_door_full_surface off, the set of
those routers, by host and rule, must equal ENROLLMENT: the requests a device
makes before it has a mesh address. Anything else on the LAN is a widening, and
anything missing breaks enrollment. With the switch on (a goatlite), every
router admits the LAN.

Run: python3 -m pytest tests/test_lan_front_door_enrollment.py
"""
import importlib.util
from pathlib import Path
import re
import sys
import tempfile
import unittest
from urllib.parse import urlsplit

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "ops/ansible/templates/lan-traefik/lan-mgmt-dynamic.yml.j2"
PLAY = ROOT / "ops/ansible/lan-traefik-routes.yml"
EXAMPLE = ROOT / "ops/ansible/group_vars/_examples/zagros_hosts/vars.yml"

SITE, ZONE, LAN = "zagros", "zagros.lan", "192.0.2.0/24"
APEX, AUTH, OAUTH2 = f"netbird.{ZONE}", f"auth.{SITE}.{ZONE}", f"oauth2.{SITE}.{ZONE}"

# (router, host, rule) of every router a device on the LAN may reach. The rule
# is compared with whitespace collapsed.
ENROLLMENT = {
    # NetBird client: setup-key and SSO login, then its control channel.
    ("lan-mgmt-grpc", f"Host(`{APEX}`) && PathPrefix(`/management.ManagementService/`)"),
    ("lan-signal", f"Host(`{APEX}`) && PathPrefix(`/signalexchange.SignalExchange/`)"),
    # Hydra: the PKCE authorization request (browser) and token exchange (client).
    ("lan-hydra-enroll", f"Host(`{OAUTH2}`) && (Path(`/oauth2/auth`) || Path(`/oauth2/token`))"),
    # Kratos browser flows: sign-in, recovery, verification, settings; passkey script.
    ("lan-kratos-enroll",
     f"Host(`{AUTH}`) && (PathPrefix(`/self-service/login`) || PathPrefix(`/self-service/recovery`) || "
     "PathPrefix(`/self-service/verification`) || PathPrefix(`/self-service/settings`) || "
     "PathPrefix(`/self-service/methods/oidc/callback/`) || "
     "Path(`/.well-known/ory/webauthn.js`))"),
    # selfservice-ui: the pages of those flows, consent and error, and their static files.
    ("lan-selfservice-enroll",
     f"Host(`{AUTH}`) && (Path(`/login`) || Path(`/consent`) || Path(`/error`) || "
     "Path(`/recovery`) || Path(`/verification`) || Path(`/settings`) || "
     "Path(`/`) || Path(`/welcome`) || "
     "Path(`/theme.css`) || Path(`/style.css`) || Path(`/main.css`) || "
     "Path(`/auth-layout.css`) || Path(`/content-layout.css`) || "
     "Path(`/favico.png`) || Path(`/ory-small.svg`) || Path(`/ory-logo.svg`) || "
     "PathPrefix(`/assets/`))"),
}

SWITCHES = ({}, {"netbird_dashboard_read_only": True}, {"id_admin_console_enabled": True},
            {"netbird_dashboard_read_only": True, "id_admin_console_enabled": True})


def mandatory(value, msg=None):
    if value is None or isinstance(value, jinja2.Undefined):
        raise AssertionError(msg or "mandatory value unset")
    return value


def rendered(**extra):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
    env.filters["mandatory"] = mandatory
    env.filters["regex_replace"] = lambda v, pat, rep: re.sub(pat, rep, v)
    env.filters["urlsplit"] = lambda v, part: getattr(urlsplit(v), part)
    tvars = {"site_id": SITE, "site_dns_zone": ZONE, "tls_root": "/etc/goat/tls",
             "lan_allowlist_cidr": LAN, "public_mgmt_fqdn": APEX,
             "mgmt_docker_network_subnet": "172.30.0.0/24", **extra}
    return yaml.safe_load(env.from_string(TEMPLATE.read_text()).render(**tvars))["http"]


def admitted(http, router):
    """The sources a router admits: None for any source (no allowlist)."""
    lists = [http["middlewares"][m]["ipAllowList"]["sourceRange"]
             for m in router.get("middlewares") or [] if "ipAllowList" in http["middlewares"].get(m, {})]
    if not lists:
        return None
    out = set(lists[0])
    for more in lists[1:]:
        out &= set(more)
    return out


def lan_reachable(http):
    out = set()
    for name, router in http["routers"].items():
        sources = admitted(http, router)
        if sources is None or LAN in sources:
            out.add((name, " ".join(router["rule"].split())))
    return out


class EnrollmentOnly(unittest.TestCase):
    def test_the_lan_reaches_exactly_the_enrollment_routes(self):
        for extra in SWITCHES:
            with self.subTest(**extra):
                self.assertEqual(lan_reachable(rendered(**extra)), ENROLLMENT)

    def test_the_mesh_reaches_every_route(self):
        # Every router admits the mesh: the dashboard, the rest of sign-in and the
        # admin APIs are reachable through NetBird, refusal routers aside.
        http = rendered(id_admin_console_enabled=True)
        for name, router in http["routers"].items():
            sources = admitted(http, router)
            with self.subTest(router=name):
                self.assertTrue(sources is None or "100.64.0.0/10" in sources)

    def test_the_mesh_allowlist_admits_no_lan(self):
        self.assertEqual(set(rendered()["middlewares"]["lan-mesh-allowlist"]["ipAllowList"]["sourceRange"]),
                         {"100.64.0.0/10", "172.30.0.0/24"})

    def test_the_dashboard_and_admin_surfaces_are_mesh_only(self):
        http = rendered(id_admin_console_enabled=True, netbird_dashboard_read_only=True)
        for name in ("lan-dashboard", "lan-id-admin-console", "lan-mgmt-mesh", "lan-mgmt-public",
                     "lan-mgmt-read", "lan-kratos-api", "lan-selfservice", "lan-hydra"):
            with self.subTest(router=name):
                self.assertNotIn(LAN, admitted(http, http["routers"][name]) or {LAN})

    def test_each_enrollment_router_outranks_the_mesh_only_router_on_its_name(self):
        http = rendered()["routers"]
        for enroll, rest in (("lan-mgmt-grpc", "lan-mgmt-public"), ("lan-signal", "lan-mgmt-public"),
                             ("lan-kratos-enroll", "lan-kratos-api"),
                             ("lan-selfservice-enroll", "lan-selfservice"),
                             ("lan-hydra-enroll", "lan-hydra")):
            with self.subTest(router=enroll):
                self.assertGreater(http[enroll]["priority"], http[rest]["priority"])

    def test_the_kratos_return_page_and_oidc_callback_are_on_the_lan(self):
        # Kratos sends the browser to default_browser_return_url after recovery and
        # settings, and an upstream identity provider back to the oidc callback;
        # both happen before the device has a mesh address.
        kratos = (ROOT / "ops/ansible/roles/ory/templates/ory/kratos.yaml.j2").read_text()
        returns = set(re.findall(r'default_browser_return_url: "https://auth\.\{\{ site_id \}\}\.\{\{ site_dns_zone \}\}(/[^"]*)"', kratos))
        self.assertEqual(returns, {"/"})
        self.assertIn("oidc:", kratos)
        rules = {name: rule for name, rule in lan_reachable(rendered())}
        self.assertIn("Path(`/`)", rules["lan-selfservice-enroll"])
        self.assertIn("Path(`/welcome`)", rules["lan-selfservice-enroll"])
        self.assertIn("PathPrefix(`/self-service/methods/oidc/callback/`)", rules["lan-kratos-enroll"])


class FullSurface(unittest.TestCase):
    """lan_front_door_full_surface: the LAN reaches every route."""

    def test_every_router_admits_the_lan(self):
        for extra in SWITCHES:
            with self.subTest(**extra):
                http = rendered(lan_front_door_full_surface=True, **extra)
                refusals = {n for n, r in http["routers"].items()
                            if "255.255.255.255/32" in (admitted(http, r) or set())}
                self.assertEqual(len(lan_reachable(http)), len(http["routers"]) - len(refusals))

    def test_the_apex_carries_no_allowlist(self):
        http = rendered(lan_front_door_full_surface=True)
        self.assertNotIn("middlewares", http["routers"]["lan-mgmt-public"])


class Switch(unittest.TestCase):
    def test_the_play_refuses_a_lan_address_without_the_switch(self):
        tasks = yaml.safe_load(PLAY.read_text())[0]["tasks"]
        task = next(t for t in tasks if "enrollment-only front door" in t.get("name", ""))
        self.assertEqual(task["when"], "not (lan_front_door_full_surface | default(false) | bool)")
        self.assertIn("GB-679", task["ansible.builtin.assert"]["fail_msg"])
        render_at = next(i for i, t in enumerate(tasks) if "lan-mgmt-dynamic.yml.j2" in str(t))
        self.assertLess(tasks.index(task), render_at)
        pattern = re.search(r"is match\('([^']+)'\)", task["ansible.builtin.assert"]["that"][0]).group(1)
        for address, ok in (("100.64.0.1", True), ("100.127.3.4", True), ("100.128.0.1", False),
                            ("100.63.255.255", False), ("192.0.2.10", False), ("", False)):
            with self.subTest(address=address):
                self.assertEqual(bool(re.match(pattern.replace("\\\\", "\\"), address)), ok)

    def test_a_goatlite_keeps_the_full_surface(self):
        spec = importlib.util.spec_from_file_location("goatlite_render", ROOT / "ops/scripts/goatlite-render.py")
        render = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = render
        spec.loader.exec_module(render)
        key = tempfile.NamedTemporaryFile("w", suffix=".pub", delete=False)
        key.write("placeholder\n")
        key.close()
        doc = {"schema": "goatbuilder/v1", "preset": "lite",
               "lite": {"name": SITE, "host": "192.0.2.50", "ssh_user": "ubuntu",
                        "admin": "admin@example.org", "ssh_pubkey": key.name}}
        cfg = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False)
        yaml.safe_dump(doc, cfg)
        cfg.close()
        gv = yaml.safe_load(render.vars_yml(render.facts(render.load_config(Path(cfg.name), SITE))))
        self.assertIs(gv["lan_front_door_full_surface"], True)
        self.assertIs(yaml.safe_load(EXAMPLE.read_text())["lan_front_door_full_surface"], True)


if __name__ == "__main__":
    unittest.main()
