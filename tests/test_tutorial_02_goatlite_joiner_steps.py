#!/usr/bin/env python3
"""Tutorial 2's "Before the real run" covers a founder that started as a goatlite.

A goatlite has goatlite.yaml and no ops/goatbuilder/goatbuilder.yaml, so
`standup --site <joiner>` and `join-node` stop with GB-244 until the goatlite is
grown and the joining site is declared there. With assay_probe_enabled on, the
standup preflight refuses a joining site with no netbird_acl_tests entry. And a
joining group added to the pins file has no pins.yml until generate-pins.py
writes it, so phase 5's compose run has no image to pull.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs/tutorials/02-first-federated-node.md"


def section(text, heading):
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return m.group(1) if m else ""


class GoatliteJoinerSteps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = section(PAGE.read_text(), "Before the real run")

    def test_a_goatlite_founder_is_grown_and_declares_the_joining_site(self):
        s = self.s
        grow = s.find("goatbuilder grow --yes")
        self.assertGreaterEqual(grow, 0, "grow the goatlite into ops/goatbuilder/goatbuilder.yaml")
        self.assertIn("ops/goatbuilder/goatbuilder.yaml", s)
        decl = s.find("role: joiner", grow)
        self.assertGreater(decl, grow, "then declare the joining site in the grown config")
        self.assertIn("joins: <founder-site>", s)
        self.assertIn("GB-244", s, "names the refusal a reader without it meets")

    def test_the_joining_site_has_acl_assertions(self):
        s = self.s
        self.assertIn("netbird_acl_tests", s)
        self.assertIn("assay_probe_enabled", s)
        i = s.find("netbird_acl_tests")
        self.assertIn("<joiner-site>:", s[i:i + 1200])

    def test_the_pins_are_generated_after_the_joining_group_is_added(self):
        s = self.s
        lite = s.find("ops/pins/lite-pins.yaml")
        gen = s.find("python3 ops/pins/generate-pins.py", lite)
        self.assertGreater(gen, lite, "generate-pins.py runs after the group is added")
        self.assertIn("group_vars/<joiner node>_hosts/pins.yml", s)


if __name__ == "__main__":
    unittest.main()
