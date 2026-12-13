#!/usr/bin/env python3
"""goat-osquery writes where goat-edr's osquery adapter reads, runs only
differential queries, and its apt source is the one the site bundle mirrors.

goat-edr's osquery adapter (crates/goat-edr/src/osquery.rs) translates the
differential lines of osqueryd's results log and keeps a snapshot line
untranslated, so every goat query is differential (roles/goat-osquery/tests/
render.yml checks the rendered packs) and the results path is the adapter's.
The reduced pack, for a no-BTF host, is a subset run no more often."""
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/goat-osquery"


class GoatOsquery(unittest.TestCase):
    def setUp(self):
        self.d = yaml.safe_load((ROLE / "defaults/main.yml").read_text())

    def test_results_go_where_the_adapter_reads(self):
        src = (ROOT / "crates/goat-edr/src/osquery.rs").read_text()
        # The default is osqueryd's file under the log directory.
        self.assertEqual(self.d["goat_osquery_results_path"], "{{ goat_osquery_log_dir }}/osqueryd.results.log")
        self.assertIn(f"`{self.d['goat_osquery_log_dir']}/osqueryd.results.log`", src)

    def test_the_reduced_pack_is_a_subset_never_run_more_often(self):
        qs = self.d["goat_osquery_queries"]
        self.assertEqual(len({q["name"] for q in qs}), len(qs))
        reduced = [q for q in qs if q["reduced_interval"]]
        self.assertTrue(0 < len(reduced) < len(qs))
        for q in reduced:
            self.assertGreaterEqual(q["reduced_interval"], q["interval"], q["name"])
        for q in qs:
            self.assertTrue(q["query"].rstrip().endswith(";"), q["name"])
            self.assertNotRegex(q["query"], r"(?i)\b(time|size|uptime)\b,", q["name"])

    def test_the_bundle_mirrors_the_role_s_source_with_its_key_pin(self):
        src = yaml.safe_load((ROOT / "ops/goatbuilder/apt-sources.yaml").read_text())["sources"]["osquery"]
        self.assertEqual(src["uri"], self.d["goat_osquery_apt_uri"])
        self.assertEqual(src["key_url"], self.d["goat_osquery_apt_key_url"])
        self.assertEqual(src["key_sha256"], "goat-osquery:goat_osquery_apt_key_sha256")
        self.assertEqual(src["packages"], "goat-osquery:goat_osquery_packages")
        self.assertRegex(self.d["goat_osquery_apt_key_sha256"], r"^[0-9a-f]{64}$")

    def test_the_health_timer_writes_the_unit_state_series_edr_sensor_stopped_reads(self):
        sh = (ROLE / "templates/goat-osquery-health.sh.j2").read_text()
        self.assertIn("goat_edr_sensor_osquery.prom", sh)
        self.assertIn('goat_edr_sensor_unit_active{sensor="osquery",unit="{{ goat_osquery_service }}"} $up', sh)
        self.assertEqual(self.d["goat_osquery_health_interval"], "60s")

    def test_it_is_off_until_a_goatnet_turns_it_on(self):
        self.assertIs(self.d["goat_osquery_enabled"], False)
        self.assertEqual(self.d["goat_osquery_pack_set"], "auto")


if __name__ == "__main__":
    unittest.main()
