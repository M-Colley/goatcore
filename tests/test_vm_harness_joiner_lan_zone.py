#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh: a joining site gets its own LAN zone file.

The harness copies the founder's group_vars to the joining site, which turns the
site's LAN DNS (lan-coredns) on. join-node builds it at the joining site from
ops/dns/<site>/<zone>.hosts, and refuses the run before any phase when that file
is missing or lacks the name the play's smoke test asks, mgmt-<site>-01.<zone>
(GB-520). The step that writes it is run here, as the harness writes it, against
a founder's zone file and against none."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
FOUNDER_ZONE = "192.0.2.1    mgmt-zagros-01.zagros.lan\n192.0.2.1    netbird.zagros.lan\n"


class JoinerLanZone(unittest.TestCase):
    def zone_step(self):
        line = next(l for l in SCRIPT.read_text().splitlines()
                    if "ops/dns/$JSITE/$zone.hosts" in l and "on_laptop" in l)
        cmd = re.search(r'on_laptop "cd ~/goatcore && (.*)"$', line).group(1)
        for k, v in (("$JSITE", "beta"), ("$NET", "zagros"), ("$NODE_ADDR", "10.88.0.3"), ("$zone", "zagros.lan")):
            cmd = cmd.replace(k, v)
        return cmd.replace("\\$", "$")

    def run_step(self, founder_zone):
        with tempfile.TemporaryDirectory() as d:
            if founder_zone is not None:
                (Path(d) / "ops/dns/zagros").mkdir(parents=True)
                (Path(d) / "ops/dns/zagros/zagros.lan.hosts").write_text(founder_zone)
            p = subprocess.run(["bash", "-c", self.zone_step()], cwd=d, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            founder = Path(d) / "ops/dns/zagros/zagros.lan.hosts"
            if founder_zone is not None:
                self.assertEqual(founder.read_text(), founder_zone, "the founder's file is unchanged")
            return (Path(d) / "ops/dns/beta/zagros.lan.hosts").read_text()

    def test_the_joiner_zone_is_the_founders_with_its_own_smoke_test_name(self):
        self.assertEqual(self.run_step(FOUNDER_ZONE), FOUNDER_ZONE + "10.88.0.3    mgmt-beta-01.zagros.lan\n")

    def test_without_a_founder_zone_it_carries_the_smoke_test_name_alone(self):
        self.assertEqual(self.run_step(None), "10.88.0.3    mgmt-beta-01.zagros.lan\n")

    def test_a_second_run_writes_the_name_once(self):
        once = self.run_step(FOUNDER_ZONE + "10.88.0.9    mgmt-beta-01.zagros.lan\n")
        self.assertEqual(once.count("mgmt-beta-01.zagros.lan"), 1, once)
        self.assertIn("10.88.0.3    mgmt-beta-01.zagros.lan\n", once)


if __name__ == "__main__":
    unittest.main()
