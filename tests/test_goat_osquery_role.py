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

    def test_file_integrity_and_deleted_binaries_run_on_both_tiers(self):
        # A no-BTF host has no Falco, so these two are its only file-integrity
        # and dropped-binary view: both stay in the reduced pack.
        qs = {q["name"]: q for q in self.d["goat_osquery_queries"]}
        fim = qs["goat_config_files"]
        for pattern in ("'/etc/goat%/%%'", "'/etc/osquery/%%'", "'/etc/falco/%%'", "'/etc/audit/%%'"):
            self.assertIn(f"f.path LIKE {pattern}", fim["query"])
        self.assertIn("THEN h.sha256 ELSE '' END AS sha256", fim["query"])
        # A file others may not read (0600, 0640) is recorded by ctime and size,
        # not by a hash the event log would carry to readers the file does not
        # have. Only the others digit decides: a group's members are not known.
        self.assertIn("THEN '' ELSE f.ctime END AS ctime", fim["query"])
        self.assertIn("THEN '' ELSE f.size END AS size", fim["query"])
        self.assertNotIn("substr(f.mode, -2, 1)", fim["query"])
        self.assertEqual(fim["query"].count("substr(f.mode, -1, 1) IN ('4', '5', '6', '7')"), 3)
        self.assertIn("f.mode, f.uid, f.gid", fim["query"])
        self.assertIn("f.type = 'regular'", fim["query"])
        # SVIDs rotate on their own; hashing them would be a change every rotation.
        self.assertIn("f.path NOT LIKE '/etc/goat-svid/%'", fim["query"])
        dq = qs["processes_binary_deleted"]["query"]
        self.assertIn("p.on_disk = 0", dq)
        # osquery checks a process's path on the host. That stands for the host's
        # mount namespace (pid 1's); any other process (a sandboxed systemd unit,
        # its children, a container) is checked in its own root, so a container
        # binary that exists only in its image is not reported.
        self.assertIn("JOIN process_namespaces n USING (pid)", dq)
        self.assertIn("n.mnt_namespace = (SELECT mnt_namespace FROM process_namespaces WHERE pid = 1)", dq)
        self.assertIn("OR NOT EXISTS (SELECT 1 FROM file f WHERE f.path = '/proc/' || p.pid || '/root' || p.path)", dq)
        for name in ("goat_config_files", "processes_binary_deleted"):
            self.assertTrue(qs[name]["reduced_interval"], name)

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


    def test_a_start_in_the_same_second_as_the_newest_write_counts_as_stale(self):
        # ActiveEnterTimestamp and stat %Y are whole seconds: osqueryd started
        # in the second the newest file was written may not have loaded it.
        tasks = (ROLE / "tasks/install.yml").read_text()
        self.assertIn('if [ "$newest" -ge "$started" ]; then echo stale;', tasks)
        self.assertNotIn('"$newest" -gt "$started"', tasks)

if __name__ == "__main__":
    unittest.main()
