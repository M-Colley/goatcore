"""The Postgres superuser password is at least 14 bytes before mgmt-host.yml or
ory-deploy.yml touches a host, and the SPIRE datastore password before the spire
role creates its role.

Kratos, Hydra and the SPIRE server log in with them over SCRAM-SHA-256, which keys
an HMAC with the password. An HMAC key under 112 bits is refused under
GODEBUG=fips140=only and a non-approved use of the Go FIPS module under fips140=on,
the mode of Kratos, Hydra and the SPIRE server (design validated-encryption-every-hop.md
§6.1). Each case runs the file's own assert task
on localhost: with that component's FIPS image pinned, 13 characters are refused
and 14 and 43 pass; on the upstream image, or with none pinned, the check does not
apply and 13 passes; the value never appears in ansible's output. mgmt-host.yml
also reads the Kratos image its .env keeps when no group_vars pin it.

mgmt-host.yml's check runs where its stack deploy reads the password and nowhere
else: a run tagged for another play (join-node phase 13's site-bootstrap
--tags hub-directives on the founder, the after-ory pass, mgmt-host.yml
--tags compose-watch) passes no password and must not be refused for it.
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

FIPS_KRATOS = "ghcr.io/usareur-af/goat-ory-kratos-fips:sha-66e1cb8@sha256:" + "a" * 64
UPSTREAM_KRATOS = "oryd/kratos:v1.3.1@sha256:" + "b" * 64
FIPS_SPIRE = "ghcr.io/usareur-af/goat-spire-server-fips:sha-d900865@sha256:" + "c" * 64
UPSTREAM_SPIRE = "ghcr.io/spiffe/spire-server:1.11.2@sha256:" + "d" * 64

# file under ops/ansible -> (assert task name, the password variable it checks,
# the image variable that turns it on, that component's FIPS image, its upstream image)
PLAYS = {
    "mgmt-host.yml": ("POSTGRES_SUPERUSER_PASSWORD is at least 14 bytes (a SCRAM password on the Go FIPS module)",
                      "postgres_superuser_password", "ory_kratos_image", FIPS_KRATOS, UPSTREAM_KRATOS),
    "ory-deploy.yml": ("The Postgres superuser password is at least 14 bytes (a SCRAM password on the Go FIPS module)",
                       "postgres_superuser_password", "ory_kratos_image", FIPS_KRATOS, UPSTREAM_KRATOS),
    "roles/spire/tasks/main.yml": ("spire | the datastore password is at least 14 bytes (a SCRAM password on the Go FIPS module)",
                                   "spire_db_password", "spire_server_image", FIPS_SPIRE, UPSTREAM_SPIRE),
}


# Tasks a file runs before its assert, which the assert's condition reads.
BEFORE = {"mgmt-host.yml": ["Read the Kratos image the stack's .env names (that key only)"]}


def find_task(node, name):
    if isinstance(node, list):
        for item in node:
            found = find_task(item, name)
            if found:
                return found
    elif isinstance(node, dict):
        if node.get("name") == name and ("ansible.builtin.assert" in node or "ansible.builtin.command" in node):
            return node
        for key in ("tasks", "pre_tasks", "post_tasks", "block", "rescue", "always"):
            found = find_task(node.get(key), name)
            if found:
                return found
    return None


def run_assert(tasks, extra_vars, env_file=None):
    with tempfile.TemporaryDirectory() as d:
        if env_file is not None:
            with open(os.path.join(d, ".env"), "w") as f:
                f.write(env_file)
        play = [{"hosts": "localhost", "connection": "local", "gather_facts": False,
                 "vars": {"_ory_is_primary": True, "spire_db_password_env_prefix": "ZAGROS", "compose_dir": d},
                 "tasks": tasks}]
        book = os.path.join(d, "play.yml")
        with open(book, "w") as f:
            yaml.safe_dump(play, f)
        extra = os.path.join(d, "extra.yml")
        with open(extra, "w") as f:
            yaml.safe_dump(extra_vars, f)
        env = dict(os.environ, ANSIBLE_LOCALHOST_WARNING="false", ANSIBLE_INVENTORY_UNPARSED_WARNING="false")
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-vvv", book, "-e", "@" + extra],
                           capture_output=True, text=True, cwd=d, env=env)
        return r.returncode, r.stdout + r.stderr


class ScramPasswordLength(unittest.TestCase):
    def setUp(self):
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                self.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
            self.skipTest("ansible-playbook is required")

    def tasks(self, play, name):
        doc = yaml.safe_load((ANSIBLE / play).read_text())
        out = []
        for n in BEFORE.get(play, []) + [name]:
            task = find_task(doc, n)
            self.assertIsNotNone(task, f"{play}: no task named {n!r}")
            out.append(task)
        return out

    def check(self, play, tasks, var, extra, refused_under_14, env_file=None):
        for password in ("Qz7Wk-thirteen"[:13], "Qz7Wk-fourteen", "Qz7Wk-" + "x" * 37):
            refused = refused_under_14 and len(password) < 14
            with self.subTest(play=play, extra=sorted(extra), env_file=env_file, length=len(password)):
                code, out = run_assert(tasks, dict(extra, **{var: password}), env_file)
                self.assertEqual(code != 0, refused, out[-2000:])
                self.assertNotIn(password[:5], out, "the value, or its start, is in ansible's output")
                if refused:
                    self.assertIn(f"is {len(password)} characters", out)

    def cases(self, image_of, expect_refused):
        for play, (name, var, image_var, fips, upstream) in PLAYS.items():
            image = image_of(fips, upstream)
            extra = {} if image is None else {image_var: image}
            self.check(play, self.tasks(play, name), var, extra, expect_refused)

    def test_with_the_fips_image_pinned_under_14_is_refused(self):
        self.cases(lambda fips, upstream: fips, expect_refused=True)

    def test_on_the_upstream_image_a_short_password_still_runs(self):
        self.cases(lambda fips, upstream: upstream, expect_refused=False)

    def test_with_no_image_pinned_a_short_password_still_runs(self):
        # mgmt-host.yml then falls back to the compose file's upstream Kratos default.
        self.cases(lambda fips, upstream: None, expect_refused=False)

    def test_mgmt_host_reads_the_kratos_image_the_env_file_keeps(self):
        # With no group_vars pin, the .env render leaves ORY_KRATOS_IMAGE as the ory role
        # wrote it, and compose runs that image.
        play = "mgmt-host.yml"
        name, var = PLAYS[play][0], PLAYS[play][1]
        tasks = self.tasks(play, name)
        env = "POSTGRES_SUPERUSER_PASSWORD=Qz7Wk-notread\nORY_KRATOS_IMAGE=%s\n"
        self.check(play, tasks, var, {}, True, env % FIPS_KRATOS)
        self.check(play, tasks, var, {}, False, env % UPSTREAM_KRATOS)
        # A group_vars pin is what the render writes, so it decides over the file's value.
        self.check(play, tasks, var, {"ory_kratos_image": UPSTREAM_KRATOS}, False, env % FIPS_KRATOS)
        self.check(play, tasks, var, {"ory_kratos_image": FIPS_KRATOS}, True, env % UPSTREAM_KRATOS)


MGMT_ASSERT = PLAYS["mgmt-host.yml"][0]
MGMT_READ = BEFORE["mgmt-host.yml"][0]
MGMT_REQUIRE = "Require POSTGRES_SUPERUSER_PASSWORD"


def listed_tasks(playbook, tags, extra):
    """The task names ansible-playbook --list-tasks prints for one site's hosts."""
    with tempfile.TemporaryDirectory() as d:
        inv = os.path.join(d, "inv.ini")
        with open(inv, "w") as f:
            f.write("[zagros_hosts]\nmgmt-zagros-01 ansible_connection=local\n[mgmt_hosts:children]\nzagros_hosts\n")
        cmd = ["ansible-playbook", "-i", inv, "--list-tasks", playbook] + extra
        if tags:
            cmd += ["--tags", tags]
        env = dict(os.environ, ANSIBLE_LOCALHOST_WARNING="false", ANSIBLE_INVENTORY_UNPARSED_WARNING="false")
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=ANSIBLE, env=env)
        if r.returncode != 0:
            raise AssertionError(r.stdout[-2000:] + r.stderr[-2000:])
        return {line.strip().split("\t")[0] for line in r.stdout.splitlines()}


