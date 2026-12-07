#!/usr/bin/env python3
"""ops/e2e/vm/types/small-computer.sh: gate row J12 at the VM tier.

A machine of the small-computer family is taken through the Raspberry Pi 5 builder's
own encryption, Tang and FIPS steps (ops/rpi-base-image), with its root on an NVMe
controller, and then held by doctor --target --live. The steps run unchanged except
for what a GRUB machine needs: the root partition given by name, and the kernel
command line in /etc/default/grub.d when there is no cmdline.txt."""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TYPE = ROOT / "ops/e2e/vm/types/small-computer.sh"
RPI = ROOT / "ops/rpi-base-image"


class SmallComputerType(unittest.TestCase):
    def test_the_type_runs_the_builders_own_steps_on_an_nvme_root(self):
        src = TYPE.read_text()
        self.assertIn("VM_ROOT_BUS=nvme", src)
        self.assertIn("ROOT_PART=/dev/nvme0n1p1", src)
        for step in ("helper-scripts/encrypt-rootfs.sh", "04-bind-tang.sh", "05-enable-fips.sh"):
            self.assertIn('"$SC/%s"' % step, src, step)
        for case in ("encrypt-rootfs", "bind-tang", "unlocked-unattended", "enable-fips", "unlocked-unattended-fips", "doctor-live"):
            self.assertRegex(src, r"step %s " % re.escape(case))

    def test_the_hold_is_gone_before_tang_is_bound(self):
        src = TYPE.read_text()
        bind = src[src.index("sc_bind_tang() {"):]
        self.assertLess(bind.index("rm -f /etc/default/grub.d/91-goat-vm-hold.cfg"), bind.index("04-bind-tang.sh\" ||"))

    def test_vm_types_runs_it_with_a_tang_server_on_the_runner(self):
        wf = yaml.safe_load((ROOT / ".github/workflows/vm-types.yml").read_text())
        job = next(j for j in wf["jobs"].values() if "matrix" in j.get("strategy", {}) and "network-tap" in j["strategy"]["matrix"].get("type", []))
        self.assertIn("small-computer", job["strategy"]["matrix"]["type"])
        installs = " ".join(s.get("run", "") for s in job["steps"])
        for pkg in ("tang", "jose", "socat"):
            self.assertRegex(installs, r"openssh-client[^\n]*\b%s\b" % pkg)

    def test_vm_sh_puts_the_root_on_nvme_when_asked(self):
        src = (ROOT / "ops/e2e/vm/vm.sh").read_text()
        self.assertIn('-device "nvme,drive=root,serial=goatroot,bootindex=0"', src)
        self.assertIn('"${VM_DISK_SIZE:-20G}"', src)

    def test_run_sh_holds_a_type_as_its_target(self):
        src = (ROOT / "ops/e2e/vm/run.sh").read_text()
        self.assertIn('TARGET="${TARGET:-$TYPE}"', src)
        self.assertIn('--class "$TARGET"', src)
        self.assertIn('doctor --target "$TARGET"', src)


class PiStepsOnAGrubMachine(unittest.TestCase):
    def test_encrypt_rootfs_takes_the_root_partition_by_name(self):
        src = (RPI / "helper-scripts/encrypt-rootfs.sh").read_text()
        self.assertIn('if [ -n "${ROOT_PART:-}" ]; then', src)
        self.assertEqual(subprocess.run(["sh", "-n", str(RPI / "helper-scripts/encrypt-rootfs.sh")]).returncode, 0)

    def test_bind_tang_needs_no_cmdline_txt_when_initramfs_conf_sets_ip(self):
        src = (RPI / "04-bind-tang.sh").read_text()
        step5 = src[src.index("Step 5/5"):]
        self.assertLess(step5.index("grep -q '^IP=' /etc/initramfs-tools/initramfs.conf"), step5.index('cmdline.txt not found'))

    def test_enable_fips_sets_fips_on_the_grub_command_line(self):
        src = (RPI / "05-enable-fips.sh").read_text()
        self.assertIn('GRUB_FIPS="/etc/default/grub.d/90-goat-fips.cfg"', src)
        self.assertIn("GRUB_CMDLINE_LINUX=\"$GRUB_CMDLINE_LINUX fips=1\"", src)

    def test_enable_fips_finds_this_machines_library_directory_without_dpkg_dev(self):
        # 05 reads the triplet before it installs dpkg-dev: with no dpkg-architecture the
        # provider must still go where this machine's OpenSSL loads modules from.
        import os, platform
        line = next(l for l in (RPI / "05-enable-fips.sh").read_text().splitlines() if l.startswith("ARCH_TRIPLET="))
        env = dict(os.environ, PATH="/nonexistent:/usr/bin:/bin")
        r = subprocess.run(["bash", "-c", "dpkg-architecture() { return 127; }; " + line + '; echo "$ARCH_TRIPLET"'], capture_output=True, text=True, env=env)
        self.assertEqual(r.stdout.strip(), "%s-linux-gnu" % platform.machine())

    def test_root_opened_reads_the_key_size_as_each_release_prints_it(self):
        # cryptsetup status prints "keysize: 512 bits" on Ubuntu 24.04 and
        # "keysize: 512 [bits]" on 26.04 (pm-arm64-small-computer-2604-1).
        line = next(l for l in TYPE.read_text().splitlines() if l.strip().startswith("step root-opened "))
        words = re.findall(r'"([^"]*)"', line.split(" -- ")[0])
        for printed in ("keysize: 512 bits", "keysize: 512 [bits]"):
            status = "/dev/mapper/rootfs\nthe root is open\n/dev/mapper/rootfs is active and is in use.\n  type:    LUKS2\n  cipher:  aes-xts-plain64\n  %s\n" % printed
            for w in words:
                self.assertIn(w, status, (printed, w))

    def test_the_fips_step_reads_the_scripts_own_last_words(self):
        src = (RPI / "05-enable-fips.sh").read_text()
        self.assertIn('step enable-fips 0 "This image is FIPS-ENFORCED"', TYPE.read_text())
        self.assertIn('This image is FIPS-ENFORCED', src)

    def test_the_rebooted_machine_is_held_to_goat_fips_check(self):
        src = (RPI / "05-enable-fips.sh").read_text()
        line = next(l for l in TYPE.read_text().splitlines() if l.strip().startswith("step fips-enforced "))
        self.assertIn("sc_fips_check", line)
        for word in re.findall(r'"([^"!][^"]*)"', line.split(" -- ")[0]):
            if word.startswith("goat FIPS: "):
                # the check's last line, with the release and certificate the script pins
                self.assertIn('OSSL_FIPS_VERSION="3.1.2"', src)
                self.assertIn('OSSL_FIPS_CMVP_CERTIFICATE="4985"', src)
            else:
                # a check goat-fips-check prints as PASS <name>
                self.assertIn('"%s' % word.removeprefix("PASS "), src, word)


