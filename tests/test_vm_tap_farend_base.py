#!/usr/bin/env python3
"""ops/e2e/vm/vm.sh vm_tap_farend_base: each run on a machine gets far-end ports of its own.

QEMU binds a dgram netdev's local port with SO_REUSEADDR, so two VMs given the same
far-end ports both start, and each loses or receives the other's frames. A base that
is only checked free (bound, then let go) is free again for the next run until the
first run's QEMU binds it. The base is held for the whole run instead: a lock on a
file per base, kept open by the run's own shell, which the kernel lets go when the
run ends.
"""
import os
import shutil
import socket
import subprocess
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VM = ROOT / "ops" / "e2e" / "vm" / "vm.sh"
BASH = os.environ.get("BASH_UNDER_TEST") or shutil.which("bash")

PICK = '. "$1"; vm_tap_farend_base || exit 3; echo "$VM_TAP_FAREND"; '


def pick_and_hold(seconds):
    """A run's shell: takes a base, prints it, and holds it for SECONDS."""
    p = subprocess.Popen([BASH, "-c", PICK + "read -t %d _ || true" % seconds, "hold", str(VM)],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return p, int(p.stdout.readline())


def pick():
    r = subprocess.run([BASH, "-c", PICK, "pick", str(VM)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    return int(r.stdout)


def ports(base):
    return [base + 10 * h + e for h in (1, 2) for e in range(4)]


class FarEndBase(unittest.TestCase):
    def test_a_second_run_does_not_get_a_base_a_running_run_holds(self):
        first, a = pick_and_hold(60)
        try:
            b = pick()
            self.assertNotEqual(a, b)
            self.assertTrue(set(ports(a)).isdisjoint(ports(b)))
        finally:
            first.stdin.close()
            first.wait(timeout=60)

    def test_ports_a_qemu_holds_with_reuse_are_not_given(self):
        first, a = pick_and_hold(60)
        first.stdin.close()
        first.wait(timeout=60)
        # The first run is over; a QEMU of another run still binds its ports, as QEMU does.
        held = []
        try:
            for p in ports(a):
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                # Another test process may be checking this base this moment, without reuse.
                for _ in range(50):
                    try:
                        s.bind(("127.0.0.1", p))
                        break
                    except OSError:
                        time.sleep(0.1)
                held.append(s)
            self.assertTrue(set(ports(a)).isdisjoint(ports(pick())))
        finally:
            for s in held:
                s.close()

    def test_the_run_s_stderr_still_reaches_its_reader_afterwards(self):
        r = subprocess.run([BASH, "-c", PICK + "echo still-said >&2", "stderr", str(VM)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("still-said", r.stderr)

    def test_lock_files_any_account_can_open(self):
        base = pick()
        lock = Path("/tmp/goat-vm-tap-farend/%d.lock" % base)
        self.assertEqual(lock.stat().st_mode & 0o666, 0o666)
        self.assertEqual(lock.parent.stat().st_mode & 0o1777, 0o1777)

    def test_a_lock_file_this_account_cannot_write_is_still_taken(self):
        # Another account's lock file in the sticky directory cannot be opened for
        # writing (fs.protected_regular=2). A file this account may only read stands
        # in for it: the base is still given, because the lock is taken read-only.
        base = pick()
        lock = Path("/tmp/goat-vm-tap-farend/%d.lock" % base)
        if os.geteuid() == 0:
            self.skipTest("root may write a file whatever its mode")
        lock.chmod(0o444)
        try:
            self.assertEqual(pick(), base)
        finally:
            lock.chmod(0o666)

    def test_every_far_end_port_is_below_the_ephemeral_range(self):
        # The kernel hands out ports in this range to sockets bound to port 0, such as
        # QEMU's user network forwarding a guest's UDP: a far end there can be taken mid-run.
        try:
            low = int(Path("/proc/sys/net/ipv4/ip_local_port_range").read_text().split()[0])
        except OSError:
            low = 32768
        base = pick()
        self.assertLess(base + 99, low, base)

    def test_the_network_tap_type_takes_its_base_from_vm_sh(self):
        src = (ROOT / "ops" / "e2e" / "vm" / "types" / "network-tap.sh").read_text()
        self.assertIn("vm_tap_farend_base", src)
        self.assertNotIn("range(41000, 60000, 100)", src)

    def test_no_type_picks_its_own_far_end_base(self):
        types = sorted((ROOT / "ops" / "e2e" / "vm" / "types").glob("*.sh"))
        own = [t.name for t in types if 'VM_TAP_FAREND="$(' in t.read_text()]
        self.assertEqual(own, [], "call vm_tap_farend_base instead")
        self.assertIn("vm_tap_farend_base", (ROOT / "ops" / "e2e" / "vm" / "types" / "scapegoat.sh").read_text())


if __name__ == "__main__":
    unittest.main()
