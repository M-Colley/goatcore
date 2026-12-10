#!/usr/bin/env python3
"""ops/ansible/roles/network-tap-machine: the declared watchdog module loads at every boot.

Ubuntu's kernel packages deny-list the watchdog drivers (blacklist lines in
/lib/modprobe.d/blacklist_linux_<kernel>.conf, i6300esb among them), and
systemd-modules-load applies that list: a module named in /etc/modules-load.d is not
loaded ("Module ... is deny-listed (by kmod)"). modprobe given the module by name
loads it regardless. So the role loads the module at boot from a oneshot unit that
runs modprobe, early, before the recorders, and takes away the modules-load.d file
an earlier run wrote (gate row J22: after a power cut the machine came back with no
watchdog device)."""
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/network-tap-machine/tasks/main.yml"


def tasks():
    out = []

    def walk(items):
        for t in items or []:
            out.append(t)
            walk(t.get("block"))
    walk(yaml.safe_load(TASKS.read_text()))
    return out


class WatchdogAtBoot(unittest.TestCase):
    def test_a_oneshot_unit_runs_modprobe_for_the_module_at_boot(self):
        unit = [t for t in tasks() if "goat-tap-watchdog.service" in str(t.get("ansible.builtin.copy", {}).get("dest", ""))]
        self.assertEqual(len(unit), 1, "one task writes the unit")
        text = unit[0]["ansible.builtin.copy"]["content"]
        self.assertIn("Type=oneshot", text)
        self.assertIn("ExecStart=/usr/sbin/modprobe -- {{ tap_watchdog_module }}", text)
        self.assertIn("WantedBy=sysinit.target", text)
        self.assertIn("Before=sysinit.target", text)
        self.assertIn("DefaultDependencies=no", text)
        enable = [t for t in tasks() if t.get("ansible.builtin.systemd_service", {}).get("name") == "goat-tap-watchdog.service"]
        self.assertEqual(len(enable), 1, "the unit is enabled")
        self.assertTrue(enable[0]["ansible.builtin.systemd_service"].get("enabled"))
        self.assertTrue(enable[0]["ansible.builtin.systemd_service"].get("daemon_reload"))

    def test_the_deny_listed_modules_load_d_file_is_not_relied_on(self):
        for t in tasks():
            f = t.get("ansible.builtin.file") or {}
            c = t.get("ansible.builtin.copy") or {}
            if str(c.get("dest", "")).startswith("/etc/modules-load.d/"):
                self.fail(f"a modules-load.d file is written: {t.get('name')}")
            if f.get("path") == "/etc/modules-load.d/goat-tap-watchdog.conf":
                self.assertEqual(f.get("state"), "absent")
                return
        self.fail("the file an earlier run wrote is not taken away")

    def test_the_vm_harnesses_read_the_boot_load_from_the_unit(self):
        for f in ("ops/e2e/vm/types/network-tap.sh", "ops/e2e/vm/f" "ounder.sh"):
            src = (ROOT / f).read_text()
            self.assertNotIn("/etc/modules-load.d/goat-tap-watchdog.conf", src, f)
            self.assertIn("goat-tap-watchdog.service", src, f)


if __name__ == "__main__":
    unittest.main()
