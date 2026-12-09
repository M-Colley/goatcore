# SPDX-License-Identifier: Apache-2.0
"""The door-admit role's compose file: the flags door-admit starts with, the
plain listener only when door_admit_plain_fallback is set, and the
spiffe-helper sidecar that writes the files door-admit reads."""
import os
import re
import unittest

import jinja2
import yaml

ROLE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMAGE = "ghcr.io/example/door-admit@sha256:" + "a" * 64
HELPER = "ghcr.io/spiffe/spiffe-helper:0.10.1@sha256:" + "b" * 64


def render(name, **over):
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(os.path.join(ROLE, "templates")),
                             undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
    env.tests["match"] = lambda v, pat: re.match(pat, v) is not None
    with open(os.path.join(ROLE, "defaults", "main.yml")) as f:
        ctx = yaml.safe_load(f)
    ctx.update(door_admit_name="wiki", door_admit_upstream="http://100.64.0.9:8080", door_admit_image=IMAGE,
               fabric_health_spiffe_helper_image=HELPER, site_id="zagros", site_dns_zone="example.org",
               ansible_managed="managed")
    ctx.update(over)
    return env.get_template(name).render(**ctx)


def compose(**over):
    return yaml.safe_load(render("docker-compose.yml.j2", **over))["services"]


class ComposeTest(unittest.TestCase):
    def test_plain_only_by_default_needs_no_spire(self):
        services = compose()
        s = services["door-admit-wiki"]
        self.assertIn("--listen=", s["command"])
        self.assertIn("--plain-listen=0.0.0.0:8080", s["command"])
        self.assertEqual(s["expose"], ["8080"])
        self.assertFalse(any(a.startswith(("--tls-", "--allow-client-id")) for a in s["command"]))
        self.assertNotIn("./svid:/svid:ro", s["volumes"])
        self.assertEqual(list(services), ["door-admit-wiki"])

    def test_plain_default_renders_without_site_names(self):
        # A host with mutual TLS off needs no trust domain, so no site_id or site_dns_zone.
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(os.path.join(ROLE, "templates")),
                                 undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
        env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
        env.tests["match"] = lambda v, pat: re.match(pat, v) is not None
        with open(os.path.join(ROLE, "defaults", "main.yml")) as f:
            ctx = yaml.safe_load(f)
        ctx.update(door_admit_name="wiki", door_admit_upstream="http://100.64.0.9:8080", door_admit_image=IMAGE,
                   fabric_health_spiffe_helper_image=HELPER, ansible_managed="managed")
        services = yaml.safe_load(env.get_template("docker-compose.yml.j2").render(**ctx))["services"]
        self.assertIn("--plain-listen=0.0.0.0:8080", services["door-admit-wiki"]["command"])

    def test_mutual_tls_only_when_switched_on(self):
        s = compose(door_admit_mtls=True)["door-admit-wiki"]
        self.assertEqual(s["image"], IMAGE)
        self.assertIn("--listen=0.0.0.0:8443", s["command"])
        self.assertFalse(any(a.startswith("--plain-listen") for a in s["command"]))
        self.assertEqual(s["expose"], ["8443"])
        self.assertIn("--allow-client-id=spiffe://zagros.example.org/oauth2-proxy-ext-wiki", s["command"])
        self.assertIn("--upstream=http://100.64.0.9:8080", s["command"])
        self.assertFalse(any(a.startswith("--upstream-spiffe-id") for a in s["command"]))

    def test_plain_fallback_keeps_the_plain_listener_with_mutual_tls(self):
        s = compose(door_admit_mtls=True, door_admit_plain_fallback=True)["door-admit-wiki"]
        self.assertIn("--plain-listen=0.0.0.0:8080", s["command"])
        self.assertEqual(s["expose"], ["8443", "8080"])

    def test_trust_domain_override(self):
        s = compose(door_admit_mtls=True, spire_trust_domain="td.example")["door-admit-wiki"]
        self.assertIn("--allow-client-id=spiffe://td.example/oauth2-proxy-ext-wiki", s["command"])

    def test_https_upstream_names_its_identity(self):
        s = compose(door_admit_mtls=True, door_admit_upstream="https://wiki.example.org:8443", door_admit_upstream_server_name="wiki",
                    door_admit_upstream_spiffe_id="spiffe://zagros.example.org/wiki")["door-admit-wiki"]
        self.assertIn("--upstream-server-name=wiki", s["command"])
        self.assertIn("--upstream-spiffe-id=spiffe://zagros.example.org/wiki", s["command"])

    def test_helper_writes_the_files_door_admit_reads(self):
        services = compose(door_admit_mtls=True)
        helper = services["door-admit-wiki-spiffe-helper"]
        self.assertEqual(helper["image"], HELPER)
        self.assertEqual(helper["user"], services["door-admit-wiki"]["user"])
        self.assertIn("./svid:/svid", helper["volumes"])
        self.assertIn("./svid:/svid:ro", services["door-admit-wiki"]["volumes"])
        conf = render("spiffe-helper.conf.j2")
        for flag, key in (("--tls-cert", "svid_file_name"), ("--tls-key", "svid_key_file_name"),
                          ("--tls-bundle", "svid_bundle_file_name")):
            path = next(a for a in services["door-admit-wiki"]["command"] if a.startswith(flag + "="))
            name = re.search(r'^%s\s*=\s*"([^"]+)"' % key, conf, re.M).group(1)
            self.assertEqual(path.split("=", 1)[1], "/svid/" + name)

    def test_helper_image_override(self):
        other = "registry.example/spiffe-helper@sha256:" + "c" * 64
        helper = compose(door_admit_mtls=True, door_admit_spiffe_helper_image=other)["door-admit-wiki-spiffe-helper"]
        self.assertEqual(helper["image"], other)


if __name__ == "__main__":
    unittest.main()
