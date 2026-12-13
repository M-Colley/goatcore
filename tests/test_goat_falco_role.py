#!/usr/bin/env python3
"""goat-falco's rules name every field goat-edr's Falco adapter reads, and its
apt source is the one the site bundle mirrors.

goat-edr's Falco adapter (crates/goat-edr/src/falco.rs) translates a Falco JSON
line from its output_fields, and Falco puts a field there only when the rule's
output names it. So every field the adapter's table lists (the first of each
"else" chain) is in goat_falco_output_fields, which every goat rule's output
names (roles/goat-falco/tests/render.yml checks the rendered rules), except the
network fields while no goat rule watches a network system call. The role's
apt key pin and package list are the ones ops/goatbuilder/apt-sources.yaml
names for Falco."""
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/goat-falco"
# Fields the adapter reads that no goat rule needs yet, with the reason.
NOT_NAMED = {
    f: "no goat rule watches a network system call yet"
    for f in ("fd.l4proto", "fd.lip", "fd.lport", "fd.rip", "fd.rport")
}


def adapter_fields():
    """The fields of falco.rs's table, without the fallbacks in "(else ...)"."""
    out = []
    for line in (ROOT / "crates/goat-edr/src/falco.rs").read_text().splitlines():
        m = re.match(r"//! \| (`.*?) \|", line)
        if not m or m.group(1).startswith("`Field"):
            continue
        cell = re.sub(r"\(else [^)]*\)", "", m.group(1))
        out += re.findall(r"`([a-z0-9_.]+)`", cell)
    return out


class GoatFalco(unittest.TestCase):
    def setUp(self):
        self.defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())

    def test_the_rules_name_every_field_the_adapter_reads(self):
        fields = adapter_fields()
        self.assertIn("evt.type", fields)
        named = set(self.defaults["goat_falco_output_fields"])
        missing = [f for f in fields if f not in named and f not in NOT_NAMED]
        self.assertEqual(missing, [], "add them to goat_falco_output_fields")

    def test_the_bundle_mirrors_the_role_s_source_with_its_key_pin(self):
        src = yaml.safe_load((ROOT / "ops/goatbuilder/apt-sources.yaml").read_text())["sources"]["falco"]
        self.assertEqual(src["uri"], self.defaults["goat_falco_apt_uri"])
        self.assertEqual(src["key_url"], self.defaults["goat_falco_apt_key_url"])
        self.assertEqual(src["key_sha256"], "goat-falco:goat_falco_apt_key_sha256")
        self.assertEqual(src["packages"], "goat-falco:goat_falco_packages")
        self.assertRegex(self.defaults["goat_falco_apt_key_sha256"], r"^[0-9a-f]{64}$")

    def test_the_health_timer_writes_the_unit_state_series_edr_sensor_stopped_reads(self):
        sh = (ROLE / "templates/goat-falco-health.sh.j2").read_text()
        self.assertIn("goat_edr_sensor_falco.prom", sh)
        self.assertIn('goat_edr_sensor_unit_active{sensor="falco",unit="{{ goat_falco_service }}"} $up', sh)
        self.assertIn('mktemp "$out.XXXXXX"', sh)
        self.assertEqual(self.defaults["goat_falco_health_interval"], "60s")

    def test_it_is_off_until_a_goatnet_turns_it_on_and_rules_are_detect_only(self):
        self.assertIs(self.defaults["goat_falco_enabled"], False)
        self.assertEqual(self.defaults["goat_falco_rules_mode"], "detect-only")
        self.assertEqual(self.defaults["goat_falco_service"], "falco-modern-bpf.service")


if __name__ == "__main__":
    unittest.main()
