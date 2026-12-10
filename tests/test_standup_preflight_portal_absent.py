#!/usr/bin/env python3
"""The config preflight reads where the portal runs from the pins.

A site for which ops/pins/fleet-pins.yaml declares the portal absent runs no
portal play, so its group_vars owe none of the portal's keys, even when they
carry some of them: the portal checks are not run there. A site that runs the
portal is still held to them."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("preflight", ROOT / "ops/scripts/standup-config-preflight.py")
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)

PINS = """goatnets:
  acme:
    members: [acme_hosts, acme_b_hosts]
components:
  portal:
    var: portal_image
    fleet: "ghcr.io/example-org/goat-zenoh-portal@sha256:0"
    deviations:
      acme_b_hosts:
        absent: true
        reason: this site runs no portal
"""
KEYS = "site_id: {site}\nportal_cert_sign_ca_id: acme\n"


class PortalDeclaredAbsent(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        (root / "ops/pins").mkdir(parents=True)
        (root / "ops/pins/fleet-pins.yaml").write_text(PINS)
        self.gv = root / "ops/ansible/group_vars"
        self._saved = (preflight.GV, preflight.REPO, list(preflight.FAILS))
        preflight.GV, preflight.REPO = self.gv, root
        preflight.FAILS.clear()

    def tearDown(self):
        preflight.GV, preflight.REPO = self._saved[0], self._saved[1]
        preflight.FAILS[:] = self._saved[2]
        self._tmp.cleanup()

    def vars_of(self, group, site):
        d = self.gv / group
        d.mkdir(parents=True, exist_ok=True)
        (d / "vars.yml").write_text(KEYS.format(site=site))
        return preflight.load_group(group)[0]

    def test_a_site_that_declares_the_portal_absent_is_not_asked_for_it(self):
        v = self.vars_of("acme_b_hosts", "acme-b")
        preflight.check_portal_release_sets("acme_b_hosts", v)
        self.assertEqual(preflight.FAILS, [])

    def test_a_site_that_runs_the_portal_is_still_held_to_its_keys(self):
        v = self.vars_of("acme_hosts", "acme")
        preflight.check_portal_release_sets("acme_hosts", v)
        self.assertEqual(len(preflight.FAILS), 1, preflight.FAILS)
        self.assertIn("GB-573", preflight.FAILS[0])


if __name__ == "__main__":
    unittest.main()
