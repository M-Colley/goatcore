#!/usr/bin/env python3
"""netbird_admin_reconcile_enabled: false removes the NetBird admin reconciler.

Left running, the timer keeps granting NetBird roles from the map of the last
enabled run. The role runs here on localhost with its host paths moved under a
temporary folder and a stand-in systemctl that keeps each unit's state.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/netbird-admin-reconcile"
UNITS = ("netbird-admin-reconcile.timer", "netbird-admin-reconcile.service")

# A unit is loaded when its file exists, active and enabled when its marker does.
SYSTEMCTL = """#!/usr/bin/env bash
echo "$*" >> "$STAND/systemctl.log"
verb=$1; for a in "$@"; do case "$a" in -*) ;; *) unit=$a ;; esac; done
case "$verb" in
  show)
    [ -e "$STAND/host/etc/systemd/system/$unit" ] && echo LoadState=loaded || echo LoadState=not-found
    [ -e "$STAND/active/$unit" ] && echo ActiveState=active || echo ActiveState=inactive ;;
  is-active) [ -e "$STAND/active/$unit" ] ;;
  is-enabled) [ -e "$STAND/enabled/$unit" ] && echo enabled || { echo disabled; exit 1; } ;;
  start) touch "$STAND/active/$unit" ;;
  enable) touch "$STAND/enabled/$unit" ;;
  stop) rm -f "$STAND/active/$unit" ;;
  disable) rm -f "$STAND/enabled/$unit" ;;
  daemon-reload) ;;
  *) echo "unexpected: $*" >&2; exit 9 ;;
esac
"""


def require_ansible_playbook(case):
    """Skip without ansible-playbook, unless GOAT_TEST_REQUIRE_ANSIBLE=1 (CI sets
    it), where its absence fails the test instead of skipping it quietly."""
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class ReconcilerOff(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stand = Path(tmp.name)
        self.host = self.stand / "host"
        for d in ("bin", "active", "enabled", "textfile"):
            (self.stand / d).mkdir()
        stub = self.stand / "bin/systemctl"
        stub.write_text(SYSTEMCTL)
        stub.chmod(0o755)
        shutil.copytree(ROLE, self.stand / "roles" / ROLE.name)
        tasks = self.stand / "roles" / ROLE.name / "tasks/main.yml"
        text = tasks.read_text()
        text = re.sub(r"^ +(owner|group): root\n", "", text, flags=re.M)  # the test does not run as root
        for top in ("/etc/systemd/system/", "/usr/local/sbin/"):
            self.assertIn(top, text)
            text = text.replace(top, f"{self.host}{top}")
            Path(f"{self.host}{top}").mkdir(parents=True)
        tasks.write_text(text)
        (tasks.parent.parent / "files/netbird-admin-reconcile.sh").write_text("#!/bin/sh\necho reconciled\n")
        # Every file an enabled run writes, as its install tasks name them.
        self.installed = [Path(p) for p in re.findall(r"^\s+dest: (\S+)$", text, re.M)]
        self.assertEqual(len(self.installed), 3)
        self.metrics = self.stand / "textfile/netbird_admin_reconcile.prom"
        (self.stand / "play.yml").write_text(
            "- hosts: localhost\n  gather_facts: false\n  roles:\n    - netbird-admin-reconcile\n")

    def run_role(self, enabled):
        env = dict(os.environ, STAND=str(self.stand), PATH=f"{self.stand}/bin:{os.environ['PATH']}",
                   ANSIBLE_LOCALHOST_WARNING="0", ANSIBLE_INVENTORY_UNPARSED_WARNING="0")
        r = subprocess.run(
            ["ansible-playbook", "-i", "localhost,", "-c", "local", "play.yml",
             "-e", f"netbird_admin_reconcile_enabled={enabled}",
             "-e", f"netbird_admin_reconcile_textfile_dir={self.stand}/textfile",
             "-e", f"ansible_python_interpreter={sys.executable}"],
            cwd=self.stand, env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        return r.stdout

    def test_off_after_an_enabled_run_removes_everything_it_installed(self):
        self.run_role(enabled=True)
        self.assertEqual([str(f) for f in self.installed if not f.exists()], [])
        self.assertEqual(os.listdir(self.stand / "active"), [UNITS[0]])
        self.assertEqual(os.listdir(self.stand / "enabled"), [UNITS[0]])
        self.metrics.write_text("from the enabled run\n")
        (self.stand / "active" / UNITS[1]).touch()  # a run in progress
        self.run_role(enabled=False)
        self.assertEqual([str(f) for f in (*self.installed, self.metrics) if f.exists()], [])
        self.assertEqual(os.listdir(self.stand / "active"), [])
        self.assertEqual(os.listdir(self.stand / "enabled"), [])
        calls = (self.stand / "systemctl.log").read_text().splitlines()
        self.assertEqual(calls[-1], "daemon-reload")
        self.assertIn("changed=0", self.run_role(enabled=False))

    def test_off_on_a_host_that_never_had_it_changes_nothing(self):
        self.assertIn("changed=0", self.run_role(enabled=False))
        self.assertFalse((self.stand / "systemctl.log").exists())


if __name__ == "__main__":
    unittest.main()
