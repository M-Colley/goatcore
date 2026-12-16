#!/usr/bin/env python3
"""Mutual TLS on Kratos's and Hydra's public listeners: what the ory role renders.

Row 7 of docs/design/validated-encryption-every-hop.md, section 1.2. One switch,
ory_backend_mtls. On, Kratos's and Hydra's public listeners serve TLS with
their SVIDs and require a client certificate, selfservice-ui reaches Kratos
over the preload, and three spiffe-helpers keep the SVIDs current; the admin
listeners stay plain. Off, nothing of it is rendered.

Run: python3 ops/ansible/tests/ory-backend-mtls/test_ory_backend_mtls_render.py
"""
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ANSIBLE = Path(__file__).resolve().parents[2]
REPO = ANSIBLE.parent.parent
ROLE = ANSIBLE / "roles/ory"
OVERLAY = ROLE / "templates/docker-compose.ory-mtls.yml.j2"
KRATOS = ROLE / "templates/ory/kratos.yaml.j2"
HYDRA = ROLE / "templates/ory/hydra.yaml.j2"
DEFAULTS = ROLE / "defaults/main.yml"
MAIN = ROLE / "tasks/main.yml"
HANDLERS = ROLE / "handlers/main.yml"
SPIRE_DEFAULTS = ANSIBLE / "roles/spire/defaults/main.yml"
WATCH = ANSIBLE / "roles/mgmt-host-compose-watch/files/mgmt-host-compose-watch.sh"
COMPOSE_DIR = REPO / "ops/compose/mgmt-host"

SITE_VARS = {
    "site_id": "zagros-b",
    "site_dns_zone": "zagros.example.org",
    "spire_trust_domain": "zagros-b.zagros.example.org",
    "ory_brand_name": "goat",
}
TD = "spiffe://zagros-b.zagros.example.org"
HAVE_ANSIBLE = shutil.which("ansible-playbook") is not None


def playbook(tasks, extra, tmp):
    play = Path(tmp) / "play.yml"
    play.write_text(yaml.safe_dump([{
        "hosts": "localhost", "gather_facts": False, "connection": "local",
        "vars_files": [str(DEFAULTS)], "vars": SITE_VARS, "tasks": tasks,
    }]))
    extra_vars = Path(tmp) / "extra.json"
    extra_vars.write_text(json.dumps(extra))
    env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False",
               ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
    # The switches go in as extra vars: the defaults file in vars_files would
    # outrank play vars.
    return subprocess.run(["ansible-playbook", "-i", "localhost,", "-e", "@%s" % extra_vars, str(play)],
                          capture_output=True, text=True, env=env, cwd=ANSIBLE)


def render(template, extra):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        p = playbook([
            {"ansible.builtin.set_fact": {"_ory_trust_domain": SITE_VARS["spire_trust_domain"]}},
            {"ansible.builtin.copy": {
                "content": "{{ lookup('ansible.builtin.template', '%s') }}" % template,
                "dest": str(out), "mode": "0644"}},
        ], extra, tmp)
        if p.returncode != 0:
            raise AssertionError(p.stdout + p.stderr)
        return out.read_text()


