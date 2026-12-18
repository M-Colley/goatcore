"""The snitch-bundle role refuses a staged binary that is not the one its release lists.

On Linux the role copies an operator-staged binary from the controller to the host and installs it.
tasks/verify-staged-binary.yml runs first: it fails when the binary has no <asset>.sha256 beside it,
and when the binary's SHA-256 differs from the one that file lists, naming both digests. These tests
run that task file through ansible-playbook on the controller, and check that Linux.yml includes it
before the copy, under the same conditions as the copy. Skips without ansible-playbook, unless
GOAT_TEST_REQUIRE_ANSIBLE=1.
"""
import hashlib
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops" / "ansible" / "roles" / "snitch-bundle" / "tasks"
VERIFY = TASKS / "verify-staged-binary.yml"
ASSET = "snitch-linux-amd64"


def require_ansible(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class StagedBinaryIsChecked(unittest.TestCase):
    def setUp(self):
        require_ansible(self)
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.binary = self.dir / ASSET
        self.binary.write_bytes(b"\x7fELF staged snitch build\n")
        self.digest = hashlib.sha256(self.binary.read_bytes()).hexdigest()
        self.playbook = self.dir / "play.yml"
        self.playbook.write_text(textwrap.dedent(f"""\
            - hosts: localhost
              gather_facts: false
              tasks:
                - ansible.builtin.include_tasks: {VERIFY}
                  vars:
                    snitch_staged_binary: {self.binary}
                - ansible.builtin.debug:
                    msg: STAGED-BINARY-ACCEPTED
            """), encoding="utf-8")

    def run_play(self):
        return subprocess.run(
            ["ansible-playbook", "-i", "localhost,", "-c", "local", str(self.playbook)],
            capture_output=True, text=True, cwd=self.dir,
            env={**os.environ, "ANSIBLE_NOCOLOR": "1", "ANSIBLE_RETRY_FILES_ENABLED": "0"},
        )

    def write_sha256(self, digest):
        (self.dir / f"{ASSET}.sha256").write_text(f"{digest}  {ASSET}\n", encoding="utf-8")

    def test_a_binary_matching_its_sha256_passes(self):
        self.write_sha256(self.digest)
        run = self.run_play()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("STAGED-BINARY-ACCEPTED", run.stdout)

    def test_an_uppercase_digest_in_the_sha256_file_passes(self):
        self.write_sha256(self.digest.upper())
        run = self.run_play()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_a_binary_differing_from_its_sha256_fails_naming_both_digests(self):
        listed = hashlib.sha256(b"the release's binary").hexdigest()
        self.write_sha256(listed)
        run = self.run_play()
        self.assertNotEqual(run.returncode, 0, run.stdout)
        self.assertNotIn("STAGED-BINARY-ACCEPTED", run.stdout)
        self.assertIn(self.digest, run.stdout)
        self.assertIn(listed, run.stdout)

    def test_a_binary_with_no_sha256_beside_it_fails_naming_the_file(self):
        run = self.run_play()
        self.assertNotEqual(run.returncode, 0, run.stdout)
        self.assertNotIn("STAGED-BINARY-ACCEPTED", run.stdout)
        self.assertIn(f"{self.binary}.sha256", run.stdout)

    def test_an_empty_sha256_file_fails(self):
        (self.dir / f"{ASSET}.sha256").write_text("", encoding="utf-8")
        run = self.run_play()
        self.assertNotEqual(run.returncode, 0, run.stdout)
        self.assertNotIn("STAGED-BINARY-ACCEPTED", run.stdout)


class LinuxChecksBeforeTheCopy(unittest.TestCase):
    def test_the_check_runs_before_the_copy_under_the_same_conditions(self):
        tasks = yaml.safe_load((TASKS / "Linux.yml").read_text(encoding="utf-8"))
        names = [str(t.get("name", "")) for t in tasks]
        check = [i for i, t in enumerate(tasks)
                 if t.get("ansible.builtin.include_tasks") == "verify-staged-binary.yml"]
        copy = [i for i, n in enumerate(names) if n.startswith("Copy snitch binary from controller")]
        self.assertEqual(len(check), 1, "Linux.yml includes verify-staged-binary.yml once")
        self.assertEqual(len(copy), 1)
        self.assertLess(check[0], copy[0], "the check runs before the copy")
        self.assertEqual(tasks[check[0]]["when"], tasks[copy[0]]["when"])
        self.assertEqual(tasks[check[0]]["vars"]["snitch_staged_binary"],
                         tasks[copy[0]]["ansible.builtin.copy"]["src"])


if __name__ == "__main__":
    unittest.main()
