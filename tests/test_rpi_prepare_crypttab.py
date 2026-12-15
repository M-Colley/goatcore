"""03-prepare-encryption.sh names the root in /etc/crypttab before it rebuilds the
initramfs. The initramfs-tools boot script unlocks only the lines the cryptsetup hook
copied from /etc/crypttab (the root's, and every line with the 'initramfs' option) or
a cryptopts= word; it does not read cryptdevice=. Without the line nothing asks for
the passphrase, and the boot waits for /dev/mapper/rootfs and drops to the initramfs
shell. Here the script's crypttab block runs against a scratch file."""
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "ops/rpi-base-image/03-prepare-encryption.sh"


def crypttab_block():
    src = SCRIPT.read_text()
    m = re.search(r'^info "Writing /etc/crypttab\.\.\."\n(.*?)^step "Phase 3', src, re.M | re.S)
    assert m, "03-prepare-encryption.sh has no crypttab block before Phase 3"
    return m.group(1)


def run(tmp_path, before):
    tab = tmp_path / "crypttab"
    if before is not None:
        tab.write_text(before)
    body = crypttab_block().replace("/etc/crypttab", str(tab))
    script = "set -euo pipefail\nok() { :; }\nROOT_PART=/dev/nvme0n1p2\n" + body
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return tab.read_text().splitlines()


def test_the_block_runs_before_the_initramfs_rebuild():
    src = SCRIPT.read_text()
    assert src.index('info "Writing /etc/crypttab..."') < src.index("update-initramfs -u")


def test_a_missing_crypttab_gets_the_root_line_with_the_initramfs_option(tmp_path):
    assert run(tmp_path, None) == ["rootfs /dev/nvme0n1p2 none luks,discard,initramfs"]


def test_an_earlier_rootfs_line_is_replaced_and_other_lines_kept(tmp_path):
    lines = run(tmp_path, "data /dev/sda1 none luks\nrootfs /dev/mmcblk0p2 none luks\n")
    assert lines == ["data /dev/sda1 none luks", "rootfs /dev/nvme0n1p2 none luks,discard,initramfs"]


def test_a_yubikey_keyscript_line_is_kept(tmp_path):
    yk = "rootfs  /dev/nvme0n1p2  -  luks,initramfs,keyscript=yubikey_unlock,noauto"
    assert run(tmp_path, yk + "\n") == [yk]


def detect_block():
    src = SCRIPT.read_text()
    m = re.search(r'^ROOT_SOURCE=\$\(findmnt -n -o SOURCE /\)\n(.*?)^ok "Root device', src, re.M | re.S)
    assert m, "03-prepare-encryption.sh has no root detection block"
    return m.group(1)


def detect(tmp_path, source, lsblk_out):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "lsblk").write_text(f"#!/bin/sh\nprintf '%s' '{lsblk_out}'\n")
    (bindir / "lsblk").chmod(0o755)
    script = ("set -euo pipefail\ninfo() { :; }\nerror() { echo \"$*\" >&2; }\n"
              f"ROOT_SOURCE={source}\n" + detect_block() + 'echo "$ROOT_PART"\n')
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                          env={"PATH": f"{bindir}:/usr/bin:/bin"})


def test_a_run_after_encryption_detects_the_nvme_under_the_mapper(tmp_path):
    r = detect(tmp_path, "/dev/mapper/rootfs", "/dev/mapper/rootfs crypt\n/dev/nvme0n1p2 part\n/dev/nvme0n1 disk\n")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "/dev/nvme0n1p2"


def test_a_mapper_root_with_no_partition_under_it_stops(tmp_path):
    r = detect(tmp_path, "/dev/mapper/rootfs", "/dev/mapper/rootfs crypt\n")
    assert r.returncode != 0
    assert "no partition under it" in r.stderr


def test_a_plaintext_nvme_root_is_detected_as_before(tmp_path):
    r = detect(tmp_path, "/dev/nvme0n1p2", "")
    assert r.stdout.strip() == "/dev/nvme0n1p2"