@unittest.skipUnless(HAVE_ANSIBLE, "ansible-playbook is not on PATH")
class Overlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = render(OVERLAY, {"ory_backend_mtls": True})
        cls.svc = yaml.safe_load(cls.text)["services"]

    def test_kratos_admits_the_ui_and_the_front_door(self):
        k = self.svc["kratos"]
        self.assertEqual(k["environment"]["GOAT_TLS_CLIENT_CA_FILE"], "/etc/goat-svid/bundle.pem")
        self.assertEqual(k["environment"]["GOAT_TLS_CLIENT_SPIFFE_IDS"], TD + "/selfservice-ui," + TD + "/traefik")
        self.assertEqual(k["volumes"], ["/var/lib/goat-ory-svid/kratos:/etc/goat-svid:ro"])

    def test_hydra_admits_management_and_the_front_door(self):
        h = self.svc["hydra"]
        self.assertEqual(h["environment"]["GOAT_TLS_CLIENT_SPIFFE_IDS"], TD + "/management-a," + TD + "/traefik")
        self.assertEqual(h["volumes"], ["/var/lib/goat-ory-svid/hydra:/etc/goat-svid:ro"])

    def test_the_ui_reaches_kratos_over_the_preload_and_admins_stay_plain(self):
        ui = self.svc["selfservice-ui"]
        env = ui["environment"]
        self.assertEqual(env["KRATOS_PUBLIC_URL"], "https://kratos:4433")
        self.assertEqual(env["NODE_OPTIONS"], "--require /goat/goat-upstream-mtls.js")
        self.assertEqual(env["GOAT_TLS_UPSTREAM_SPIFFE_IDS"], "kratos:4433=" + TD + "/kratos")
        for v in ("CERT_FILE", "KEY_FILE", "CA_FILE"):
            self.assertTrue(env["GOAT_TLS_UPSTREAM_" + v].startswith("/etc/goat-svid/"))
        # Admin URLs are the base file's (http); the overlay does not touch them.
        self.assertNotIn("KRATOS_ADMIN_URL", env)
        self.assertNotIn("HYDRA_ADMIN_URL", env)
        self.assertIn("./ory/goat-upstream-mtls.js:/goat/goat-upstream-mtls.js:ro", ui["volumes"])

    def test_each_helper_runs_as_its_workload_and_is_selected_by_its_service(self):
        users = {"kratos": "65532:65532", "hydra": "65532:65532", "selfservice-ui": "1000:1000"}
        self.assertEqual(self.svc["selfservice-ui"]["user"], "1000:1000")
        for svc, user in users.items():
            with self.subTest(svc=svc):
                h = self.svc[svc + "-spiffe-helper"]
                self.assertEqual(h["user"], user)
                self.assertEqual(h["network_mode"], "none")
                self.assertIn("/var/lib/goat-ory-svid/%s:/svid" % svc, h["volumes"])
                self.assertIn("/run/spire/sockets:/run/spire/sockets:ro", h["volumes"])
                self.assertRegex(h["image"], r"@sha256:[0-9a-f]{64}$")
                self.assertEqual(self.svc[svc]["depends_on"], {svc + "-spiffe-helper": {"condition": "service_started"}})

    @unittest.skipUnless(shutil.which("docker"), "docker is not on PATH")
    def test_compose_merges_the_overlay_over_the_ory_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            for f in ("docker-compose.yml", "docker-compose.ory.yml"):
                shutil.copy(COMPOSE_DIR / f, Path(tmp) / f)
            (Path(tmp) / "docker-compose.ory-mtls.yml").write_text(self.text)
            # Interpolated, with a stand-in for each variable the base files
            # require (${VAR:?...}): --no-interpolate leaves ${VAR:-default}
            # in volume specs, which older Compose releases cannot split.
            required = sorted(set(re.findall(r"\$\{([A-Z0-9_]+):?\?",
                                             "".join((COMPOSE_DIR / f).read_text() for f in
                                                     ("docker-compose.yml", "docker-compose.ory.yml")))))
            (Path(tmp) / "stand-in.env").write_text("".join("%s=stand-in\n" % v for v in required))
            env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONFIG")}
            p = subprocess.run(["docker", "compose", "--env-file", "stand-in.env",
                                "-f", "docker-compose.yml", "-f", "docker-compose.ory.yml",
                                "-f", "docker-compose.ory-mtls.yml", "config", "--format", "json"],
                               capture_output=True, text=True, cwd=tmp, env=env)
            self.assertEqual(p.returncode, 0, p.stderr)
            merged = json.loads(p.stdout)["services"]

        def env(svc):
            e = merged[svc]["environment"]
            return e if isinstance(e, dict) else dict(x.split("=", 1) for x in e)
        k = merged["kratos"]
        self.assertIn("SECRETS_COOKIE", env("kratos"))  # the ory file's env is kept
        self.assertIn("GOAT_TLS_CLIENT_CA_FILE", env("kratos"))
        targets = [v["target"] for v in k["volumes"]]
        self.assertIn("/etc/config/kratos.yaml", targets)
        self.assertIn("/etc/goat-svid", targets)
        ui = env("selfservice-ui")
        self.assertEqual(ui["KRATOS_PUBLIC_URL"], "https://kratos:4433")
        # The admin URLs stay as the ory file sets them.
        base = yaml.safe_load((COMPOSE_DIR / "docker-compose.ory.yml").read_text())
        base_ui = base["services"]["selfservice-ui"]["environment"]
        for v in ("KRATOS_ADMIN_URL", "HYDRA_ADMIN_URL"):
            self.assertEqual(ui[v], base_ui[v])


