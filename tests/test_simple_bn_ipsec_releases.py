#!/usr/bin/env python3
"""roles/simple-bn/tasks/ipsec.yml: the Ubuntu releases encryption stage 2 (IPsec) is built for.

The role's release gate is evaluated here as Ansible evaluates an assert's `that`
list (each line a Jinja2 expression over the host's facts), for Ubuntu 24.04 and
26.04, which it builds stage 2 for, and for a release and a distribution it does
not. The tasks that name the strongSwan unit name strongswan, the unit charon-systemd
ships on both releases (/usr/lib/systemd/system/strongswan.service)."""
import unittest
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = yaml.safe_load((ROOT / "ops/ansible/roles/simple-bn/tasks/ipsec.yml").read_text())


def gate():
    return next(t for t in TASKS if "ansible.builtin.assert" in t and "distribution_version" in str(t["ansible.builtin.assert"]["that"]))


def passes(distribution, version):
    facts = {"ansible_facts": {"distribution": distribution, "distribution_version": version}}
    env = jinja2.Environment()
    return all(env.compile_expression(line)(**facts) for line in gate()["ansible.builtin.assert"]["that"])


class IpsecReleases(unittest.TestCase):
    def test_stage_2_is_built_for_ubuntu_24_04_and_26_04(self):
        self.assertTrue(passes("Ubuntu", "24.04"))
        self.assertTrue(passes("Ubuntu", "26.04"))

    def test_another_release_or_distribution_is_refused_and_named(self):
        self.assertFalse(passes("Ubuntu", "22.04"))
        self.assertFalse(passes("Ubuntu", "25.10"))
        self.assertFalse(passes("Debian", "26.04"))
        msg = gate()["ansible.builtin.assert"]["fail_msg"]
        self.assertIn("Ubuntu 24.04 and 26.04", msg)
        self.assertIn("{{ ansible_facts.distribution_version }}", msg)

    def test_the_unit_is_strongswan(self):
        units = {t["ansible.builtin.systemd"]["name"] for t in TASKS if "ansible.builtin.systemd" in t}
        self.assertEqual(units, {"strongswan"})


if __name__ == "__main__":
    unittest.main()
