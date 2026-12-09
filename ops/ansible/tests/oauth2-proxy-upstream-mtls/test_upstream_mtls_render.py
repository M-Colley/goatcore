#!/usr/bin/env python3
"""oauth2-proxy-surface to its upstream over mutual TLS: what the role renders.

ADR 1302 decision 2; validated-encryption-every-hop.md section 1 row 7. With
oauth2_proxy_surface_upstream_mtls on, the door dials https, presents the
SPIFFE certificate a spiffe-helper sidecar fetches, and accepts one upstream
SPIFFE ID. The admit door (external-service.yml) turns it on with
door_admit_mtls, and then dials door-admit-<name>:8443.

Run: python3 ops/ansible/tests/oauth2-proxy-upstream-mtls/test_upstream_mtls_render.py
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
ROLE = ANSIBLE / "roles/oauth2-proxy-surface"
ENV = ROLE / "templates/oauth2-proxy-surface.env.j2"
COMPOSE = ROLE / "templates/docker-compose.yml.j2"
HELPER_CONF = ROLE / "templates/spiffe-helper.conf.j2"
DEFAULTS = ROLE / "defaults/main.yml"
TASKS = ROLE / "tasks/main.yml"
PLAY = ANSIBLE / "external-service.yml"
META = ROLE / "meta/main.yml"
FLEET_PINS = ANSIBLE.parent / "pins/fleet-pins.yaml"
RUN_IMAGE = ("{{ oauth2_proxy_surface_upstream_mtls_image if oauth2_proxy_surface_upstream_mtls | bool"
             " else oauth2_proxy_surface_image }}")

TD = "zagros-b.zagros.example.org"
FIPS_IMAGE = "ghcr.io/usareur-af/goat-oauth2-proxy-fips@sha256:" + "a" * 64
DOOR = {
    "site_id": "zagros-b",
    "site_dns_zone": "zagros.example.org",
    "mesh_ip_a": "100.127.0.1",
    "oauth2_proxy_surface_name": "ext-wiki",
    "oauth2_proxy_surface_hostname": "wiki.zagros-b.zagros.example.org",
    "oauth2_proxy_surface_upstream_host": "door-admit-wiki",
    "oauth2_proxy_surface_upstream_port": "8443",
    "oauth2_proxy_surface_client_secret": "c" * 32,
    "oauth2_proxy_surface_cookie_secret": "k" * 32,
    "oauth2_proxy_surface_upstream_spiffe_id": "door-admit-wiki",
    "oauth2_proxy_surface_upstream_mtls_image": FIPS_IMAGE,
    "_oauth2_proxy_surface_trust_domain": TD,
}


def render(template, extra):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        play = Path(tmp) / "render.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False, "connection": "local",
            "vars_files": [str(DEFAULTS)],
            "tasks": [{"ansible.builtin.copy": {
                "content": "{{ lookup('ansible.builtin.template', '%s') }}" % template,
                "dest": str(out), "mode": "0644"}}],
        }]))
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False",
                   ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
        # Extra vars outrank the role defaults loaded as vars_files.
        extra_vars = Path(tmp) / "extra.json"
        extra_vars.write_text(json.dumps(extra))
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", "-e", "@%s" % extra_vars, str(play)],
                           capture_output=True, text=True, env=env, cwd=ANSIBLE)
        if p.returncode != 0:
            raise AssertionError(p.stdout + p.stderr)
        return out.read_text()


def env_lines(text):
    return dict(l.split("=", 1) for l in text.splitlines() if l and not l.startswith("#") and "=" in l)


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class Rendered(unittest.TestCase):
    def door(self, mtls):
        return dict(DOOR, oauth2_proxy_surface_upstream_mtls=mtls)

    def test_on_the_door_dials_https_with_all_four_upstream_tls_settings(self):
        env = env_lines(render(ENV, self.door(True)))
        self.assertEqual(env["OAUTH2_PROXY_UPSTREAMS"], "https://door-admit-wiki:8443")
        self.assertEqual(env["OAUTH2_PROXY_UPSTREAM_TLS_CERT_FILE"], "/svid/svid.pem")
        self.assertEqual(env["OAUTH2_PROXY_UPSTREAM_TLS_KEY_FILE"], "/svid/svid-key.pem")
        self.assertEqual(env["OAUTH2_PROXY_UPSTREAM_CA_FILE"], "/svid/bundle.pem")
        self.assertEqual(env["OAUTH2_PROXY_UPSTREAM_SPIFFE_ID"], f"spiffe://{TD}/door-admit-wiki")
        self.assertNotIn("OAUTH2_PROXY_SSL_UPSTREAM_INSECURE_SKIP_VERIFY", env)

    def test_off_the_door_dials_plain_http_and_names_no_upstream_tls_setting(self):
        env = env_lines(render(ENV, dict(self.door(False), oauth2_proxy_surface_upstream_port="8080")))
        self.assertEqual(env["OAUTH2_PROXY_UPSTREAMS"], "http://door-admit-wiki:8080")
        self.assertEqual([k for k in env if k.startswith("OAUTH2_PROXY_UPSTREAM_")], [])

    def test_on_the_compose_runs_the_build_with_the_flags_and_a_helper_writing_its_svid(self):
        services = yaml.safe_load(render(COMPOSE, self.door(True)))["services"]
        door = services["oauth2-proxy-ext-wiki"]
        self.assertEqual(door["image"], FIPS_IMAGE)
        self.assertIn("/opt/oauth2-proxy-svid/ext-wiki:/svid:ro", door["volumes"])
        helper = services["oauth2-proxy-ext-wiki-spiffe-helper"]
        self.assertEqual(helper["user"], "65532:65532")
        self.assertEqual(helper["network_mode"], "none")
        self.assertIn("NET_RAW", helper["cap_drop"])
        self.assertIn("/run/spire/sockets:/run/spire/sockets:ro", helper["volumes"])
        self.assertIn("/opt/oauth2-proxy-svid/ext-wiki:/svid", helper["volumes"])

    def test_off_the_compose_is_the_upstream_image_alone(self):
        services = yaml.safe_load(render(COMPOSE, self.door(False)))["services"]
        self.assertEqual(list(services), ["oauth2-proxy-ext-wiki"])
        self.assertTrue(services["oauth2-proxy-ext-wiki"]["image"].startswith("quay.io/oauth2-proxy/oauth2-proxy:"))
        self.assertNotIn("volumes", services["oauth2-proxy-ext-wiki"])

    def test_the_helper_writes_the_file_names_the_env_reads(self):
        conf = render(HELPER_CONF, self.door(True))
        self.assertIn('svid_file_name        = "svid.pem"', conf)
        self.assertIn('svid_key_file_name    = "svid-key.pem"', conf)
        self.assertIn('svid_bundle_file_name = "bundle.pem"', conf)
        self.assertIn('cert_dir              = "/svid"', conf)


class TasksAndPlay(unittest.TestCase):
    def setUp(self):
        self.tasks = yaml.safe_load(TASKS.read_text())
        self.names = [t.get("name", "") for t in self.tasks]

    def task(self, fragment):
        return next(t for t in self.tasks if fragment in t.get("name", ""))

    def test_the_spire_entry_selects_the_helper_service_and_names_the_id_door_admit_admits(self):
        t = self.task("SPIRE entry for the door's sidecar")
        self.assertTrue(t["ansible.builtin.include_tasks"].endswith("/spire/tasks/entry.yml"))
        v = t["vars"]
        self.assertEqual(v["spire_entry_spiffe_id"], "oauth2-proxy-{{ oauth2_proxy_surface_name }}")
        self.assertEqual(v["spire_entry_selector"],
                         "docker:label:com.docker.compose.service:oauth2-proxy-{{ oauth2_proxy_surface_name }}-spiffe-helper")
        self.assertEqual(t["when"], "oauth2_proxy_surface_upstream_mtls | bool")

    def test_the_helper_and_its_certificate_come_before_the_door(self):
        i = self.names.index
        self.assertLess(i("oauth2-proxy-surface | SPIRE entry for the door's sidecar"),
                        i("oauth2-proxy-surface | bring the spiffe-helper up first"))
        self.assertLess(i("oauth2-proxy-surface | bring the spiffe-helper up first"),
                        i("oauth2-proxy-surface | the door's certificate is on disk"))
        self.assertLess(i("oauth2-proxy-surface | the door's certificate is on disk"),
                        i("oauth2-proxy-surface | bring the sidecar up"))

    def test_on_needs_an_upstream_id_and_the_fips_build_by_digest(self):
        that = self.task("mutual TLS to the upstream needs")["ansible.builtin.assert"]["that"]
        self.assertTrue(any("upstream_spiffe_id" in c for c in that))
        self.assertTrue(any("@sha256:" in c for c in that))

    def test_the_admit_door_moves_port_and_switch_together_on_door_admit_mtls(self):
        play = yaml.safe_load(PLAY.read_text())
        tasks = [t for p in play for t in p.get("tasks", [])]
        signin = next(t for t in tasks if t.get("name", "").startswith("The sign-in (oauth2-proxy-surface"))
        v = signin["vars"]
        self.assertEqual(v["oauth2_proxy_surface_upstream_port"],
                         "{{ '8443' if door_admit_mtls | default(false) | bool else '8080' }}")
        self.assertEqual(v["oauth2_proxy_surface_upstream_mtls"], "{{ door_admit_mtls | default(false) | bool }}")
        self.assertEqual(v["oauth2_proxy_surface_upstream_spiffe_id"], "door-admit-{{ ext.name }}")
        gone = next(t for t in tasks if t.get("name", "") == "Remove the sign-in's SPIRE entry (absent)")
        self.assertEqual(gone["vars"]["spire_entry_spiffe_id"], "oauth2-proxy-ext-{{ ext.name }}")


class PinAndLedger(unittest.TestCase):
    def test_the_default_is_the_fleet_pin_of_the_fips_build(self):
        default = yaml.safe_load(DEFAULTS.read_text())["oauth2_proxy_surface_upstream_mtls_image"]
        row = yaml.safe_load(FLEET_PINS.read_text())["components"]["oauth2-proxy-surface-upstream-mtls"]
        self.assertEqual(row["var"], "oauth2_proxy_surface_upstream_mtls_image")
        self.assertEqual(row["image_workflow"], ".github/workflows/oauth2-proxy-fips-image.yml")
        self.assertTrue(row["opt_in"])
        self.assertEqual(default, row["fleet"].replace("{{ ghcr_org }}", "usareur-af"))
        self.assertRegex(default, r"^ghcr\.io/usareur-af/goat-oauth2-proxy-fips:sha-[0-9a-f]{7}@sha256:[0-9a-f]{64}$")
        self.assertTrue(row["source_commit"].startswith(default.split(":sha-")[1][:7]))

    def test_the_ledger_records_the_image_the_container_runs(self):
        dep = yaml.safe_load(META.read_text())["dependencies"][0]["vars"]
        self.assertEqual(dep["rollback_ref"], RUN_IMAGE)
        promote = next(t for t in yaml.safe_load(TASKS.read_text())
                       if t.get("name", "").startswith("oauth2-proxy-surface | record deploy convergence"))
        self.assertEqual(promote["vars"]["rollback_ref"], RUN_IMAGE)
        compose = COMPOSE.read_text()
        self.assertIn('image: "%s"' % RUN_IMAGE, compose)


if __name__ == "__main__":
    unittest.main()
