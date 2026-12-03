"""A second run of luks-unlock on a host it already encrypted changes nothing: on a
node whose installer partition has its TPM2 keyslot bound and whose docker-data LV
is carved, formatted and mounted, no keyslot is bound, no LV created, no filesystem
made and nothing mounted, and every task it runs reports no change.

The test runs the role's installer-partition steps (tpm2 class), its mount-point
check and its LV carve on localhost only (connection local, no privilege). The
commands they call (cryptsetup, blkid, vgs, lvs, lsblk, findmnt, mountpoint,
systemd-cryptenroll, clevis, lvcreate, mkfs.ext4, mount) are stand-ins on PATH that
answer as such a host does and log every call. Left out: the apt installs and the
two file steps (the mount point's directory and the fstab block), whose modules
change nothing when the directory and the block are already as declared.

Skipped, and saying so, when ansible-playbook is not on PATH or the machine has no
block device to stand for the installer partition.
"""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

import yaml

HERE = Path(__file__).resolve().parent
TASKS = HERE.parent / "tasks"
DEFAULTS = HERE.parent / "defaults" / "main.yml"
LEFT_OUT = ("ansible.builtin.apt", "ansible.builtin.file", "ansible.builtin.blockinfile", "ansible.builtin.lineinfile")

# What each stand-in answers on a host that is already encrypted and carved.
STUBS = {
    "cryptsetup": 'case "$1" in isLuks) exit 0;; *) exit 0;; esac',
    "blkid": 'case "$*" in *"-s TYPE"*/dev/ubuntu-vg/*) echo ext4;; *"-s TYPE"*) echo crypto_LUKS;; *"-s UUID"*) echo 0b0b0b0b-0000-4000-8000-000000000001;; esac',
    "vgs": 'case "$*" in *vg_free*) echo "  ubuntu-vg|1073741824";; *) echo "  ubuntu-vg";; esac',
    "lvs": 'echo "  ubuntu-lv"; echo "  docker-data"',
    "lsblk": 'case "$*" in *MAJ:MIN*) echo " 253:1";; *MOUNTPOINT*) echo "$MOUNT_POINT";; esac',
    "findmnt": 'case "$*" in *MAJ:MIN*) echo "253:1";; *SOURCE*) echo /dev/mapper/ubuntu--vg-docker--data;; *) exit 0;; esac',
    "mountpoint": "exit 0",
    "systemd-cryptenroll": 'echo "PATH        DEVICE     DRIVER"; echo "/dev/tpmrm0 MSFT0101:00 tpm_crb"',
    "clevis": 'case "$*" in "luks list"*) echo "1: tpm2 \'{\\"hash\\":\\"sha256\\",\\"key\\":\\"ecc\\",\\"pcr_bank\\":\\"sha256\\",\\"pcr_ids\\":\\"7\\"}\'";; *) exit 0;; esac',
    "lvcreate": "exit 0",
    "mkfs.ext4": "exit 0",
    "mount": "exit 0",
}
# Calls that would change the host.
CHANGING = ("lvcreate", "mkfs.ext4", "mount ", "clevis luks bind", "cryptsetup luksAddKey", "cryptsetup luksFormat")


def a_block_device():
    for d in sorted(os.listdir("/dev")):
        try:
            if stat.S_ISBLK(os.stat(f"/dev/{d}").st_mode):
                return f"/dev/{d}"
        except OSError:
            continue
    return None


def tasks_of(name, keep=lambda t: True):
    return [t for t in yaml.safe_load((TASKS / name).read_text())
            if not any(m in t for m in LEFT_OUT) and keep(t)]


def run(device, mount_point):
    tasks = (tasks_of("installer-luks.yml", lambda t: "tang_initramfs" not in t.get("name", ""))
             + tasks_of("encrypted-lv-mount-point-check.yml")
             + tasks_of("encrypted-lv-carve.yml"))
    lab = {
        "luks_installer_partitions": [{"name": "root", "device": device, "expected_vg": "ubuntu-vg",
                                       "unlock_class": "tpm2", "passphrase": "lab-only"}],
        "luks_encrypted_lvs": [{"name": "docker-data", "vg": "ubuntu-vg", "mount_point": mount_point,
                                "filesystem": "ext4", "size_percent_free": 90}],
    }
    play = [{"hosts": "localhost", "gather_facts": False,
             "vars": {**yaml.safe_load(DEFAULTS.read_text()), **lab}, "tasks": tasks}]
    with tempfile.TemporaryDirectory() as tmp:
        bin_ = Path(tmp) / "bin"
        bin_.mkdir()
        log = Path(tmp) / "calls.log"
        for name, body in STUBS.items():
            f = bin_ / name
            f.write_text(f'#!/bin/bash\necho "{name} $*" >> "$STUB_LOG"\n{body}\n')
            f.chmod(0o755)
        (Path(tmp) / "play.yml").write_text(yaml.safe_dump(play, sort_keys=False))
        env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", STUB_LOG=str(log), MOUNT_POINT=mount_point,
                   ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0", ANSIBLE_LOCALHOST_WARNING="False")
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local",
                            "-e", json.dumps({"ansible_python_interpreter": sys.executable}),
                            f"{tmp}/play.yml"], env=env, capture_output=True, text=True)
        calls = log.read_text() if log.exists() else ""
        return r.returncode, r.stdout + r.stderr, calls


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
@unittest.skipUnless(a_block_device(), "no block device to stand for the installer partition")
class RerunChangesNothing(unittest.TestCase):
    def test_a_second_run_on_an_encrypted_carved_host_changes_nothing(self):
        with tempfile.TemporaryDirectory() as mp:
            rc, out, calls = run(a_block_device(), mp)
            self.assertEqual(rc, 0, out)
            recap = [line for line in out.splitlines() if line.startswith("localhost") and "changed=" in line]
            self.assertTrue(recap and "changed=0" in recap[-1] and "failed=0" in recap[-1], out)
            for c in CHANGING:
                self.assertNotIn(c, calls, f"{c} was called:\n{calls}")
            # It did look: the probes ran.
            for c in ("clevis luks list", "lvs ", "blkid -s TYPE -o value /dev/ubuntu-vg/docker-data", "findmnt"):
                self.assertIn(c, calls, calls)


if __name__ == "__main__":
    unittest.main(verbosity=2)
