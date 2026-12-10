#!/usr/bin/env python3
"""ops/e2e/vm/run.sh: the harness's machine declares its disk as the lab has it.

The lab's VM is a cloud image whose disk is not encrypted, so the goatnet the harness
writes declares the exclusion `luks_volumes_mgmt_host: []` for the machine's group, as
founder.sh declares it for its obs machine. Without it, join-node refuses a machine of
a family that encrypts with LUKS at its first phase (GB-481).

Here, without a VM: run.sh's own script that writes the synthetic goatnet runs into a
temporary clone, then a type's GROUP_VARS and HOST_VARS are written over it as run.sh
writes them; the exclusion is still declared for the machine's group, in a file of its
own, and no type file declares a LUKS entry that would contradict it.

Run: python3 -m pytest tests/test_vm_harness_lab_disk.py
"""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "ops/e2e/vm/run.sh"
TYPES = ROOT / "ops/e2e/vm/types"
LUKS_LISTS = ("luks_installer_partitions", "luks_encrypted_lvs")


def goatnet_script():
    src = RUN.read_text()
    start = src.index("<<'PY'\n", src.index('python3 - "$CLONE"')) + len("<<'PY'\n")
    return src[start:src.index("\nPY\n", start)]


class LabDisk(unittest.TestCase):
    def test_the_machines_group_declares_the_lab_disk_unencrypted(self):
        group, node = "zagros_breakglass_hosts", "vm-node-1"
        with tempfile.TemporaryDirectory() as clone:
            subprocess.run(["python3", "-c", goatnet_script(), clone, "zagros", group, node,
                            "ssh-ed25519 AAAA lab", "", "", "", ""], check=True, timeout=30)
            gv = Path(clone) / "ops/ansible/group_vars" / group
            # What run.sh does next with a type's values: GROUP_VARS replaces vars.yml.
            (gv / "vars.yml").write_text("something_of_the_type: true\n")
            found = {p.name: yaml.safe_load(p.read_text()) or {} for p in gv.glob("*.yml")}
            holding = [n for n, v in found.items() if "luks_volumes_mgmt_host" in v]
            self.assertEqual(len(holding), 1, found)
            self.assertNotEqual(holding[0], "vars.yml", "a type's GROUP_VARS would replace it")
            self.assertEqual(found[holding[0]]["luks_volumes_mgmt_host"], [])

    def test_no_type_declares_a_luks_entry(self):
        for t in sorted(TYPES.glob("*.sh")):
            for key in LUKS_LISTS + ("luks_volumes_mgmt_host",):
                self.assertIsNone(re.search(rf"^\s*{key}\s*:", t.read_text(), re.M), f"{t.name} sets {key}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