@unittest.skipUnless(HAVE_ANSIBLE, "ansible-playbook is not on PATH")
class Configs(unittest.TestCase):
    def serve(self, template, on):
        return yaml.safe_load(render(template, {"ory_backend_mtls": on}))["serve"]

    def test_on_gives_the_public_listeners_the_svid_and_leaves_admin_plain(self):
        k = self.serve(KRATOS, True)
        self.assertEqual(k["public"]["tls"], {"cert": {"path": "/etc/goat-svid/svid.pem"},
                                              "key": {"path": "/etc/goat-svid/svid-key.pem"}})
        self.assertNotIn("tls", k["admin"])
        h = self.serve(HYDRA, True)
        self.assertEqual(h["public"]["tls"], {"enabled": True, "cert": {"path": "/etc/goat-svid/svid.pem"},
                                              "key": {"path": "/etc/goat-svid/svid-key.pem"}})
        self.assertNotIn("tls", h["admin"])
        self.assertNotIn("tls", h)  # serve.tls unset: Hydra's admin listener has no TLS

    def test_off_renders_no_tls(self):
        for t in (KRATOS, HYDRA):
            with self.subTest(template=t.name):
                s = self.serve(t, False)
                self.assertNotIn("tls", s["public"])
                self.assertNotIn("tls", s)


