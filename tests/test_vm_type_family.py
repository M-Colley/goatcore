#!/usr/bin/env python3
"""ops/e2e/vm/run.sh --family: one VM type run on a platform family the run names.

Seven VM types declare two families (small-computer and host-class) in
ops/goatbuilder/targets/<type>.yaml. Without --family each type file keeps the
family it chose before: billie, first-bite, network-jump, octo-pod and
vendor-gateway take host-class on amd64 and small-computer on arm64; breakglass
and network-tap take small-computer on both. With --family (or VM_FAMILY) the
machine declares the family named, on either chip, and what a type's doctor
--target --live steps expect follows the family, never the chip.

run.sh refuses, with exit 2 and before any VM, a family the type does not declare
and a type file that does not take one."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TYPES = ROOT / "ops/e2e/vm/types"
RUN = ROOT / "ops/e2e/vm/run.sh"

BY_CHIP = ["billie", "first-bite", "network-jump", "octo-pod", "vendor-gateway"]
SMALL_ALWAYS = ["breakglass", "network-tap"]
FAMILIES = ["host-class", "small-computer"]


def sourced(typ, arch, family=None):
    """The type file as run.sh sources it: VM_FAMILY after it, the platform_family
    lines of the host vars it declares, and each doctor-live step's exit and words."""
    env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp")}
    if family:
        env["VM_FAMILY"] = family
    script = (
        f'NODE=vm-node-1; SITE=zagros; ENV=zagros; GROUP=g; WORK=/nonexistent; VM_ARCH={arch}; '
        f'. "{TYPES.parent / "vm.sh"}"; . "{TYPES / typ}.sh"; '
        'echo "family=$VM_FAMILY"; '
        'printf "%s\\n%s\\n%s\\n" "$HOST_VARS" "${TAP_INLINE:-}" "${TAP_LISTEN:-}" | grep "^platform_family:" | sort -u; '
        'for f in $(declare -F | awk \'{print $3}\'); do case "$f" in type_cases) ;; *) eval "$f() { :; }" ;; esac; done; '
        'step() { local n="$1" w="$2"; shift 2; case "$n" in doctor-live*) ;; *) return 0 ;; esac; '
        'printf "step %s %s" "$n" "$w"; while [ "$#" -gt 0 ] && [ "$1" != -- ]; do printf " |%s" "$1"; shift; done; echo; }; '
        'not_run() { :; }; type_cases'
    )
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, env=env)
    if out.returncode != 0:
        raise AssertionError("sourcing %s (%s, %s) failed: %s" % (typ, arch, family, out.stderr[-800:]))
    lines = out.stdout.splitlines()
    fam = next(l.split("=", 1)[1] for l in lines if l.startswith("family="))
    declared = sorted({l.split(":", 1)[1].strip() for l in lines if l.startswith("platform_family:")})
    steps = [l for l in lines if l.startswith("step ")]
    return fam, declared, steps


class TypeFamily(unittest.TestCase):
    def test_without_a_family_each_type_keeps_the_one_it_chose(self):
        for typ in BY_CHIP:
            for arch, want in (("amd64", "host-class"), ("arm64", "small-computer")):
                fam, declared, _ = sourced(typ, arch)
                self.assertEqual((fam, declared), (want, [want]), (typ, arch))
        for typ in SMALL_ALWAYS:
            for arch in ("amd64", "arm64"):
                fam, declared, _ = sourced(typ, arch)
                self.assertEqual((fam, declared), ("small-computer", ["small-computer"]), (typ, arch))

    def test_a_named_family_is_the_one_the_machine_declares_on_either_chip(self):
        for typ in BY_CHIP + SMALL_ALWAYS:
            for arch in ("amd64", "arm64"):
                for family in FAMILIES:
                    fam, declared, _ = sourced(typ, arch, family)
                    self.assertEqual((fam, declared), (family, [family]), (typ, arch, family))

    def test_doctor_live_expectations_follow_the_family_not_the_chip(self):
        for typ in BY_CHIP + SMALL_ALWAYS:
            for family in FAMILIES:
                amd = sourced(typ, "amd64", family)[2]
                arm = sourced(typ, "arm64", family)[2]
                strip = lambda steps: [s.replace("aarch64-linux-gnu", "ARCH").replace("x86_64-linux-gnu", "ARCH").replace("arm64", "ARCH").replace("amd64", "ARCH") for s in steps]
                self.assertEqual(strip(amd), strip(arm), (typ, family))

    def test_small_computer_rows_are_expected_only_of_a_small_computer(self):
        for typ in BY_CHIP + SMALL_ALWAYS:
            for arch in ("amd64", "arm64"):
                host = " ".join(sourced(typ, arch, "host-class")[2])
                self.assertNotIn("|small-computer vm-node-1 board", host, (typ, arch))
        for typ in ("breakglass", "network-jump"):
            small = " ".join(sourced(typ, "amd64", "small-computer")[2])
            self.assertIn("|small-computer vm-node-1 board", small, typ)
        # breakglass on host-class: no small-computer row reads the root, so doctor
        # reads its encrypted root UNKNOWN from the checkout, and exits 1.
        host = sourced("breakglass", "arm64", "host-class")[2]
        self.assertTrue(any(s.startswith("step doctor-live 1 ") and "|UNKNOWN — breakglass requires an encrypted root" in s for s in host), host)
        for typ in ("first-bite", "vendor-gateway", "network-jump"):
            for arch in ("amd64", "arm64"):
                for family, want in (("host-class", "0"), ("small-computer", "1")):
                    live = [s.split()[2] for s in sourced(typ, arch, family)[2] if s.split()[1] in ("doctor-live", "doctor-live-first-bite", "doctor-live-bridges")]
                    self.assertTrue(live and all(w == want for w in live), (typ, arch, family, live))


