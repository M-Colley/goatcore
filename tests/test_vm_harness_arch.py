#!/usr/bin/env python3
"""--arch amd64|arm64 and --ubuntu on the founder harness and its two image builders.

ops/e2e/vm/founder.sh, ops/vm-image/build.sh (the goatlite image) and
ops/vm-image/zero-saas/lab.sh prepare-laptop (the laptop VM) each boot QEMU. The
emulator and its machine line for an architecture come from one place, vm_machine in
ops/e2e/vm/vm.sh: q35 for amd64; virt with UEFI firmware for arm64. Each builder is run
here to its first QEMU call with a recording QEMU on PATH and a local Ubuntu release
directory standing in for cloud-images.ubuntu.com, so no VM boots and nothing is fetched."""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VM = ROOT / "ops/e2e/vm/vm.sh"
FOUNDER = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
BUILD = ROOT / "ops/vm-image/build.sh"
LAB = ROOT / "ops/vm-image/zero-saas/lab.sh"

RECORDER = """#!/bin/bash
printf '%s' "$(basename "$0")" >> "$QEMU_LOG"; printf ' %s' "$@" >> "$QEMU_LOG"; echo >> "$QEMU_LOG"
"""
# qemu-img convert writes its output (the last argument); the rest succeed and write nothing.
QEMU_IMG = """#!/bin/bash
[ "$1" != convert ] || : > "${@: -1}"
"""
TOUCH_OUTPUT = """#!/bin/bash
for a in "$@"; do case "$a" in *.iso) : > "$a"; break ;; esac; done
"""
REFUSE = "#!/bin/bash\nexit 255\n"


def machine(arch, accel, env=None):
    script = f'. "{VM}"; vm_machine {arch} {accel} && printf "%s\\n" "${{VM_QEMU[@]}}"'
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                          env=dict(os.environ, **(env or {})))


class Fakes:
    """A PATH with a recording QEMU and the tools the builders check for, and a local
    Ubuntu release directory for UBUNTU_BASE."""

    def __init__(self, d, ubuntu, arch):
        self.d = Path(d)
        self.bin = self.d / "bin"
        self.bin.mkdir()
        for name, body in (("qemu-system-x86_64", RECORDER), ("qemu-system-aarch64", RECORDER),
                           ("qemu-img", QEMU_IMG), ("cloud-localds", TOUCH_OUTPUT), ("xorriso", TOUCH_OUTPUT),
                           ("ansible-playbook", REFUSE), ("ssh", REFUSE), ("scp", REFUSE)):
            p = self.bin / name
            p.write_text(body)
            p.chmod(0o755)
        self.release = self.d / "release"
        self.release.mkdir()
        self.img_name = f"ubuntu-{ubuntu}-server-cloudimg-{arch}.img"
        self.img = self.release / self.img_name
        self.img.write_bytes(b"not an image\n")
        digest = subprocess.run(["sha256sum", str(self.img)], capture_output=True, text=True, check=True).stdout.split()[0]
        (self.release / "SHA256SUMS").write_text(f"{digest} *{self.img_name}\n")
        self.log = self.d / "qemu.log"
        self.env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", QEMU_LOG=str(self.log),
                        UBUNTU_BASE=f"file://{self.release}", VM_IMAGE_SSH_PORT="1", LAB_SSH_PORT="1")

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []


