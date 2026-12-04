#!/usr/bin/env python3
"""Phase 5 stops with GB-514 when the box selects no time source.

ntp-hygiene waits for chrony to select a time source (tasks/settle.yml). A box
that reaches none of its sources (a site with no route out reaches no public NTS
server) used to fail with Ansible's own "retries exhausted" and nothing naming
what to declare. It now stops with GB-514, naming chrony_nts_sources and
chrony_plain_ntp_sources and what each holds; with both empty it stops at once,
without waiting.

The task file runs on this machine with stand-ins first on PATH: `chronyc`
prints the source list a case gives and records each call; `sudo` records any
call and fails.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SELECTED = "^,*,192.0.2.1,2,6,377,12,0.000001,0.000001,0.000100\n"
NOT_SELECTED = "^,?,192.0.2.1,0,6,0,4294967295,0.0,0.0,0.0\n"


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class Settle(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp(prefix="ntp-settle-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.sources = self.tmp / "sources"
        self.calls = self.tmp / "calls"
        for name, body in (("chronyc", f"echo \"chronyc $*\" >> '{self.calls}'\ncat '{self.sources}'\n"),
                           ("sudo", f"echo \"sudo $*\" >> '{self.calls}'\nexit 1\n")):
            p = self.bin / name
            p.write_text("#!/bin/sh\n" + body)
            p.chmod(0o755)
        (self.tmp / "play.yml").write_text(
            "- hosts: localhost\n  gather_facts: false\n  tasks:\n"
            "    - ansible.builtin.include_role:\n        name: ntp-hygiene\n        tasks_from: settle.yml\n")

    def run_settle(self, sources, nts=("time.example.org",), plain=()):
        nts, plain = list(nts), list(plain)
        self.sources.write_text(sources)
        env = {k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_")}
        env.update(PATH=f"{self.bin}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1",
                   ANSIBLE_ROLES_PATH=str(ROOT / "ops/ansible/roles"), ANSIBLE_RETRY_FILES_ENABLED="0",
                   ANSIBLE_LOCALHOST_WARNING="0", ANSIBLE_INVENTORY_UNPARSED_WARNING="0")
        argv = ["ansible-playbook", "-i", "localhost,", "-c", "local", "-e", "ansible_become=false",
                "-e", json.dumps({"chrony_nts_sources": nts, "chrony_plain_ntp_sources": plain}),
                "-e", "chrony_settle_retries=2", "-e", "chrony_settle_delay=0",
                str(self.tmp / "play.yml")]
        r = subprocess.run(argv, cwd=self.tmp, env=env, capture_output=True, text=True, timeout=300)
        calls = self.calls.read_text() if self.calls.exists() else ""
        self.assertNotIn("sudo", calls)
        return r, r.stdout + r.stderr, calls

    def test_a_selected_source_passes(self):
        r, out, calls = self.run_settle(SELECTED)
        self.assertEqual(r.returncode, 0, out)
        self.assertIn("chronyc", calls)

    def test_no_selected_source_stops_with_gb_514_naming_both_keys(self):
        r, out, _ = self.run_settle(NOT_SELECTED, plain=("192.0.2.1",))
        self.assertNotEqual(r.returncode, 0, out)
        self.assertIn("GB-514: ", out)
        for key in ("chrony_nts_sources", "chrony_plain_ntp_sources", "time.example.org", "192.0.2.1"):
            self.assertIn(key, out)

    def test_no_source_declared_stops_at_once_without_asking_chrony(self):
        r, out, calls = self.run_settle(SELECTED, nts=(), plain=())
        self.assertNotEqual(r.returncode, 0, out)
        self.assertIn("GB-514: ", out)
        self.assertIn("chrony_plain_ntp_sources", out)
        self.assertEqual(calls, "")

    def test_the_role_waits_through_settle_yml(self):
        main = (ROOT / "ops/ansible/roles/ntp-hygiene/tasks/main.yml").read_text()
        self.assertIn("include_tasks: settle.yml", main)
        self.assertNotIn("chrony_settle.stdout", main)

    def test_gb_514_is_in_the_catalog(self):
        import yaml
        entry = yaml.safe_load((ROOT / "ops/errors/catalog.d/GB-514.yaml").read_text())
        self.assertEqual(entry["code"], "GB-514")
        self.assertIn("GB-514: ", entry["matches"])
        self.assertIn("chrony_plain_ntp_sources", " ".join(entry["fixes"]))


if __name__ == "__main__":
    unittest.main()
