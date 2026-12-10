#!/usr/bin/env python3
"""The Kratos revoker role gets a login per site, and the runner its DSN.

ops/postgres/spock/revocation-guard/kratos.sql creates goat_identity_revoker
NOLOGIN; its only grant is EXECUTE on goat_revoke_identity. ory-narrow-repset
generates the role's password once per site on the host, in a root-only file
kept with the host's other database secrets, and gives the role a login with it.
onboard-runner reads the same file and hands the runner GOAT_KRATOS_REVOKER_DSN
in its 0600 .env. The password is never in the repository or a task's output."""
from pathlib import Path
import json
import re
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
PER_DB = ROOT / "ops/ansible/roles/ory-narrow-repset/tasks/per_db.yml"
RUNNER_TASKS = ROOT / "ops/ansible/roles/onboard-runner/tasks/main.yml"
RUNNER_ENV = ROOT / "ops/ansible/roles/onboard-runner/templates/onboard-runner.env.j2"
RUNNER_DEFAULTS = ROOT / "ops/ansible/roles/onboard-runner/defaults/main.yml"
SECRET_FILE = "/etc/goat/kratos-revoker.env"


def tasks(path):
    out = []
    def walk(items):
        for t in items or []:
            if isinstance(t, dict):
                out.append(t)
                walk(t.get("block"))
    walk(yaml.safe_load(path.read_text()))
    return out


def named(path, fragment):
    found = [t for t in tasks(path) if fragment in str(t.get("name", ""))]
    if len(found) != 1:
        raise AssertionError(f"{path.name}: want one task naming {fragment!r}, found {len(found)}")
    return found[0]


class RevokerLogin(unittest.TestCase):
    def test_the_password_is_generated_once_on_the_host_root_only(self):
        t = named(PER_DB, "generate this site's Kratos revoker password")
        text = yaml.safe_dump(t, width=10**6)
        self.assertIn(SECRET_FILE, text)
        self.assertIn("umask 077", text)
        self.assertIn("openssl rand -hex 32", text)
        self.assertRegex(text, r"\[ -s " + re.escape(SECRET_FILE) + r" \] \|\|")
        self.assertIs(t.get("no_log"), True)
        self.assertIn("ory_spock_db == 'kratos'", str(t.get("when")))

    def test_the_role_gets_its_login_from_that_file_never_printed(self):
        t = named(PER_DB, "give the revoker its login")
        text = yaml.safe_dump(t, width=10**6)
        self.assertIn("ALTER ROLE goat_identity_revoker LOGIN PASSWORD", text)
        self.assertIn(SECRET_FILE, text)
        self.assertIs(t.get("no_log"), True)
        cmd = (t.get("ansible.builtin.shell") or {}).get("cmd", "")
        self.assertNotRegex(cmd, r"psql[^\n]*(-v|--set)[^\n]*GOAT_KRATOS_REVOKER_PASSWORD",
                            "a psql variable puts the password in the process list")
        # The server logs DDL (ops/postgres/spock/conf/postgresql.conf, log_statement = 'ddl'):
        # the statement carries a SCRAM verifier, never the password, and the
        # session logs no statement, not even one that fails.
        self.assertIn("SCRAM-SHA-256", cmd)
        self.assertIn("SET log_statement = 'none'", cmd)
        self.assertIn("SET log_min_error_statement = 'panic'", cmd)
        self.assertIn("SET log_min_duration_statement = -1", cmd)

    def test_the_file_is_root_only_whatever_made_it(self):
        t = named(PER_DB, "revoker password file is root's alone")
        f = t.get("ansible.builtin.file") or {}
        self.assertEqual((f.get("path"), f.get("owner"), f.get("mode")), (SECRET_FILE, "root", "0600"))

    def test_only_the_kratos_database_admits_the_revoker(self):
        hba = (ROOT / "ops/postgres/spock/conf/pg_hba.conf").read_text()
        lines = [l.split() for l in hba.splitlines() if "goat_identity_revoker" in l and not l.startswith("#")]
        self.assertEqual(lines, [["host", "kratos", "goat_identity_revoker", "0.0.0.0/0", "scram-sha-256"]])
        t = named(PER_DB, "admits the revoker to kratos")
        cmd = (t.get("ansible.builtin.shell") or {}).get("cmd", "")
        self.assertIn("host kratos goat_identity_revoker 0.0.0.0/0 scram-sha-256", cmd)
        self.assertIn("pg_reload_conf()", cmd)
        self.assertIn("ory_spock_db == 'kratos'", str(t.get("when")))

    def test_the_runner_reads_the_same_file_and_renders_the_dsn(self):
        t = named(RUNNER_TASKS, "revoker password")
        self.assertIn(SECRET_FILE, yaml.safe_dump(t))
        self.assertIs(t.get("no_log"), True)
        env = RUNNER_ENV.read_text()
        m = re.search(r"\{% if onboard_runner_kratos_revoker_password[^%]*%\}(.*?)\{% endif %\}", env, re.S)
        self.assertIsNotNone(m, "the DSN is rendered only when the site has a revoker password")
        self.assertIn("GOAT_KRATOS_REVOKER_DSN=host={{ onboard_runner_kratos_postgres_host }} port=5432 "
                      "dbname=kratos user=goat_identity_revoker password={{ onboard_runner_kratos_revoker_password }}",
                      m.group(1))
        defaults = yaml.safe_load(RUNNER_DEFAULTS.read_text())
        self.assertEqual(defaults.get("onboard_runner_kratos_revoker_password"), "")

    @unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-playbook")
    def test_the_runner_task_renders_the_password(self):
        # The set_fact as the role holds it, run by Ansible against a slurp result.
        task = named(RUNNER_TASKS, "Hand the runner the Kratos revoker login")
        cases = {
            "GOAT_KRATOS_REVOKER_PASSWORD=abc123\n": "abc123",
            "# made by ory-narrow-repset\nGOAT_KRATOS_REVOKER_PASSWORD=00ff\n": "00ff",
            "GOAT_KRATOS_REVOKER_PASSWORD=abcXYZ\n": "",
        }
        for content, want in cases.items():
            with self.subTest(content=content), tempfile.TemporaryDirectory() as d:
                import base64
                play = [{"hosts": "localhost", "gather_facts": False, "tasks": [
                    {"ansible.builtin.set_fact": {"onboard_runner_kratos_revoker_file": {
                        "content": base64.b64encode(content.encode()).decode()}}},
                    dict(task, no_log=False),
                    {"ansible.builtin.copy": {"dest": d + "/out.json",
                                              "content": "{{ {'pw': onboard_runner_kratos_revoker_password} | to_json }}"}},
                ]}]
                Path(d, "play.yml").write_text(yaml.safe_dump(play))
                r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", "play.yml"],
                                   cwd=d, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
                self.assertEqual(json.loads(Path(d, "out.json").read_text())["pw"], want)

    def test_no_password_is_in_the_repository(self):
        for p in (PER_DB, RUNNER_TASKS, RUNNER_ENV, RUNNER_DEFAULTS):
            self.assertNotRegex(p.read_text(), r"goat_identity_revoker[^\n]*password=[0-9a-f]{16,}")


if __name__ == "__main__":
    unittest.main()
