#!/usr/bin/env python3
"""first-boot.sh hands site-bootstrap.yml the secrets its plays take as variables.

Runs the script's own hand-off (Phase 6) with the environment file it writes and a
play that records what reached it. An ansible-playbook in front of the real one
records the command line: no secret value may be on it, because ps shows it.

Run: GOAT_TEST_REQUIRE_ANSIBLE=1 python3 -m pytest -q tests/test_first_boot_passes_secrets.py
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/bootstrap/first-boot/first-boot.sh"
ANSIBLE = shutil.which("ansible-playbook")
SECRETS = {"PG_PASS": "pg value", "REPLICATOR_PASS": "replicator-value", "LUKS_PASS": "luks-value"}
FULL = {"NB_ENCKEY": "enckey+value/44=", "BKP_KEY": "backup-value"}
NAMES = ("postgres_superuser_password", "netbird_encryption_key", "pgbackrest_cipher_pass")


def handoff():
    """Phase 6 of the script, as written."""
    text = SCRIPT.read_text()
    start, end = text.index("# -- Phase 6:"), text.index("# -- Phase 7:")
    return text[start:end]


@unittest.skipUnless(ANSIBLE or os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE"), "ansible-playbook not installed")
class FirstBootHandsOverSecrets(unittest.TestCase):
    def run_handoff(self, profile):
        secrets = {**SECRETS, **(FULL if profile == "full" else {})}
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "bin").mkdir()
            (d / "ops/ansible/inventory").mkdir(parents=True)
            for name in ("hosts.ini", "mgmt-hosts.ini"):
                (d / "ops/ansible/inventory" / name).write_text("localhost\n")
            (d / "ops/ansible/site-bootstrap.yml").write_text(json.dumps([{
                "hosts": "localhost", "gather_facts": False, "tasks": [{"ansible.builtin.copy": {
                    "dest": str(d / "seen.json"), "mode": "0600",
                    "content": "{{ {%s} | to_json }}" % ", ".join(
                        f"'{n}': {n} | default('(unset)')" for n in NAMES)}}]}]))
            (d / "envrc").write_text("".join(f"export ZAGROS_{k}='{v}'\n" for k, v in secrets.items()))
            stub = d / "bin/ansible-playbook"
            stub.write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" > "{d}/argv"\nexec "{ANSIBLE}" "$@"\n')
            stub.chmod(0o755)
            run = subprocess.run(
                ["bash", "-c", 'set -euo pipefail\nemit() { :; }\ndie() { echo "die: $*" >&2; exit 1; }\n' + handoff()],
                capture_output=True, text=True, timeout=120,
                env={"PATH": f"{d}/bin:{os.environ['PATH']}", "HOME": str(d), "LC_ALL": "C.UTF-8",
                     "REPO_ROOT": str(d), "ENVRC": str(d / "envrc"), "SITE_ID": "zagros",
                     "SITE_UPPER": "ZAGROS", "PROFILE": profile})
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            argv = (d / "argv").read_text()
            for value in secrets.values():
                self.assertNotIn(value, argv)
            return json.loads((d / "seen.json").read_text())

    def test_the_postgres_password_reaches_the_play(self):
        seen = self.run_handoff("postgres-spock-only")
        self.assertEqual(seen["postgres_superuser_password"], SECRETS["PG_PASS"])
        # This profile asks for neither, so neither is handed over.
        self.assertEqual(seen["netbird_encryption_key"], "(unset)")
        self.assertEqual(seen["pgbackrest_cipher_pass"], "(unset)")

    def test_a_full_site_also_gets_its_two_keys(self):
        self.assertEqual(self.run_handoff("full"), {
            "postgres_superuser_password": SECRETS["PG_PASS"],
            "netbird_encryption_key": FULL["NB_ENCKEY"],
            "pgbackrest_cipher_pass": FULL["BKP_KEY"]})


if __name__ == "__main__":
    unittest.main()
