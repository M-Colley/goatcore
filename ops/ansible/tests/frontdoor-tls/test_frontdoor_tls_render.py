#!/usr/bin/env python3
"""The front door's TLS option sets: TLS 1.3 only, no ChaCha20-Poly1305.

ADR 1302 decision 1; validated-encryption-every-hop.md section 1 row 7. Go
takes no TLS 1.3 suite list, so an option set allows ChaCha20-Poly1305 over
TLS 1.2 whenever it allows TLS 1.2 without naming its suites, and over
TLS 1.3 unless Traefik runs the validated build (row 8). Every option set the
front door renders therefore sets minVersion VersionTLS13 and names no
ChaCha20 suite.

Run: python3 ops/ansible/tests/frontdoor-tls/test_frontdoor_tls_render.py
"""
import os
from pathlib import Path
import shutil
import sys
import unittest

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import render  # noqa: E402

ANSIBLE = render.ANSIBLE
# Option sets in templates that need no rendering to read.
STATIC_OPTION_FILES = [
    ANSIBLE / "roles/traefik/templates/dynamic.yml.j2",
    ANSIBLE / "roles/goat-public-mtls-crutch/templates/traefik-dynamic.yml.j2",
]


def problems(options):
    out = []
    for name, opt in options.items():
        if opt.get("minVersion") != "VersionTLS13":
            out.append("%s: minVersion %r, not VersionTLS13" % (name, opt.get("minVersion")))
        for suite in opt.get("cipherSuites") or []:
            if "CHACHA20" in suite:
                out.append("%s: names %s" % (name, suite))
    return out


def options_in(path):
    """The tls.options block of a template, read with its Jinja lines dropped."""
    lines = [l for l in path.read_text().splitlines()
             if not l.lstrip().startswith(("{%", "{#")) and "{{" not in l]
    doc = yaml.safe_load("\n".join(lines))
    return doc["tls"]["options"]


class Classifier(unittest.TestCase):
    def test_flags_tls12_and_chacha(self):
        self.assertEqual(problems({"a": {"minVersion": "VersionTLS13",
                                         "cipherSuites": ["TLS_AES_256_GCM_SHA384"]}}), [])
        self.assertEqual(len(problems({"a": {"minVersion": "VersionTLS12"}})), 1)
        self.assertEqual(len(problems({"a": {"minVersion": "VersionTLS13",
                                             "cipherSuites": ["TLS_CHACHA20_POLY1305_SHA256"]}})), 1)
        self.assertEqual(len(problems({"a": {}})), 1)


class StaticTemplates(unittest.TestCase):
    def test_every_option_set_is_tls13_without_chacha(self):
        for path in STATIC_OPTION_FILES:
            with self.subTest(path=path.relative_to(ANSIBLE)):
                options = options_in(path)
                self.assertTrue(options)
                self.assertEqual(problems(options), [])


def require_ansible():
    if not shutil.which("ansible-playbook"):
        if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
            raise AssertionError("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
        raise unittest.SkipTest("ansible-playbook is not on PATH")


class FrontDoor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_ansible()
        cls.doc = render.dynamic()

    def test_every_rendered_option_set_is_tls13_without_chacha(self):
        options = self.doc["tls"]["options"]
        self.assertIn("default", options)
        self.assertIn("zenoh-door-mtls", options)
        self.assertEqual(problems(options), [])

    def test_zenoh_door_still_requires_a_client_certificate(self):
        auth = self.doc["tls"]["options"]["zenoh-door-mtls"]["clientAuth"]
        self.assertEqual(auth["clientAuthType"], "RequireAndVerifyClientCert")
        self.assertEqual(self.doc["tcp"]["routers"]["zenoh-door"]["tls"]["options"], "zenoh-door-mtls")

    def test_door_off_renders_only_default(self):
        doc = render.dynamic(extra={"zenoh_door_ingress_enabled": False})
        self.assertEqual(list(doc["tls"]["options"]), ["default"])
        self.assertEqual(problems(doc["tls"]["options"]), [])

    def test_lab_copy_keeps_the_rendered_option_sets(self):
        self.assertEqual(render.lab(render.dynamic())["tls"]["options"], self.doc["tls"]["options"])


class RelayHealth(unittest.TestCase):
    """The relay-health public Traefik (roles/relay-health): one option set, every router on it."""

    @classmethod
    def setUpClass(cls):
        require_ansible()
        cls.doc = render.relay_health()

    def test_default_is_tls13_without_chacha(self):
        options = self.doc["tls"]["options"]
        self.assertEqual(list(options), ["default"])
        self.assertEqual(problems(options), [])

    def test_every_router_takes_the_default_option_set(self):
        routers = self.doc["http"]["routers"]
        self.assertEqual(sorted(routers), sorted([
            "relay-metrics-ingest", "host-net-ingest", "relay-health-allowlist-ingest", "zenoh-health-ingest",
            "goatnet-summary-ingest", "ntfy", "relay-health"]))
        for name, router in routers.items():
            with self.subTest(router=name):
                self.assertNotIn("options", router["tls"])

    def test_switches_off_keep_the_option_set(self):
        doc = render.relay_health(extra={"relay_metrics_ingest_enabled": False, "ntfy_enabled": False})
        self.assertEqual(list(doc["http"]["routers"]), ["relay-health"])
        self.assertEqual(problems(doc["tls"]["options"]), [])

    def test_the_sibling_aggregator_router_takes_the_default_option_set(self):
        # roles/consistency-console renders its router into the same Traefik's
        # dynamic directory, so `default` here governs it too.
        text = (ANSIBLE / "roles/consistency-console/templates/traefik-consistency-aggregator.yml.j2").read_text()
        self.assertIn("consistency-aggregator:", text)
        self.assertNotRegex(text, r"(?m)^\s*options\s*:")

    def test_lab_copy_keeps_the_rendered_option_set(self):
        self.assertEqual(render.relay_health_lab(render.relay_health())["tls"]["options"], self.doc["tls"]["options"])


if __name__ == "__main__":
    unittest.main()
