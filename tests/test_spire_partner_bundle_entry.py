#!/usr/bin/env python3
"""A spire_federates_with entry takes its bundle one way only.

A partner's entry carries `bundle_b64` (set once by partner-bundle-bootstrap.yml);
a sibling site's entry names `bootstrap_from` (its bundle read on its own server
by federation-bootstrap.yml, with that file's checks). An entry carrying both is
refused by the role's first task (tasks/federation-entries.yml), before
server.conf is rendered or any bundle is read or set, whether federation is on
or off.

Run: python3 -m pytest -q tests/test_spire_partner_bundle_entry.py
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/spire/tasks/federation-entries.yml"
MAIN = ROOT / "ops/ansible/roles/spire/tasks/main.yml"


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class OneSourcePerEntry(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def run_with(self, entries, enabled=False):
        play = self.tmp / "play.yml"
        play.write_text(json.dumps([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars": {"spire_bin_dir": "/opt/spire/bin", "spire_federation_enabled": enabled,
                     "spire_federates_with": entries},
            "tasks": [{"ansible.builtin.import_tasks": str(TASKS)}],
        }]))
        return subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)],
                              env=dict(os.environ, ANSIBLE_NOCOLOR="1"), capture_output=True, text=True)

    def test_an_entry_with_both_sources_is_refused(self):
        for enabled in (False, True):
            r = self.run_with([{"trust_domain": "zagros.zagros.example.org", "bootstrap_from": "zagros-core-1",
                                "bundle_b64": "AAAA"}], enabled)
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertIn("bundle_b64", r.stdout)
            self.assertIn("bootstrap_from", r.stdout)
            self.assertIn("zagros.zagros.example.org", r.stdout)

    def test_entries_with_one_source_each_pass_the_check(self):
        r = self.run_with([{"trust_domain": "partner.example.org", "bundle_b64": "AAAA"},
                           {"trust_domain": "zagros.zagros.example.org", "bootstrap_from": "zagros-core-1"}])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_the_check_is_the_roles_first_task(self):
        import yaml
        first = yaml.safe_load(MAIN.read_text())[0]
        self.assertEqual(first.get("ansible.builtin.import_tasks"), "federation-entries.yml", first)


if __name__ == "__main__":
    unittest.main()
