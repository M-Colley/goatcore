#!/usr/bin/env python3
"""The oldest ansible-core goatbuilder supports is stated once, in
ops/ansible/ansible-core-min.txt (GB-694).

`goatbuilder doctor`, federate's phase 1 and ansible-preflight.sh read that file.
goat-peering-spire states the release itself, in its assert and in its metadata, so
that the role also refuses in a play started by hand: both are compared with the
file here, and the assert is run.

Run: GOAT_TEST_REQUIRE_ANSIBLE=1 python3 -m pytest -q tests/test_ansible_core_min.py
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/goat-peering-spire"
TASKS = ROLE / "tasks/server-host-site.yml"
MINIMUM = (ROOT / "ops/ansible/ansible-core-min.txt").read_text().strip()
HAVE = shutil.which("ansible-playbook") is not None


class OneMinimum(unittest.TestCase):
    def test_the_file_holds_one_release(self):
        self.assertRegex(MINIMUM, r"\A\d+\.\d+\Z")

    def test_the_role_asserts_the_same_release_first(self):
        first = yaml.safe_load(TASKS.read_text())[0]["ansible.builtin.assert"]
        self.assertEqual(first["that"], [f"ansible_version.full is version('{MINIMUM}', '>=')"])
        self.assertIn(f"{MINIMUM} is the oldest", first["fail_msg"])

    def test_the_role_metadata_names_the_same_release(self):
        meta = yaml.safe_load((ROLE / "meta/main.yml").read_text())
        self.assertEqual(str(meta["galaxy_info"]["min_ansible_version"]), MINIMUM)


@unittest.skipUnless(HAVE or os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE"), "ansible-playbook not installed")
class RoleRefuses(unittest.TestCase):
    def run_tasks(self, text):
        with tempfile.TemporaryDirectory() as d:
            tasks, play = Path(d) / "tasks.yml", Path(d) / "play.yml"
            tasks.write_text(text)
            play.write_text(json.dumps([{
                "hosts": "localhost", "gather_facts": False,
                "vars": {"peering_spire_server_host": "localhost", "peering_spire_half": "both"},
                "tasks": [{"ansible.builtin.import_tasks": str(tasks)}]}]))
            return subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(play)],
                                  capture_output=True, text=True, timeout=120,
                                  env={**os.environ, "ANSIBLE_NOCOLOR": "1"})

    def test_this_ansible_passes_and_an_older_one_would_be_refused(self):
        text = TASKS.read_text()
        r = self.run_tasks(text)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # The running release is older than a minimum raised above it.
        raised = re.sub(re.escape(f"version('{MINIMUM}'"), "version('99.0'", text)
        self.assertNotEqual(raised, text)
        r = self.run_tasks(raised)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("GB-694", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
