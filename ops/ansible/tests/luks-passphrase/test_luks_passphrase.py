"""mgmt-host-luks.yml checks, before any host is touched, the LUKS passphrase each
machine's declared entries carry: two machines with one router_role name their own
variables and do not collide on a variable built from the role.

The test runs the playbook's plays that come before the first play applying a role
(the scope gate and the passphrase check) on localhost only: connection local, no
privilege, nothing on a disk. Each case writes an inventory of one or two machines
and an environment, and checks whether the run passed and what a refusal names.

Skipped, and saying so, when ansible-playbook is not on PATH.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

HERE = Path(__file__).resolve().parent
ANSIBLE = HERE.parents[1]
PLAYBOOK = ANSIBLE / "mgmt-host-luks.yml"


def own(var):
    return "{{ lookup('env', '%s') }}" % var


def partition(name, passphrase=None):
    p = {"name": name, "device": "/dev/nvme0n1p3", "unlock_class": "tpm2"}
    if passphrase is not None:
        p["passphrase"] = passphrase
    return p


def checks():
    """The plays before the first that applies a role, as one playbook."""
    plays = yaml.safe_load(PLAYBOOK.read_text())
    out = []
    for play in plays:
        if "roles" in play:
            break
        out.append(play)
    return out


def run(hosts, env):
    """hosts: {name: {var: value}}. Returns (returncode, output)."""
    inv = {"all": {"hosts": hosts, "vars": {"ansible_connection": "local",
                                             "ansible_python_interpreter": sys.executable,
                                             "site_id": "zagros"}}}
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "inventory.yml").write_text(json.dumps(inv))
        (Path(tmp) / "checks.yml").write_text(yaml.safe_dump(checks(), sort_keys=False))
        e = {k: v for k, v in os.environ.items() if not k.endswith("_LUKS_PASS")}
        e.update(ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0",
                 ANSIBLE_LOCALHOST_WARNING="False", ANSIBLE_INVENTORY_ENABLED="yaml",
                 ANSIBLE_CONFIG=str(ANSIBLE / "ansible.cfg"))
        e.update(env)
        r = subprocess.run(["ansible-playbook", "-i", f"{tmp}/inventory.yml", f"{tmp}/checks.yml",
                            "-e", "target=all"], cwd=ANSIBLE, env=e, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class LuksPassphrase(unittest.TestCase):
    def test_two_machines_of_one_role_each_use_their_own_variable(self):
        hosts = {
            "obs-a": {"router_role": "C", "luks_installer_partitions": [partition("root", own("ZAGROS_OBS_A_LUKS_PASS"))]},
            "obs-b": {"router_role": "C", "luks_installer_partitions": [partition("root", own("ZAGROS_OBS_B_LUKS_PASS"))]},
        }
        rc, out = run(hosts, {"ZAGROS_OBS_A_LUKS_PASS": "lab-a", "ZAGROS_OBS_B_LUKS_PASS": "lab-b"})
        self.assertEqual(rc, 0, out)

    def test_an_unset_variable_is_refused_naming_the_machine_and_entry(self):
        hosts = {
            "obs-a": {"router_role": "C", "luks_installer_partitions": [partition("root", own("ZAGROS_OBS_A_LUKS_PASS"))]},
            "obs-b": {"router_role": "C", "luks_installer_partitions": [partition("root", own("ZAGROS_OBS_B_LUKS_PASS"))]},
        }
        rc, out = run(hosts, {"ZAGROS_OBS_A_LUKS_PASS": "lab-a"})
        self.assertNotEqual(rc, 0, out)
        self.assertRegex(out, r"(failed|fatal): \[obs-b\]")
        self.assertNotRegex(out, r"(failed|fatal): \[obs-a\]")
        self.assertIn("'root'", out)

    def test_an_entry_with_no_passphrase_is_refused(self):
        hosts = {"core-a": {"router_role": "A", "luks_installer_partitions": [partition("root")]}}
        rc, out = run(hosts, {"ZAGROS_A_LUKS_PASS": "lab-a"})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("'root'", out)

    def test_the_role_built_name_still_serves_an_entry_that_uses_it(self):
        hosts = {"core-a": {"router_role": "A",
                            "luks_installer_partitions": [partition("root", "{{ lookup('env', luks_passphrase_envvar) }}")]}}
        rc, out = run(hosts, {"ZAGROS_A_LUKS_PASS": "lab-a"})
        self.assertEqual(rc, 0, out)
        rc, out = run(hosts, {})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("ZAGROS_A_LUKS_PASS", out)

    def test_a_machine_without_router_role_whose_entries_name_their_variable(self):
        hosts = {"obs-a": {"luks_installer_partitions": [partition("root", own("ZAGROS_OBS_A_LUKS_PASS"))]}}
        rc, out = run(hosts, {"ZAGROS_OBS_A_LUKS_PASS": "lab-a"})
        self.assertEqual(rc, 0, out)

    def test_encrypted_lvs_alone_need_no_passphrase(self):
        hosts = {"core-a": {"router_role": "A",
                            "luks_encrypted_lvs": [{"name": "docker-data", "vg": "ubuntu-vg", "mount_point": "/opt/docker-data"}]}}
        rc, out = run(hosts, {})
        self.assertEqual(rc, 0, out)

    def test_nothing_to_encrypt_needs_no_passphrase(self):
        rc, out = run({"lite": {"router_role": "A"}}, {})
        self.assertEqual(rc, 0, out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