def judge(doctor_output):
    """sc_one_refusal, the doctor-live step's judge, run on a doctor output."""
    script = 'REPO="$1"; HERE="$1/ops/e2e/vm"; WORK=/nonexistent; . "$HERE/types/small-computer.sh"; sc_one_refusal vm-node-1'
    return subprocess.run(["bash", "-c", script, "judge", str(ROOT)], input=doctor_output, capture_output=True, text=True)


ROWS = ["os", "board", "root", "primitives", "unlock", "fips", "ssh", "first boot", "keys"]


def doctor(failing):
    lines = ["%s  small-computer vm-node-1 %s  detail" % ("FAIL" if r in failing else "ok  ", r) for r in ROWS]
    return "\n".join(lines) + "\n\ndoctor: refused (%d checks, %d problem)\n" % (len(ROWS), len(failing))


class DoctorLiveJudge(unittest.TestCase):
    def test_the_board_alone_refused_passes(self):
        r = judge(doctor({"board"}))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("the one refused row: small-computer vm-node-1 board", r.stdout)

    def test_a_second_refused_row_fails_the_step(self):
        for other in ("root", "fips", "unlock", "ssh", "primitives"):
            r = judge(doctor({"board", other}))
            self.assertNotEqual(r.returncode, 0, other)
            self.assertIn("small-computer vm-node-1 %s" % other, r.stdout)

    def test_no_refused_row_fails_the_step(self):
        self.assertNotEqual(judge(doctor(set())).returncode, 0)

    def test_the_step_runs_the_judge(self):
        src = TYPE.read_text()
        self.assertIn('step doctor-live 0 "the one refused row: small-computer $NODE board" -- sc_doctor_live', src)


class TheRecordSaysWhatIsNotRun(unittest.TestCase):
    def test_every_builder_step_the_vm_does_not_run_is_named(self):
        src = TYPE.read_text()
        cases = src[src.index("type_cases() {"):]
        for name in ("00-prerequisites.sh", "01-flash.sh", "01b-verify-image.sh", "02-clone-to-nvme.sh", "03-prepare-encryption.sh",
                     "03b-headless-dropbear-unlock.sh", "verify-box", "goatbuilder image rpi5"):
            self.assertRegex(cases, r'not_run "[^"]*%s' % re.escape(name), name)


class TangdGoesWithTheRun(unittest.TestCase):
    def test_run_sh_calls_a_types_cleanup_on_exit(self):
        src = (ROOT / "ops/e2e/vm/run.sh").read_text()
        trap = next(l for l in src.splitlines() if l.startswith("trap 'rc=$?"))
        self.assertIn("type_cleanup", trap)
        self.assertIn("type_cleanup() {", TYPE.read_text())



TANGD_PATHS = [Path(d) / n for d in ("/usr/libexec", "/usr/lib/x86_64-linux-gnu", "/usr/lib/aarch64-linux-gnu", "/usr/lib/tang") for n in ("tangd", "tangd-keygen")]


class HostPreflight(unittest.TestCase):
    """The type runs tangd on the host that runs the VM; a host without it stops before a VM is made."""

    def test_a_host_without_tang_stops_before_the_vm(self):
        if any(p.exists() for p in TANGD_PATHS):
            self.skipTest("tang is installed on this machine")
        with tempfile.TemporaryDirectory() as d:
            stubs = Path(d) / "bin"
            stubs.mkdir()
            for t in ("qemu-img", "curl", "ssh", "ssh-keygen", "ansible-playbook", "xorriso", "goatbuilder"):
                (stubs / t).write_text("#!/bin/sh\nexit 0\n")
                (stubs / t).chmod(0o755)
            env = dict(os.environ, PATH="%s:/usr/bin:/bin" % stubs, VM_IMAGES=str(Path(d) / "images"))
            r = subprocess.run(["bash", str(ROOT / "ops/e2e/vm/run.sh"), "small-computer", "--goatbuilder", str(stubs / "goatbuilder"),
                                "--work", str(Path(d) / "work")], capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("package tang", r.stderr)
        self.assertNotIn("the VM:", r.stdout)

    def test_run_sh_reads_the_types_preflight_before_the_vm(self):
        src = (ROOT / "ops/e2e/vm/run.sh").read_text()
        self.assertLess(src.index("type_preflight"), src.index("vm_up ||"))

if __name__ == "__main__":
    unittest.main()
