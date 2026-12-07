#!/usr/bin/env python3
"""ops/e2e/vm/types/{federation,simple}-boundary.sh: both families a boundary declares.

Each boundary type's targets file lists the small-computer and host-class families.
The VM scripts take the family from VM_FAMILY (host-class when it is unset). On the
small-computer family the machine is declared so, and doctor --live's small-computer
rows read the cloud VM as what it is, not a Pi the builder made: the board and root
rows fail, so each doctor --live step expects exit 1 and says why. A family the type
does not declare stops the run before the VM boots. Each script is sourced here with
its harness functions stubbed, and type_cases prints the steps it would run."""
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TYPES = ROOT / "ops/e2e/vm/types"
BOARD = ("small-computer vm-node-1 board", "small-computer vm-node-1 root", "is not on an encrypted device")

STUBS = r'''
step() { local name="$1" want="$2"; shift 2; local -a says=(); while [ "$1" != -- ]; do says+=("$1"); shift; done; printf 'STEP %s %s' "$name" "$want"; printf ' |%s' "${says[@]}"; echo; }
not_run() { :; }; vm_ssh() { :; }; sbn_declare() { :; }; acceptance() { :; }
'''


def run(type_name, family, arch="amd64"):
    env = "" if family is None else f"VM_FAMILY={family}; "
    script = (f"set -euo pipefail\nNODE=vm-node-1; SITE=zagros; GROUP=g; VM_ARCH={arch}; {env}JOIN=(join); DOCTOR=(doctor)\n"
              f". {TYPES / (type_name + '.sh')}\n{STUBS}\nprintf 'HOST_VARS=%s\\n' \"$HOST_VARS\"\ntype_cases\n")
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)


def steps(out, prefix):
    return [l for l in out.splitlines() if l.startswith(f"STEP {prefix}")]


class BoundaryFamily(unittest.TestCase):
    def test_host_class_is_the_default_and_unchanged(self):
        for t in ("federation-boundary", "simple-boundary"):
            p = run(t, None)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("HOST_VARS=platform_family: host-class", p.stdout)
            for s in steps(p.stdout, "doctor-live") + steps(p.stdout, "stage-1-doctor-live") + steps(p.stdout, "stage-2-doctor-live"):
                self.assertEqual(s.split()[2], "0", s)
                self.assertNotIn("board", s)
        # federation-boundary has no doctor --live step on host-class, as before.
        self.assertEqual(steps(run("federation-boundary", None).stdout, "doctor-live"), [])

    def test_small_computer_is_declared_and_doctor_live_reads_the_vm_as_not_a_pi(self):
        for arch in ("amd64", "arm64"):
            for t, live in (("federation-boundary", ["doctor-live"]),
                            ("simple-boundary", ["doctor-live", "stage-1-doctor-live", "stage-2-doctor-live"])):
                p = run(t, "small-computer", arch)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn("HOST_VARS=platform_family: small-computer", p.stdout)
                for name in live:
                    got = [s for s in steps(p.stdout, name + " ")]
                    self.assertEqual(len(got), 1, (t, name, p.stdout))
                    self.assertEqual(got[0].split()[2], "1", got[0])
                    for want in BOARD:
                        self.assertIn("|" + want, got[0])
        # simple-boundary's own rows are still read on the small computer.
        sb = steps(run("simple-boundary", "small-computer").stdout, "doctor-live ")[0]
        self.assertIn("|simple boundary vm-node-1", sb)
        self.assertIn("|!UNKNOWN", sb)

    def test_a_family_the_type_does_not_declare_stops_the_run(self):
        for t in ("federation-boundary", "simple-boundary"):
            p = run(t, "pi-cluster")
            self.assertEqual(p.returncode, 2, p.stdout)
            self.assertIn("VM_FAMILY", p.stderr)
            self.assertNotIn("STEP", p.stdout)

    def test_the_type_files_declare_both_families(self):
        for t in ("federation-boundary", "simple-boundary"):
            src = (ROOT / f"ops/goatbuilder/targets/{t}.yaml").read_text()
            self.assertIn("families: [small-computer, host-class]", src)
            self.assertNotIn("variant waits for the small-computer builder", (TYPES / f"{t}.sh").read_text())


if __name__ == "__main__":
    unittest.main()
