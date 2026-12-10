"""ops/e2e/vm/types/first-bite.sh: doctor --target first-bite --live (gate J20).

The VM type reads the machine with doctor after the first install, while the settings
capture on another interface, and after the rollback.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TYPE = ROOT / "ops/e2e/vm/types/first-bite.sh"


class DoctorLive(unittest.TestCase):
    src = TYPE.read_text()

    def step(self, name):
        line = next((l for l in self.src.splitlines() if l.strip().startswith(f"step {name} ")), None)
        self.assertIsNotNone(line, name)
        return line

    def test_each_doctor_step_runs_doctor_live(self):
        for name in ("doctor-live", "doctor-live-other-interface", "doctor-live-after-rollback"):
            self.assertTrue(self.step(name).rstrip().endswith('-- "${DOCTOR[@]}" --live'), name)

    def test_the_passing_reads_name_the_installed_archive_and_no_failed_first_bite_row(self):
        for name in ("doctor-live", "doctor-live-after-rollback"):
            line = self.step(name)
            self.assertIn('"$FB_LIVE_EXIT" "installed and capturing: $FB_FILE is in place"', line)
            self.assertIn('"!FAIL  first-bite $NODE"', line)

    def test_the_other_interface_is_read_as_not_declared(self):
        self.assertIn('step doctor-live-other-interface 1 "captures on eth9, not the declared tap0 (GB-416)"', self.src)

    def test_the_order_follows_the_machine_state(self):
        order = [m.group(1) for m in re.finditer(r"^\s*step ([a-z0-9-]+) ", self.src, re.M)]
        def at(n):
            return order.index(n)
        self.assertLess(at("decodes"), at("doctor-live"))
        self.assertLess(at("phase-13-other-interface"), at("doctor-live-other-interface"))
        self.assertLess(at("doctor-live-other-interface"), at("phase-13-put-right"))
        self.assertLess(at("decodes-after-rollback"), at("doctor-live-after-rollback"))

    def test_a_small_computer_expects_the_small_computer_rows_to_fail(self):
        self.assertIn('FB_LIVE_EXIT=0; [ "$VM_FAMILY" != small-computer ] || FB_LIVE_EXIT=1', self.src)


if __name__ == "__main__":
    unittest.main()