class MgmtHostCheckRunsWithItsDeploy(unittest.TestCase):
    def setUp(self):
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                self.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
            self.skipTest("ansible-playbook is required")

    def assert_runs(self, playbook, tags, extra, runs):
        names = listed_tasks(playbook, tags, extra)
        with self.subTest(playbook=playbook, tags=tags):
            # The deploy's own password check and the length check run together or not at all.
            self.assertEqual(MGMT_REQUIRE in names, runs, f"{MGMT_REQUIRE!r} listed: {MGMT_REQUIRE in names}")
            self.assertEqual(MGMT_ASSERT in names, runs, f"{MGMT_ASSERT!r} listed: {MGMT_ASSERT in names}")
            self.assertEqual(MGMT_READ in names, runs, f"{MGMT_READ!r} listed: {MGMT_READ in names}")

    def test_site_bootstrap_by_tag(self):
        site = ["-e", "bootstrap_site=zagros"]
        self.assert_runs("site-bootstrap-for.yml", None, site, True)
        self.assert_runs("site-bootstrap-for.yml", "stack", site, True)
        self.assert_runs("site-bootstrap-for.yml", "hub-directives", site, False)
        self.assert_runs("site-bootstrap-for.yml", "after-ory", site, False)

    def test_mgmt_host_by_tag(self):
        target = ["-e", "mgmt_host_target=zagros_hosts"]
        self.assert_runs("mgmt-host.yml", None, target, True)
        self.assert_runs("mgmt-host.yml", "compose-watch", target, False)
        self.assert_runs("mgmt-host.yml", "service-revival-report", target, False)


if __name__ == "__main__":
    unittest.main()
