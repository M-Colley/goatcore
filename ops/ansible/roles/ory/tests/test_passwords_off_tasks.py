"""The ory role's "Passwords off" tasks (ADR 1319 decision 11), run by ansible
against stand-ins for the two scripts they call: when the gap check runs, and
when the role refuses.

Run: python3 -m unittest ops/ansible/roles/ory/tests/test_passwords_off_tasks.py
Needs ansible-playbook on PATH.
"""
import os
import pathlib
import shutil
import subprocess
import tempfile
import textwrap
import unittest

import yaml

ROLE = pathlib.Path(__file__).resolve().parents[1]


def passwords_off_tasks():
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    picked = [t for t in tasks if t.get("name", "").startswith("Passwords off |")]
    for t in picked:
        t.pop("become", None)
    return picked


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook not installed")
class PasswordsOffTasks(unittest.TestCase):
    def run_play(self, *, password_enabled, deployed, gaps_rc):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            role = tmp / "roles/t"
            (role / "tasks").mkdir(parents=True)
            (role / "files").mkdir()
            (role / "tasks/main.yml").write_text(yaml.safe_dump(passwords_off_tasks(), sort_keys=False))
            (role / "files/ory-passkey-gaps.sh").write_text(
                f"touch {tmp}/gaps-ran\n" + ("echo 11111111-1111-1111-1111-111111111111\n" if gaps_rc == 1 else "") + f"exit {gaps_rc}\n")
            cfg = tmp / "compose/ory"
            cfg.mkdir(parents=True)
            if isinstance(deployed, str):
                (cfg / "kratos.yaml").write_text(deployed)
            elif deployed is not None:
                (cfg / "kratos.yaml").write_text(yaml.safe_dump(
                    {"selfservice": {"methods": {"password": {"enabled": deployed}}}}))
            (tmp / "play.yml").write_text(textwrap.dedent("""\
                - hosts: localhost
                  gather_facts: false
                  connection: local
                  roles: [t]
                """))
            env = dict(os.environ, ANSIBLE_ROLES_PATH=str(tmp / "roles"), ANSIBLE_NOCOLOR="1",
                       ANSIBLE_PYTHON_INTERPRETER="auto_silent")
            out = subprocess.run(
                ["ansible-playbook", "-i", "localhost,", str(tmp / "play.yml"),
                 "-e", f"ory_kratos_password_enabled={str(password_enabled).lower()}",
                 "-e", f"ory_compose_dir={tmp / 'compose'}", "-e", "ory_config_subdir=ory"],
                capture_output=True, text=True, env=env, timeout=120)
            # A module that could not run on this interpreter would skip the check silently.
            self.assertNotIn("MODULE FAILURE", out.stdout)
            self.assertNotIn("deserialization failed", out.stdout)
            return out.returncode, (tmp / "gaps-ran").exists(), out.stdout

    def test_passwords_on_checks_nothing(self):
        rc, ran, _ = self.run_play(password_enabled=True, deployed=True, gaps_rc=1)
        self.assertEqual((rc, ran), (0, False))

    def test_turning_off_refuses_while_someone_lacks_a_passkey(self):
        rc, ran, out = self.run_play(password_enabled=False, deployed=True, gaps_rc=1)
        self.assertEqual((rc != 0, ran), (True, True))
        self.assertIn("11111111-1111-1111-1111-111111111111", out)

    def test_turning_off_refuses_when_the_database_is_unreadable(self):
        rc, ran, out = self.run_play(password_enabled=False, deployed=True, gaps_rc=2)
        self.assertEqual((rc != 0, ran), (True, True))
        self.assertIn("could not be read", out)

    def test_turning_off_refuses_when_no_one_holds_a_passkey(self):
        # A running site with no active identity holding one (none at all, say):
        # with passwords off nobody could sign in, and only the id console mints
        # the recovery code that would let someone in.
        rc, ran, out = self.run_play(password_enabled=False, deployed=True, gaps_rc=3)
        self.assertEqual((rc != 0, ran), (True, True))
        self.assertIn("no active identity at this site holds a passwordless passkey", out)

    def test_turning_off_passes_when_everyone_has_one(self):
        rc, ran, _ = self.run_play(password_enabled=False, deployed=True, gaps_rc=0)
        self.assertEqual((rc, ran), (0, True))

    def test_a_site_with_no_kratos_yaml_yet_is_refused(self):
        rc, ran, out = self.run_play(password_enabled=False, deployed=None, gaps_rc=0)
        self.assertEqual((rc != 0, ran), (True, False))
        self.assertIn("runs no kratos.yaml yet", out)

    def test_bad_yaml_in_the_deployed_kratos_yaml_refuses(self):
        rc, ran, _ = self.run_play(password_enabled=False, deployed="::not yaml: [", gaps_rc=0)
        self.assertEqual((rc != 0, ran), (True, False))

    def test_once_passwords_are_off_later_runs_do_not_check(self):
        rc, ran, _ = self.run_play(password_enabled=False, deployed=False, gaps_rc=1)
        self.assertEqual((rc, ran), (0, False))


if __name__ == "__main__":
    unittest.main()