@unittest.skipUnless(HAVE_ANSIBLE, "ansible-playbook is not on PATH")
class Tasks(unittest.TestCase):
    def run_include(self, extra, tmp):
        return playbook([
            {"ansible.builtin.include_tasks": str(ROLE / "tasks/backend-mtls.yml")},
            {"ansible.builtin.debug": {"msg": "ARGS={{ _ory_compose_args }}"}},
        ], dict({"role_path": str(ROLE), "ory_compose_dir": tmp,
                 "ory_backend_mtls_svid_root": tmp + "/svid"}, **extra), tmp)

    def failed_task(self, out):
        """The name of the task the play stopped on: the last TASK header
        before the first fatal line."""
        lines = out.splitlines()
        fatal = next((i for i, l in enumerate(lines) if l.startswith("fatal:")), None)
        self.assertIsNotNone(fatal, "the play has no fatal line:\n" + out)
        names = [l for l in lines[:fatal] if l.startswith("TASK [")]
        self.assertTrue(names, "no TASK header before the fatal line:\n" + out)
        return names[-1]

    def test_refuses_the_switch_while_management_reads_hydra_in_plain_http(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.run_include({"ory_backend_mtls": True, "traefik_backend_mtls": True,
                                  "auth_oidc_config_endpoint": "http://hydra:4444/.well-known/openid-configuration"}, tmp)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("NetBird management reads Hydra's discovery", p.stdout)
            self.assertIn("NetBird management reads Hydra with a certificate", self.failed_task(p.stdout))
            self.assertEqual(sorted(os.listdir(tmp)), ["extra.json", "play.yml"])

    def test_refuses_the_switch_while_the_management_endpoint_is_not_set(self):
        for extra in ({}, {"auth_oidc_config_endpoint": ""}):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as tmp:
                p = self.run_include(dict({"ory_backend_mtls": True, "traefik_backend_mtls": True}, **extra), tmp)
                self.assertNotEqual(p.returncode, 0)
                self.assertIn("auth_oidc_config_endpoint is not set", p.stdout)
                self.assertIn("NetBird management reads Hydra with a certificate", self.failed_task(p.stdout))
                self.assertEqual(sorted(os.listdir(tmp)), ["extra.json", "play.yml"])

    def test_refuses_the_switch_while_host_readers_use_plain_http(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.run_include({"ory_backend_mtls": True, "traefik_backend_mtls": True,
                                  "auth_oidc_config_endpoint": "https://hydra:4444/.well-known/openid-configuration"}, tmp)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("readers of Hydra's public listener on", p.stdout)
            self.assertIn("netbird_dashboard_hydra_public_url", p.stdout)
            self.assertIn("the host's readers of Hydra present a certificate", self.failed_task(p.stdout))
            self.assertEqual(sorted(os.listdir(tmp)), ["extra.json", "play.yml"])

    def test_refuses_the_switch_without_the_front_doors(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.run_include({"ory_backend_mtls": True, "traefik_backend_mtls": False}, tmp)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("ory_backend_mtls is on and traefik_backend_mtls is off", p.stdout)
            self.assertEqual(sorted(os.listdir(tmp)), ["extra.json", "play.yml"])

    def test_off_removes_what_on_left_and_names_two_compose_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(tmp + "/ory")
            os.makedirs(tmp + "/svid/kratos")
            for f in ("ory/spiffe-helper.conf", "ory/goat-upstream-mtls.js", "svid/kratos/svid-key.pem"):
                Path(tmp, f).write_text("x")
            p = self.run_include({"ory_backend_mtls": False}, tmp)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn('"ARGS=-f docker-compose.yml -f docker-compose.ory.yml"', p.stdout)
            self.assertEqual(os.listdir(tmp + "/ory"), [])
            self.assertFalse(os.path.exists(tmp + "/svid"))

    def test_every_compose_command_names_the_compose_files_fact(self):
        for path in (MAIN, HANDLERS, ROLE / "tasks/backend-mtls-svids.yml"):
            with self.subTest(path=path.name):
                text = path.read_text()
                self.assertNotIn("-f docker-compose.yml -f docker-compose.ory.yml", text)
        self.assertEqual(MAIN.read_text().count("{{ _ory_compose_args }}"), 4)


class Declarations(unittest.TestCase):
    def test_the_switch_is_off_by_default(self):
        self.assertIs(yaml.safe_load(DEFAULTS.read_text())["ory_backend_mtls"], False)

    def test_spire_issues_each_svid_to_its_helper(self):
        entries = yaml.safe_load(SPIRE_DEFAULTS.read_text())["spire_registration_entries"]
        for svc in ("kratos", "hydra", "selfservice-ui"):
            with self.subTest(svc=svc):
                e = [x for x in entries if x["spiffe_id"] == svc]
                self.assertEqual(len(e), 1)
                self.assertEqual(e[0]["selector"], "docker:label:com.docker.compose.service:%s-spiffe-helper" % svc)
                self.assertEqual(e[0]["cn_dns_name"], svc)

    def test_the_compose_watcher_layers_the_overlay_after_the_ory_file(self):
        text = WATCH.read_text()
        self.assertLess(text.index("docker-compose.ory.yml \\"), text.index("docker-compose.ory-mtls.yml \\"))
        self.assertLess(text.index("docker-compose.ory-mtls.yml \\"), text.index("docker-compose.obs.yml \\"))


FRONT_DOOR = ROLE / "tasks/backend-mtls-front-door.yml"

PLAIN_ROWS = """http:
  services:
    kratos-api:
      loadBalancer:
        servers:
          - url: "http://kratos:4433"
    hydra:
      loadBalancer:
        servers:
          - url: "http://hydra:4444"
"""
MTLS_ROWS = """http:
  services:
    kratos-api:
      loadBalancer:
        servers:
          - url: "https://kratos:4433"
        serversTransport: spiffe-kratos
    hydra:
      loadBalancer:
        servers:
          - url: "https://hydra:4444"
        serversTransport: spiffe-hydra
"""
OTHER_ROWS = """http:
  services:
    dashboard:
      loadBalancer:
        servers:
          - url: "http://dashboard:80"
"""


@unittest.skipUnless(HAVE_ANSIBLE, "ansible-playbook is not on PATH")
class FrontDoor(unittest.TestCase):
    """The switch is refused until a front door on the host dials Kratos and
    Hydra over mutual TLS, and while any still dials them in plain text."""

    def check(self, files, make_dir=True):
        with tempfile.TemporaryDirectory() as tmp:
            dyn = Path(tmp) / "dynamic"
            if make_dir:
                dyn.mkdir()
                for name, text in files.items():
                    (dyn / name).write_text(text)
            p = playbook([{"ansible.builtin.include_tasks": str(FRONT_DOOR)}],
                         {"ory_backend_mtls": True, "ory_backend_mtls_traefik_dynamic_dir": str(dyn)}, tmp)
            return p.returncode, p.stdout + p.stderr

    def test_the_rows_main_renders_today_are_refused(self):
        rc, out = self.check({"mgmt.yml": PLAIN_ROWS})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("does not reach Kratos and Hydra over mutual TLS", out)
        self.assertRegex(out, r"spiffe-hydra transports: \S*mgmt\.yml")

    def test_mutual_tls_rows_pass(self):
        rc, out = self.check({"mgmt.yml": MTLS_ROWS, "other.yml": OTHER_ROWS})
        self.assertEqual(rc, 0, out)

    def test_a_plain_row_in_the_same_file_as_mutual_tls_rows_is_refused(self):
        plain_row = """    kratos-plain:
      loadBalancer:
        servers:
          - url: "http://kratos:4433"
"""
        rc, out = self.check({"mgmt.yml": MTLS_ROWS + plain_row})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("mgmt.yml", out)

    def test_a_plain_lan_front_door_beside_mutual_tls_rows_is_refused(self):
        rc, out = self.check({"mgmt.yml": MTLS_ROWS, "lan-mgmt-zagros.yml": PLAIN_ROWS.replace("kratos-api", "lan-kratos-api")})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("lan-mgmt-zagros.yml", out)

    def test_mains_lan_front_door_beside_mutual_tls_rows_is_refused(self):
        lan = (ANSIBLE / "templates/lan-traefik/lan-mgmt-dynamic.yml.j2").read_text()
        rc, out = self.check({"mgmt.yml": MTLS_ROWS, "lan-mgmt-zagros.yml": lan})
        self.assertNotEqual(rc, 0, out)
        self.assertRegex(out, r"spiffe-hydra transports: \S*lan-mgmt-zagros\.yml\.")

    def test_a_lan_front_door_with_the_mutual_tls_rows_beside_the_acme_one_passes(self):
        # The LAN front door as lan-traefik/lan-mgmt-dynamic.yml.j2 renders it
        # with traefik_backend_mtls and ory_backend_mtls on.
        lan = render(ANSIBLE / "templates/lan-traefik/lan-mgmt-dynamic.yml.j2", {
            "traefik_backend_mtls": True, "ory_backend_mtls": True,
            "lan_allowlist_cidr": "100.64.0.0/10", "mgmt_docker_network_subnet": "172.30.0.0/24",
            "public_mgmt_fqdn": "mgmt.zagros.example.org", "tls_root": "/etc/traefik/tls",
            "id_admin_console_enabled": True})
        services = yaml.safe_load(lan)["http"]["services"]
        self.assertEqual(services["lan-kratos-api"]["loadBalancer"]["serversTransport"], "spiffe-kratos")
        self.assertEqual(services["lan-hydra"]["loadBalancer"]["serversTransport"], "spiffe-hydra")
        rc, out = self.check({"mgmt.yml": MTLS_ROWS, "lan-mgmt-zagros.yml": lan})
        self.assertEqual(rc, 0, out)

    def test_a_lan_front_door_on_https_without_the_transports_is_refused(self):
        lan = MTLS_ROWS.replace("kratos-api", "lan-kratos-api").replace("    hydra:", "    lan-hydra:")
        lan = lan.replace("        serversTransport: spiffe-kratos\n", "").replace("        serversTransport: spiffe-hydra\n", "")
        rc, out = self.check({"mgmt.yml": MTLS_ROWS, "lan-mgmt-zagros.yml": lan})
        self.assertNotEqual(rc, 0, out)
        self.assertRegex(out, r"spiffe-hydra transports: \S*lan-mgmt-zagros\.yml\.")

    def test_https_without_the_spiffe_transports_is_refused(self):
        rc, out = self.check({"mgmt.yml": MTLS_ROWS.replace("        serversTransport: spiffe-hydra\n", "")})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("Files routing to both with them: none", out)

    def test_no_front_door_is_refused(self):
        for files, make_dir in (({"other.yml": OTHER_ROWS}, True), ({}, True), ({}, False)):
            with self.subTest(files=sorted(files), make_dir=make_dir):
                rc, out = self.check(files, make_dir)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("does not reach Kratos and Hydra over mutual TLS", out)

    def test_the_role_runs_it_only_with_the_switch_on(self):
        tasks = yaml.safe_load((ROLE / "tasks/backend-mtls.yml").read_text())
        inc = [t for t in tasks if t.get("ansible.builtin.include_tasks") == "backend-mtls-front-door.yml"]
        self.assertEqual(len(inc), 1)
        self.assertEqual(inc[0]["when"], "ory_backend_mtls | bool")


if __name__ == "__main__":
    unittest.main(verbosity=2)
