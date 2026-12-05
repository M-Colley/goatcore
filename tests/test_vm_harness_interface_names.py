"""The VM harness gives each interface the name its seed declares (mgmt0, tap<N>,
link0) before a type's phases run. Where cloud-init could not rename an interface
on the first boot (Ubuntu 26.04: the interface is already up, "[busy] Error
renaming"), vm_named restarts the machine once, so udev names it from the netplan
link files, and refuses when a name is still missing.

Run: python3 -m unittest tests/test_vm_harness_interface_names.py
"""
import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
VM_SH = ROOT / "ops/e2e/vm/vm.sh"

# A stand-in vm_ssh: the machine's interfaces come from $STATE/links, its boot id
# from $STATE/boot; a reboot replaces both with $STATE/links-after and a new id, and
# is logged in $STATE/calls.
STUB = r'''
vm_ssh() {
  case "$*" in
    *"ip -o link"*) cat "$STATE/links" ;;
    *boot_id*) cat "$STATE/boot" ;;
    *reboot*)
      echo reboot >> "$STATE/calls"
      cp "$STATE/links-after" "$STATE/links"; echo "boot-$(wc -l < "$STATE/calls")" > "$STATE/boot" ;;
    *) return 0 ;;
  esac
}
sleep() { :; }
'''


def links(*names):
    return "".join("%d: %s: <BROADCAST,MULTICAST,UP> mtu 1500\n" % (i + 1, n) for i, n in enumerate(("lo",) + names))


class VmNamed(unittest.TestCase):
    def run_named(self, before, after, taps="2", link=""):
        with tempfile.TemporaryDirectory() as d:
            st = pathlib.Path(d)
            (st / "links").write_text(before)
            (st / "links-after").write_text(after)
            (st / "boot").write_text("boot-0\n")
            (st / "calls").write_text("")
            script = "set -u\n. %s\n%s\nvm_named\n" % (VM_SH, STUB)
            env = dict(os.environ, STATE=str(st), VM_TAPS=taps, VM_LINK=link, VM_BOOT_WAIT="30", VM_WORK=d)
            p = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
            return p, (st / "calls").read_text().count("reboot")

    def test_names_in_place_need_no_restart(self):
        p, reboots = self.run_named(links("mgmt0", "tap0", "tap1"), "")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(reboots, 0)

    def test_a_name_cloud_init_left_is_given_by_one_restart(self):
        p, reboots = self.run_named(links("enp0s3", "tap0", "tap1"), links("mgmt0", "tap0", "tap1"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(reboots, 1)

    def test_a_name_still_missing_after_the_restart_is_refused(self):
        p, reboots = self.run_named(links("enp0s3", "tap0", "tap1"), links("enp0s3", "tap0", "tap1"))
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(reboots, 1)
        self.assertIn("mgmt0", p.stderr)

    def test_link0_is_checked_when_the_vm_has_a_wire(self):
        p, reboots = self.run_named(links("mgmt0", "enp0s5"), links("mgmt0", "enp0s5"), taps="0", link="40001:40002")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("link0", p.stderr)

    def test_vm_up_checks_the_names_once_ssh_answers(self):
        src = VM_SH.read_text()
        up = src[src.index("vm_up() {"):src.index("vm_ssh() {")]
        self.assertIn("vm_named", up)


if __name__ == "__main__":
    unittest.main()
