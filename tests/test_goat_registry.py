#!/usr/bin/env python3
"""The goat-registry role and the docker-engine registry trust (ADR 1350).

Off by default in both roles. Rendered on, the registry is two listeners of one
image on one store: a read listener on the site address with mutual TLS and
read-only storage, and a write listener on loopback with the fill's password.
Both carry the service profile. The docker-engine role writes the CA, the
host's client certificate and its key under /etc/docker/certs.d/<host:port>/
and leaves daemon.json alone."""
import importlib.util
from pathlib import Path
import unittest

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/goat-registry"
ENGINE = ROOT / "ops/ansible/roles/docker-engine"
_spec = importlib.util.spec_from_file_location(
    "container_service_profile", ROOT / "ops/ansible/filter_plugins/container_service_profile.py")
_csp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_csp)


def defaults(role):
    return yaml.safe_load((role / "defaults/main.yml").read_text())


def render(name, **over):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.filters.update(_csp.FilterModule().filters())
    env.filters["bool"] = lambda x: x if isinstance(x, bool) else str(x).lower() in ("1", "true", "yes", "on")
    v = defaults(ROLE)
    v.update(goat_registry_enabled=True, goat_registry_read_bind="192.0.2.10")
    v.update(over)
    return env.from_string((ROLE / "templates" / name).read_text()).render(**v)


class Defaults(unittest.TestCase):
    def test_registry_off_by_default(self):
        d = defaults(ROLE)
        self.assertIs(d["goat_registry_enabled"], False)
        main = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        self.assertEqual(len(main), 1)
        self.assertEqual(main[0]["when"], "goat_registry_enabled | bool")

    def test_required_settings_have_no_deployment_default(self):
        d = defaults(ROLE)
        for k in ("read_bind", "tls_cert_src", "tls_key_src", "client_ca_src", "fill_htpasswd"):
            self.assertEqual(d["goat_registry_" + k], "", k)

    def test_image_pinned_by_digest(self):
        self.assertRegex(defaults(ROLE)["goat_registry_image"], r"@sha256:[0-9a-f]{64}$")

    def test_engine_trust_off_by_default(self):
        d = defaults(ENGINE)
        for k in ("", "_ca_src", "_client_cert_src", "_client_key_src"):
            self.assertEqual(d["docker_engine_image_registry" + k], "", k)
        main = yaml.safe_load((ENGINE / "tasks/main.yml").read_text())
        inc = [t for t in main if t.get("name") == "Trust the goatnet image registry"]
        self.assertEqual(len(inc), 1)
        self.assertEqual(inc[0]["when"], "docker_engine_image_registry | length > 0")


class Compose(unittest.TestCase):
    def setUp(self):
        self.c = yaml.safe_load(render("docker-compose.yml.j2"))["services"]

    def test_two_listeners(self):
        self.assertEqual(sorted(self.c), ["registry-read", "registry-write"])

    def test_read_on_site_address_write_on_loopback(self):
        self.assertEqual(self.c["registry-read"]["ports"], ["192.0.2.10:5443:5443"])
        self.assertEqual(self.c["registry-write"]["ports"], ["127.0.0.1:5444:5444"])

    def test_ipv6_read_bind_is_bracketed(self):
        for bind in ("2001:db8::10", "[2001:db8::10]"):
            c = yaml.safe_load(render("docker-compose.yml.j2", goat_registry_read_bind=bind))["services"]
            self.assertEqual(c["registry-read"]["ports"], ["[2001:db8::10]:5443:5443"])

    def test_read_listener_mounts_storage_read_only_and_no_password(self):
        vols = self.c["registry-read"]["volumes"]
        self.assertTrue(any(v.endswith(":/var/lib/registry:ro") for v in vols), vols)
        self.assertFalse(any("htpasswd" in v for v in vols), vols)
        self.assertTrue(any("client-ca.crt" in v for v in vols), vols)

    def test_write_listener_has_no_client_ca(self):
        vols = self.c["registry-write"]["volumes"]
        self.assertTrue(any("htpasswd" in v for v in vols), vols)
        self.assertFalse(any("client-ca.crt" in v for v in vols), vols)

    def test_profile_switch_off_by_default(self):
        self.assertIs(defaults(ROLE)["goat_registry_service_profile"], False)

    def test_profile_filters_render_the_same_services(self):
        on = yaml.safe_load(render("docker-compose.yml.j2", goat_registry_service_profile=True))["services"]
        self.assertEqual(on, self.c)

    def test_every_service_carries_the_profile(self):
        on = yaml.safe_load(render("docker-compose.yml.j2", goat_registry_service_profile=True))["services"]
        for name, s in list(self.c.items()) + [(n + " (filters)", v) for n, v in on.items()]:
            self.assertEqual(s["cap_drop"], ["ALL"], name)
            self.assertNotIn("cap_add", s, name)
            self.assertEqual(s["security_opt"], ["no-new-privileges:true"], name)
            self.assertIs(s["read_only"], True, name)
            self.assertEqual(s["tmpfs"], ["/tmp"], name)
            lim = s["deploy"]["resources"]["limits"]
            self.assertGreaterEqual(lim["pids"], 128, name)
            self.assertIn("memory", lim, name)
            self.assertNotIn("pids_limit", s, name)
            self.assertNotIn("privileged", s, name)


class Config(unittest.TestCase):
    def test_read_listener(self):
        c = yaml.safe_load(render("config-read.yml.j2"))
        self.assertIs(c["storage"]["maintenance"]["readonly"]["enabled"], True)
        self.assertEqual(c["http"]["tls"]["clientcas"], ["/etc/goat-registry/client-ca.crt"])
        self.assertNotIn("auth", c)

    def test_write_listener(self):
        c = yaml.safe_load(render("config-write.yml.j2"))
        self.assertIn("htpasswd", c["auth"])
        self.assertNotIn("clientcas", c["http"]["tls"])


class Tasks(unittest.TestCase):
    def test_secrets_written_owner_only_and_not_logged(self):
        t = yaml.safe_load((ROLE / "tasks/deploy.yml").read_text())
        cred = [x for x in t if x["name"] == "goat-registry | fill credential"][0]
        self.assertIs(cred["no_log"], True)
        cmd = cred["ansible.builtin.command"]
        # The value goes on stdin only: not in argv, and no copy/template module
        # that would stage it in a temporary file.
        self.assertIn("goat_registry_fill_htpasswd", cmd["stdin"])
        self.assertFalse(any("goat_registry_fill_htpasswd" in a for a in cmd["argv"]), cmd["argv"])
        self.assertIn("umask 077", cmd["argv"][2])
        tls = [x for x in t if x["name"] == "goat-registry | server certificate and client CA"][0]
        key = [i for i in tls["loop"] if i["dest"] == "server.key"][0]
        self.assertEqual(key["mode"], "0600")
        self.assertIs(tls["diff"], False)

    def test_read_bind_refuses_every_address(self):
        t = yaml.safe_load((ROLE / "tasks/deploy.yml").read_text())
        that = t[0]["ansible.builtin.assert"]["that"]
        self.assertIn("goat_registry_read_bind not in ['0.0.0.0', '::', '[::]']", that)

    def test_engine_client_key_owner_only(self):
        t = yaml.safe_load((ENGINE / "tasks/image-registry-trust.yml").read_text())
        files = [x for x in t if "loop" in x][0]["loop"]
        self.assertEqual({i["dest"]: i["mode"] for i in files},
                         {"ca.crt": "0644", "client.cert": "0644", "client.key": "0600"})
        self.assertIs([x for x in t if "loop" in x][0]["diff"], False)


if __name__ == "__main__":
    unittest.main()
