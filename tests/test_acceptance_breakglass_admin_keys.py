#!/usr/bin/env python3
"""A break-glass node accepts every declared platform-admin key.

ops/validation/generate-values.py reads the declared roster
(PLATFORM_ADMIN_SSH_PUBKEYS) into platform_admin_key_bodies for a goatnet whose
break-glass group has a machine, and the row breakglass-accepts-platform-admin-keys
passes only when every body is in the login account's authorized_keys. A missing
key fails the row, naming the count; no declared roster reads UNKNOWN (exit 2).

Run: python3 -m pytest tests/test_acceptance_breakglass_admin_keys.py -v
"""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("generate_values", ROOT / "ops/validation/generate-values.py")
gv = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gv
spec.loader.exec_module(gv)

A = "AAAAC3NzaC1lZDI1NTE5AAAAI" + "A" * 43
B = "AAAAC3NzaC1lZDI1NTE5AAAAI" + "B" * 43
C = "AAAAC3NzaC1lZDI1NTE5AAAAI" + "C" * 43
ROSTER = f"ssh-ed25519 {A} one@example.org\nssh-ed25519 {B} two@example.org\n\nssh-ed25519 {C}\n"


def row():
    tests = yaml.safe_load((ROOT / "ops/validation/acceptance-tests.yaml").read_text())["tests"]
    return next(t for t in tests if t["id"] == "breakglass-accepts-platform-admin-keys")


def run_row(bodies, authorized):
    home = Path(tempfile.mkdtemp())
    if authorized is not None:
        (home / ".ssh").mkdir()
        (home / ".ssh/authorized_keys").write_text(authorized)
    cmd = row()["params"]["cmd"].replace("{{ platform_admin_key_bodies }}", bodies)
    return subprocess.run(["sh", "-c", cmd], capture_output=True, text=True,
                          env={"HOME": str(home), "PATH": os.environ["PATH"]})


class TheValuesCarryTheDeclaredRoster(unittest.TestCase):
    def values(self, roster, machine=True):
        d = Path(tempfile.mkdtemp())
        g = d / "group_vars" / "zagros_hosts"
        g.mkdir(parents=True)
        (g / "vars.yml").write_text("site_id: zagros\nhas_breakglass_node: true\n")
        inv = d / "inventory/mgmt-hosts.ini"
        inv.parent.mkdir(parents=True)
        bg = "[zagros_breakglass_hosts]\nbreakglass-zagros ansible_host=100.127.0.30\n" if machine else ""
        inv.write_text("[zagros_hosts]\nmgmt-zagros-01 ansible_host=100.127.0.10\n" + bg)
        with unittest.mock.patch.dict(os.environ, {"PLATFORM_ADMIN_SSH_PUBKEYS": roster}):
            return gv.generate("zagros", gv_dir=g, inv_path=inv)

    def test_every_key_body_in_order(self):
        self.assertEqual(self.values(ROSTER)["platform_admin_key_bodies"], f"{A} {B} {C}")

    def test_no_roster_is_empty(self):
        self.assertEqual(self.values("")["platform_admin_key_bodies"], "")

    def test_a_line_that_is_not_a_key_is_skipped(self):
        self.assertEqual(gv._platform_admin_key_bodies(f"not a key\nssh-ed25519 {A}\nssh-ed25519 {A} again\n"), [A])

    def test_no_machine_in_the_group_carries_no_value(self):
        self.assertNotIn("platform_admin_key_bodies", self.values(ROSTER, machine=False))


class TheRowJudgesTheLoginAccount(unittest.TestCase):
    def test_every_key_present_passes(self):
        r = run_row(f"{A} {B} {C}", f"ssh-ed25519 {C} c\nssh-ed25519 {A} a\nssh-ed25519 {B} b\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(row()["params"]["expect"], r.stdout)

    def test_one_key_missing_fails(self):
        r = run_row(f"{A} {B} {C}", f"ssh-ed25519 {A} a\nssh-ed25519 {B} b\n")
        self.assertNotIn(row()["params"]["expect"], r.stdout)
        self.assertIn("1 of 3 declared keys missing", r.stdout)

    def test_no_authorized_keys_fails(self):
        r = run_row(f"{A} {B}", None)
        self.assertIn("2 of 2 declared keys missing", r.stdout)

    def test_no_declared_roster_is_unknown(self):
        r = run_row("", f"ssh-ed25519 {A} a\n")
        self.assertIn(r.returncode, [int(x) for x in [row()["params"]["unknown_rc"]]])
        self.assertNotIn(row()["params"]["expect"], r.stdout)


if __name__ == "__main__":
    unittest.main()
