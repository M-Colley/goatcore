#!/usr/bin/env python3
"""The dead-man rows require the services whose heartbeat they judge.

Prometheus's Watchdog rule, routed through Alertmanager, is the dead-man
heartbeat. A row that judges where that heartbeat goes (its receiver, or the
receiver's placement) has nothing to judge at a site that declares Prometheus
or Alertmanager absent: it reads N/A there, as `deadman-switch-firing` does,
never a FAIL ("none") and never a PASS read from a file that is not there."""
import importlib.util
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROWS = yaml.safe_load((ROOT / "ops/validation/acceptance-tests.yaml").read_text())["tests"]
sys.path.insert(0, str(ROOT / "ops/validation"))
spec = importlib.util.spec_from_file_location("run_acceptance", ROOT / "ops/validation/run-acceptance.py")
RUN = importlib.util.module_from_spec(spec)
spec.loader.exec_module(RUN)

DEADMAN = [t for t in ROWS if t.get("aspect") == "observability/alerting-deadman"]


class DeadmanRowsRequirePrometheus(unittest.TestCase):
    def test_every_deadman_row_requires_prometheus_and_alertmanager(self):
        self.assertTrue(DEADMAN, "no dead-man rows found")
        for t in DEADMAN:
            with self.subTest(row=t["id"]):
                self.assertLessEqual({"prometheus", "alertmanager"}, set(t.get("requires", [])))

    def test_the_off_site_row_reads_na_where_prometheus_is_declared_absent(self):
        row = next(t for t in DEADMAN if t["id"] == "deadman-receiver-is-off-site")
        detail = RUN.absent_detail(row, {"prometheus", "alertmanager"}, {})
        self.assertEqual(detail, "declared absent on this site: alertmanager, prometheus")


if __name__ == "__main__":
    unittest.main()
