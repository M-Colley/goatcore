"""The co-located spire-agent reaches spire-server without a DNS question.

Dialled by the name "spire-server", the agent's gRPC resolver asks for the SRV
record _grpclb._tcp.spire-server, which Docker's DNS forwards to the host's
upstream resolver. The agent runs in the server's network namespace and dials
127.0.0.1 instead, and Compose restarts it with the server.
"""

import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest

import jinja2
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "ops/ansible/roles/spire/templates"
COMPOSE = ROOT / "ops/compose/mgmt-host/docker-compose.spire.yml"
TASKS = ROOT / "ops/ansible/roles/spire/tasks"

VARS = {
    "ansible_managed": "managed",
    "spire_log_level": "INFO",
    "spire_trust_domain": "zagros.example.org",
    "spire_agent_server_address": "192.0.2.10",
    "spire_agent_server_port": "8081",
    "spire_agent_trust_bundle_path": "/opt/spire/config/bundle.pem",
}


def render(agent_only):
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(TEMPLATES)),
                             undefined=jinja2.StrictUndefined)
    env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).lower() in ("true", "yes", "1")
    return env.get_template("agent.conf.j2").render(dict(VARS, spire_agent_only=agent_only))


def setting(conf, key):
    return re.findall(rf'^\s*{key}\s*=\s*"([^"]*)"', conf, re.MULTILINE)


class AgentConf(unittest.TestCase):
    def test_colocated_agent_dials_loopback(self):
        conf = render(False)
        self.assertEqual(setting(conf, "server_address"), ["127.0.0.1"])
        self.assertEqual(setting(conf, "server_port"), ["8081"])

    def test_agent_only_host_keeps_its_configured_address(self):
        conf = render(True)
        self.assertEqual(setting(conf, "server_address"), ["192.0.2.10"])


class ComposeShape(unittest.TestCase):
    def setUp(self):
        self.agent = yaml.safe_load(COMPOSE.read_text())["services"]["spire-agent"]

    def test_agent_shares_the_server_network_namespace(self):
        self.assertEqual(self.agent.get("network_mode"), "service:spire-server")
        self.assertNotIn("networks", self.agent)

    def test_compose_restarts_the_agent_with_the_server(self):
        dep = self.agent["depends_on"]["spire-server"]
        self.assertEqual(dep.get("condition"), "service_healthy")
        self.assertIs(dep.get("restart"), True)

    def test_agent_has_a_healthcheck(self):
        test = self.agent["healthcheck"]["test"]
        self.assertEqual(test[:3], ["CMD", "/opt/spire/bin/spire-agent", "healthcheck"])
        self.assertIn("/run/spire/sockets/agent.sock", test)


def tasks(name):
    return yaml.safe_load((TASKS / name).read_text())


def named(task_list, name):
    found = [t for t in task_list if t.get("name") == name]
    assert len(found) == 1, (name, len(found))
    return found[0]


