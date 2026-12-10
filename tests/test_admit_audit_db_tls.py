"""admit-audit's database client certificate (design row 5).

docs/design/validated-encryption-every-hop.md row 5: every database client
connects with sslmode=verify-full and a SPIFFE client certificate. With
admit_audit_db_tls, the admit-audit role puts the TLS parameters into
ADMIT_AUDIT_DB_SSL in .env, which the overlay's DSN reads (unset is
sslmode=disable), and starts admit-audit-spiffe-helper, which writes
admit-audit's SVID into the directory admit-audit mounts read only as /svid.

Checked:
  - the overlay: the helper is profile-gated, runs as the image's user (65532)
    with no network, no capabilities and a memory ceiling; admit-audit mounts
    the SVID directory read only; `docker compose config` without the variable
    or the profile gives sslmode=disable and no helper, and with both gives the
    TLS parameters and the helper;
  - the helper configuration names the three files the DSN reads and no
    federated bundles; the SPIRE entry selects the helper by its compose label;
  - tasks/db-tls.yml on: refuses without the agent socket before starting
    anything; starts the helper under its profile with the role's compose
    files, recreating it only when its configuration changed; off: removes the
    helper container, its configuration and the SVID files, and keeps the
    directory admit-audit mounts;
  - deploy.yml refuses a non-boolean admit_audit_db_tls, writes
    ADMIT_AUDIT_DB_SSL into .env only when it is true, and runs db-tls.yml
    after .env and before admit-audit comes up.

Run: python3 -m pytest tests/test_admit_audit_db_tls.py
"""
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/admit-audit"
OVERLAY = ROOT / "ops/compose/mgmt-host/docker-compose.admit-audit.yml"
SSL = ("sslmode=verify-full&sslcert=/svid/admit-audit-cert.pem"
       "&sslkey=/svid/admit-audit-key.pem&sslrootcert=/svid/spire-bundle.pem")
FILES = ("admit-audit-cert.pem", "admit-audit-key.pem", "spire-bundle.pem")

RECORDING_DOCKER = textwrap.dedent("""\
    #!/usr/bin/env python3
    # Stand-in docker: records each call's argv as one JSON line.
    import json, os, sys
    with open(os.environ["FAKE_DOCKER_LOG"], "a") as log:
        log.write(json.dumps(sys.argv[1:]) + "\\n")
    """)


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


def deploy_tasks():
    return yaml.safe_load((ROLE / "tasks/deploy.yml").read_text())


def task_named(name):
    return next(t for t in deploy_tasks() if t.get("name") == name)


