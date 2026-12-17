#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The object store's certificate and name (minio_service_host, minio_service_host_entry).

The MinIO role's checks (roles/minio/tasks/tls.yml) run here with real certificates,
up to the first step that needs root. The compose files of the store's clients are
rendered by ansible-playbook with and without the host entry.

Run: python3 -m pytest tests/test_storage_tls_name_and_leaf.py
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

REPO = Path(__file__).resolve().parents[1]
ANS = REPO / "ops/ansible"
TLS = ANS / "roles/minio/tasks/tls.yml"
EXAMPLE = ANS / "group_vars/_examples/zagros_hosts"
HOST = "minio.zagros.zagros.lan"
ENTRY = HOST + ":192.0.2.10"
BLOCK = ("# BEGIN goat minio storage name (rendered by the minio role; do not edit)\n{}    " + HOST
         + "\n# END goat minio storage name (rendered by the minio role; do not edit)\n")
CLIENTS = {
    "writer": ("roles/audit-subscriber/templates/docker-compose.yml.j2", "roles/audit-subscriber/defaults/main.yml"),
    "portal": ("roles/goat-zenoh-portal/templates/docker-compose.yml.j2", "roles/goat-zenoh-portal/defaults/main.yml"),
    "obs-host": ("roles/obs-host/templates/docker-compose.yml.j2", "roles/obs-host/defaults/main.yml"),
    "goat-obs": ("../compose/goat-obs/docker-compose.yml", None),
    "prometheus": ("../compose/mgmt-host/docker-compose.minio-tls.yml", None),
}


def sh(*argv, **kw):
    return subprocess.run(argv, check=True, capture_output=True, text=True, **kw)


