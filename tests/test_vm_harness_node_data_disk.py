#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh FOUNDER_NODE_DATA_DISK=/dev/<disk> with --node-address: the real
machine's data disk is declared as join-node encrypts one (gate row J9's hardware tier, a
machine with a TPM): a LUKS volume that phase 5 formats when the disk holds no LUKS header,
opened at boot by the machine's TPM, its passphrase slot kept as the break-glass. At the
run's end the machine is rebooted once, and the volume is read open and mounted with no
passphrase given.

Here: the setting's checks; the declaration, read as YAML, with a passphrase made on the
laptop and absent from the command text and the record; every real machine's leg declaring
its disk through one helper; and the reboot check, with the machine stood in for."""
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")


def sh(script, env=None):
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60,
                          env={**os.environ, **(env or {})})


def function(src, name):
    start = src.index(f"\n{name}() {{") + 1
    return src[start:src.index("\n}\n", start) + 3]


class NodeDataDisk(unittest.TestCase):
    src = SCRIPT.read_text()

    def run_checks(self, then, real, disk):
        start = self.src.index("# --node-address: the --then machine is the real machine named")
        checks = self.src[start:self.src.index("\nfi\n", start) + 4]
        env = {"FOUNDER_OOB_INTERFACE": "ens6", "FOUNDER_TAP_PORTS": "eth1"}
        if disk is not None:
            env["FOUNDER_NODE_DATA_DISK"] = disk
        p = sh('die() { echo "$*" >&2; exit 2; }\nTHEN=%s; REAL=%s; SEG=23310; TP_N=9; NJ_N=6; BG_N=5; FB_N=8\n%s\n'
               'echo "disk=$REAL_DISK"\n' % (then, real, checks), env)
        return p.returncode, p.stdout + p.stderr

    def test_without_the_setting_the_disk_is_left_as_it_is(self):
        rc, out = self.run_checks("federation-boundary", "ubuntu@192.0.2.10", None)
        self.assertEqual(rc, 0, out)
        self.assertIn("disk=\n", out)

    def test_a_real_machines_data_disk_is_a_device_path(self):
        for then in ("federation-boundary", "network-jump", "breakglass"):
            rc, out = self.run_checks(then, "ubuntu@192.0.2.10", "/dev/nvme1n1")
            self.assertEqual(rc, 0, out)
            self.assertIn("disk=/dev/nvme1n1", out)
        for bad in ("nvme1n1", "/dev/nvme1n1;true", "/dev/../sda", "/dev/"):
            rc, out = self.run_checks("federation-boundary", "ubuntu@192.0.2.10", bad)
            self.assertEqual(rc, 2, f"{bad}: {out}")
            self.assertIn("FOUNDER_NODE_DATA_DISK", out)

    def test_the_setting_needs_a_real_machine_whose_leg_declares_its_disk(self):
        rc, out = self.run_checks("federation-boundary", '""', "/dev/nvme1n1")
        self.assertEqual(rc, 2, out)
        self.assertIn("FOUNDER_NODE_DATA_DISK", out)
        self.assertIn("--node-address", out)
        rc, out = self.run_checks("network-tap", "ubuntu@192.0.2.10", "/dev/nvme1n1")
        self.assertEqual(rc, 2, out)
        self.assertIn("FOUNDER_NODE_DATA_DISK", out)

    def test_the_data_disk_must_be_a_whole_blank_unmounted_disk_on_the_machine(self):
        # Phase 5 formats a disk that holds no LUKS header, so the machine is asked first.
        # Its answers, stood in for: a partition, an md array and a loop device are refused
        # by their lsblk TYPE; a disk with a signature (a filesystem, a partition table, a
        # LUKS header from an earlier run) or with anything mounted from it is refused; a
        # blank whole disk passes.
        for kind, sig, mnt, ok in (("part", "", "", False), ("raid1", "", "", False), ("loop", "", "", False),
                                   ("disk", "DEVICE OFFSET TYPE\nnvme1n1 0x438 ext4", "", False),
                                   ("disk", "DEVICE OFFSET TYPE\nnvme1n1 0x0 crypto_LUKS", "", False),
                                   ("disk", "", "/data", False), ("disk", "", "", True)):
            stub = ('on_real() { case "$1" in "lsblk -dno TYPE"*) echo %s ;; *wipefs*) printf "%%s\\n%%s" %s %s ;; esac; }\n'
                    % (kind, repr(sig), repr(mnt)))
            p = sh(stub + "REAL_DISK=/dev/nvme1n1\n" + function(self.src, "real_disk_blank") + "real_disk_blank")
            self.assertEqual(p.returncode == 0, ok, (kind, sig, mnt, p.stdout))

    def test_the_data_disk_is_read_before_any_vm_and_a_disk_in_use_stops_the_run(self):
        line = '[ -z "$REAL_DISK" ] || DISK_SAYS="$(real_disk_blank)" || die '
        self.assertIn(line, self.src)
        # Before any VM is made: after the jump box's listeners are read, before the first boot.
        self.assertGreater(self.src.index(line), self.src.index("LISTEN_RC=0; LISTENERS="))
        self.assertLess(self.src.index(line), self.src.index('qemu-img create -q -f qcow2 -F qcow2 -b "$WORK/laptop.qcow2"'))
        # Read only: wipefs lists (-n), it never erases.
        body = function(self.src, "real_disk_blank")
        self.assertIn("wipefs -n", body)
        self.assertNotIn("wipefs -a", body)

    def test_the_declaration_is_a_tpm2_volume_whose_passphrase_is_made_on_the_laptop(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ops/ansible").mkdir(parents=True)
            script = ('on_laptop() { printf "%s\\n" "$1"; }\nREAL=ubuntu@192.0.2.10; REAL_DISK=/dev/nvme1n1; DECLS=()\n'
                      + function(self.src, "real_disk_tpm2")
                      + 'real_disk_tpm2 zagros_federation_boundary_hosts\nprintf "DECL %s\\n" "${DECLS[@]}"\n')
            out = sh(script).stdout
            sent = out.split("\n")[0]
            self.assertIn("openssl rand", sent)
            self.assertNotRegex(sent, r"lab-[0-9a-f]{48}")
            for _ in range(2):
                r = sh(sent.replace("cd ~/goatcore", f"cd {d}"))
                self.assertEqual(r.returncode, 0, r.stderr)
            f = Path(d) / "ops/ansible/group_vars/zagros_federation_boundary_hosts/zz-real-disk.yml"
            self.assertEqual(stat.S_IMODE(f.stat().st_mode) & 0o077, 0, "the passphrase file is the laptop user's alone")
            v = yaml.safe_load(f.read_text())
            self.assertEqual(len(v["luks_volumes_mgmt_host"]), 1)
            e = v["luks_volumes_mgmt_host"][0]
            self.assertEqual((e["name"], e["device"], e["mount_point"], e["filesystem"]),
                             ("goat-data", "/dev/nvme1n1", "/opt/goat-data", "ext4"))
            self.assertEqual(e["unlock_modes"], ["passphrase", "tpm2"])
            self.assertIs(e["format_if_unformatted"], True)
            self.assertRegex(e["passphrase"], r"^lab-[0-9a-f]{48}$")
            decls = [l for l in out.split("\n") if l.startswith("DECL ")]
            self.assertEqual(len(decls), 1)
            self.assertIn("/dev/nvme1n1", decls[0])
            self.assertIn("tpm2", decls[0])
            self.assertNotIn(e["passphrase"], out)

    def test_every_real_machines_leg_declares_its_disk_through_one_helper(self):
        for g in ("BGG", "NJG", "FBG"):
            self.assertIn(f'if [ -n "$REAL" ]; then real_disk "${g}"; else lab_disk_unencrypted "${g}"; fi', self.src)
        helper = function(self.src, "real_disk")
        self.assertIn('real_disk_tpm2 "$1"', helper)
        self.assertIn('real_disk_unmanaged "$1"', helper)
        self.assertIn('if [ -n "$REAL_DISK" ]', helper)

    def check(self, status, mount, tokens, reboots=True):
        # The machine stood in for: its boot id changes once the reboot has run, unless it never reboots.
        script = ('sleep() { :; }\nREAL_DISK=/dev/nvme1n1; FOUNDER_REBOOT_SETTLE=0\n'
                  'on_real() { echo "on_real $1" >> "$LOG"; case "$1" in'
                  ' *reboot*) [ "$REBOOTS" = 1 ] && touch "$LOG.rebooted"; return 255 ;;'
                  ' *boot_id*) if [ -e "$LOG.rebooted" ]; then echo 2222-after; else echo 1111-before; fi; return 0 ;; esac;'
                  ' printf "%s\\n" "$STATUS" "mount: $MOUNT" "tpm2 tokens: $TOKENS" "journal: unlocked"; }\n'
                  + function(self.src, "real_disk_tpm2_check") + "real_disk_tpm2_check\n")
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "calls"
            p = sh(script, {"LOG": str(log), "STATUS": status, "MOUNT": mount, "TOKENS": tokens,
                            "REBOOTS": "1" if reboots else "0"})
            return p.returncode, p.stdout + p.stderr, log.read_text()

    def test_the_check_reboots_the_machine_then_reads_the_volume_opened_by_its_tpm(self):
        rc, out, calls = self.check("/dev/mapper/goat-data is active and is in use.", "/dev/mapper/goat-data", "1")
        self.assertEqual(rc, 0, out)
        lines = calls.split("\n")
        self.assertIn("boot_id", lines[0])
        self.assertIn("reboot", lines[1])
        self.assertIn("boot_id", lines[2])
        self.assertIn("1111-before -> 2222-after", out)
        self.assertIn("cryptsetup status goat-data", calls)
        self.assertIn("/dev/nvme1n1", calls)
        self.assertIn("journal: unlocked", out)

    def test_the_check_fails_when_the_volume_is_shut_unmounted_or_has_no_tpm_token(self):
        for status, mount, tokens in (("/dev/mapper/goat-data is inactive.", "/dev/mapper/goat-data", "1"),
                                      ("/dev/mapper/goat-data is active and is in use.", "", "1"),
                                      ("/dev/mapper/goat-data is active and is in use.", "/dev/mapper/goat-data", "0")):
            rc, out, _ = self.check(status, mount, tokens)
            self.assertNotEqual(rc, 0, f"{status} / {mount} / {tokens}: {out}")

    def test_the_check_fails_when_the_machine_never_reboots(self):
        # Phase 5 left the volume open with its passphrase: without a new boot every read would pass.
        rc, out, calls = self.check("/dev/mapper/goat-data is active and is in use.", "/dev/mapper/goat-data", "1",
                                    reboots=False)
        self.assertNotEqual(rc, 0, out)
        self.assertIn("1111-before", out)
        self.assertNotIn("cryptsetup status goat-data", calls)

    def test_the_check_runs_once_at_the_runs_end_when_the_setting_is_given(self):
        self.assertIn('[ -n "$STOPPED" ] || [ -z "$REAL_DISK" ] || host_step real-disk-tpm-unlock real_disk_tpm2_check'
                      ' || STOPPED="', self.src)
        self.assertLess(self.src.index("host_step real-disk-tpm-unlock"),
                        self.src.index('\nif [ -z "$STOPPED" ] && [ "$ANSWER11" = 0 ]; then'))


if __name__ == "__main__":
    unittest.main()