class RoleBringsTheAgentUpWithAHealthyServer(unittest.TestCase):
    """The agent runs in the server's network namespace. The role brings the
    server up, waits (bounded) for it to report healthy, and only then runs an
    `up` naming both services, so a server it recreated takes the agent with
    it. A server that never reports healthy is refused with X-ANSIBLE-007 and
    the agent is left as it was: an `up` naming the agent while the server is
    not healthy would replace a running agent with one that never starts.

    Runs main.yml's tasks of that name on localhost with a stand-in docker
    that logs each call."""

    TASK_NAMES = [
        "spire | whether the spire-agent container exists",
        "spire | up spire-server",
        "spire | wait for spire-server healthcheck",
        "spire | refuse when spire-server never reports healthy",
        "spire | up spire-agent with the healthy spire-server",
    ]

    def setUp(self):
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                self.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
            self.skipTest("ansible-playbook is required")
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "bin").mkdir()
        docker = self.tmp / "bin/docker"
        docker.write_text(
            "#!/bin/sh\n"
            "echo \"$@\" >> \"$FAKE_LOG\"\n"
            "if [ \"$1 $2\" = \"container inspect\" ]; then exit \"$AGENT_INSPECT_RC\"; fi\n"
            "if [ \"$1\" = inspect ]; then echo \"$RECORDED_HEALTH\"; exit 0; fi\n"
            "if [ \"$1\" = exec ]; then exit \"$HEALTH_RC\"; fi\n")
        docker.chmod(0o755)
        main = tasks("main.yml")
        picked = [named(main, n) for n in self.TASK_NAMES]
        (self.tmp / "tasks.yml").write_text(yaml.safe_dump(picked, sort_keys=False))

    def run_role(self, agent_exists, healthy, recorded=None, check=False):
        log = self.tmp / "docker.log"
        log.write_text("")
        play = self.tmp / "play.yml"
        play.write_text(textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars:
                spire_compose_dir: {self.tmp}
                spire_bin_dir: /opt/spire/bin
                spire_server_health_retries: 2
                spire_server_health_delay_s: 0
              tasks:
                - ansible.builtin.import_tasks: {self.tmp / 'tasks.yml'}
            """))
        env = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1",
                   FAKE_LOG=str(log), AGENT_INSPECT_RC="0" if agent_exists else "1",
                   HEALTH_RC="0" if healthy else "1",
                   RECORDED_HEALTH=recorded or ("healthy" if healthy else "unhealthy"))
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)] + (["--check"] if check else []),
                           env=env, capture_output=True, text=True)
        ups = [l.split(" up -d ", 1)[1] for l in log.read_text().splitlines()
               if l.startswith("compose ") and " up -d " in l]
        return r, ups

    def test_existing_agent_comes_up_after_the_server_is_healthy(self):
        r, ups = self.run_role(agent_exists=True, healthy=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ups, ["spire-server", "spire-server spire-agent"])

    def test_unhealthy_server_is_refused_and_the_agent_left_alone(self):
        r, ups = self.run_role(agent_exists=True, healthy=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("X-ANSIBLE-007", r.stdout + r.stderr)
        self.assertEqual(ups, ["spire-server"])

    def test_a_server_docker_still_records_unhealthy_is_refused(self):
        # The server answers its own healthcheck again, but Docker has not run
        # its next check (30 s interval): Compose's service_healthy gate reads
        # the recorded status, so an up naming the agent would leave it created.
        r, ups = self.run_role(agent_exists=True, healthy=True, recorded="unhealthy")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("X-ANSIBLE-007", r.stdout + r.stderr)
        self.assertEqual(ups, ["spire-server"])

    def test_the_refusal_counts_every_check(self):
        # Ansible makes retries + 1 attempts; the test play sets retries 2.
        r, _ = self.run_role(agent_exists=True, healthy=False)
        self.assertIn("in 3 checks", " ".join((r.stdout + r.stderr).split()))

    def test_check_mode_neither_waits_nor_refuses(self):
        # Under --check the command tasks do not run, so the wait has no
        # status to read; a check run must not report a refusal.
        r, ups = self.run_role(agent_exists=True, healthy=False, check=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("X-ANSIBLE-007", r.stdout + r.stderr)
        self.assertEqual(ups, [])

    def test_no_agent_yet_brings_up_the_server_only(self):
        r, ups = self.run_role(agent_exists=False, healthy=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(ups, ["spire-server"])

    def test_the_wait_is_bounded_by_role_defaults(self):
        defaults = yaml.safe_load((ROOT / "ops/ansible/roles/spire/defaults/main.yml").read_text())
        # Covers the server's 20 s start period and two 30 s healthcheck
        # intervals: (retries) x delay >= 80 s.
        self.assertGreaterEqual(defaults["spire_server_health_retries"] * defaults["spire_server_health_delay_s"], 80)
        self.assertEqual(defaults["spire_server_health_retries"], 15)
        self.assertEqual(defaults["spire_server_health_delay_s"], 6)


class ReloadRestartsOnlyTheServer(unittest.TestCase):
    """server-conf-reload.yml restarts spire-server with `docker restart` and
    nothing else: the agent rejoins the server's new namespace in the role's
    `up` after the health wait."""

    def test_reload_names_only_the_server(self):
        reload = tasks("server-conf-reload.yml")
        restarts = [t["ansible.builtin.command"]["argv"] for t in reload
                    if "ansible.builtin.command" in t and "argv" in t["ansible.builtin.command"]]
        self.assertEqual(restarts, [["docker", "restart", "spire-server"]])

if __name__ == "__main__":
    unittest.main()
