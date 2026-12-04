"""The Pi builder's Ubuntu 26.04 Tang step (ops/rpi-base-image/dracut/04-bind-tang.sh).

26.04's raspi image boots through dracut and systemd-cryptsetup, so its Tang
unlock is a second form of ../04-bind-tang.sh (the 24.04 step, on
initramfs-tools). The binding on the device is the same; what changes is how
the initramfs reaches the server and answers the prompt: clevis-dracut's
modules, and the network words on the kernel command line. These tests read
that without a Pi or root. ops/ci/test-rpi-tang-linux.sh binds a real LUKS2
device to a real tangd with this step; ops/ci/test-rpi-dracut-tang-linux.sh
builds a real 26.04 initramfs with its dracut configuration.
"""
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STEP = ROOT / "ops" / "rpi-base-image" / "dracut" / "04-bind-tang.sh"
BASH = os.environ.get("BASH_UNDER_TEST") or shutil.which("bash")

UUID = "0b1e5e2a-6f0c-4f7e-9a51-3c2d8f4e7a10"
# The command line the 26.04 encryption helper leaves: the LUKS root named.
CMDLINE = f"console=serial0,115200 multipath=off dwc_otg.lpm_enable=0 console=tty1 root=/dev/mapper/rootfs rootfstype=ext4 rootwait fixrtc quiet rd.luks.name={UUID}=rootfs"
THP = "a" * 43
URL = "http://192.0.2.10"


def run(script, *args, env=None):
    return subprocess.run([BASH, "-c", textwrap.dedent(script), "_", *map(str, args)],
                          capture_output=True, text=True, timeout=30, env=env)


def fns(body, *args):
    # The step's functions alone; its main runs only when it is executed.
    return run('. "$1"\nshift\n' + body, STEP, *args)


def step(*args, **env):
    e = {"PATH": os.environ["PATH"], **env}
    return subprocess.run([BASH, str(STEP), *args], capture_output=True, text=True, timeout=30, env=e)


class Cmdline(unittest.TestCase):
    def cmdline(self, text, uuid=UUID, runs=1):
        with tempfile.TemporaryDirectory() as d:
            c = Path(d) / "cmdline.txt"
            c.write_text(text + "\n")
            for _ in range(runs):
                r = fns('tang_cmdline "$1" "$2"', c, uuid)
                if r.returncode:
                    return r, None
            return r, c.read_text()

    def test_the_initramfs_brings_the_network_up_by_dhcp_and_waits_for_it(self):
        r, text = self.cmdline(CMDLINE, runs=2)  # a second run changes nothing
        self.assertEqual(r.returncode, 0, r.stderr)
        words = text.split()
        self.assertEqual(words.count("rd.neednet=1"), 1, words)
        self.assertEqual(words.count("ip=dhcp"), 1, words)
        # Every word already there stays, in its order.
        self.assertEqual([w for w in words if w not in ("rd.neednet=1", "ip=dhcp")], CMDLINE.split())
        self.assertEqual(text.count("\n"), 1)

    def test_an_address_already_on_the_command_line_is_kept(self):
        # 03b's static address for the initramfs's SSH: dracut's network uses it.
        static = CMDLINE + " ip=192.0.2.20::192.0.2.1:255.255.255.0::eth0:none"
        r, text = self.cmdline(static)
        self.assertEqual(r.returncode, 0, r.stderr)
        words = text.split()
        self.assertNotIn("ip=dhcp", words)
        self.assertEqual(len([w for w in words if w.startswith("ip=")]), 1, words)
        self.assertEqual(words.count("rd.neednet=1"), 1, words)

    def test_a_root_the_encryption_has_not_named_is_refused(self):
        r, text = self.cmdline(CMDLINE.replace(f" rd.luks.name={UUID}=rootfs", ""))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("rd.luks.name", r.stderr)
        self.assertIn("encrypt-rootfs.sh", r.stderr)

    def test_a_command_line_that_names_another_device_is_refused(self):
        r, text = self.cmdline(CMDLINE, uuid="11111111-2222-3333-4444-555555555555")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(UUID, r.stderr)