@unittest.skipUnless(shutil.which("ansible-playbook") and shutil.which("openssl"), "needs ansible-playbook and openssl")
class StorageTls(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def play(self, tasks, variables):
        doc = [{"hosts": "localhost", "gather_facts": False, "vars": variables, "tasks": tasks}]
        (self.tmp / "play.yml").write_text(yaml.safe_dump(doc))
        env = dict(os.environ, ANSIBLE_FILTER_PLUGINS=str(ANS / "filter_plugins"), LC_ALL="C.UTF-8",
                   ANSIBLE_LOCALHOST_WARNING="false", GOAT_LEAF_DIR=str(self.tmp / "leaves"))
        done = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(self.tmp / "play.yml")],
                              cwd=self.tmp, env=env, capture_output=True, text=True, check=False)
        self.out = " ".join((done.stdout + done.stderr).split())
        return done.returncode

    def mint(self, name=HOST):
        d = self.tmp / "leaves"
        d.mkdir()
        curve = ("-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes")
        sh("openssl", "req", "-x509", *curve, "-subj", "/CN=zagros-ca", "-days", "2",
           "-keyout", str(d / "ca.key"), "-out", str(d / "ca.pem"))
        sh("openssl", "req", *curve, "-subj", "/CN=" + name, "-keyout", str(d / "minio-key.pem"), "-out", str(d / "r.csr"))
        (d / "ext").write_text(f"subjectAltName=DNS:{name}\nextendedKeyUsage=serverAuth\n")
        sh("openssl", "x509", "-req", "-in", str(d / "r.csr"), "-CA", str(d / "ca.pem"), "-CAkey", str(d / "ca.key"),
           "-CAcreateserial", "-days", "1", "-extfile", str(d / "ext"), "-out", str(d / "minio-cert.pem"))

    def check(self, **override):
        defaults = yaml.safe_load((ANS / "roles/minio/defaults/main.yml").read_text())
        keep = {k: v for k, v in defaults.items() if k.startswith(("minio_tls", "minio_service", "minio_s3", "minio_api"))}
        hosts = self.tmp / "hosts"
        if not hosts.exists():
            hosts.write_text("127.0.0.1    localhost\n")
        tasks = yaml.safe_load(TLS.read_text())
        root = [t["name"] for t in tasks].index("Create protected storage TLS directory")
        return self.play(tasks[:root], {**keep, "site_id": "zagros", "minio_service_host": HOST,
                                        "minio_tls_ca_src": str(self.tmp / "leaves/ca.pem"),
                                        "minio_hosts_file": str(hosts), "minio_service_host_entry": ENTRY, **override})

    def test_the_minted_leaf_is_found_and_the_host_learns_the_name_once(self):
        self.mint()
        self.assertEqual(self.check(), 0, getattr(self, "out", ""))
        self.assertEqual(self.check(), 0, self.out)
        self.assertEqual((self.tmp / "hosts").read_text(), "127.0.0.1    localhost\n" + BLOCK.format("192.0.2.10"))

    def test_other_names_on_a_line_with_the_storage_name_stay(self):
        self.mint()
        line = f"192.0.2.10    zagros portal.zagros.lan {HOST}\n"
        (self.tmp / "hosts").write_text(line)
        self.assertEqual(self.check(), 0, getattr(self, "out", ""))
        self.assertEqual((self.tmp / "hosts").read_text(), line + BLOCK.format("192.0.2.10"))
        self.assertEqual(self.check(minio_service_host_entry=""), 0, self.out)
        self.assertEqual((self.tmp / "hosts").read_text(), line)

    def test_a_changed_address_replaces_the_line(self):
        self.mint()
        self.assertEqual(self.check(), 0, getattr(self, "out", ""))
        self.assertEqual(self.check(minio_service_host_entry=HOST + ":192.0.2.11"), 0, self.out)
        self.assertEqual((self.tmp / "hosts").read_text(), "127.0.0.1    localhost\n" + BLOCK.format("192.0.2.11"))

    def test_without_an_entry_the_hosts_file_is_left_alone(self):
        self.mint()
        self.assertEqual(self.check(minio_service_host_entry=""), 0, getattr(self, "out", ""))
        self.assertEqual((self.tmp / "hosts").read_text(), "127.0.0.1    localhost\n")

    def test_a_missing_leaf_names_the_mint_command(self):
        self.assertNotEqual(self.check(), 0)
        self.assertIn("ops/scripts/mint-site-certs.sh zagros --only minio", self.out)
        self.assertIn("minio-cert.pem", self.out)

    def test_an_entry_for_another_name_is_refused(self):
        self.mint()
        for entry in ("other.zagros.lan:192.0.2.10", HOST, HOST + ":nowhere"):
            with self.subTest(entry=entry):
                self.assertNotEqual(self.check(minio_service_host_entry=entry), 0)
                self.assertIn("minio_service_host_entry is", self.out)

    def test_a_leaf_for_another_name_is_refused(self):
        self.mint("other.zagros.lan")
        self.assertNotEqual(self.check(), 0)
        self.assertIn("ostname mismatch", self.out)

    def render(self, client, **override):
        template, defaults = CLIENTS[client]
        out = self.tmp / f"{client}.yml"
        role = ANS / Path(template).parents[1]
        tasks = [{"ansible.builtin.include_vars": {"file": str(ANS / defaults)}}] if defaults else []
        tasks.append({"ansible.builtin.template": {"src": str((ANS / template).resolve()), "dest": str(out), "mode": "0600"}})
        image = "registry.example/x@sha256:" + "1" * 64
        code = self.play(tasks, {"site_id": "zagros", "site_dns_zone": "zagros.lan", "ghcr_org": "example", "mesh_ip_a": "192.0.2.10",
                                 "audit_subscriber_image": image, "portal_image": image, "role_path": str(role),
                                 # What the roles' own tasks find out on a host.
                                 "portal_ca_root_cert_flag_effective": "--ca-root-cert",
                                 "ansible_date_time": {"iso8601": "2026-01-01T00:00:00Z"},
                                 "_obs_bind_ips": ["127.0.0.1"], "obs_blackbox_image": image,
                                 "obs_storage_tier": "nvme", "minio_service_host": HOST, **override})
        self.assertEqual(code, 0, self.out)
        services = yaml.safe_load(out.read_text())["services"]
        return {name: svc.get("extra_hosts", []) for name, svc in services.items()}

    def test_every_client_of_the_store_gets_the_entry(self):
        for client in CLIENTS:
            with self.subTest(client=client):
                with_entry = self.render(client, minio_tls_enabled=True, minio_service_host_entry=ENTRY)
                self.assertIn(ENTRY, json.dumps(with_entry))
                self.assertNotIn(HOST, json.dumps(self.render(client, minio_tls_enabled=True)))
                if client != "prometheus":  # that file is used only with storage TLS
                    self.assertNotIn(HOST, json.dumps(self.render(client, minio_service_host_entry=ENTRY)))

    def test_the_console_route_uses_the_address_and_checks_the_name(self):
        for entry, url in (("", f"https://{HOST}:9001"), (ENTRY, "https://192.0.2.10:9001"),
                           (HOST + ":2001:db8::10", "https://[2001:db8::10]:9001")):
            with self.subTest(entry=entry):
                out = self.tmp / "route.yml"
                code = self.play([{"ansible.builtin.template": {
                    "src": str(ANS / "roles/minio/templates/traefik-minio.yml.j2"), "dest": str(out), "mode": "0600"}}],
                    {**yaml.safe_load((ANS / "roles/minio/defaults/main.yml").read_text()),
                     "site_id": "zagros", "site_dns_zone": "zagros.lan", "mesh_ip_a": "192.0.2.10", "minio_tls_enabled": True,
                     "minio_service_host": HOST, "minio_service_host_entry": entry})
                self.assertEqual(code, 0, self.out)
                http = yaml.safe_load(out.read_text())["http"]
                (service,) = http["services"].values()
                self.assertEqual(service["loadBalancer"]["servers"], [{"url": url}])
                (transport,) = http["serversTransports"].values()
                self.assertEqual(transport["serverName"], HOST)

    def test_the_example_site_agrees_with_its_certificate_and_zone(self):
        site = yaml.safe_load((EXAMPLE / "minio.yml").read_text())
        leaves = yaml.safe_load((EXAMPLE / "site-files/certs.yaml.example").read_text())["leaves"]
        leaf = next(row for row in leaves if row["name"] == "minio")
        self.assertEqual((leaf["eku"], leaf["sans"]), ("serverAuth", [site["minio_service_host"]]))
        self.assertIn(site["minio_service_host"], (EXAMPLE / "site-files/lan.hosts.example").read_text().split())
        self.assertNotIn("minio_tls_enabled", site)


if __name__ == "__main__":
    unittest.main()
