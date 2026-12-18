"""GOVERNANCE is the only Object Lock mode a role accepts (ADR 1355).

Runs roles/cold-storage-bucket on localhost with a stand-in `docker` on PATH
that records each call and answers as a store with no buckets would. With the
defaults the new bucket's default retention is GOVERNANCE; with COMPLIANCE the
role stops before its first docker call.

Run: python3 ops/ansible/tests/object-lock-mode/test_object_lock_mode.py
Skipped, and saying so, when ansible-playbook is not on PATH;
GOAT_TEST_REQUIRE_ANSIBLE=1 turns a missing ansible-playbook into a failure.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROLES = Path(__file__).resolve().parents[2] / "roles"

DOCKER = """\
#!/bin/sh
echo "$*" >> "$DOCKER_LOG"
case "$*" in
  inspect*) echo running ;;
  *"alias list"*) echo '{"status":"success","URL":"https://minio.example.org:9000"}' ;;
  *" mc ls "*) exit 1 ;;
esac
"""


def run(**overrides):
    """Return the play's exit code, its output and the docker calls it made."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "bin").mkdir()
        fake = root / "bin/docker"
        fake.write_text(DOCKER)
        fake.chmod(0o755)
        log = root / "docker.log"
        log.touch()
        play = root / "play.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars": {"cold_storage_dataset_id": "zagros-1.0", **overrides},
            "roles": ["cold-storage-bucket"],
        }]))
        env = dict(os.environ, PATH=f"{root / 'bin'}:{os.environ['PATH']}", DOCKER_LOG=str(log),
                   ANSIBLE_ROLES_PATH=str(ROLES), ANSIBLE_NOCOLOR="1",
                   ANSIBLE_RETRY_FILES_ENABLED="0", ANSIBLE_LOCALHOST_WARNING="False")
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", "-e", "ansible_become=false", str(play)],
                           capture_output=True, text=True, env=env, cwd=root)
        return p.returncode, p.stdout + p.stderr, log.read_text().splitlines()


class ColdStorageLockMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                raise AssertionError("ansible-playbook not found")
            raise unittest.SkipTest("ansible-playbook is not on PATH")

    def test_the_default_locks_a_new_bucket_in_governance_mode(self):
        rc, out, calls = run()
        self.assertEqual(rc, 0, out)
        self.assertIn("exec minio mc mb --with-lock local/zagros-1.0-cold-storage", calls)
        self.assertIn("exec minio mc retention set --default GOVERNANCE 365d local/zagros-1.0-cold-storage", calls)

    def test_compliance_is_refused_before_the_store_is_touched(self):
        rc, out, calls = run(cold_storage_object_lock="COMPLIANCE")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("cold_storage_object_lock must be GOVERNANCE", out)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
