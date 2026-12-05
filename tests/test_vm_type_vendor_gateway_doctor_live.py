#!/usr/bin/env python3
"""ops/e2e/vm/types/vendor-gateway.sh: doctor --target vendor-gateway --live (gate J19).

The VM type reads the machine with doctor once the bridge is installed and has carried a
track, and again after its service is stopped, when the row must say so.

Run: python3 -m pytest tests/test_vm_type_vendor_gateway_doctor_live.py
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TYPE = ROOT / "ops/e2e/vm/types/vendor-gateway.sh"


class DoctorLive(unittest.TestCase):
    src = TYPE.read_text()

    def step(self, name):
        line = next((l for l in self.src.splitlines() if l.strip().startswith(f"step {name} ")), None)
        self.assertIsNotNone(line, name)
        return line

    def test_each_doctor_step_runs_doctor_live(self):
        self.assertTrue(self.step("doctor-live").rstrip().endswith('-- "${DOCTOR[@]}" --live'))
        self.assertTrue(self.step("doctor-live-stopped").rstrip().endswith("-- vg_doctor_stopped"))

    def test_the_passing_read_names_the_installed_bridge_and_no_failed_row(self):
        line = self.step("doctor-live")
        self.assertIn('"$VG_LIVE_EXIT" "installed and running: picogrid-ecn $VG_VER"', line)
        self.assertIn('"!FAIL  vendor-bridges $NODE"', line)
        # The version the run expects is the one the public table pins (vendor-bridge-picogrid-ecn).
        pins = (ROOT / "ops/pins/fleet-pins.yaml").read_text()
        pinned = re.search(r'fleet: "USAREUR-AF/vendor-bridges@picogrid-ecn-v([0-9.]+)@', pins).group(1)
        self.assertIn(f"\nVG_VER={pinned}\n", self.src)

    def test_a_stopped_service_is_read_as_not_running(self):
        line = self.step("doctor-live-stopped")
        self.assertIn('step doctor-live-stopped 1 "vendor-bridges-picogrid-ecn.service is inactive/dead, not active/running"', line)
        fn = self.src[self.src.index("vg_doctor_stopped() {"):]
        fn = fn[:fn.index("\n}\n")]
        self.assertIn("systemctl stop vendor-bridges-picogrid-ecn.service", fn)
        self.assertIn('"${DOCTOR[@]}" --live', fn)

    def test_the_order_follows_the_machine_state(self):
        order = [m.group(1) for m in re.finditer(r"^\s*step ([a-z0-9-]+) ", self.src, re.M)]
        at = order.index
        self.assertLess(at("bridges-a-track"), at("doctor-live"))
        self.assertLess(at("doctor-live"), at("phase-13-again"))
        self.assertLess(at("phase-13-again"), at("doctor-live-stopped"))
        self.assertLess(at("doctor-live-stopped"), at("router-gone"))

    def test_a_small_computer_expects_the_small_computer_rows_to_fail(self):
        self.assertIn('VG_LIVE_EXIT=0; [ "$VM_FAMILY" != small-computer ] || VG_LIVE_EXIT=1', self.src)


if __name__ == "__main__":
    unittest.main()