class MachineLine(unittest.TestCase):
    def test_amd64_is_q35(self):
        p = machine("amd64", "kvm")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.split("\n")[:5], ["qemu-system-x86_64", "-machine", "q35,accel=kvm", "-cpu", "host"])
        self.assertEqual(machine("amd64", "tcg").stdout.split("\n")[:5],
                         ["qemu-system-x86_64", "-machine", "q35,accel=tcg", "-cpu", "max"])

    def test_arm64_is_virt_with_uefi_firmware(self):
        p = machine("arm64", "kvm", {"VM_UEFI": "/fw/QEMU_EFI.fd"})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.split(),
                         ["qemu-system-aarch64", "-machine", "virt,accel=kvm", "-cpu", "host", "-bios", "/fw/QEMU_EFI.fd"])
        self.assertIn("cortex-a72", machine("arm64", "tcg").stdout.split())

    def test_another_architecture_is_refused(self):
        p = machine("riscv64", "tcg")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("no architecture riscv64", p.stderr)

    def test_kvm_only_for_this_machines_own_architecture(self):
        host = subprocess.run(["bash", "-c", "dpkg --print-architecture 2>/dev/null || echo amd64"],
                              capture_output=True, text=True).stdout.strip()
        other = "arm64" if host == "amd64" else "amd64"
        p = subprocess.run(["bash", "-c", f'. "{VM}"; vm_accel {other}'], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.stdout.strip(), "tcg")

    def test_no_script_carries_its_own_machine_line(self):
        for script in (VM, FOUNDER, BUILD, LAB):
            src = script.read_text()
            body = src.replace(re.search(r"vm_machine\(\) \{.*?\n\}\n", src, re.S).group(0), "") if script == VM else src
            self.assertNotRegex(body, r"qemu-system-x86_64 -machine|-machine \"?q35", script.name)


class Builders(unittest.TestCase):
    def run_to_first_boot(self, argv, arch, ubuntu, d, extra_env=None):
        f = Fakes(d, ubuntu, arch)
        env = dict(f.env, **(extra_env or {}), VM_UEFI="/fw/QEMU_EFI.fd")
        p = subprocess.run(argv, capture_output=True, text=True, timeout=120, env=env, cwd=d)
        return f, p

    def test_build_takes_arch_and_ubuntu(self):
        for arch, ubuntu, emulator, mach in (("amd64", "24.04", "qemu-system-x86_64", "q35"),
                                             ("arm64", "26.04", "qemu-system-aarch64", "virt")):
            with self.subTest(arch=arch, ubuntu=ubuntu), tempfile.TemporaryDirectory() as d:
                f, p = self.run_to_first_boot(["bash", str(BUILD), "--out", f"{d}/out", "--arch", arch, "--ubuntu", ubuntu],
                                              arch, ubuntu, d)
                calls = f.calls()
                self.assertEqual(len(calls), 1, p.stdout + p.stderr)
                argv = calls[0].split()
                self.assertEqual(argv[0], emulator)
                self.assertTrue(argv[argv.index("-machine") + 1].startswith(mach + ","), calls[0])
                self.assertEqual("-bios" in argv, arch == "arm64", calls[0])
                self.assertIn(f"ok: ubuntu-{ubuntu}-server-cloudimg-{arch}.img", p.stdout + p.stderr)
                self.assertEqual(p.returncode, 2)
                self.assertIn("the VM exited before SSH came up", p.stdout + p.stderr)

    def test_build_defaults_are_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            f, p = self.run_to_first_boot(["bash", str(BUILD), "--out", f"{d}/out"], "amd64", "24.04", d)
            self.assertTrue(f.calls() and f.calls()[0].startswith("qemu-system-x86_64 -machine q35,"), p.stdout + p.stderr)
            self.assertIn("ok: ubuntu-24.04-server-cloudimg-amd64.img", p.stdout + p.stderr)

    def test_build_names_the_image_by_ubuntu_and_arch(self):
        src = BUILD.read_text()
        self.assertIn('NAME="goatlite-ubuntu-$UBUNTU-$ARCH"', src)
        self.assertIn('"image": sys.argv[7]', src)

    def test_lab_prepare_laptop_takes_arch_and_ubuntu(self):
        for arch, ubuntu, emulator in (("amd64", "24.04", "qemu-system-x86_64"), ("arm64", "26.04", "qemu-system-aarch64")):
            with self.subTest(arch=arch, ubuntu=ubuntu), tempfile.TemporaryDirectory() as d:
                f = Fakes(d, ubuntu, arch)
                env = dict(f.env, VM_UEFI="/fw/QEMU_EFI.fd")
                p = subprocess.run(["bash", str(LAB), "prepare-laptop", "--work", f"{d}/work", "--arch", arch, "--ubuntu", ubuntu,
                                    "--ubuntu-img", str(f.img)], capture_output=True, text=True, timeout=120, env=env)
                calls = f.calls()
                self.assertEqual(len(calls), 1, p.stdout + p.stderr)
                self.assertEqual(calls[0].split()[0], emulator)
                self.assertEqual("-bios" in calls[0].split(), arch == "arm64")
                self.assertEqual(p.returncode, 2)
                self.assertIn("the laptop VM exited before SSH came up", p.stderr)
        # The site bundle is for the box, which is the same architecture as the laptop.
        self.assertIn("goatbuilder bundle $NAME --site $NAME --arch $ARCH --ubuntu $UBUNTU --out ~/site-bundle", LAB.read_text())

    def test_unknown_arch_is_refused_before_anything_runs(self):
        for script, argv in ((BUILD, ["--out", "o"]), (LAB, ["prepare-laptop", "--work", "w"])):
            with self.subTest(script=script.name), tempfile.TemporaryDirectory() as d:
                f = Fakes(d, "24.04", "amd64")
                p = subprocess.run(["bash", str(script), *argv, "--arch", "riscv64"], capture_output=True, text=True,
                                   timeout=60, env=f.env, cwd=d)
                self.assertEqual(p.returncode, 2)
                self.assertIn("--arch is amd64 or arm64", p.stderr)
                self.assertEqual(f.calls(), [])


