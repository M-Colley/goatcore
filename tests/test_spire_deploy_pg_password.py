"""spire-deploy.yml reads the Postgres superuser password from the deployer's
environment, as ory-deploy.yml does.

The spire role writes postgres_superuser_password into a 0600 env file to create
its role and database on postgres-a. goatbuilder deploy and deploy-component.sh
pass no -e for it, so the play reads <SITE>_PG_PASS itself. Each case runs the
play's own `vars:` on localhost: the goatnet's variable is read (a dash in site_id
becomes an underscore), and a caller's -e still wins.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ANSIBLE = ROOT / "ops/ansible"


def play_vars(book):
    plays = yaml.safe_load((ANSIBLE / book).read_text())
    return plays[0].get("vars") or {}


class SpireDeployReadsThePgPassword(unittest.TestCase):
    def setUp(self):
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                self.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
            self.skipTest("ansible-playbook is required")

    def resolve(self, site_id, env, extra=None):
        """postgres_superuser_password as spire-deploy.yml's play vars resolve it."""
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "value"
            play = [{
                "hosts": "localhost", "gather_facts": False, "connection": "local",
                "vars": play_vars("spire-deploy.yml"),
                "tasks": [{"ansible.builtin.copy": {"dest": str(out), "content": "{{ postgres_superuser_password }}"}}],
            }]
            book = Path(d) / "play.yml"
            book.write_text(yaml.safe_dump(play))
            argv = ["ansible-playbook", "-i", "localhost,", str(book), "-e", f"site_id={site_id}"]
            if extra:
                argv += ["-e", extra]
            r = subprocess.run(argv, env={**os.environ, **env}, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return out.read_text()

    def test_the_goatnets_own_variable_is_read(self):
        self.assertEqual(self.resolve("zagros", {"ZAGROS_PG_PASS": "synthetic-pg-zagros-0001"}), "synthetic-pg-zagros-0001")

    def test_a_dash_in_site_id_becomes_an_underscore(self):
        self.assertEqual(self.resolve("zagros-b", {"ZAGROS_B_PG_PASS": "synthetic-pg-zagros-b-01"}), "synthetic-pg-zagros-b-01")

    def test_a_callers_extra_var_wins(self):
        got = self.resolve("zagros", {"ZAGROS_PG_PASS": "synthetic-from-the-env-01"},
                           "postgres_superuser_password=synthetic-from-the-caller")
        self.assertEqual(got, "synthetic-from-the-caller")

    def test_the_same_expression_as_ory_deploy(self):
        self.assertEqual(play_vars("spire-deploy.yml")["postgres_superuser_password"],
                         play_vars("ory-deploy.yml")["postgres_superuser_password"])


if __name__ == "__main__":
    unittest.main()
