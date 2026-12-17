#!/usr/bin/env python3
"""wg_kmod_state=absent removes the WireGuard modules without the artifacts.

The role runs here on localhost with its host paths moved under a temporary
folder, and stand-ins for every command that would touch the kernel, systemd or
netbird. The control machine's artifact folder is empty unless a test fills it.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/wireguard-kmod"
KERNEL = "5.15.148-tegra"
MODULES = ("libchacha20poly1305", "libpoly1305", "nft_ct", "nft_fib", "nft_fib_ipv4", "nft_fib_ipv6",
           "sch_fq", "tcp_bbr", "wireguard", "xt_TCPMSS")
SETTINGS = ("/etc/modules-load.d/wireguard.conf", "/etc/modules-load.d/goat-bbr.conf",
            "/etc/sysctl.d/90-goat-bbr.conf", "/etc/apt/apt.conf.d/99-goat-wg-kmod-guard",
            "/usr/local/sbin/goat-wg-kmod-bump-guard")

STUBS = {
    "modinfo": 'echo "$INTREE"',
    "sysctl": "echo cubic",
    "ip": "echo 'wt0: <UP> mtu 1280 tun type tun'",
    "netbird": "echo 'Management: Connected'",
    "depmod": "", "rmmod": "", "modprobe": "", "systemctl": "",
}


def require_ansible_playbook(case):
    """Skip without ansible-playbook, unless GOAT_TEST_REQUIRE_ANSIBLE=1 (CI sets
    it), where its absence fails the test instead of skipping it quietly."""
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class KmodAbsent(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stand = Path(tmp.name)
        self.host = self.stand / "host"
        self.extra = self.host / "lib/modules" / KERNEL / "extra"
        self.artifacts = self.stand / "kmod/artifacts" / KERNEL
        for d in (self.stand / "bin", self.extra, self.artifacts):
            d.mkdir(parents=True)
        for name, body in STUBS.items():
            stub = self.stand / "bin" / name
            stub.write_text(f'#!/bin/sh\necho "{name} $*" >> "$STAND/calls.log"\n{body}\n')
            stub.chmod(0o755)
        # Without meta/: its one dependency writes the host's deploy ledger, which has its own tests.
        shutil.copytree(ROLE, self.stand / "roles" / ROLE.name, ignore=shutil.ignore_patterns("meta"))
        tasks = self.stand / "roles" / ROLE.name / "tasks/main.yml"
        text = tasks.read_text()
        for top in ("/lib/modules/", "/etc/", "/usr/local/sbin/"):
            self.assertIn(top, text)
            text = text.replace(top, f"{self.host}{top}")
        tasks.write_text(text)
        (self.stand / "play.yml").write_text(
            "- hosts: localhost\n  gather_facts: false\n  roles:\n    - wireguard-kmod\n")
        for name in MODULES:
            (self.extra / f"{name}.ko").write_text("module\n")
        (self.extra / "vendor_nic.ko").write_text("not this role's\n")
        for f in SETTINGS:
            Path(f"{self.host}{f}").parent.mkdir(parents=True, exist_ok=True)
            Path(f"{self.host}{f}").write_text("setting\n")

    def run_role(self, state, intree=""):
        env = dict(os.environ, STAND=str(self.stand), INTREE=intree,
                   PATH=f"{self.stand}/bin:{os.environ['PATH']}", ANSIBLE_ASYNC_DIR=f"{self.stand}/async",
                   ANSIBLE_LOCALHOST_WARNING="0", ANSIBLE_INVENTORY_UNPARSED_WARNING="0")
        return subprocess.run(
            ["ansible-playbook", "-i", "localhost,", "-c", "local", "play.yml",
             "-e", f"wg_kmod_state={state}", "-e", f"wg_kmod_artifact_root={self.stand}/kmod",
             "-e", f"ansible_kernel={KERNEL}", "-e", f"ansible_python_interpreter={sys.executable}"],
            cwd=self.stand, env=env, capture_output=True, text=True, timeout=300)

    def assert_removed(self, r):
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        self.assertEqual(os.listdir(self.extra), ["vendor_nic.ko"])
        self.assertEqual([f for f in SETTINGS if Path(f"{self.host}{f}").exists()], [])
        calls = (self.stand / "calls.log").read_text()
        for call in ("depmod -a", "systemctl stop netbird", "rmmod wireguard", "systemctl start netbird"):
            self.assertIn(call, calls)

    def test_absent_with_an_empty_artifact_folder(self):
        self.assert_removed(self.run_role("absent"))

    def test_absent_without_an_artifact_folder(self):
        shutil.rmtree(self.stand / "kmod")
        self.assert_removed(self.run_role("absent"))

    def test_absent_also_removes_an_artifact_the_list_does_not_name(self):
        (self.artifacts / "new_module.ko").write_text("module\n")
        (self.extra / "new_module.ko").write_text("module\n")
        self.assert_removed(self.run_role("absent"))

    def test_absent_leaves_a_kernel_with_its_own_wireguard_alone(self):
        r = self.run_role("absent", intree="Y")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        calls = (self.stand / "calls.log").read_text()
        self.assertIn("modinfo -F intree wireguard", calls)
        for command in ("systemctl", "rmmod", "depmod"):
            self.assertNotIn(command, calls)
        self.assertEqual(len(os.listdir(self.extra)), len(MODULES) + 1)

    def test_present_still_refuses_without_artifacts(self):
        r = self.run_role("present")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"No .ko artifacts for kernel {KERNEL}", r.stdout)
        self.assertEqual(len(os.listdir(self.extra)), len(MODULES) + 1)


if __name__ == "__main__":
    unittest.main()
