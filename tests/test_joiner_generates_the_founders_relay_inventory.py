"""A joining site's phase 7 passes ansible the FOUNDER's relay inventory, a
generated file no checkout holds. Both drivers generate it in a step of their
own before the wiring, so the phase-1 inputs scan finds it made by the plan."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
STEP = "[joiner] generate the founder's ("
WIRE = "[joiner] wire "


class BothDrivers(unittest.TestCase):
    def check(self, text, generate):
        self.assertIn(STEP, text)
        self.assertLess(text.index(STEP), text.index(WIRE), "generated before the wiring that reads it")
        self.assertIn(generate, text)

    def test_the_script(self):
        self.check((ROOT / "ops/scripts/goat-standup.sh").read_text(),
                   "generate-relays.sh' $JFS_W $JFS_TF_W")

    def test_the_binary(self):
        self.check((ROOT / "crates/goatbuilder/src/standup.rs").read_text(),
                   "generate-relays.sh' {w} {tf}")

    def test_the_scan_reads_that_command_as_a_generated_inventory(self):
        scan = (ROOT / "ops/scripts/standup-required-inputs.py").read_text()
        pat = re.search(r're\.search\(r"(generate-relays[^"]+)"', scan).group(1)
        m = re.search(pat, "'/x/ops/ansible/inventory/generate-relays.sh' zagros terraform-zagros")
        self.assertEqual(m.group(1), "zagros")


if __name__ == "__main__":
    unittest.main()
