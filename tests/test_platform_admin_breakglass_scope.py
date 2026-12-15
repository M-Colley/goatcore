#!/usr/bin/env python3
"""A grant and a revoke on a goatnet with a break-glass node both reach it.

ops/ansible/platform-admin-ssh-keys.yml refuses, before touching any host:
  K2.0  a grant (pa_state=present) unless PLATFORM-ADMIN resolves a non-empty
        breakglass-path scope;
  K2.3  a revoke (pa_state=absent) unless operator_ssh_hosts plus
        operator_ssh_revoke_extra_hosts include every breakglass-path host.
A goatnet without a break-glass node is not held to either.

Each case runs the playbook against a synthetic goatnet with --limit localhost,
so the resolve play runs and the per-host play matches no host: nothing
connects anywhere.

Run: python3 -m pytest tests/test_platform_admin_breakglass_scope.py -v
"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ANSIBLE = ROOT / "ops/ansible"
KEY = "ssh-ed25519 " + "A" * 68 + " who@example.org"

HOST = {"ssh_host": "192.0.2.10", "ssh_user": "goat"}
BREAKGLASS = {"ssh_host": "192.0.2.20", "ssh_user": "goat"}
UNION = "{{ operator_ssh_scopes.values() | list | flatten | unique }}"


def goatnet(has_breakglass_node, breakglass_path, ssh_hosts, extra=None):
    values = {
        "has_breakglass_node": has_breakglass_node,
        "operator_ssh_scopes": {"host-nodes": [HOST], "breakglass-path": breakglass_path},
        "operator_ssh_role_scopes": {"PLATFORM-ADMIN": ["host-nodes", "breakglass-path"]},
        "operator_ssh_hosts": ssh_hosts,
    }
    if extra is not None:
        values["operator_ssh_revoke_extra_hosts"] = extra
    return values


@unittest.skipIf(shutil.which("ansible-playbook") is None, "ansible-playbook not installed")
class TheBreakGlassNodeIsInEveryDirection(unittest.TestCase):
    def run_play(self, state, values):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            shutil.copy(ANSIBLE / "platform-admin-ssh-keys.yml", d)
            (d / "tasks").mkdir()
            shutil.copy(ANSIBLE / "tasks/operator-ssh-scope.yml", d / "tasks")
            gv = d / "group_vars/zagros_hosts"
            gv.mkdir(parents=True)
            (gv / "vars.yml").write_text(yaml.safe_dump(values))
            extra = yaml.safe_dump({"pa_env": "zagros", "pa_state": state, "pa_keys": [KEY]}, default_flow_style=True)
            p = subprocess.run(
                ["ansible-playbook", "-i", "localhost,", "--limit", "localhost",
                 str(d / "platform-admin-ssh-keys.yml"), "-e", extra.strip()],
                capture_output=True, text=True, cwd=d, timeout=120,
            )
            return p.returncode, p.stdout + p.stderr

    def assertRefused(self, state, values, task, *names):
        rc, out = self.run_play(state, values)
        self.assertNotEqual(rc, 0, out)
        self.assertIn(task, out)
        self.assertIn("Nothing was changed", out)
        for n in names:
            self.assertIn(n, out)

    def assertResolves(self, state, values):
        rc, out = self.run_play(state, values)
        self.assertEqual(rc, 0, out)
        self.assertIn("K3.1", out)

    def test_a_grant_with_no_breakglass_path_is_refused(self):
        self.assertRefused("present", goatnet(True, [], [HOST]), "K2.0")

    def test_a_grant_that_scopes_the_breakglass_node_resolves(self):
        self.assertResolves("present", goatnet(True, [BREAKGLASS], [HOST, BREAKGLASS]))

    def test_a_revoke_that_misses_the_breakglass_node_is_refused_naming_it(self):
        self.assertRefused("absent", goatnet(True, [BREAKGLASS], [HOST]), "K2.3", BREAKGLASS["ssh_host"])

    def test_a_revoke_with_no_breakglass_path_is_refused(self):
        self.assertRefused("absent", goatnet(True, [], [HOST]), "K2.3", "which is empty")

    def test_a_revoke_reaching_the_breakglass_node_through_the_extra_hosts_resolves(self):
        self.assertResolves("absent", goatnet(True, [BREAKGLASS], [HOST], extra=[BREAKGLASS]))

    def test_a_revoke_on_the_union_of_every_scope_reaches_the_breakglass_node(self):
        # The shape a deployment declares: operator_ssh_hosts is every scope's hosts.
        self.assertResolves("absent", goatnet(True, [BREAKGLASS], UNION))

    def test_a_goatnet_without_a_breakglass_node_is_not_held_to_it(self):
        self.assertResolves("absent", goatnet(False, [], [HOST]))
        self.assertResolves("present", goatnet(False, [], [HOST]))


if __name__ == "__main__":
    unittest.main()
