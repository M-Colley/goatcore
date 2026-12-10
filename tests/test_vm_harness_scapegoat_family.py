#!/usr/bin/env python3
"""ops/e2e/vm/types/scapegoat.sh: both families the scapegoat type declares, on either chip.

ops/goatbuilder/targets/scapegoat.yaml lists the small-computer and host-class families.
The VM script takes the family from VM_FAMILY, as run.sh --family sets it; unset, an arm64
VM is a small computer and every other machine, a real host (RUN_HOST) included, is
host-class. run.sh refuses --family for a type file that does not read VM_FAMILY, so
without it the arm64 host-class cell of gate row J31 cannot run in a VM."""
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm/types/scapegoat.sh"


def host_vars(arch, family=None, run_host=None):
    env = "" if family is None else f"VM_FAMILY={family}; "
    env += "" if run_host is None else f"RUN_HOST={run_host}; "
    script = f"set -euo pipefail\nHERE={ROOT / 'ops/e2e/vm'}; NODE=vm-node-1; SITE=zagros; VM_ARCH={arch}; {env}\n. {ROOT / 'ops/e2e/vm/vm.sh'}; . {SCRIPT}\nprintf '%s\\n' \"$HOST_VARS\" | head -1\n"
    p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    return p.returncode, p.stdout.strip(), p.stderr


class ScapegoatFamily(unittest.TestCase):
    def test_the_family_named_for_the_run_is_declared_on_either_chip(self):
        for arch in ("amd64", "arm64"):
            for fam in ("small-computer", "host-class"):
                rc, out, err = host_vars(arch, fam)
                self.assertEqual(rc, 0, err)
                self.assertEqual(out, f"platform_family: {fam}", (arch, fam))

    def test_unnamed_an_arm64_vm_is_a_small_computer_and_the_rest_host_class(self):
        self.assertEqual(host_vars("arm64")[1], "platform_family: small-computer")
        self.assertEqual(host_vars("amd64")[1], "platform_family: host-class")
        self.assertEqual(host_vars("arm64", run_host="ubuntu@192.0.2.5")[1], "platform_family: host-class")

    def test_run_sh_lets_the_type_take_a_family(self):
        self.assertIn("VM_FAMILY", SCRIPT.read_text())
        self.assertIn("families: [small-computer, host-class]", (ROOT / "ops/goatbuilder/targets/scapegoat.yaml").read_text())


if __name__ == "__main__":
    unittest.main()
