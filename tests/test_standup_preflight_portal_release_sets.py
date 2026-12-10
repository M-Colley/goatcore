#!/usr/bin/env python3
"""The config preflight asks for the portal's release-set decision.

A goatnet whose portal renders a release-set registry either declares its own
sets (portal_release_sets) or takes the example registry on purpose
(portal_release_sets_use_example: true). Without either, phase 12's portal role
stops at tasks/release-sets-guard.yml; phase 1 names the decision first (GB-573)."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("preflight", ROOT / "ops/scripts/standup-config-preflight.py")
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)

PORTAL = "site_id: acme\nportal_image: ghcr.io/example-org/goat-zenoh-portal@sha256:0\n"


class PortalReleaseSets(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.gv = Path(self._tmp.name) / "ops/ansible/group_vars"
        self._saved = (preflight.GV, list(preflight.FAILS))
        preflight.GV = self.gv
        preflight.FAILS.clear()

    def tearDown(self):
        preflight.GV = self._saved[0]
        preflight.FAILS[:] = self._saved[1]
        self._tmp.cleanup()

    def check(self, body):
        d = self.gv / "acme_hosts"
        d.mkdir(parents=True, exist_ok=True)
        (d / "vars.yml").write_text(body)
        preflight.FAILS.clear()
        preflight.check_portal_release_sets("acme_hosts", preflight.load_group("acme_hosts")[0])
        return list(preflight.FAILS)

    def test_no_decision_fails_naming_both_keys(self):
        fails = self.check(PORTAL)
        self.assertEqual(len(fails), 1, fails)
        for want in ("GB-573", "portal_release_sets", "portal_release_sets_use_example: true",
                     "group_vars/acme_hosts/data-access.yml"):
            self.assertIn(want, fails[0])

    def test_an_empty_list_is_no_decision(self):
        self.assertEqual(len(self.check(PORTAL + "portal_release_sets: []\n")), 1)

    def test_declared_sets_pass(self):
        self.assertEqual(self.check(PORTAL + "portal_release_sets:\n  - {set: s, prefix: p, members: []}\n"), [])

    def test_sets_given_by_reference_count_as_decided(self):
        # The role templates the reference; the preflight cannot see its value.
        self.assertEqual(self.check(PORTAL + 'portal_release_sets: "{{ my_sets }}"\n'), [])

    def test_taking_the_example_on_purpose_passes(self):
        self.assertEqual(self.check(PORTAL + "portal_release_sets_use_example: true\n"), [])

    def test_use_example_false_is_no_decision(self):
        self.assertEqual(len(self.check(PORTAL + "portal_release_sets_use_example: false\n")), 1)

    def test_the_example_goatnet_takes_the_example_by_default(self):
        for site in ("zagros", "zagros-b"):
            body = PORTAL.replace("site_id: acme", f"site_id: {site}")
            self.assertEqual(self.check(body), [], site)

    def test_the_release_reveal_turned_off_needs_no_sets(self):
        self.assertEqual(self.check(PORTAL + 'portal_release_sets_path: ""\n'), [])

    def test_a_group_without_the_portal_is_not_asked(self):
        self.assertEqual(self.check("site_id: acme\n"), [])


if __name__ == "__main__":
    unittest.main()
