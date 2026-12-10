#!/usr/bin/env python3
"""Disk checks and boot copy list of ops/rpi-base-image/01-flash.sh, on stubbed host commands.

Nothing here touches a disk: uname, lsblk, findmnt and diskutil are stubs on
PATH, the block-device test is replaced after sourcing, and the copy runs into
a temporary directory. ops/ci/test-rpi-flash-linux.sh is the Linux end-to-end
run against a kernel-backed scratch disk.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
FLASH = ROOT / "ops" / "rpi-base-image" / "01-flash.sh"
PREREQ = ROOT / "ops" / "rpi-base-image" / "00-prerequisites.sh"
BASH = os.environ.get("BASH_UNDER_TEST") or shutil.which("bash")

STUBS = {
    "uname": """
        #!/usr/bin/env bash
        echo "${STUB_OS:-Linux}"
    """,
    "lsblk": """
        #!/usr/bin/env bash
        case "$*" in
          *-nrpso*)     printf '%s\\n' ${STUB_ROOT_CHAIN:-} ;;
          *TYPE*)       echo "${STUB_TYPE:-disk}" ;;
          *RM*)         echo "${STUB_RM:-0}" ;;
          *TRAN*)       echo "${STUB_TRAN:-}" ;;
          *MOUNTPOINT*) printf '%b' "${STUB_MOUNTS:-}" ;;
          *)            exit 64 ;;
        esac
    """,
    "findmnt": """
        #!/usr/bin/env bash
        echo "${STUB_ROOT_SRC:-}"
    """,
    "diskutil": """
        #!/usr/bin/env bash
        [ "$1" = info ] || exit 64
        if [ "$2" = / ]; then printf '%b' "${STUB_DU_ROOT:-}"; exit 0; fi
        [ -n "${STUB_DU_DISK:-}" ] || exit 1
        printf '%b' "$STUB_DU_DISK"
    """,
}

MAC_ROOT = "   Part of Whole:            disk3\\n   APFS Physical Store:      disk0s2\\n"
MAC_SD = ("   Device Location:          Internal\\n   Removable Media:          Removable\\n"
          "   Protocol:                 Secure Digital\\n")
MAC_USB = ("   Device Location:          External\\n   Removable Media:          Fixed\\n"
           "   Protocol:                 USB\\n")
MAC_INTERNAL = ("   Device Location:          Internal\\n   Removable Media:          Fixed\\n"
                "   Protocol:                 Apple Fabric\\n")


class FlashTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name, body in STUBS.items():
            p = self.bin / name
            p.write_text(textwrap.dedent(body).lstrip())
            p.chmod(0o755)
        self.image = self.tmp / "ubuntu-test.img.xz"
        self.image.write_bytes(b"not a real image")

    def env(self, **kw):
        e = {k: v for k, v in os.environ.items() if not k.startswith("STUB_")}
        e["PATH"] = f"{self.bin}{os.pathsep}{e['PATH']}"
        e.update(kw)
        return e

    def fn(self, snippet, blocks="", **kw):
        """Source 01-flash.sh, treat the paths in `blocks` as block devices, run `snippet`."""
        script = (
            'source "$1"; SYS_BLOCK="$2"; BLOCKS=" $3 "\n'
            'is_block_device() { case "$BLOCKS" in *" $1 "*) return 0 ;; esac; return 1; }\n'
            + snippet
        )
        return subprocess.run([BASH, "-c", script, "_", str(FLASH), str(self.tmp / "sys"), blocks],
                              capture_output=True, text=True, env=self.env(**kw), timeout=30)

    def cli(self, *args, **kw):
        return subprocess.run([BASH, str(FLASH), *args], capture_output=True, text=True,
                              env=self.env(**kw), timeout=30, stdin=subprocess.DEVNULL)


class DiskPathValidation(FlashTestCase):
    def check(self, os_name, disk):
        return self.fn(f'disk_path_valid {os_name} "{disk}"').returncode == 0

    def test_macos_takes_whole_disks_only(self):
        self.assertTrue(self.check("darwin", "/dev/disk4"))
        self.assertTrue(self.check("darwin", "/dev/disk12"))
        for bad in ("/dev/disk4s1", "/dev/rdisk4", "/dev/sdb", "/dev/mmcblk0", "/tmp/disk4"):
            self.assertFalse(self.check("darwin", bad), bad)

    def test_linux_takes_sd_mmcblk_and_nvme_whole_disks(self):
        for good in ("/dev/sdb", "/dev/sdaa", "/dev/mmcblk0", "/dev/mmcblk1", "/dev/nvme0n1", "/dev/nvme1n2"):
            self.assertTrue(self.check("linux", good), good)
        for bad in ("/dev/sdb1", "/dev/mmcblk0p1", "/dev/nvme0n1p1", "/dev/disk4", "/dev/loop0",
                    "/dev/dm-0", "/tmp/sdb", "sdb"):
            self.assertFalse(self.check("linux", bad), bad)

    def test_boot_partition_suffix(self):
        r = self.fn('for d in /dev/sdb /dev/mmcblk0 /dev/nvme0n1 /dev/disk4; do boot_partition_of "$d"; done')
        self.assertEqual(r.stdout.split(), ["/dev/sdb1", "/dev/mmcblk0p1", "/dev/nvme0n1p1", "/dev/disk4s1"])


class LinuxRefusals(FlashTestCase):
    def refuse(self, disk="/dev/sdb", allow=0, blocks="/dev/sdb", **kw):
        return self.fn(f'linux_disk_refusal "{disk}" {allow}', blocks=blocks, **kw)

    def test_usb_card_reader_unmounted_passes(self):
        r = self.refuse(STUB_RM="1", STUB_TRAN="usb", STUB_MOUNTS="/dev/sdb \\n/dev/sdb1 \\n",
                        STUB_ROOT_SRC="/dev/nvme0n1p2", STUB_ROOT_CHAIN="/dev/nvme0n1p2 /dev/nvme0n1")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_path_that_is_not_a_block_device_is_refused(self):
        r = self.refuse(blocks="", STUB_RM="1", STUB_TRAN="usb")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not a block device", r.stderr)

    def test_the_disk_holding_root_is_refused_even_with_the_override(self):
        for allow in (0, 1):
            r = self.refuse(disk="/dev/sda", blocks="/dev/sda", allow=allow, STUB_RM="1", STUB_TRAN="usb",
                            STUB_ROOT_SRC="/dev/mapper/vg-root",
                            STUB_ROOT_CHAIN="/dev/mapper/vg-root /dev/mapper/crypt /dev/sda3 /dev/sda")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("holds the running system's root filesystem", r.stderr)

    def test_root_seen_in_the_mount_list_is_refused(self):
        r = self.refuse(STUB_RM="1", STUB_TRAN="usb", STUB_MOUNTS="/dev/sdb \\n/dev/sdb2 /\\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("root filesystem", r.stderr)

    def test_a_mounted_partition_is_refused(self):
        r = self.refuse(STUB_RM="1", STUB_TRAN="usb",
                        STUB_MOUNTS="/dev/sdb \\n/dev/sdb1 /media/u/system-boot\\n/dev/sdb2 \\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("/dev/sdb1 on /media/u/system-boot", r.stderr)

    def test_a_fixed_sata_disk_is_refused_unless_overridden(self):
        kw = dict(STUB_RM="0", STUB_TRAN="sata", STUB_MOUNTS="/dev/sdb \\n")
        r = self.refuse(**kw)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not removable, USB or an SD card", r.stderr)
        self.assertEqual(self.refuse(allow=1, **kw).returncode, 0)

    def test_a_partition_or_loop_device_is_refused_by_type(self):
        r = self.refuse(STUB_TYPE="loop", STUB_RM="0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not a whole disk", r.stderr)

    def test_builtin_sd_reader_passes_and_emmc_is_refused(self):
        dev = self.tmp / "sys" / "mmcblk0" / "device"
        dev.mkdir(parents=True)
        (dev / "type").write_text("SD\n")
        kw = dict(disk="/dev/mmcblk0", blocks="/dev/mmcblk0", STUB_RM="0", STUB_TRAN="")
        self.assertEqual(self.refuse(**kw).returncode, 0)
        (dev / "type").write_text("MMC\n")
        r = self.refuse(**kw)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not removable", r.stderr)

    def test_nvme_needs_the_override(self):
        kw = dict(disk="/dev/nvme1n1", blocks="/dev/nvme1n1", STUB_RM="0", STUB_TRAN="nvme")
        self.assertNotEqual(self.refuse(**kw).returncode, 0)
        self.assertEqual(self.refuse(allow=1, **kw).returncode, 0)


class MacRefusals(FlashTestCase):
    def refuse(self, details, allow=0, disk="/dev/disk4"):
        return self.fn(f'darwin_disk_refusal "{disk}" {allow}', STUB_DU_ROOT=MAC_ROOT, STUB_DU_DISK=details)

    def test_sd_and_usb_pass(self):
        self.assertEqual(self.refuse(MAC_SD).returncode, 0)
        self.assertEqual(self.refuse(MAC_USB).returncode, 0)

    def test_internal_fixed_disk_is_refused(self):
        r = self.refuse(MAC_INTERNAL)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not removable", r.stderr)

    def test_root_physical_store_is_refused_even_with_the_override(self):
        r = self.refuse(MAC_USB, allow=1, disk="/dev/disk0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("root filesystem", r.stderr)

    def test_unknown_disk_is_refused(self):
        r = self.refuse("")
        self.assertNotEqual(r.returncode, 0)


class CommandLine(FlashTestCase):
    def test_a_regular_file_is_refused_before_anything_else(self):
        target = self.tmp / "disk.img"
        target.write_bytes(b"\0" * 1024)
        for os_name in ("Linux", "Darwin"):
            r = self.cli("--dry-run", str(target), str(self.image), STUB_OS=os_name)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("Invalid disk path", r.stderr)
        self.assertEqual(target.read_bytes(), b"\0" * 1024)

    def test_a_linux_disk_name_that_does_not_exist_is_refused(self):
        r = self.cli("--dry-run", "/dev/sdzz", str(self.image), STUB_OS="Linux")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not a block device", r.stderr)

    def test_a_partition_is_refused(self):
        for os_name, disk in (("Linux", "/dev/sdb1"), ("Linux", "/dev/mmcblk0p1"), ("Darwin", "/dev/disk4s1")):
            r = self.cli("--dry-run", disk, str(self.image), STUB_OS=os_name)
            self.assertEqual(r.returncode, 1)
            self.assertIn("Invalid disk path", r.stderr)

    def test_macos_dry_run_on_an_sd_card_prints_the_plan(self):
        r = self.cli("--dry-run", "/dev/disk4", str(self.image), STUB_OS="Darwin",
                     STUB_DU_ROOT=MAC_ROOT, STUB_DU_DISK=MAC_SD)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("/dev/rdisk4", r.stdout)
        self.assertIn("Dry run: nothing written", r.stdout)

    def test_unsupported_os_is_refused(self):
        r = self.cli("--dry-run", "/dev/sdb", str(self.image), STUB_OS="FreeBSD")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Unsupported OS", r.stderr)


class BootCopyList(FlashTestCase):
    def test_copy_lands_every_step_script_and_helper_scripts(self):
        boot = self.tmp / "boot"
        boot.mkdir()
        r = self.fn(f'copy_boot_files "{boot}"')
        self.assertEqual(r.returncode, 0, r.stderr)
        names = sorted(str(p.relative_to(boot)) for p in boot.rglob("*") if p.is_file())
        expected = [
            "02-clone-to-nvme.sh", "03-prepare-encryption.sh", "03b-headless-dropbear-unlock.sh",
            "04-bind-tang.sh", "04-enroll-yubikey.sh", "05-enable-fips.sh", "encrypt-rootfs-unlock.sh", "encrypt-rootfs.sh",
            "helper-scripts/encrypt-rootfs-unlock.sh", "helper-scripts/encrypt-rootfs.sh",
            "network-config", "user-data",
        ]
        self.assertEqual(names, expected)

    def test_every_step_script_in_the_directory_is_on_the_list(self):
        on_disk = sorted(p.name for p in FLASH.parent.glob("0[2-9]*.sh"))
        r = self.fn('printf "%s\\n" "$BOOT_COPY_LIST"')
        listed = sorted({line.split()[1] for line in r.stdout.splitlines() if line.strip()
                         and line.split()[1][:2].isdigit()})
        self.assertEqual(listed, on_disk)
        self.assertNotIn("04-post-encryption-setup.sh", r.stdout)


class Prerequisites(unittest.TestCase):
    def test_no_bsd_only_sed_and_no_darwin_only_exit(self):
        text = PREREQ.read_text()
        self.assertNotIn("sed -i ''", text)
        self.assertNotIn("is for macOS only", text)

    def test_linux_package_names_and_commands(self):
        script = textwrap.dedent('''
            eval "$(sed -n '/^linux_pkg_name()/,/^}/p;/^linux_install_cmd()/,/^}/p;/^sed_inplace()/,/^}/p' "$1")"
            linux_pkg_name apt xz; linux_pkg_name dnf xz; linux_pkg_name pacman pv
            linux_install_cmd apt xz-utils pv; linux_install_cmd dnf nmap; linux_install_cmd pacman curl
            f="$2"; printf 'key: REPLACE_WITH_YOUR_PUBLIC_KEY\\n' > "$f"
            sed_inplace "s|REPLACE_WITH_YOUR_PUBLIC_KEY|ssh-ed25519 TEST-ONLY-NOT-A-KEY|g" "$f"
            cat "$f"; ls "$f.bak" 2>/dev/null || echo no-backup
        ''')
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([BASH, "-c", script, "_", str(PREREQ), str(Path(d) / "user-data")],
                               capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            "xz-utils", "xz", "pv",
            "sudo apt-get install -y xz-utils pv", "sudo dnf install -y nmap", "sudo pacman -S --needed curl",
            "key: ssh-ed25519 TEST-ONLY-NOT-A-KEY", "no-backup",
        ])


    def test_the_image_is_the_one_goatbuilder_names_else_any_raspi_server_image(self):
        # goatbuilder image passes the pin of the Ubuntu release it builds; by hand
        # the script finds any raspi server image and downloads 24.04.
        script = textwrap.dedent('''
            eval "$(sed -n '/^image_pattern()/,/^}/p;/^image_download()/,/^}/p' "$1")"
            image_pattern; image_download
            IMAGE_FILE=ubuntu-26.04.1-preinstalled-server-arm64+raspi.img.xz IMAGE_URL=https://cdimage.ubuntu.com/releases/26.04/release/
            image_pattern; image_download
        ''')
        r = subprocess.run([BASH, "-c", script, "_", str(PREREQ)], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            "ubuntu-*-preinstalled-server-arm64+raspi.img.xz",
            "ubuntu-24.04.4-preinstalled-server-arm64+raspi.img.xz https://cdimage.ubuntu.com/releases/24.04/release/ubuntu-24.04.4-preinstalled-server-arm64+raspi.img.xz",
            "ubuntu-26.04.1-preinstalled-server-arm64+raspi.img.xz",
            "ubuntu-26.04.1-preinstalled-server-arm64+raspi.img.xz https://cdimage.ubuntu.com/releases/26.04/release/ubuntu-26.04.1-preinstalled-server-arm64+raspi.img.xz",
        ])

ELEVATION_STUBS = {
    # sudo records each call; with STUB_SUDO_RUN it runs the command as "root".
    "sudo": """
        #!/usr/bin/env bash
        echo "sudo $*" >> "$STUB_CALLS"
        [ -n "${STUB_SUDO_RUN:-}" ] || exit 0
        while [ $# -gt 0 ]; do case "$1" in -A) shift ;; --) shift; break ;; *) break ;; esac; done
        STUB_UID=0 exec "$@"
    """,
    "id": """
        #!/usr/bin/env bash
        [ "$1" = -u ] && { echo "${STUB_UID:-501}"; exit 0; }
        exit 64
    """,
    "diskutil": """
        #!/usr/bin/env bash
        echo "diskutil $*" >> "$STUB_CALLS"
        case "$1" in
          info) [ "$2" = / ] && { printf '%b' "${STUB_DU_ROOT:-}"; exit 0; }; printf '%b' "${STUB_DU_DISK:-}" ;;
          mountDisk) mkdir -p "$BOOT_VOLUMES/system-boot" ;;
        esac
    """,
    "dd": """
        #!/usr/bin/env bash
        for a in "$@"; do case "$a" in of=*) echo "dd ${a#of=}" >> "$STUB_CALLS" ;; esac; done
        cat > "$STUB_DD_OUT"
    """,
    "pv": """
        #!/usr/bin/env bash
        last="${*: -1}"
        if [ -f "$last" ]; then exec cat "$last"; fi
        exec cat
    """,
}
for _name in ("partprobe", "udevadm", "mount", "sync", "mdutil"):
    ELEVATION_STUBS[_name] = '#!/usr/bin/env bash\necho "%s $*" >> "$STUB_CALLS"\n' % _name
# umount leaves the mount point empty, as a real one does.
ELEVATION_STUBS["umount"] = '#!/usr/bin/env bash\necho "umount $*" >> "$STUB_CALLS"\nfind "$1" -mindepth 1 -delete\n'


class OneElevationPerStep(FlashTestCase):
    """A flash asks for root once for the write and the read-back together, and
    nothing in the step asks again: with no terminal, sudo caches nothing between
    calls, so every sudo in the step was a fresh prompt."""

    def setUp(self):
        super().setUp()
        for name, body in ELEVATION_STUBS.items():
            p = self.bin / name
            p.write_text(textwrap.dedent(body).lstrip())
            p.chmod(0o755)
        import lzma
        self.payload = b"pi image bytes " * 64
        self.image.write_bytes(lzma.compress(self.payload, format=lzma.FORMAT_XZ))
        self.calls = self.tmp / "calls"
        self.out = self.tmp / "card"
        self.vols = self.tmp / "Volumes"

    def lines(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def run_main(self, os_name, disk, **kw):
        """main as a person runs it, with a key in user-data and the disk checks passing."""
        builder = self.tmp / "builder"
        if not builder.exists():
            shutil.copytree(FLASH.parent, builder)
        ud = builder / "cloud-init-configs/user-data"
        ud.write_text(ud.read_text().replace("REPLACE_WITH_YOUR_PUBLIC_KEY", "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5TestKeyOnly test"))
        script = 'source "$1"; SCRIPT_DIR="$2"; disk_refusal() { return 0; }; main "$3" "$4"'
        kw.setdefault("FLASH_ERASE_CONFIRMED", disk)  # goatbuilder's --yes, for this disk
        return subprocess.run([BASH, "-c", script, "_", str(builder / "01-flash.sh"), str(builder), disk, str(self.image)],
                              input="\n", capture_output=True, text=True, timeout=30,
                              env=self.env(STUB_OS=os_name, STUB_CALLS=str(self.calls), STUB_DD_OUT=str(self.out),
                                           BOOT_VOLUMES=str(self.vols), **kw))

    def test_a_flash_asks_sudo_once_for_the_whole_step_through_askpass_with_no_terminal(self):
        r = self.run_main("Darwin", "/dev/disk4", SUDO_ASKPASS="/usr/local/bin/askpass")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        sudo = [l for l in self.lines() if l.startswith("sudo ")]
        self.assertEqual(len(sudo), 1, self.lines())
        self.assertTrue(sudo[0].startswith("sudo -A -- env "), sudo)
        self.assertIn("01-flash.sh --as-root darwin /dev/disk4 %s 0" % self.image, sudo[0])
        self.assertNotIn("BOOT_VOLUMES", sudo[0], "nothing from the caller chooses where root writes")
        self.assertFalse([l for l in self.lines() if l.startswith("dd ")], "nothing is written before the one elevation")
        self.calls.unlink()
        r = self.run_main("Linux", "/dev/sdb")
        sudo = [l for l in self.lines() if l.startswith("sudo ")]
        self.assertEqual(len(sudo), 1, self.lines())
        self.assertTrue(sudo[0].startswith("sudo -- env "), sudo)

    def test_with_no_terminal_and_no_yes_nothing_is_written(self):
        r = self.run_main("Darwin", "/dev/disk4", FLASH_ERASE_CONFIRMED="")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("no terminal to confirm erasing /dev/disk4", r.stderr)
        self.assertEqual([l for l in self.lines() if l.startswith(("sudo ", "dd "))], [], self.lines())
        self.assertFalse(self.out.exists(), "nothing is written")

    def test_yes_for_another_disk_does_not_confirm_this_one(self):
        r = self.run_main("Darwin", "/dev/disk4", FLASH_ERASE_CONFIRMED="/dev/disk5")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertFalse(self.out.exists(), "nothing is written")

    def askpass_run(self, answer):
        """main with no terminal, a sudo that asks SUDO_ASKPASS again after a
        failed answer (three tries, as sudo does), and a helper that records
        each dialog and answers with `answer` (exit 1: it timed out)."""
        (self.bin / "sudo").write_text(textwrap.dedent("""
            #!/usr/bin/env bash
            echo "sudo $*" >> "$STUB_CALLS"
            for _ in 1 2 3; do
              if "$SUDO_ASKPASS" "[sudo] password:" >/dev/null; then
                while [ $# -gt 0 ]; do case "$1" in -A) shift ;; --) shift; break ;; *) break ;; esac; done
                STUB_UID=0 exec "$@"
              fi
            done
            echo "sudo: 3 incorrect password attempts" >&2
            exit 1
        """).lstrip())
        helper = self.tmp / "askpass"
        helper.write_text('#!/usr/bin/env bash\necho "askpass dialog" >> "$STUB_CALLS"\n%s\n' % answer)
        helper.chmod(0o755)
        tmp = self.tmp / "t"
        tmp.mkdir(exist_ok=True)
        builder = self.tmp / "builder"
        shutil.copytree(FLASH.parent, builder)
        (builder / "01b-verify-image.sh").write_text('echo "read_back $*" >> "$STUB_CALLS"\n')
        r = self.run_main("Darwin", "/dev/disk4", SUDO_ASKPASS=str(helper), TMPDIR=str(tmp), STUB_DU_ROOT=MAC_ROOT, STUB_DU_DISK=MAC_SD)
        return r, tmp

    def test_a_timed_out_askpass_is_not_asked_again_and_nothing_is_written(self):
        r, tmp = self.askpass_run("exit 1")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([l for l in self.lines() if l == "askpass dialog"], ["askpass dialog"], self.lines())
        self.assertFalse(self.out.exists(), "nothing is written without root")
        self.assertEqual(list(tmp.iterdir()), [], "the one-time helper is removed")

    def test_an_askpass_answered_once_runs_the_whole_step_on_that_one_answer(self):
        r, tmp = self.askpass_run("echo secret")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([l for l in self.lines() if l == "askpass dialog"], ["askpass dialog"], self.lines())
        self.assertEqual(self.out.read_bytes(), self.payload)
        self.assertEqual(list(tmp.iterdir()), [], "the one-time helper is removed")

    def test_where_the_one_time_helper_cannot_run_the_real_helper_is_used(self):
        # A TMPDIR mounted noexec: sudo could not run the one-time helper.
        helper = self.tmp / "askpass"
        helper.write_text("#!/bin/sh\necho secret\n")
        helper.chmod(0o755)
        script = 'source "$1"; askpass_once() { return 1; }; as_root echo ran'
        r = subprocess.run([BASH, "-c", script, "_", str(FLASH)], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                           env=self.env(SUDO_ASKPASS=str(helper), STUB_CALLS=str(self.calls), STUB_SUDO_RUN="1"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ran", r.stdout)
        self.assertEqual([l for l in self.lines() if l.startswith("sudo ")], ["sudo -A -- echo ran"], self.lines())

    def test_the_root_step_on_macos_writes_reads_back_then_unmounts_never_ejects_and_asks_nothing(self):
        r = self.fn('read_back() { echo "read_back $*" >> "$STUB_CALLS"; }\n'
                    'as_root_main darwin /dev/disk4 "$IMG" 0',
                    STUB_OS="Darwin", STUB_UID="0", STUB_DU_ROOT=MAC_ROOT, STUB_DU_DISK=MAC_SD, STUB_CALLS=str(self.calls), STUB_DD_OUT=str(self.out),
                    BOOT_VOLUMES=str(self.vols), IMG=str(self.image))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse([l for l in self.lines() if l.startswith("sudo ")], self.lines())
        self.assertEqual(self.out.read_bytes(), self.payload)
        steps = [l.split()[0] + " " + l.split()[1] for l in self.lines()]
        # Spotlight is off on the boot partition from the moment it is mounted
        # for the copy, and the card is unmounted before it is read back. At the
        # end it is left attached, unmounted: an eject would remove /dev/disk4,
        # and goatbuilder's verify-image reads the card by that name.
        self.assertEqual(steps, ["diskutil info", "diskutil info", "diskutil unmountDisk", "dd /dev/rdisk4", "diskutil mountDisk", "mdutil -i",
                                 "diskutil unmountDisk", "read_back /dev/disk4", "diskutil unmountDisk"])
        self.assertFalse([l for l in self.lines() if l.startswith("diskutil eject")], self.lines())
        self.assertIn("mdutil -i off %s" % (self.vols / "system-boot"), self.lines())
        self.assertTrue((self.vols / "system-boot" / "user-data").is_file())

    def test_on_macos_the_boot_files_are_copied_without_appledouble_files(self):
        # macOS cp writes a ._ file beside each copy that has extended
        # attributes on a FAT volume, unless COPYFILE_DISABLE is set.
        (self.bin / "cp").write_text('#!/usr/bin/env bash\necho "cp COPYFILE_DISABLE=${COPYFILE_DISABLE:-}" >> "$STUB_CALLS"\nexec %s "$@"\n'
                                     % shutil.which("cp"))
        (self.bin / "cp").chmod(0o755)
        r = self.fn('read_back() { :; }\nas_root_main darwin /dev/disk4 "$IMG" 0',
                    STUB_OS="Darwin", STUB_UID="0", STUB_DU_ROOT=MAC_ROOT, STUB_DU_DISK=MAC_SD, STUB_CALLS=str(self.calls), STUB_DD_OUT=str(self.out),
                    BOOT_VOLUMES=str(self.vols), IMG=str(self.image))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cps = [l for l in self.lines() if l.startswith("cp ")]
        self.assertTrue(cps, self.lines())
        self.assertEqual(set(cps), {"cp COPYFILE_DISABLE=1"}, cps)

    def test_the_root_step_on_linux_writes_and_reads_back_and_asks_nothing(self):
        r = self.fn('read_back() { echo "read_back $*" >> "$STUB_CALLS"; return 1; }\n'
                    'as_root_main linux /dev/sdb "$IMG" 0',
                    blocks="/dev/sdb /dev/sdb1",
                    STUB_OS="Linux", STUB_UID="0", STUB_RM="1", STUB_CALLS=str(self.calls), STUB_DD_OUT=str(self.out),
                    IMG=str(self.image), TMPDIR=str(self.tmp))
        # The read-back's verdict is the step's: a card that does not hold fails it.
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertFalse([l for l in self.lines() if l.startswith("sudo ")], self.lines())
        self.assertEqual(self.out.read_bytes(), self.payload)
        self.assertIn("read_back /dev/sdb " + str(self.image), self.lines())


    def test_the_root_step_checks_the_disk_again_and_writes_nothing_to_one_it_refuses(self):
        # The disk number may have changed hands while the person sat at the prompt.
        r = self.fn('as_root_main darwin /dev/disk4 "$IMG" 0',
                    STUB_OS="Darwin", STUB_UID="0", STUB_DU_ROOT=MAC_ROOT, STUB_DU_DISK=MAC_INTERNAL,
                    STUB_CALLS=str(self.calls), STUB_DD_OUT=str(self.out), BOOT_VOLUMES=str(self.vols), IMG=str(self.image))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Refusing", r.stdout + r.stderr)
        self.assertFalse([l for l in self.lines() if not l.startswith("diskutil info")], self.lines())
        self.assertFalse(self.out.exists())

    def test_as_root_takes_no_dry_run_and_refuses_when_not_root(self):
        r = self.cli("--dry-run", "--as-root", "darwin", "/dev/disk4", str(self.image), "0",
                     STUB_OS="Darwin", STUB_UID="0", STUB_CALLS=str(self.calls), STUB_DD_OUT=str(self.out))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("does not take --dry-run", r.stdout + r.stderr)
        r = self.cli("--as-root", "darwin", "/dev/disk4", str(self.image), "0",
                     STUB_OS="Darwin", STUB_UID="501", STUB_CALLS=str(self.calls), STUB_DD_OUT=str(self.out))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("runs as root only", r.stdout + r.stderr)
        self.assertFalse(self.out.exists())


def keygen(directory, name, comment):
    """A throwaway public key line, made here by ssh-keygen (never a real key)."""
    path = Path(directory) / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", comment, "-f", str(path)],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL)
    return (path.parent / (name + ".pub")).read_text().strip()


@unittest.skipIf(shutil.which("ssh-keygen") is None, "needs ssh-keygen")
class AuthorizedKeyList(OneElevationPerStep):
    """With AUTHORIZED_KEYS_FILE (goatbuilder image writes it), 01-flash.sh puts
    every key of the list on the card's user-data and leaves the checkout's
    user-data, placeholder and all, as it is."""

    def setUp(self):
        super().setUp()
        self.k1 = keygen(self.tmp, "k1", "zagros-operator-one")
        self.k2 = keygen(self.tmp, "k2", "zagros-operator-two")
        self.keys = self.tmp / "authorized_keys"
        self.keys.write_text("# the zagros operators\n%s\n\n%s\n" % (self.k1, self.k2))
        self.got_keys = self.tmp / "got-keys"

    def root_step(self, keys_file, **kw):
        return self.fn('read_back() { echo "read_back $*" >> "$STUB_CALLS"; cp "$AUTHORIZED_KEYS_FILE" "$GOT_KEYS"; }\n'
                       'as_root_main darwin /dev/disk4 "$IMG" 0',
                       STUB_OS="Darwin", STUB_UID="0", STUB_DU_ROOT=MAC_ROOT, STUB_DU_DISK=MAC_SD, STUB_CALLS=str(self.calls),
                       STUB_DD_OUT=str(self.out), BOOT_VOLUMES=str(self.vols), IMG=str(self.image),
                       AUTHORIZED_KEYS_FILE=str(keys_file), GOT_KEYS=str(self.got_keys), TMPDIR=str(self.tmp), **kw)

    def test_the_cards_user_data_holds_every_key_and_the_checkout_is_untouched(self):
        checkout = (FLASH.parent / "cloud-init-configs/user-data").read_bytes()
        r = self.root_step(self.keys)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        card = (self.vols / "system-boot" / "user-data").read_text()
        self.assertNotIn("REPLACE_WITH_YOUR_PUBLIC_KEY", card)
        items = [l.strip() for l in card.splitlines() if l.strip().startswith('- "ssh-')]
        self.assertEqual(items, ['- "%s"' % self.k1, '- "%s"' % self.k2], card)
        # Only the placeholder line changed.
        want = checkout.decode().replace("      - REPLACE_WITH_YOUR_PUBLIC_KEY\n", '      - "%s"\n      - "%s"\n' % (self.k1, self.k2))
        self.assertEqual(card, want)
        self.assertEqual((FLASH.parent / "cloud-init-configs/user-data").read_bytes(), checkout, "the checkout's user-data is untouched")
        # The read-back is held to the same list, from root's own copy.
        self.assertEqual(self.got_keys.read_text().split("\n")[:2], [self.k1, self.k2])
        self.assertEqual([p for p in self.tmp.iterdir() if p.name.startswith("authorized-keys.")], [], "root's copy is removed")

    def test_a_duplicate_key_is_written_once(self):
        self.keys.write_text("%s\n%s\n%s\n" % (self.k1, self.k1.rsplit(" ", 1)[0] + " another-comment", self.k2))
        r = self.root_step(self.keys)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        card = (self.vols / "system-boot" / "user-data").read_text()
        self.assertEqual(card.count(self.k1.split()[1]), 1, card)

    def refused(self, text, line):
        self.keys.write_text(text)
        r = self.root_step(self.keys)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("%s:%d" % (self.keys, line), r.stderr)
        self.assertFalse(self.out.exists(), "nothing is written")
        self.assertFalse([l for l in self.lines() if l.startswith(("dd ", "read_back"))], self.lines())
        return r

    def test_a_line_that_is_not_exactly_one_public_key_is_refused_naming_its_line(self):
        body = self.k1.split()[1]
        r = self.refused('%s\ncommand="touch /tmp/x" ssh-ed25519 %s\n' % (self.k2, body), 2)
        self.assertNotIn("touch", r.stdout + r.stderr, "the line itself is never printed")
        self.refused("ssh-ed25519 not*base64 x\n", 1)
        self.refused("ssh-dss AAAAB3NzaC1kc3MAAACBAP x\n", 1)
        self.refused("%s %s\n" % (self.k1, self.k2), 1)

    def test_a_comment_that_could_break_the_yaml_or_the_shell_is_refused(self):
        typ, body = self.k1.split()[:2]
        for comment in ('a"b', "x: y #z", "$(id)", "a\\b", "it's", "a`id`"):
            self.refused("%s %s %s\n" % (typ, body, comment), 1)

    def test_an_empty_list_or_a_missing_file_is_refused(self):
        self.keys.write_text("# nothing but a comment\n\n")
        r = self.root_step(self.keys)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no public key", r.stderr)
        r = self.root_step(self.tmp / "no-such-file")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no-such-file", r.stderr)
        self.assertFalse(self.out.exists())

    def run_main_keys(self, os_name, disk, placeholder=True, **kw):
        builder = self.tmp / "builder"
        if not builder.exists():
            shutil.copytree(FLASH.parent, builder)
        script = 'source "$1"; SCRIPT_DIR="$2"; disk_refusal() { return 0; }; main "$3" "$4"'
        kw.setdefault("FLASH_ERASE_CONFIRMED", disk)  # goatbuilder's --yes, for this disk
        return subprocess.run([BASH, "-c", script, "_", str(builder / "01-flash.sh"), str(builder), disk, str(self.image)],
                              input="\n", capture_output=True, text=True, timeout=30,
                              env=self.env(STUB_OS=os_name, STUB_CALLS=str(self.calls), STUB_DD_OUT=str(self.out),
                                           BOOT_VOLUMES=str(self.vols), **kw))

    def test_the_list_is_carried_into_the_one_root_process_and_the_placeholder_is_not_refused(self):
        r = self.run_main_keys("Linux", "/dev/sdb", AUTHORIZED_KEYS_FILE=str(self.keys))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        sudo = [l for l in self.lines() if l.startswith("sudo ")]
        self.assertEqual(len(sudo), 1, self.lines())
        self.assertIn("AUTHORIZED_KEYS_FILE=%s " % self.keys, sudo[0])
        # Without a list the placeholder still stops a run, as before.
        self.calls.unlink()
        r = self.run_main_keys("Linux", "/dev/sdb")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("placeholder", r.stderr)
        self.assertFalse([l for l in self.lines() if l.startswith("sudo ")], self.lines())

    def test_a_bad_list_stops_before_sudo_is_asked(self):
        self.keys.write_text("not a key\n")
        r = self.run_main_keys("Linux", "/dev/sdb", AUTHORIZED_KEYS_FILE=str(self.keys))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("%s:1" % self.keys, r.stderr)
        self.assertFalse([l for l in self.lines() if l.startswith("sudo ")], self.lines())

    def test_a_dry_run_names_the_keys_it_would_write(self):
        r = self.cli("--dry-run", "/dev/disk4", str(self.image), STUB_OS="Darwin", STUB_DU_ROOT=MAC_ROOT, STUB_DU_DISK=MAC_SD,
                     STUB_CALLS=str(self.calls), AUTHORIZED_KEYS_FILE=str(self.keys))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("2 SSH public keys", r.stdout + r.stderr)
        self.assertNotIn("still has the SSH key placeholder", r.stdout + r.stderr)


class LinuxFlashTestStartsOnlyInCI(unittest.TestCase):
    """ops/ci/test-rpi-flash-linux.sh (sudo, a kernel module, a RAM disk) and
    ops/ci/test-rpi-tang-linux.sh (sudo, a loop device, LUKS): asked for its
    usage each prints it and does nothing else, and outside CI each refuses to
    start, before anything touches sudo."""

    SCRIPTS = [ROOT / "ops" / "ci" / "test-rpi-flash-linux.sh", ROOT / "ops" / "ci" / "test-rpi-tang-linux.sh"]

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.calls = self.tmp / "calls"
        for name in ("sudo", "modprobe", "losetup", "mktemp"):
            p = self.bin / name
            p.write_text('#!/usr/bin/env bash\necho "%s $*" >> "%s"\nexit 97\n' % (name, self.calls))
            p.chmod(0o755)

    def run_script(self, script, *args, **env):
        e = {k: v for k, v in os.environ.items() if k not in ("CI", "GITHUB_ACTIONS")}
        e["PATH"] = f"{self.bin}{os.pathsep}{e['PATH']}"
        e.update(env)
        return subprocess.run([BASH, str(script), *args], capture_output=True, text=True, env=e,
                              timeout=30, stdin=subprocess.DEVNULL)

    def test_help_prints_usage_and_does_nothing_else(self):
        for script in self.SCRIPTS:
            for flag in ("-h", "--help"):
                for env in ({}, {"CI": "true"}):
                    r = self.run_script(script, flag, **env)
                    self.assertEqual(r.returncode, 0, "%s %s: %s" % (script.name, flag, r.stdout + r.stderr))
                    self.assertIn("Usage:", r.stdout)
                    self.assertFalse(self.calls.exists(), self.calls.read_text() if self.calls.exists() else "")

    def test_outside_ci_it_refuses_to_start_before_anything_runs(self):
        for script in self.SCRIPTS:
            r = self.run_script(script)
            self.assertEqual(r.returncode, 2, "%s: %s" % (script.name, r.stdout + r.stderr))
            self.assertIn("CI only", r.stderr)
            self.assertFalse(self.calls.exists(), self.calls.read_text() if self.calls.exists() else "")
            # An unknown option is refused the same way, not run past.
            r = self.run_script(script, "--dry-run", CI="true")
            self.assertEqual(r.returncode, 2, "%s: %s" % (script.name, r.stdout + r.stderr))
            self.assertIn("Unknown option", r.stderr)
            self.assertFalse(self.calls.exists())


if __name__ == "__main__":
    unittest.main()
