"""A site publishes its SPIRE bundle endpoint on the host only when it federates with
the goatnet's other sites, and then on its own mesh address only.

ADR 1164 D2: a sibling site's server refreshes this site's bundle from its bundle
endpoint, so a site that federates publishes that endpoint on its mesh address. The
spire role renders docker-compose.spire-bundle.yml, which every compose call for
spire-server passes. A site that does not publish gets no port from it, so its
spire-server keeps the config it had and is not recreated; the host port is not
8443, which Traefik's enrollment entrypoint holds on loopback. A site that
publishes on any address but its own mesh address, or without federation on, is
refused before anything is rendered.

Each case runs the role's tasks/bundle-endpoint.yml, with its template, on localhost
with ansible-playbook (the defaults it reads from the role's defaults file) and
reads the rendered overlay.

Checked:
  - not published: the overlay names spire-server with no port;
  - published on the mesh address: one port, <mesh address>:8444 to the endpoint;
  - published on 0.0.0.0, on loopback, or with federation off: refused, nothing rendered;
  - published on a host that does not allow binding an address it does not hold yet
    (net.ipv4.ip_nonlocal_bind, which the mesh address needs at boot): refused.

Run: python3 -m pytest tests/test_spire_bundle_endpoint.py
"""
import getpass
import grp
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / "ops/ansible/roles/spire/defaults/main.yml"
MESH = "100.127.0.5"


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class BundleEndpoint(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def run_with(self, **v):
        play = self.tmp / "play.yml"
        defaults = yaml.safe_load(DEFAULTS.read_text())
        base = {
            "spire_compose_dir": str(self.tmp),
            "spire_overlay_owner": getpass.getuser(),
            "spire_overlay_group": grp.getgrgid(os.getgid()).gr_name,
            "mesh_ip_a": MESH,
            "spire_federation_bundle_host_port": defaults["spire_federation_bundle_host_port"],
            "spire_federation_bundle_endpoint_port": defaults["spire_federation_bundle_endpoint_port"],
            "spire_federation_bundle_host_bind": defaults["spire_federation_bundle_host_bind"],
            "spire_federation_publish_bundle_endpoint": defaults["spire_federation_publish_bundle_endpoint"],
            "spire_federation_enabled": defaults["spire_federation_enabled"],
            "spire_nonlocal_bind_proc": str(self.tmp / "ip_nonlocal_bind"),
        }
        (self.tmp / "ip_nonlocal_bind").write_text(v.pop("_nonlocal", "1") + "\n")
        base.update(v)
        play.write_text(textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars: {json.dumps(base)}
              tasks:
                - ansible.builtin.include_role:
                    name: spire_bundle
                    tasks_from: bundle-endpoint.yml
            """))
        # The task file and its template alone, as a role with no dependencies.
        role = self.tmp / "roles/spire_bundle"
        for sub_dir, name in (("tasks", "bundle-endpoint.yml"), ("templates", "docker-compose.spire-bundle.yml.j2")):
            (role / sub_dir).mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / "ops/ansible/roles/spire" / sub_dir / name, role / sub_dir / name)
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_ROLES_PATH=str(self.tmp / "roles"))
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)], env=env, capture_output=True, text=True)
        out = self.tmp / "docker-compose.spire-bundle.yml"
        return r, (yaml.safe_load(out.read_text()) if out.exists() else None)

    def test_a_site_that_does_not_publish_adds_no_port(self):
        r, doc = self.run_with()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(doc, {"services": {"spire-server": {}}})

    def test_a_federating_site_publishes_on_its_mesh_address(self):
        r, doc = self.run_with(spire_federation_publish_bundle_endpoint=True, spire_federation_enabled=True,
                               spire_federation_bundle_host_bind=MESH)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(doc, {"services": {"spire-server": {"ports": [f"{MESH}:8444:8443"]}}})

    def test_a_host_that_cannot_bind_its_mesh_address_at_boot_is_refused(self):
        r, doc = self.run_with(spire_federation_publish_bundle_endpoint=True, spire_federation_enabled=True,
                               spire_federation_bundle_host_bind=MESH, _nonlocal="0")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("ip_nonlocal_bind", r.stdout)
        self.assertIsNone(doc)

    def test_any_other_address_or_federation_off_is_refused(self):
        for bind, enabled in (("0.0.0.0", True), ("127.0.0.1", True), ("192.0.2.7", True), (MESH, False)):
            r, doc = self.run_with(spire_federation_publish_bundle_endpoint=True, spire_federation_enabled=enabled,
                                   spire_federation_bundle_host_bind=bind)
            self.assertNotEqual(r.returncode, 0, (bind, enabled, r.stdout))
            self.assertIn("on its own mesh address", r.stdout, (bind, enabled))
            self.assertIsNone(doc, (bind, enabled))


if __name__ == "__main__":
    unittest.main()
