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


HELPER = ROOT / "ops" / "rpi-base-image" / "dracut" / "lib" / "boot-files.sh"
PI_TRY = "[all]\nos_prefix=current/\n[tryboot]\nos_prefix=new/\n"


def listing(spec):
    # A stub lsinitrd listing from Rebuild's quoted-lines form.
    return "\n".join(re.findall(r"'([^']*)'", spec)) + "\n"


class BootFiles(unittest.TestCase):
    """The shared helper, run by dash: the 26.04 steps' boot files, per copy."""

    def helper(self, body, config=None, state=None):
        with tempfile.TemporaryDirectory() as d:
            if config is not None:
                Path(d, "config.txt").write_text(config)
            if state is not None:
                Path(d, "new").mkdir()
                Path(d, "new", "state").write_text(state + "\n")
            sh = shutil.which("dash") or "/bin/sh"
            r = subprocess.run([sh, "-c", '. "$1"; fw="$2"; ' + body, "_", HELPER, d],
                               capture_output=True, text=True, timeout=30)
            return r.returncode, r.stdout.replace(d, "FW")

    def test_on_piboot_try_the_next_boot_reads_new_and_the_fallback_current(self):
        rc, out = self.helper('boot_file "$fw" next initrd.img; boot_file "$fw" current cmdline.txt; boot_tryboot "$fw" && echo tryboot', PI_TRY)
        self.assertEqual(out.split(), ["FW/new/initrd.img", "FW/current/cmdline.txt", "tryboot"])

    def test_without_os_prefix_both_copies_are_the_top_level_files(self):
        for config in (None, "[all]\narm_64bit=1\n"):
            rc, out = self.helper('boot_file "$fw" next initrd.img; boot_file "$fw" current initrd.img; boot_tryboot "$fw" || echo none', config)
            self.assertEqual(out.split(), ["FW/initrd.img", "FW/initrd.img", "none"], config)

    def test_a_tryboot_prefix_equal_to_the_all_prefix_is_not_a_tryboot_copy(self):
        rc, out = self.helper('boot_file "$fw" next initrd.img; boot_tryboot "$fw" || echo none', "os_prefix=a/\n[tryboot]\nos_prefix=a/\n")
        self.assertEqual(out.split(), ["FW/a/initrd.img", "none"])

    def test_only_an_untried_copy_is_pending(self):
        for state, want in (("unknown", "pending"), ("good", "no"), ("bad", "no"), (None, "no")):
            rc, out = self.helper('boot_tryboot_pending "$fw" && echo pending || echo no', PI_TRY, state)
            self.assertEqual(out.strip(), want, state)

    def test_the_note_says_a_plain_reboot_boots_current_first(self):
        # piboot-try-reboot runs at sysinit, after the root is open: a plain
        # reboot boots current/ first, and only piboot-try --reboot boots new/.
        rc, out = self.helper('boot_tryboot_note "$fw"', PI_TRY)
        flat = " ".join(out.replace(">", " ").split())
        self.assertIn("A plain reboot boots FW/current/ first", flat)
        self.assertNotIn("reboot, or", flat)
        # A later flash-kernel run copies current/cmdline.txt over new/'s.
        self.assertIn("before any other package change", flat)

    def test_the_note_names_the_tryboot_command_and_the_console_fallback(self):
        rc, out = self.helper('boot_tryboot_note "$fw"', PI_TRY)
        self.assertIn("sudo piboot-try --reboot", out)
        self.assertIn("FW/current/", out)
        self.assertIn("console", out)


