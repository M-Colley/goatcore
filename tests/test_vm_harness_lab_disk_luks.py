#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh: every extra machine's group declares the lab's disk unencrypted.

join-node refuses, at phase 5, a machine of a family that encrypts with LUKS unless
the machine declares its LUKS entries or its group the exclusion
`luks_volumes_mgmt_host: []` (GB-481). The lab's cloud image is not encrypted, as
the goatlite declares for its own machine and the obs leg for its machine. Here:
each --then leg's group gets the exclusion before its machine's first join-node
phase, and the helper writes it as a YAML list with no entries, once."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")

# The legs whose machine's group the harness writes itself, by the group's variable.
LEGS = {"bg": "BGG", "nj": "NJG", "sb": "SBG", "vg": "VGG", "gp": "GPG", "fb": "FBG", "tp": "TPG", "bt": "BTG", "overlay": "OVG"}


class LabDiskLuks(unittest.TestCase):
    src = SCRIPT.read_text()

    def test_every_legs_group_declares_the_exclusion_before_its_first_join(self):
        for leg, group in LEGS.items():
            join = self.src.index(f'step "{leg}-join-$n"')
            loop = self.src.rindex("for n in $(seq 1 15); do", 0, join)
            loop_line = self.src.rindex("\n", 0, loop) + 1
            line = self.src[self.src.rindex("\n", 0, loop_line - 1) + 1:loop_line]
            self.assertIn(f'lab_disk_unencrypted "${group}"', line, leg)
            # The leg's own group: its inventory line names it before.
            self.assertLess(self.src.index(f"[${group}]"), loop, leg)

    def test_the_obs_leg_declares_its_own(self):
        start = self.src.index('if [ -z "$STOPPED" ] && [ "$THEN" = obs ]')
        self.assertIn("luks_volumes_mgmt_host: []", self.src[start:self.src.index('step "obs-join-$n"', start)])

    def test_the_helper_writes_an_empty_list_once(self):
        body = re.search(r"\nlab_disk_unencrypted\(\) \{\n(.*?)\n\}\n", self.src, re.S).group(1)
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            (home / "goatcore/ops/ansible/group_vars").mkdir(parents=True)
            script = ("on_laptop() { HOME=%s bash -c \"$1\"; }\nDECLS=()\nlab_disk_unencrypted() {\n%s\n}\n"
                      "lab_disk_unencrypted zagros_first_bite_hosts && lab_disk_unencrypted zagros_first_bite_hosts && echo \"${#DECLS[@]}\"\n") % (home, body)
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.stdout.strip(), "2")
            files = list((home / "goatcore/ops/ansible/group_vars/zagros_first_bite_hosts").iterdir())
            self.assertEqual([f.name for f in files], ["zz-vm-disk.yml"])
            text = files[0].read_text()
            self.assertEqual(yaml.safe_load(text), {"luks_volumes_mgmt_host": []})
            self.assertEqual(text.count("luks_volumes_mgmt_host"), 1)
            self.assertIn("not encrypted", text)


if __name__ == "__main__":
    unittest.main()
