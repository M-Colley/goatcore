#!/usr/bin/env python3
"""The config preflight compares the audit subscriber's pin with the site's cutover.

The audit-subscriber pin row says, in `cutover:`, whether its image is the
metadata-only (V2) writer, from the image's io.goat.audit-subscriber.cutover
label; a deviation that pins another image may say so for that image. The
role's cutover gate (roles/audit-subscriber/tasks/cutover-gate.yml) refuses
the image unless audit_subscriber_v2_enabled agrees with the label, which a
joiner meets only in phase 13. The preflight names the mismatch in phase 3,
before the node changes (GB-612)."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("preflight", ROOT / "ops/scripts/standup-config-preflight.py")
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)

V1 = "ghcr.io/example-org/goat-audit-subscriber@sha256:1"
V2 = "ghcr.io/example-org/goat-audit-subscriber@sha256:2"


def pins(**devs):
    """A pin table whose fleet value is the V1 writer; `devs` are deviations."""
    row = {"var": "audit_subscriber_image", "cutover": "none", "fleet": V1}
    if devs:
        row["deviations"] = devs
    return {"goatnets": {"zagros": {"members": ["zagros_hosts", "zagros_b_hosts"]}},
            "components": {"audit-subscriber": row}}


class AuditSubscriberCutover(unittest.TestCase):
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

    def check(self, table, body="site_id: zagros-b\n"):
        d = self.gv / "zagros_b_hosts"
        d.mkdir(parents=True, exist_ok=True)
        (d / "vars.yml").write_text(body)
        preflight.FAILS.clear()
        preflight.check_audit_subscriber_cutover("zagros_b_hosts", preflight.load_group("zagros_b_hosts")[0], table)
        return list(preflight.FAILS)

    def test_a_goatnet_v2_pin_at_a_site_that_has_not_cut_over_is_refused(self):
        # The reported case: the goatnet's deviation pins the V2 writer, and a
        # joiner scaffolded from a site that had not cut over declares nothing.
        fails = self.check(pins(zagros={"value": V2, "cutover": "v2", "reason": "r"}))
        self.assertEqual(len(fails), 1, fails)
        for want in ("GB-612", "deviation 'zagros'", "audit_subscriber_v2_enabled: true",
                     "group_vars/zagros_b_hosts/", "docs/operations/audit-replay-cutover.md",
                     "absent: true", "ops/pins/fleet-pins.yaml"):
            self.assertIn(want, fails[0])

    def test_a_site_that_has_cut_over_passes(self):
        self.assertEqual(self.check(pins(zagros={"value": V2, "cutover": "v2", "reason": "r"}),
                                    "site_id: zagros-b\naudit_subscriber_v2_enabled: true\n"), [])

    def test_the_member_deviation_wins_over_the_goatnets(self):
        # The site keeps the V1 writer by its own deviation: no cutover owed.
        table = pins(zagros={"value": V2, "cutover": "v2", "reason": "r"},
                     zagros_b_hosts={"value": V1, "cutover": "none", "reason": "r"})
        self.assertEqual(self.check(table), [])

    def test_a_deviation_without_cutover_inherits_the_rows(self):
        self.assertEqual(self.check(pins(zagros={"value": V1, "reason": "r"})), [])

    def test_the_subscriber_declared_absent_is_not_judged(self):
        self.assertEqual(self.check(pins(zagros_b_hosts={"absent": True, "reason": "r"})), [])

    def test_the_v2_flag_under_a_v1_pin_is_refused(self):
        # The gate refuses the other way too: an older image ignores the V2
        # settings and would keep storing message bodies.
        fails = self.check(pins(), "site_id: zagros-b\naudit_subscriber_v2_enabled: true\n")
        self.assertEqual(len(fails), 1, fails)
        self.assertIn("GB-612", fails[0])
        self.assertIn("the fleet value", fails[0])

    def test_the_flag_given_by_reference_is_not_judged(self):
        # The role templates the reference; the preflight cannot see its value.
        self.assertEqual(self.check(pins(zagros={"value": V2, "cutover": "v2", "reason": "r"}),
                                    'site_id: zagros-b\naudit_subscriber_v2_enabled: "{{ v2 }}"\n'), [])


if __name__ == "__main__":
    unittest.main()
