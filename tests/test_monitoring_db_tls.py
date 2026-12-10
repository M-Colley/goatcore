"""postgres-exporter's database client certificate (design row 5).

docs/design/validated-encryption-every-hop.md row 5: every database client
connects with sslmode=verify-full and a SPIFFE client certificate. The
postgres-exporter has two deployers, the observability role (mgmt-host overlay
docker-compose.obs.yml) and obs.yml (the goat-obs stack). One switch,
postgres_exporter_db_tls, serves both: each puts the TLS parameters into
POSTGRES_EXPORTER_DB_SSL in its .env, which the exporter's DSN reads (unset is
sslmode=disable), and starts postgres-exporter-spiffe-helper through
ops/ansible/tasks/postgres-exporter-db-tls.yml, which writes the `monitoring`
SVID into the directory the exporter mounts read only as /svid.

Checked:
  - both compose files: the helper is profile-gated, runs as the exporter
    image's user (65534) with no network, no capabilities and a variable memory
    ceiling; the exporter mounts the SVID directory read only; `docker compose
    config` without the variable or the profile gives sslmode=disable and no
    helper, and with both gives the TLS parameters and the helper;
  - the helper configuration names the three files the DSN reads and no
    federated bundles; the one SPIRE entry selects the helper by its compose
    label, which both compose files share;
  - the assert task refuses a non-boolean switch and sets the facts;
  - the shared tasks on: refuse without the agent socket before starting
    anything; start the helper under its profile with the caller's compose
    files, recreating it only when its configuration changed; off: remove the
    helper container, its configuration and the SVID files, and keep the
    directory the exporter mounts;
  - each deployer writes POSTGRES_EXPORTER_DB_SSL only when the switch is on,
    runs the assert before its .env and the shared tasks after .env and before
    the exporter comes up, and passes paths that match its compose file.

Run: python3 -m pytest tests/test_monitoring_db_tls.py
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
TASKS = ROOT / "ops/ansible/tasks/postgres-exporter-db-tls.yml"
ASSERT = ROOT / "ops/ansible/tasks/postgres-exporter-db-tls-assert.yml"
ROLE = ROOT / "ops/ansible/roles/observability"
OBS_PLAY = ROOT / "ops/ansible/obs.yml"
MGMT_OVERLAY = ROOT / "ops/compose/mgmt-host/docker-compose.obs.yml"
GOAT_OBS = ROOT / "ops/compose/goat-obs/docker-compose.yml"
SSL = ("sslmode=verify-full&sslcert=/svid/monitoring-cert.pem"
       "&sslkey=/svid/monitoring-key.pem&sslrootcert=/svid/spire-bundle.pem")
FILES = ("monitoring-cert.pem", "monitoring-key.pem", "spire-bundle.pem")
HELPER = "postgres-exporter-spiffe-helper"
HELPER_IMAGE = "ghcr.io/spiffe/spiffe-helper:0.10.1@sha256:" + "b" * 64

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


def role_tasks():
    return yaml.safe_load((ROLE / "tasks/main.yml").read_text())


def obs_tasks():
    play = yaml.safe_load(OBS_PLAY.read_text())[0]
    return play.get("pre_tasks", []) + play.get("tasks", [])


def named(tasks, name):
    return next(t for t in tasks if t.get("name") == name)


def compose_services(path):
    # goat-obs's compose file is an Ansible template; its only Jinja is the
    # storage trust mount, a block that renders to nothing with the default.
    text = re.sub(r"\{%.*?%\}.*?\{%.*?%\}\n", "", path.read_text(), flags=re.S)
    return yaml.safe_load(text)["services"]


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
        # The tasks run with become; here the test user owns every path.
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-e", "ansible_become=false",
                            str(self.tmp / "play.yml")], env=env, capture_output=True, text=True)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        else:
            self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def docker_calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]


class ComposeFiles(unittest.TestCase):
    CASES = (
        (MGMT_OVERLAY, "/netbird?", "/opt/docker-data/postgres-exporter-svid"),
        (GOAT_OBS, "/postgres?",
         "/opt/docker-data/${OBS_PREFIX:?set OBS_PREFIX in .env}-postgres-exporter-svid"),
    )

    def test_helper_is_profile_gated_and_least_privileged(self):
        for path, _, svid in self.CASES:
            with self.subTest(path.name):
                h = compose_services(path)[HELPER]
                self.assertEqual(h["profiles"], ["postgres-exporter-tls"])
                self.assertEqual(h["user"], "65534:65534")
                self.assertEqual(h["network_mode"], "none")
                self.assertEqual(h["cap_drop"], ["ALL"])
                self.assertIn("@sha256:", h["image"])
                limits = h["deploy"]["resources"]
                self.assertEqual(limits["limits"]["memory"], "${POSTGRES_EXPORTER_SPIFFE_HELPER_MEMORY:-64M}")
                self.assertEqual(limits["reservations"]["memory"],
                                 "${POSTGRES_EXPORTER_SPIFFE_HELPER_MEMORY_RESERVATION:-16M}")
                self.assertIn(f"{svid}:/svid", h["volumes"])
                self.assertIn("/run/spire/sockets:/run/spire/sockets:ro", h["volumes"])
                self.assertIn("./postgres-exporter-spiffe-helper.conf:/etc/spiffe-helper/helper.conf:ro",
                              h["volumes"])

    def test_exporter_reads_the_svid_read_only_and_tls_from_env(self):
        for path, db, svid in self.CASES:
            with self.subTest(path.name):
                e = compose_services(path)["postgres-exporter"]
                self.assertIn(f"{svid}:/svid:ro", e["volumes"])
                self.assertTrue(e["environment"]["DATA_SOURCE_NAME"].endswith(
                    db + "${POSTGRES_EXPORTER_DB_SSL:-sslmode=disable}"))

    def test_compose_config_off_and_on(self):
        if not shutil.which("docker") or subprocess.run(["docker", "compose", "version"],
                                                        capture_output=True).returncode != 0:
            self.skipTest("docker compose is required")
        env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"),
               "POSTGRES_EXPORTER_PASSWORD": "p" * 16, "SITE_NAME": "zagros-a",
               "OBS_PREFIX": "zagros-a-obs", "PEER_NODE_EXPORTER_TARGET": "192.0.2.1:9100",
               "PEER_SIGNAL_METRICS_TARGET": "192.0.2.1:9090",
               "GRAFANA_ADMIN_PASSWORD": "g" * 16, "GRAFANA_SERVER_DOMAIN": "grafana.zagros.example.org",
               "GRAFANA_OIDC_CLIENT_ID": "grafana", "GRAFANA_OIDC_CLIENT_SECRET": "s" * 16,
               "GRAFANA_OIDC_ISSUER_URL": "https://oauth2.zagros.example.org",
               "GRAFANA_OIDC_HYDRA_HOST": "oauth2.zagros.example.org:192.0.2.1",
               "NODE_EXPORTER_LISTEN_ADDR": "172.17.0.1",
               "BLACKBOX_EXTRA_PROBE_HOST": "x.invalid:127.0.0.1"}
        for path, db, _ in self.CASES:
            with self.subTest(path.name), tempfile.TemporaryDirectory() as d:
                rendered = Path(d) / "compose.yml"
                rendered.write_text(re.sub(r"\{%.*?%\}.*?\{%.*?%\}\n", "", path.read_text(), flags=re.S))
                required = set(re.findall(r"\$\{([A-Z0-9_]+):\?", rendered.read_text()))
                self.assertLessEqual(required, set(env))
                # Both files join the mgmt network; the overlay also waits on
                # postgres-a. A stand-in base for the two.
                base = Path(d) / "base.yml"
                base.write_text(yaml.safe_dump({
                    "networks": {"mgmt": {}},
                    "services": {"postgres-a": {"image": "registry.example/pg@sha256:" + "b" * 64,
                                                "healthcheck": {"test": ["CMD", "true"]}}}}))

                def config(extra_env, *args):
                    r = subprocess.run(["docker", "compose", "--project-directory", d, "-f", str(base),
                                        "-f", str(rendered), *args,
                                        "config", "--format", "json", "--no-path-resolution"],
                                       env=dict(env, **extra_env), capture_output=True, text=True)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    return json.loads(r.stdout)["services"]

                off = config({})
                self.assertNotIn(HELPER, off)
                self.assertTrue(off["postgres-exporter"]["environment"]["DATA_SOURCE_NAME"]
                                .endswith(db + "sslmode=disable"))
                on = config({"POSTGRES_EXPORTER_DB_SSL": SSL}, "--profile", "postgres-exporter-tls")
                self.assertIn(HELPER, on)
                self.assertTrue(on["postgres-exporter"]["environment"]["DATA_SOURCE_NAME"]
                                .endswith(db + SSL))

    def test_spire_entry_selects_the_helper_of_both_files(self):
        entries = yaml.safe_load((ROOT / "ops/ansible/roles/spire/defaults/main.yml").read_text())
        entry = next(e for e in entries["spire_registration_entries"] if e["spiffe_id"] == "monitoring")
        self.assertEqual(entry["cn_dns_name"], "monitoring")
        self.assertEqual(entry["selector"], f"docker:label:com.docker.compose.service:{HELPER}")


class HelperConfig(PlayCase):
    def test_writes_the_dsn_files_and_this_site_bundle_only(self):
        content = named(yaml.safe_load(TASKS.read_text()),
                        "postgres-exporter database TLS | spiffe-helper config")["ansible.builtin.copy"]["content"]
        settings = dict(line.split("=", 1) for line in content.splitlines()
                        if "=" in line and not line.startswith("#"))
        settings = {k.strip(): v.strip().strip('"') for k, v in settings.items()}
        self.assertEqual(settings["cert_dir"], "/svid")
        self.assertEqual([settings["svid_file_name"], settings["svid_key_file_name"],
                          settings["svid_bundle_file_name"]], list(FILES))
        self.assertEqual(settings["agent_address"], "/run/spire/sockets/agent.sock")
        self.assertNotIn("include_federated_domains", settings)
        for f in FILES:
            self.assertIn(f"/svid/{f}", SSL)


class AssertTask(PlayCase):
    def test_a_non_boolean_switch_is_refused(self):
        task = f"- ansible.builtin.include_tasks: {ASSERT}\n"
        for value in ("true", "false", "yes", 1):
            self.play({"postgres_exporter_db_tls": value}, task, ok=False)
        for value in (True, False):
            self.play({"postgres_exporter_db_tls": value, "fabric_health_spiffe_helper_image": HELPER_IMAGE}, task)

    def test_on_refuses_a_helper_image_not_pinned_by_digest(self):
        task = f"- ansible.builtin.include_tasks: {ASSERT}\n"
        out = self.play({"postgres_exporter_db_tls": True,
                         "fabric_health_spiffe_helper_image": "ghcr.io/spiffe/spiffe-helper:0.10.1"}, task, ok=False)
        self.assertIn("pinned by digest", out)
        self.play({"postgres_exporter_db_tls": True}, task, ok=False)
        self.play({"postgres_exporter_db_tls": False}, task)

    def test_sets_the_switch_false_when_unset_and_the_parameters(self):
        out = self.play({}, f"- ansible.builtin.include_tasks: {ASSERT}\n"
                            "- ansible.builtin.debug:\n"
                            "    msg: \"SWITCH={{ _pedt_db_tls | to_json }} SSL={{ _pedt_db_ssl }}\"\n")
        self.assertIn("SWITCH=false SSL=" + SSL, out)


class SharedTasks(PlayCase):
    def vars_(self, on):
        return {"pedt_on": on, "pedt_compose_dir": str(self.tmp / "compose"),
                "pedt_svid_dir": str(self.tmp / "svid"), "pedt_helper": "zagros-a-obs-" + HELPER,
                "pedt_compose_files": ["docker-compose.yml", "docker-compose.obs.yml"],
                "postgres_exporter_uid": os.getuid(),
                "postgres_exporter_spire_socket_dir": str(self.tmp / "sockets")}

    def run_tasks(self, on, ok=True):
        return self.play(self.vars_(on), f"- ansible.builtin.include_tasks: {TASKS}\n", ok=ok)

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
        up = ["compose", "-f", "docker-compose.yml", "-f", "docker-compose.obs.yml",
              "--profile", "postgres-exporter-tls", "up", "-d"]
        self.run_tasks(True)
        self.assertEqual(self.docker_calls(), [up + ["--force-recreate", HELPER]])
        self.assertTrue((self.tmp / "compose/postgres-exporter-spiffe-helper.conf").exists())
        self.log.write_text("")
        self.run_tasks(True)
        self.assertEqual(self.docker_calls(), [up + [HELPER]])
        self.assertEqual(oct((self.tmp / "svid").stat().st_mode & 0o777), "0o700")

    def test_off_removes_the_helper_its_config_and_the_files_and_keeps_the_directory(self):
        self.with_svid()
        (self.tmp / "compose/postgres-exporter-spiffe-helper.conf").write_text("x")
        self.run_tasks(False)
        self.assertEqual(self.docker_calls(), [["rm", "--force", "zagros-a-obs-" + HELPER]])
        self.assertFalse((self.tmp / "compose/postgres-exporter-spiffe-helper.conf").exists())
        self.assertTrue((self.tmp / "svid").is_dir())
        self.assertEqual(list((self.tmp / "svid").iterdir()), [])


class Deployers(PlayCase):
    ASSERT_NAME = "postgres-exporter's database TLS switch (postgres_exporter_db_tls)"
    TLS_NAME = "postgres-exporter's database client certificate (postgres_exporter_db_tls)"

    def render(self, template, vars_):
        src, dest = self.tmp / "t.j2", self.tmp / "out"
        src.write_text(template)
        self.play(vars_, f"- ansible.builtin.template:\n    src: {src}\n    dest: {dest}\n")
        return dest.read_text()

    def test_observability_env_carries_the_tls_parameters_only_when_on(self):
        block = named(role_tasks(), "Append observability env vars to /opt/mgmt-host/.env")[
            "ansible.builtin.blockinfile"]["block"]
        base = {"peer_node_exporter_target": "a", "peer_signal_metrics_target": "b",
                "postgres_exporter_password": "pw", "pg_monitoring_spock_databases": ["netbird"],
                "_pedt_db_ssl": SSL, "_pedt_helper_image": HELPER_IMAGE}
        off = self.render(block, dict(base, _pedt_db_tls=False))
        on = self.render(block, dict(base, _pedt_db_tls=True))
        self.assertNotIn("POSTGRES_EXPORTER_DB_SSL", off)
        self.assertEqual(on, off + f"POSTGRES_EXPORTER_DB_SSL={SSL}\nPOSTGRES_EXPORTER_SPIFFE_HELPER_IMAGE={HELPER_IMAGE}\n")

    def test_obs_env_carries_the_tls_parameters_only_when_on(self):
        content = named(obs_tasks(), "Render the obs stack .env (mode 0600)")["ansible.builtin.copy"]["content"]
        base = {"site_id": "zagros-a", "obs_prefix": "zagros-a-obs", "grafana_admin_password": "g",
                "grafana_server_domain": "d", "grafana_oidc_client_id": "c",
                "operator_idp_grafana_client_secret": "s", "grafana_oidc_issuer_url": "u",
                "site_dns_zone": "example.org", "mesh_ip_a": "192.0.2.1",
                "postgres_exporter_password": "pw", "_docker_bridge_gw": {"stdout": "172.17.0.1"},
                "_pedt_db_ssl": SSL, "_pedt_helper_image": HELPER_IMAGE}
        off = self.render(content, dict(base, _pedt_db_tls=False))
        on = self.render(content, dict(base, _pedt_db_tls=True))
        self.assertNotIn("POSTGRES_EXPORTER_DB_SSL", off)
        tls = f"POSTGRES_EXPORTER_DB_SSL={SSL}\nPOSTGRES_EXPORTER_SPIFFE_HELPER_IMAGE={HELPER_IMAGE}\n"
        self.assertIn(f"POSTGRES_EXPORTER_PASSWORD=pw\n{tls}", on)
        self.assertEqual(on.replace(tls, ""), off)

    def test_the_switch_and_image_are_checked_before_either_deployer_changes_anything(self):
        # The assert reads variables only, so it runs first: as the first
        # pre_task of obs.yml and as the role's first task.
        play = yaml.safe_load(OBS_PLAY.read_text())[0]
        self.assertEqual(play["pre_tasks"][0].get("name"), self.ASSERT_NAME)
        self.assertEqual(role_tasks()[0].get("name"), self.ASSERT_NAME)

    def test_order_in_each_deployer(self):
        for tasks, env, up in (
                (role_tasks(), "Append observability env vars to /opt/mgmt-host/.env",
                 "docker compose up -d with observability overlay (overlay-aware, service-scoped)"),
                (obs_tasks(), "Render the obs stack .env (mode 0600)", "docker compose up -d")):
            names = [t.get("name", "") for t in tasks]
            with self.subTest(env):
                self.assertLess(names.index(self.ASSERT_NAME), names.index(env))
                self.assertLess(names.index(env), names.index(self.TLS_NAME))
                self.assertLess(names.index(self.TLS_NAME), names.index(up))

    def test_each_deployer_passes_its_compose_files_paths(self):
        role = named(role_tasks(), self.TLS_NAME)["vars"]
        self.assertEqual(role["pedt_svid_dir"], "/opt/docker-data/postgres-exporter-svid")
        self.assertEqual(role["pedt_helper"], HELPER)
        self.assertEqual(role["pedt_compose_files"], "{{ _obs_compose_files }}")
        obs = named(obs_tasks(), self.TLS_NAME)["vars"]
        self.assertEqual(obs["pedt_svid_dir"], "/opt/docker-data/{{ obs_prefix }}-postgres-exporter-svid")
        self.assertEqual(obs["pedt_helper"], "{{ obs_prefix }}-" + HELPER)
        self.assertEqual(obs["pedt_compose_files"], ["docker-compose.yml"])
        # obs_prefix is OBS_PREFIX in .env, which goat-obs's compose file names.
        self.assertEqual(compose_services(GOAT_OBS)[HELPER]["container_name"],
                         "${OBS_PREFIX:?set OBS_PREFIX in .env}-" + HELPER)
        for vars_ in (role, obs):
            self.assertIn("'postgres-exporter' in", vars_["pedt_on"])

    def test_observability_role_brings_up_with_the_same_compose_files(self):
        up = named(role_tasks(), "docker compose up -d with observability overlay (overlay-aware, service-scoped)")
        self.assertIn("{{ _obs_compose_files | join(' -f ') }}", up["ansible.builtin.command"]["cmd"])

    def test_role_default_is_off(self):
        defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
        self.assertIs(defaults["postgres_exporter_db_tls"], False)


if __name__ == "__main__":
    unittest.main()