class PibootLayout(unittest.TestCase):
    """26.04's flash-kernel on the Pi 5 is piboot-try's pi-try method.

    It keeps the known-good boot files in current/ ([all] os_prefix) and
    writes each rebuild to new/ ([tryboot] os_prefix), with current/cmdline.txt
    copied in and new/state "unknown"; the next boot tries new/ once, and a
    failed or interrupted try boots current/. The step requires the tryboot
    copy to hold the unlock, leaves current/ alone and reports it separately.
    """

    HAS = Rebuild.HAS
    LACKS = "'-rwxr-xr-x 1 root root 1 Jan 1 00:00 usr/bin/curl'"

    def go(self, body, new=None, cur=None, config=PI_TRY, state="unknown", dirs=("current/", "new/")):
        with tempfile.TemporaryDirectory() as d:
            fw = Path(d) / "fw"
            fw.mkdir()
            a, t = dirs
            # The top-level copies the migration left behind: stale, with clevis.
            (fw / "cmdline.txt").write_text(CMDLINE + "\n")
            (fw / "initrd.img").write_text(listing(self.HAS))
            if config is not None:
                (fw / "config.txt").write_text(config.replace("current/", a).replace("new/", t))
                (fw / a).mkdir()
                (fw / a / "cmdline.txt").write_text(CMDLINE + "\n")
                (fw / a / "state").write_text("good\n")
                (fw / a / "initrd.img").write_text(listing(cur or self.LACKS))
                fk = (f'mkdir -p {fw}/{t}; printf "%s\\n" {new} > {fw}/{t}initrd.img; '
                      f'cp {fw}/{a}cmdline.txt {fw}/{t}cmdline.txt; echo {state} > {fw}/{t}state')
            else:
                fk = f'printf "%s\\n" {new} > {fw}/initrd.img'
            b = Path(d) / "bin"
            b.mkdir()
            for name, sbody in {"dracut": "true", "flash-kernel": fk, "lsinitrd": 'cat "$1"'}.items():
                (b / name).write_text("#!/bin/sh\n" + sbody + "\n")
                (b / name).chmod(0o755)
            env = {"PATH": f"{b}:{os.environ['PATH']}"}
            r = run('. "$1"\n' + body, STEP, fw, UUID, env=env)
            files = {str(q.relative_to(fw)): q.read_text().split() for q in sorted(fw.rglob("cmdline.txt"))}
            return r, files

    def test_the_image_read_is_the_tryboot_copy(self):
        r, _ = self.go('tang_rebuild "$2"', new=self.HAS)
        self.assertEqual(r.returncode, 0, r.stderr)
        r, _ = self.go('tang_rebuild "$2"', new=self.LACKS, cur=self.HAS)
        self.assertNotEqual(r.returncode, 0, "current/ or a stale top-level image with clevis must not pass")
        self.assertIn("new/initrd.img", r.stderr)

    def test_a_tryboot_copy_the_next_boot_will_not_try_is_refused(self):
        r, _ = self.go('tang_rebuild "$2"', new=self.HAS, state="good")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("new/state", r.stderr)

    def test_only_the_tryboot_command_line_changes(self):
        r, files = self.go('tang_rebuild "$2" && tang_next_cmdline "$2" "$3"', new=self.HAS)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("rd.neednet=1", files["new/cmdline.txt"])
        self.assertIn("ip=dhcp", files["new/cmdline.txt"])
        self.assertEqual(files["current/cmdline.txt"], CMDLINE.split(), "current/ is left as it boots")
        self.assertEqual(files["cmdline.txt"], CMDLINE.split(), "the top-level copy is not read")

    def test_the_current_copy_is_reported_separately(self):
        r, _ = self.go('tang_rebuild "$2" && tang_report "$2"', new=self.HAS)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("current/ does not hold the Tang unlock yet", r.stdout)
        self.assertIn("sudo piboot-try --reboot", r.stdout)
        r, _ = self.go('tang_rebuild "$2" && tang_report "$2"', new=self.HAS, cur=self.HAS)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("does not hold", r.stdout)
        self.assertIn("current/ holds the Tang unlock", r.stdout)

    def done(self, cur):
        r, _ = self.go('tang_rebuild "$2" && tang_done "$2" http://192.0.2.10', new=self.HAS, cur=cur)
        self.assertEqual(r.returncode, 0, r.stderr)
        return " ".join(r.stdout.split())

    def test_without_the_unlock_in_current_the_last_line_says_piboot_try_not_reboot(self):
        out = self.done(self.LACKS)
        last = out[out.index("Done."):]
        self.assertIn("sudo piboot-try --reboot", last)
        self.assertNotIn("Done. Reboot", last)

    def test_with_the_unlock_in_current_a_plain_reboot_is_enough(self):
        self.assertIn("Done. Reboot", self.done(self.HAS))

    def test_the_prefixes_are_read_from_config_txt(self):
        config = "# comment os_prefix=nope/\n[pi5]\narm_64bit=1\n" + PI_TRY
        r, files = self.go('tang_rebuild "$2" && tang_next_cmdline "$2" "$3"', new=self.HAS, config=config, dirs=("stable/", "trial/"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("rd.neednet=1", files["trial/cmdline.txt"])
        self.assertNotIn("rd.neednet=1", files["stable/cmdline.txt"])

    def test_on_the_old_layout_the_top_level_files_are_used_and_no_tryboot_is_named(self):
        r, files = self.go('tang_rebuild "$2" && tang_next_cmdline "$2" "$3" && tang_report "$2" && tang_done "$2" http://192.0.2.10', new=self.HAS, config=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("rd.neednet=1", files["cmdline.txt"])
        self.assertNotIn("piboot-try", r.stdout)
        self.assertIn("Done. Reboot", r.stdout)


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