class Founder(unittest.TestCase):
    src = FOUNDER.read_text()

    def founder(self, *argv):
        return subprocess.run(["bash", str(FOUNDER), *argv], capture_output=True, text=True, timeout=60)

    def test_arch_and_ubuntu_are_checked_first(self):
        p = self.founder("--arch", "riscv64")
        self.assertEqual(p.returncode, 2)
        self.assertIn("--arch is amd64 or arm64", p.stderr)
        p = self.founder("--ubuntu", "noble")
        self.assertEqual(p.returncode, 2)
        self.assertIn("--ubuntu is a release number such as 24.04", p.stderr)

    def test_the_phone_stand_in_is_amd64_only(self):
        p = self.founder("--arch", "arm64", "--class", "phone", "--node-image", "debian-13", "--joiner-site", "beta")
        self.assertEqual(p.returncode, 2)
        self.assertIn("--node-image debian-13 is an amd64 image", p.stderr)

    def test_first_bite_is_amd64_only(self):
        p = self.founder("--arch", "arm64", "--then", "first-bite")
        self.assertEqual(p.returncode, 2)
        self.assertIn("--then first-bite runs the release's amd64 file", p.stderr)

    def test_the_vms_take_the_runs_arch_and_ubuntu(self):
        self.assertIn('export VM_WORK="$R" VM_ARCH="$ARCH" VM_UBUNTU="$UBUNTU"', self.src)

    def test_boot_runs_the_machine_line_for_the_arch(self):
        boot = re.search(r"\nboot\(\) \{.*?\n\}\n", self.src, re.S).group(0)
        line = next(l for l in self.src.splitlines() if l.startswith("vm_machine "))
        for arch, emulator in (("amd64", "qemu-system-x86_64"), ("arm64", "qemu-system-aarch64")):
            with self.subTest(arch=arch), tempfile.TemporaryDirectory() as d:
                f = Fakes(d, "24.04", arch)
                script = (f'. "{VM}"\nVM_ARCH={arch}; R={d}; RECORD={d}; SEG=1; WIRE_PORTS=""; PIDS=()\n'
                          'mac() { printf "52:54:00:00:%02x:%02x" "$1" "$2"; }\n'
                          f'die() {{ echo "$*" >&2; exit 2; }}\n{line}\n{boot}\nboot box {d}/box.qcow2 2 1024 2 ""\nwait\n')
                p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                                   env=dict(f.env, VM_UEFI="/fw/QEMU_EFI.fd"))
                self.assertEqual(p.returncode, 0, p.stderr)
                argv = f.calls()[0].split()
                self.assertEqual(argv[0], emulator)
                self.assertIn("accel=kvm", argv[argv.index("-machine") + 1])
                self.assertEqual("-bios" in argv, arch == "arm64")


if __name__ == "__main__":
    unittest.main()