class RunRefuses(unittest.TestCase):
    """run.sh's refusals of --family, before any VM: tools it checks for are stood in."""

    def run_sh(self, *args):
        with tempfile.TemporaryDirectory() as d:
            bin_ = Path(d, "bin")
            bin_.mkdir()
            for tool in ("qemu-img", "ansible-playbook", "xorriso", "cloud-localds"):
                p = bin_ / tool
                p.write_text("#!/bin/sh\nexit 0\n")
                p.chmod(0o755)
            gb = bin_ / "goatbuilder"
            gb.write_text("#!/bin/sh\necho 'goatbuilder 0.0.0'\n")
            gb.chmod(0o755)
            env = dict(os.environ, PATH="%s:%s" % (bin_, os.environ["PATH"]), TMPDIR=d)
            env.pop("VM_FAMILY", None)
            return subprocess.run([str(RUN), *args, "--goatbuilder", str(gb), "--work", str(Path(d, "w"))],
                                  capture_output=True, text=True, timeout=60, env=env)

    def test_a_family_the_type_does_not_declare(self):
        r = self.run_sh("goat-processors", "--family", "small-computer")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("goat-processors declares the families host-class, not small-computer", r.stderr)

    def test_a_family_that_is_none(self):
        r = self.run_sh("billie", "--family", "rack")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("billie declares the families small-computer, host-class, not rack", r.stderr)

    def test_a_type_file_that_takes_no_family(self):
        r = self.run_sh("goat-processors", "--family", "host-class")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("ops/e2e/vm/types/goat-processors.sh does not take a family", r.stderr)


ROWS_HOST = """ok    automatic security updates vm-node-1  enabled: unattended-upgrades is installed and enabled
FAIL  encryption  UNKNOWN — octo-pod requires an encrypted root
skip  end state  not checked"""
ROWS_SMALL = """ok    automatic security updates vm-node-1  enabled: unattended-upgrades is installed and enabled
FAIL  small-computer vm-node-1 board        unknown: /proc/device-tree/model: No such file or directory
FAIL  small-computer vm-node-1 root         the root (/dev/vda1) is not on an encrypted device
FAIL  small-computer vm-node-1 primitives   unknown: the LUKS header: the root is on no LUKS device
FAIL  small-computer vm-node-1 unlock       unknown: the unlock: the root's LUKS device was not read
FAIL  small-computer vm-node-1 fips         OpenSSL has no FIPS provider loaded
FAIL  small-computer vm-node-1 ssh          sshd offers ciphers that are not FIPS-approved here
skip  end state  not checked"""
# A small-computer row a cloud image can pass, failing: a regression, never allowed.
ROWS_SMALL_PLUS_OS = ROWS_SMALL.replace("skip  end state", "FAIL  small-computer vm-node-1 os           not Ubuntu 24.04\nskip  end state")


def pod_doctor_updated(family, rows):
    """octo-pod.sh's pod_doctor_updated on a machine of the family, with doctor
    standing in: it prints these rows and exits 1."""
    script = (
        f'NODE=vm-node-1; VM_ARCH=arm64; VM_FAMILY={family}; . "{TYPES}/octo-pod.sh"; '
        'fake_doctor() { printf "%s\\n" "$ROWS"; return 1; }; DOCTOR=(fake_doctor); pod_doctor_updated'
    )
    env = {"PATH": os.environ["PATH"], "ROWS": rows}
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, env=env)


class OctoPodDoctor(unittest.TestCase):
    """After the update, the only rows that may fail are the ones a cloud image fails
    for the machine's family: the encrypted root read UNKNOWN on host-class, the
    small-computer rows (which read the root) on small-computer."""

    def test_each_family_passes_with_its_own_rows(self):
        self.assertEqual(pod_doctor_updated("host-class", ROWS_HOST).returncode, 0)
        r = pod_doctor_updated("small-computer", ROWS_SMALL)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_the_other_family_s_rows_fail(self):
        self.assertNotEqual(pod_doctor_updated("host-class", ROWS_SMALL).returncode, 0)
        self.assertNotEqual(pod_doctor_updated("small-computer", ROWS_HOST).returncode, 0)

    def test_on_small_computer_only_the_six_rows_a_vm_cannot_pass_may_fail(self):
        # board, root, primitives, unlock, fips and ssh read a Pi the builder made
        # (measured: pm-arm64-octo-pod-2404-3); any other small-computer row failing fails.
        self.assertNotEqual(pod_doctor_updated("small-computer", ROWS_SMALL_PLUS_OS).returncode, 0)
        five = "\n".join(l for l in ROWS_SMALL.splitlines() if " ssh " not in l)
        self.assertNotEqual(pod_doctor_updated("small-computer", five).returncode, 0)


if __name__ == "__main__":
    unittest.main()
