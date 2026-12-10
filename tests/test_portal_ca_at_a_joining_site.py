#!/usr/bin/env python3
"""A joining site's portal mints with its founder's CA.

A goatnet has one CA, its founder's: a joining site (join_founder_site in its
group_vars) is never given a CA of its own, and its leaves are signed by the
founder's (ops/scripts/mint-site-certs.sh, GB-588; mesh-enroll-host.yml reads
the root the same way). The portal role stages the CA root and the encrypted
CA key from the controller for its cert-mint (roles/goat-zenoh-portal,
real-mint mode), so at a joining site it reads the founder's, and at the
founder its own. The role's defaults are rendered here by ansible-playbook as
the role gives them."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / "ops/ansible/roles/goat-zenoh-portal/defaults/main.yml"

PLAY = """- hosts: localhost
  gather_facts: false
  vars_files: [{defaults}]
  tasks:
    - ansible.builtin.copy:
        dest: "{{{{ out }}}}"
        content: "{{{{ {{'root': portal_ca_root_src, 'key': portal_ca_key_src}} | to_json }}}}"
"""


def sources(**extra):
    with tempfile.TemporaryDirectory() as d:
        play = Path(d) / "play.yml"
        out = Path(d) / "out.json"
        play.write_text(PLAY.format(defaults=DEFAULTS))
        args = ["ansible-playbook", "-i", "localhost,", "-c", "local", str(play),
                "-e", f"out={out}", "-e", "goat_controller_state_dir=/state"]
        for k, v in extra.items():
            args += ["-e", f"{k}={v}"]
        r = subprocess.run(args, capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise AssertionError(r.stdout[-2000:] + r.stderr[-2000:])
        got = json.loads(out.read_text())
        got["root"] = got["root"].replace(str(Path(d)) + "/../", "")
        return got


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-core (CI installs it)")
class PortalCA(unittest.TestCase):
    def test_the_founder_mints_with_its_own_ca(self):
        self.assertEqual(sources(site_id="zagros"),
                         {"root": "enrollment/ca/zagros/root-cert.pem", "key": "/state/zagros-ca/ca.key.age"})

    def test_a_joining_site_mints_with_its_founders_ca(self):
        self.assertEqual(sources(site_id="beta", join_founder_site="zagros"),
                         {"root": "enrollment/ca/zagros/root-cert.pem", "key": "/state/zagros-ca/ca.key.age"})

    def test_an_empty_founder_name_is_the_sites_own(self):
        self.assertEqual(sources(site_id="zagros", join_founder_site="")["root"], "enrollment/ca/zagros/root-cert.pem")


if __name__ == "__main__":
    unittest.main()
