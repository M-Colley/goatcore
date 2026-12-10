"""SpockCeilingRefused (ADR 1205 D10) reaches the Alertmanager of either monitoring stack.

A site's obs machine (obs-host role) installs an explicit list of goat-obs rule
files; the mgmt-host stack (observability role) installs its own rules dir plus
named goat-obs files. The ceiling alert was only in the mgmt-host rules, so a
site whose core node is scraped by an obs machine never raised it: a VM run
(cloud-horse a-i4-all-2) saw the count rise at beta's obs Prometheus and no
alert in its Alertmanager in ten minutes.
"""
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
GOAT_OBS = ROOT / "ops/compose/goat-obs/prometheus/rules"
MGMT = ROOT / "ops/compose/mgmt-host/monitoring/rules"
ALERT = "SpockCeilingRefused"


def alerts(path):
    doc = yaml.safe_load(path.read_text()) or {}
    return [r.get("alert") for g in doc.get("groups") or [] for r in g.get("rules") or []]


class CeilingAlert(unittest.TestCase):
    def test_the_obs_machine_installs_a_rule_file_that_defines_it(self):
        defaults = yaml.safe_load((ROOT / "ops/ansible/roles/obs-host/defaults/main.yml").read_text())
        files = [f for f in defaults["obs_rule_files"] if f not in (defaults.get("obs_rule_files_exclude") or [])]
        # A listed file absent from the tree is a site's to exclude (obs_rule_files_exclude), not this test's.
        holding = [f for f in files if (GOAT_OBS / f).exists() and ALERT in alerts(GOAT_OBS / f)]
        self.assertTrue(holding, f"no file in obs-host's obs_rule_files defines {ALERT}")

    def test_the_mgmt_host_stack_installs_it(self):
        tasks = (ROOT / "ops/ansible/roles/observability/tasks/main.yml").read_text()
        in_own_dir = any(ALERT in alerts(p) for p in MGMT.glob("*.yml"))
        copied = [m for m in re.findall(r"compose/goat-obs/prometheus/rules/([\w.-]+\.yml)", tasks)
                  if ALERT in alerts(GOAT_OBS / m)]
        self.assertTrue(in_own_dir or copied, f"the observability role installs no file defining {ALERT}")

    def test_it_has_one_home(self):
        homes = [p for d in (GOAT_OBS, MGMT) for p in sorted(d.glob("*.yml")) if ALERT in alerts(p)]
        self.assertEqual(len(homes), 1, f"{ALERT} is defined in {[str(p.relative_to(ROOT)) for p in homes]}")


if __name__ == "__main__":
    unittest.main()