class DracutConf(unittest.TestCase):
    def test_the_initramfs_carries_clevis_and_its_tang_pin(self):
        r = fns("tang_dracut_conf")
        self.assertEqual(r.returncode, 0, r.stderr)
        mods = re.search(r'add_dracutmodules\+="([^"]*)"', r.stdout).group(1).split()
        self.assertEqual(set(mods), {"clevis", "clevis-pin-tang"}, r.stdout)
        # Module names only: the 26.04 encryption step's configuration (03) carries the rest.
        self.assertNotRegex(r.stdout, r"(?m)^(?!#)\s*hostonly")


class Rebuild(unittest.TestCase):
    """The image checked is the one the bootloader loads (/boot/firmware/initrd.img).

    flash-kernel with no argument copies the newest installed kernel's image
    there, which is not the running kernel's after an upgrade without a reboot:
    the step rebuilds every kernel's image, and reads the loaded one back.
    """

    def rebuild(self, copied):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "bin").mkdir()
            (d / "fw").mkdir()
            log = d / "calls"
            stubs = {
                "dracut": f'echo "dracut $*" >> {log}',
                # flash-kernel copies "the newest kernel's" image: here, a listing.
                "flash-kernel": f'echo "flash-kernel $*" >> {log}; printf "%s\\n" {copied} > {d}/fw/initrd.img',
                "lsinitrd": 'cat "$1"',
            }
            for name, body in stubs.items():
                f = d / "bin" / name
                f.write_text("#!/bin/sh\n" + body + "\n")
                f.chmod(0o755)
            env = {"PATH": f"{d}/bin:{os.environ['PATH']}"}
            r = run('. "$1"\ntang_rebuild "$2"', STEP, d / "fw", env=env)
            return r, log.read_text() if log.exists() else ""

    HAS = "'-rwxr-xr-x 1 root root 1 Jan 1 00:00 usr/bin/clevis' '-rwxr-xr-x 1 root root 1 Jan 1 00:00 usr/bin/clevis-decrypt-tang' '-rwxr-xr-x 1 root root 1 Jan 1 00:00 usr/bin/curl' '-rw-r--r-- 1 root root 1 Jan 1 00:00 usr/lib/systemd/system/clevis-luks-askpass.path'"

    def test_every_kernel_is_rebuilt_and_the_loaded_image_is_read(self):
        r, calls = self.rebuild(self.HAS)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dracut --regenerate-all -f", calls)
        self.assertLess(calls.index("dracut"), calls.index("flash-kernel"))

    def test_a_loaded_image_without_clevis_fails_the_step(self):
        r, _ = self.rebuild("'-rwxr-xr-x 1 root root 1 Jan 1 00:00 usr/bin/curl'")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("initrd.img has no", r.stderr)


class Refusals(unittest.TestCase):
    """The values are checked before anything else, root included."""

    def refused(self, says, *args, **env):
        r = step(*args, **env)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(says, r.stderr)

    def test_a_url_that_is_not_plain_http_to_a_host_is_refused(self):
        for url in ("ftp://192.0.2.10", "https://192.0.2.10", URL + "/adv", "", URL + "\nx"):
            self.refused("TANG_URL is the Tang server's URL", TANG_URL=url, TANG_THP=THP)

    def test_a_thumbprint_that_is_not_one_is_refused(self):
        for thp in ("short", "a" * 44, "a" * 42 + "!", "a" * 27 + "\n" + "a" * 43):
            self.refused("never trusts a key on first sight", TANG_URL=URL, TANG_THP=thp)

    def test_an_unknown_argument_is_refused(self):
        self.refused("--device-only", "--bogus", TANG_URL=URL, TANG_THP=THP)

    def test_good_values_reach_the_root_check(self):
        if os.geteuid() == 0:
            self.skipTest("runs as root")
        self.refused("Run as root", TANG_URL=URL, TANG_THP=THP)


if __name__ == "__main__":
    unittest.main()
