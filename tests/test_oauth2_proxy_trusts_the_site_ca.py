#!/usr/bin/env python3
"""Every oauth2-proxy sidecar trusts the goatnet's own CA where the site Hydra serves it.

A LAN goatnet's Traefik serves the Hydra issuer https://oauth2.<site>.<zone>/ with
a certificate from the goatnet's own CA (dashboard_cert_delivery_mode file). The
oauth2-proxy image trusts only public roots, so OIDC discovery fails with
"x509: certificate signed by unknown authority" and the sidecar restarts in a
loop. The oauth2-proxy-provider-ca role derives the goatnet's root by the same
rule as the onboard runner, and the sidecar roles (oauth2-proxy-dashboard,
oauth2-proxy-id-console, oauth2-proxy-surface) mount it read-only and name it in
OAUTH2_PROXY_PROVIDER_CA_FILES, keeping the public roots with
OAUTH2_PROXY_USE_SYSTEM_TRUST_STORE. Where no CA is declared the sidecar gets
neither the variable nor the mount. Renders the roles' defaults and templates
with ansible-playbook."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "ops/ansible/roles"
CA_ROLE = ROLES / "oauth2-proxy-provider-ca"
CA_DEFAULTS = CA_ROLE / "defaults/main.yml"
WATCH = ROLES / "mgmt-host-compose-watch/files/mgmt-host-compose-watch.sh"
CONTAINER_CA = "/etc/oauth2-proxy/provider-ca.pem"
HOST_CA = "/opt/mgmt-host/oauth2-proxy-provider-ca.pem"
MOUNT = f"{HOST_CA}:{CONTAINER_CA}:ro"

BASE = {
    "site_id": "zagros",
    "site_dns_zone": "zagros.lan",
    "mesh_ip_a": "192.0.2.10",
    "dashboard_oauth2_proxy_client_secret": "c" * 32,
    "dashboard_oauth2_proxy_cookie_secret": "k" * 32,
    "id_admin_console_oauth2_proxy_client_secret": "c" * 32,
    "id_admin_console_oauth2_proxy_cookie_secret": "k" * 32,
    "oauth2_proxy_surface_name": "brief",
    "oauth2_proxy_surface_hostname": "brief.zagros.zagros.lan",
    "oauth2_proxy_surface_upstream_host": "brief",
    "oauth2_proxy_surface_upstream_port": "8080",
    "oauth2_proxy_surface_client_secret": "c" * 32,
    "oauth2_proxy_surface_cookie_secret": "k" * 32,
}

# Each sidecar role: its env template, and how its read-only mount is rendered
# (an overlay from the shared role, or its own compose template), plus the
# tasks/handlers whose `docker compose` must name the overlay.
SIDECARS = {
    "oauth2-proxy-id-console": {
        "env": "templates/oauth2-proxy-id-console.env.j2",
        "service": "oauth2-proxy-id-console",
        "overlay_var": "id_admin_console_oauth2_proxy_provider_ca_overlay",
    },
    "oauth2-proxy-dashboard": {
        "env": "templates/oauth2-proxy-dashboard.env.j2",
        "service": "oauth2-proxy-dashboard",
        "overlay_var": "dashboard_oauth2_proxy_provider_ca_overlay",
    },
    "oauth2-proxy-surface": {
        "env": "templates/oauth2-proxy-surface.env.j2",
        "service": "oauth2-proxy-brief",
        "compose": "templates/docker-compose.yml.j2",
    },
}


def play(role, out):
    """A play that renders role's env template, its mount (overlay or compose
    template), and the commands its tasks and handlers run, into out."""
    spec = SIDECARS[role]
    r = ROLES / role
    tasks = [
        {"ansible.builtin.copy": {"dest": f"{out}/src.json",
                                  "content": "{{ {'src': oauth2_proxy_provider_ca_src} | to_json }}"}},
        {"ansible.builtin.template": {"src": str(r / spec["env"]), "dest": f"{out}/env"}},
    ]
    if "compose" in spec:
        tasks.append({"ansible.builtin.template": {"src": str(r / spec["compose"]), "dest": f"{out}/compose.yml"}})
    else:
        tasks.append({"ansible.builtin.template": {
            "src": str(CA_ROLE / "templates/docker-compose.provider-ca.yml.j2"),
            "dest": f"{out}/compose.yml"},
            "vars": {"oauth2_proxy_provider_ca_service": spec["service"]},
            "when": "(oauth2_proxy_provider_ca_src | length) > 0"})
        cmds = []
        for f in ("tasks/main.yml", "handlers/main.yml"):
            for t in yaml.safe_load((r / f).read_text()):
                cmd = (t.get("ansible.builtin.command") or {}).get("cmd", "")
                if "docker compose" in cmd and " up " in cmd:
                    cmds.append(cmd)
        tasks.append({"ansible.builtin.copy": {"dest": f"{out}/cmds.json",
                                               "content": "{{ _cmds | to_json }}"},
                      "vars": {"_cmds": cmds}})
    return [{"hosts": "localhost", "gather_facts": False,
             "vars_files": [str(CA_DEFAULTS), str(r / "defaults/main.yml")],
             "tasks": tasks}]


def render(role, **extra):
    """(the CA source the role derives, resolved; env file text, compose YAML or
    None, compose commands or None) for these group vars.

    The role derives the root from playbook_dir/../enrollment, so the play runs
    from <tmp>/ansible beside a link <tmp>/enrollment to ops/enrollment: nothing
    is written in the checkout, which other tests copy while this one runs."""
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "ansible").mkdir()
        (d / "enrollment").symlink_to(ROOT / "ops/enrollment", target_is_directory=True)
        p = d / "ansible/play.yml"
        p.write_text(yaml.safe_dump(play(role, d), sort_keys=False))
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(p),
                            "-e", json.dumps(dict(BASE, **extra))],
                           capture_output=True, text=True, timeout=180)
        if r.returncode != 0:
            raise AssertionError(r.stdout[-3000:] + r.stderr[-2000:])
        src = json.loads((d / "src.json").read_text())["src"]
        src = os.path.realpath(src) if src else src
        env = (d / "env").read_text()
        compose = yaml.safe_load((d / "compose.yml").read_text()) if (d / "compose.yml").exists() else None
        cmds = json.loads((d / "cmds.json").read_text()) if (d / "cmds.json").exists() else None
        return src, env, compose, cmds


def env_keys(env):
    return dict(line.split("=", 1) for line in env.splitlines() if line and not line.startswith("#") and "=" in line)


def ca(site):
    return os.path.normpath(ROOT / "ops/enrollment/ca" / site / "root-cert.pem")


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-core (CI installs it)")
class TheSiteCaRule(unittest.TestCase):
    def test_a_lan_founder_declares_its_own_root(self):
        src, _, _, _ = render("oauth2-proxy-id-console")
        self.assertEqual(os.path.normpath(src), ca("zagros"))

    def test_a_joining_site_uses_its_founders_root(self):
        src, _, _, _ = render("oauth2-proxy-id-console", site_id="beta", join_founder_site="zagros")
        self.assertEqual(os.path.normpath(src), ca("zagros"))

    def test_a_publicly_trusted_issuer_declares_no_root(self):
        for extra in ({"dashboard_cert_delivery_mode": "acme"}, {"netbird_api_ca": "public"}):
            with self.subTest(**extra):
                src, _, _, _ = render("oauth2-proxy-id-console", **extra)
                self.assertEqual(src, "")


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-core (CI installs it)")
class EverySidecarTrustsTheDeclaredCa(unittest.TestCase):
    def test_a_declared_ca_is_named_and_mounted_read_only(self):
        for role, spec in SIDECARS.items():
            with self.subTest(role=role):
                _, env, compose, cmds = render(role, oauth2_proxy_provider_ca_src="/srv/ca/root-cert.pem")
                keys = env_keys(env)
                self.assertEqual(keys.get("OAUTH2_PROXY_PROVIDER_CA_FILES"), CONTAINER_CA)
                self.assertEqual(keys.get("OAUTH2_PROXY_USE_SYSTEM_TRUST_STORE"), "true")
                self.assertIn(MOUNT, compose["services"][spec["service"]]["volumes"])
                if cmds is not None:
                    self.assertTrue(cmds)
                    for cmd in cmds:
                        self.assertIn(f"-f /opt/mgmt-host/docker-compose.{spec['service']}.provider-ca.yml", cmd)

    def test_no_declared_ca_leaves_the_image_trust_store_alone(self):
        for role, spec in SIDECARS.items():
            with self.subTest(role=role):
                _, env, compose, cmds = render(role, dashboard_cert_delivery_mode="acme")
                keys = env_keys(env)
                self.assertNotIn("OAUTH2_PROXY_PROVIDER_CA_FILES", keys)
                self.assertNotIn("OAUTH2_PROXY_USE_SYSTEM_TRUST_STORE", keys)
                if "compose" in spec:
                    svc = compose["services"][spec["service"]]
                    self.assertFalse([v for v in svc.get("volumes", []) if CONTAINER_CA in v])
                else:
                    self.assertIsNone(compose)
                    for cmd in cmds:
                        self.assertNotIn("provider-ca", cmd)

    def test_the_surface_keeps_its_request_log_mount_beside_the_ca(self):
        _, _, compose, _ = render("oauth2-proxy-surface", oauth2_proxy_provider_ca_src="/srv/ca/root-cert.pem",
                                  oauth2_proxy_surface_request_log_file="/var/log/oauth2-proxy/requests.log")
        vols = compose["services"]["oauth2-proxy-brief"]["volumes"]
        self.assertIn(MOUNT, vols)
        self.assertIn("/opt/oauth2-proxy-logs/brief:/var/log/oauth2-proxy", vols)


class TheRolesUseTheSharedCaRole(unittest.TestCase):
    def test_each_sidecar_role_includes_it_publicly_before_rendering(self):
        for role in SIDECARS:
            with self.subTest(role=role):
                tasks = yaml.safe_load((ROLES / role / "tasks/main.yml").read_text())
                names = [t.get("name", "") for t in tasks]
                inc = next(i for i, t in enumerate(tasks)
                           if (t.get("ansible.builtin.include_role") or {}).get("name") == "oauth2-proxy-provider-ca")
                self.assertTrue(tasks[inc]["ansible.builtin.include_role"].get("public"))
                env = next(i for i, n in enumerate(names) if ".env" in n or "sidecar env" in n)
                self.assertLess(inc, env)
                self.assertTrue(tasks[inc]["vars"]["oauth2_proxy_provider_ca_notify"])

    def test_the_role_refuses_a_declared_root_missing_from_the_checkout(self):
        tasks = yaml.safe_load((CA_ROLE / "tasks/main.yml").read_text())
        guard = tasks[0]["ansible.builtin.assert"]
        self.assertEqual(guard["that"], "oauth2_proxy_provider_ca_src is file")

    def test_the_compose_watcher_layers_the_ca_overlays(self):
        text = WATCH.read_text()
        for svc in ("oauth2-proxy-dashboard", "oauth2-proxy-id-console"):
            with self.subTest(svc=svc):
                base = text.index(f"docker-compose.{svc}.yml")
                self.assertLess(base, text.index(f"docker-compose.{svc}.provider-ca.yml"))


if __name__ == "__main__":
    unittest.main()