class PlayCase(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "bin").mkdir()
        tool = self.tmp / "bin" / "docker"
        tool.write_text(RECORDING_DOCKER)
        tool.chmod(0o755)
        self.log = self.tmp / "docker.log"
        self.log.write_text("")

    def play(self, vars_, tasks, ok=True):
        (self.tmp / "play.yml").write_text(textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars: {json.dumps(vars_)}
              tasks:
            """) + textwrap.indent(tasks, "    "))
        env = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}",
                   FAKE_DOCKER_LOG=str(self.log), ANSIBLE_NOCOLOR="1")
        # The role's tasks run with become; here the test user owns every path.
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-e", "ansible_become=false",
                            str(self.tmp / "play.yml")], env=env, capture_output=True, text=True)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        else:
            self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def docker_calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]


class Overlay(unittest.TestCase):
    def setUp(self):
        self.services = yaml.safe_load(OVERLAY.read_text())["services"]

    def test_helper_is_profile_gated_and_least_privileged(self):
        h = self.services["admit-audit-spiffe-helper"]
        self.assertEqual(h["profiles"], ["admit-audit-tls"])
        self.assertEqual(h["user"], "65532:65532")
        self.assertEqual(h["network_mode"], "none")
        self.assertEqual(h["cap_drop"], ["ALL"])
        self.assertIn("@sha256:", h["image"])
        self.assertIn("memory", h["deploy"]["resources"]["limits"])
        self.assertIn("/opt/docker-data/admit-audit-svid:/svid", h["volumes"])
        self.assertIn("/run/spire/sockets:/run/spire/sockets:ro", h["volumes"])
        self.assertIn("./admit-audit-spiffe-helper.conf:/etc/spiffe-helper/helper.conf:ro", h["volumes"])

    def test_admit_audit_reads_the_svid_read_only_and_tls_from_env(self):
        a = self.services["admit-audit"]
        self.assertIn("/opt/docker-data/admit-audit-svid:/svid:ro", a["volumes"])
        self.assertTrue(a["environment"]["ADMIT_AUDIT_DSN"].endswith("/netbird?${ADMIT_AUDIT_DB_SSL:-sslmode=disable}"))

    def test_role_paths_match_the_overlay(self):
        defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
        self.assertEqual(defaults["admit_audit_db_tls"], False)
        self.assertEqual(defaults["admit_audit_db_ssl_params"], SSL)
        self.assertIn(f"{defaults['admit_audit_svid_dir']}:/svid:ro", self.services["admit-audit"]["volumes"])
        self.assertIn(f"{defaults['admit_audit_spire_socket_dir']}:/run/spire/sockets:ro",
                      self.services["admit-audit-spiffe-helper"]["volumes"])
        self.assertEqual(self.services["admit-audit-spiffe-helper"]["user"],
                         f"{defaults['admit_audit_uid']}:{defaults['admit_audit_uid']}")

    def test_compose_config_off_and_on(self):
        if not shutil.which("docker") or subprocess.run(["docker", "compose", "version"],
                                                        capture_output=True).returncode != 0:
            self.skipTest("docker compose is required")
        env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"),
               "ADMIT_AUDIT_PASSWORD": "p" * 16, "SITE_NAME": "zagros-a",
               "ADMIT_AUDIT_IMAGE": "registry.example/x@sha256:" + "a" * 64}
        required = set(re.findall(r"\$\{([A-Z0-9_]+):\?", OVERLAY.read_text()))
        self.assertLessEqual(required, set(env))
        with tempfile.TemporaryDirectory() as d:
            # The overlay layers on the mgmt-host stack: a stand-in for the two
            # things it uses from it, the mgmt network and postgres-a.
            base = Path(d) / "base.yml"
            base.write_text(yaml.safe_dump({
                "networks": {"mgmt": {}},
                "services": {"postgres-a": {"image": "registry.example/pg@sha256:" + "b" * 64,
                                            "healthcheck": {"test": ["CMD", "true"]}}}}))

            def config(extra_env, *args):
                r = subprocess.run(["docker", "compose", "--project-directory", d, "-f", str(base),
                                    "-f", str(OVERLAY), *args,
                                    "config", "--format", "json", "--no-path-resolution"],
                                   env=dict(env, **extra_env), capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                return json.loads(r.stdout)["services"]

            off = config({})
            self.assertNotIn("admit-audit-spiffe-helper", off)
            self.assertTrue(off["admit-audit"]["environment"]["ADMIT_AUDIT_DSN"].endswith("/netbird?sslmode=disable"))
            on = config({"ADMIT_AUDIT_DB_SSL": SSL}, "--profile", "admit-audit-tls")
            self.assertIn("admit-audit-spiffe-helper", on)
            self.assertTrue(on["admit-audit"]["environment"]["ADMIT_AUDIT_DSN"].endswith("/netbird?" + SSL))


class HelperConfig(PlayCase):
    def test_writes_the_dsn_files_and_this_site_bundle_only(self):
        dest = self.tmp / "helper.conf"
        self.play({}, f"- ansible.builtin.template:\n"
                      f"    src: {ROLE / 'templates/admit-audit-spiffe-helper.conf.j2'}\n"
                      f"    dest: {dest}\n")
        settings = dict(line.split("=", 1) for line in dest.read_text().splitlines()
                        if "=" in line and not line.startswith("#"))
        settings = {k.strip(): v.strip().strip('"') for k, v in settings.items()}
        self.assertEqual(settings["cert_dir"], "/svid")
        self.assertEqual([settings["svid_file_name"], settings["svid_key_file_name"],
                          settings["svid_bundle_file_name"]], list(FILES))
        self.assertEqual(settings["agent_address"], "/run/spire/sockets/agent.sock")
        self.assertNotIn("include_federated_domains", settings)
        for f in FILES:
            self.assertIn(f"/svid/{f}", SSL)

    def test_spire_entry_selects_the_helper(self):
        entries = yaml.safe_load((ROOT / "ops/ansible/roles/spire/defaults/main.yml").read_text())
        entry = next(e for e in entries["spire_registration_entries"] if e["spiffe_id"] == "admit-audit")
        self.assertEqual(entry["cn_dns_name"], "admit-audit")
        self.assertEqual(entry["selector"], "docker:label:com.docker.compose.service:admit-audit-spiffe-helper")


HELPER = "ghcr.io/spiffe/spiffe-helper:0.10.1@sha256:" + "b" * 64


class DbTlsTasks(PlayCase):
    def vars_(self, on):
        return {"admit_audit_db_tls": on, "compose_dir": str(self.tmp / "compose"),
                "fabric_health_spiffe_helper_image": HELPER,
                "admit_audit_svid_dir": str(self.tmp / "svid"), "admit_audit_uid": os.getuid(),
                "admit_audit_spire_socket_dir": str(self.tmp / "sockets"),
                "_admit_audit_compose_files": ["docker-compose.yml", "docker-compose.admit-audit.yml"]}

    def run_tasks(self, on, ok=True):
        # Outside the role, template looks in the play's templates directory.
        (self.tmp / "templates").mkdir(exist_ok=True)
        shutil.copy(ROLE / "templates/admit-audit-spiffe-helper.conf.j2", self.tmp / "templates")
        return self.play(self.vars_(on), f"- ansible.builtin.include_tasks: {ROLE / 'tasks/db-tls.yml'}\n", ok=ok)

    def with_svid(self):
        (self.tmp / "compose").mkdir(exist_ok=True)
        (self.tmp / "svid").mkdir(exist_ok=True)
        for f in FILES:
            (self.tmp / "svid" / f).write_text("x")

    def test_on_refuses_without_the_agent_socket(self):
        self.with_svid()
        out = self.run_tasks(True, ok=False)
        self.assertIn("agent.sock", out)
        self.assertEqual(self.docker_calls(), [])

    def test_on_starts_the_helper_under_its_profile_and_recreates_only_on_a_new_config(self):
        self.with_svid()
        (self.tmp / "sockets").mkdir()
        (self.tmp / "sockets" / "agent.sock").write_text("")
        up = ["compose", "-f", "docker-compose.yml", "-f", "docker-compose.admit-audit.yml",
              "--profile", "admit-audit-tls", "up", "-d"]
        self.run_tasks(True)
        self.assertEqual(self.docker_calls(), [up + ["--force-recreate", "admit-audit-spiffe-helper"]])
        self.assertTrue((self.tmp / "compose/admit-audit-spiffe-helper.conf").exists())
        self.log.write_text("")
        self.run_tasks(True)
        self.assertEqual(self.docker_calls(), [up + ["admit-audit-spiffe-helper"]])
        self.assertEqual(oct((self.tmp / "svid").stat().st_mode & 0o777), "0o700")

    def test_off_removes_the_helper_its_config_and_the_files_and_keeps_the_directory(self):
        self.with_svid()
        (self.tmp / "compose/admit-audit-spiffe-helper.conf").write_text("x")
        self.run_tasks(False)
        self.assertEqual(self.docker_calls(), [["rm", "--force", "admit-audit-spiffe-helper"]])
        self.assertFalse((self.tmp / "compose/admit-audit-spiffe-helper.conf").exists())
        self.assertTrue((self.tmp / "svid").is_dir())
        self.assertEqual(list((self.tmp / "svid").iterdir()), [])


class Deploy(PlayCase):
    def test_a_non_boolean_switch_is_refused(self):
        task = yaml.safe_dump([task_named("Require admit_audit_db_tls to be a boolean")])
        for value in ("true", "false", "yes", 1):
            self.play({"admit_audit_db_tls": value}, task, ok=False)
        for value in (True, False):
            self.play({"admit_audit_db_tls": value}, task)

    def test_an_unpinned_helper_image_is_refused_before_any_change(self):
        task = yaml.safe_dump([task_named("Require admit-audit's spiffe-helper image pinned by digest when admit_audit_db_tls")])
        names = [t.get("name", "") for t in deploy_tasks()]
        self.assertLess(names.index("Require admit-audit's spiffe-helper image pinned by digest when admit_audit_db_tls"),
                        names.index("Create the admit_audit PG role, set its password and grant (primary only)"))
        out = self.play({"admit_audit_db_tls": True, "fabric_health_spiffe_helper_image": "ghcr.io/spiffe/spiffe-helper:0.10.1"},
                        task, ok=False)
        self.assertIn("pinned by", out)
        self.play({"admit_audit_db_tls": True}, task, ok=False)
        self.play({"admit_audit_db_tls": True, "fabric_health_spiffe_helper_image": HELPER}, task)
        self.play({"admit_audit_db_tls": False}, task)

    def test_env_carries_the_tls_parameters_only_when_on(self):
        block = task_named("Append admit-audit env vars to /opt/mgmt-host/.env")["ansible.builtin.blockinfile"]["block"]
        src = self.tmp / "env.j2"
        src.write_text(block)
        rendered = {}
        for on in (True, False):
            dest = self.tmp / f"env-{on}"
            self.play({"admit_audit_db_tls": on, "admit_audit_password": "pw", "admit_audit_image": "img",
                       "admit_audit_db_ssl_params": SSL, "fabric_health_spiffe_helper_image": HELPER},
                      f"- ansible.builtin.template:\n    src: {src}\n    dest: {dest}\n")
            rendered[on] = dest.read_text()
        self.assertEqual(rendered[False], "ADMIT_AUDIT_PASSWORD=pw\nADMIT_AUDIT_IMAGE=img\n")
        self.assertEqual(rendered[True], rendered[False] + f"ADMIT_AUDIT_DB_SSL={SSL}\n"
                         f"ADMIT_AUDIT_SPIFFE_HELPER_IMAGE={HELPER}\n")

    def test_db_tls_runs_after_env_and_before_admit_audit_comes_up(self):
        names = [t.get("name", "") for t in deploy_tasks()]
        env = names.index("Append admit-audit env vars to /opt/mgmt-host/.env")
        tls = names.index("admit-audit's database client certificate (admit_audit_db_tls)")
        up = names.index("docker compose up -d admit-audit (overlay-aware, service-scoped)")
        self.assertLess(env, tls)
        self.assertLess(tls, up)
        self.assertLess(names.index("Require admit_audit_db_tls to be a boolean"), env)


if __name__ == "__main__":
    unittest.main()
