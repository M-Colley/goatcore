#!/usr/bin/env python3
"""The VM harness sets each lab VM's clock from this machine's before the standup.

A QEMU guest boots with its clock read from an emulated RTC that counts whole seconds,
so a lab box can start up to a second out. Chrony first starts in standup phase 5
(ops/ansible/site-bootstrap.yml, role ntp-hygiene), and that role steps the clock only
when no container runs yet, so a lab box could reach phase 5's smoke-test ceiling
(chrony_smoketest_offset_s, 0.1 s) still slewing. The harness, in lab runs only, sets
each VM's clock once after cloud-init and before the first standup step. The time is
sent on standard input after both ssh hops are open, so connection time is not in it.
The real machine (--node-address) keeps its own clock. The product ceiling is unchanged.
"""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")


class LabClock(unittest.TestCase):
    def setUp(self):
        self.text = SCRIPT.read_text()
        self.code = [l for l in self.text.splitlines() if not l.lstrip().startswith("#")]

    def line_of(self, pattern):
        return next(i for i, l in enumerate(self.code) if re.search(pattern, l))

    def test_each_lab_vm_clock_is_set_after_cloud_init_and_before_the_first_step(self):
        cloud_init = self.line_of(r"cloud-init status --wait")
        clock = self.line_of(r"^for h in \$HOSTS; do lab_clock ")
        first_step = self.line_of(r"^\s*step [a-z0-9-]+ ")
        self.assertLess(cloud_init, clock)
        self.assertLess(clock, first_step)

    def test_the_time_is_sent_after_the_connection_opens(self):
        fn = self.text[self.text.index("lab_clock() {"):]
        fn = fn[:fn.index("\n}\n")]
        self.assertIn("read t", fn)
        self.assertIn("date -u +%s.%N", fn)
        self.assertRegex(fn, r"sudo -n date -u -s @")

    def test_the_real_machine_keeps_its_own_clock(self):
        fn = self.text[self.text.index("lab_clock() {"):]
        fn = fn[:fn.index("\n}\n")]
        self.assertIn('[ -n "$REAL" ] && [ "$1" = "$REAL_N" ] && return 0', fn)

    def test_the_run_record_says_the_lab_set_the_clock(self):
        self.assertRegex(self.text, r'DECLS\+=\("each lab VM\'s clock was set from this machine\'s')

    def test_the_product_ceiling_is_unchanged(self):
        defaults = (ROOT / "ops/ansible/roles/ntp-hygiene/defaults/main.yml").read_text()
        self.assertRegex(defaults, r"(?m)^chrony_smoketest_offset_s: 0\.1\b")
        self.assertNotIn("chrony_smoketest_offset_s", self.text)

    def test_the_script_still_parses(self):
        p = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)


if __name__ == "__main__":
    unittest.main()
