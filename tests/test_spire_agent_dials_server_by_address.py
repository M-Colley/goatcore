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


class RoleKeepsAgentWithServer(unittest.TestCase):
    """A server recreated by `up -d spire-server` alone leaves the agent in
    the removed container's namespace, and `docker restart spire-agent` then
    fails. The role names the agent whenever it brings the server up."""

    def test_agent_existence_is_read_before_the_server_comes_up(self):
        main = tasks("main.yml")
        names = [t.get("name") for t in main]
        probe = named(main, "spire | whether the spire-agent container exists")
        self.assertLess(names.index(probe["name"]), names.index("spire | up spire-server"))
        self.assertEqual(probe["ansible.builtin.command"]["argv"],
                         ["docker", "container", "inspect", "spire-agent"])
        self.assertEqual(probe.get("register"), "spire_agent_container")
        self.assertIs(probe.get("failed_when"), False)
        self.assertIs(probe.get("changed_when"), False)

    def test_server_up_names_the_agent_when_it_exists(self):
        cmd = named(tasks("main.yml"), "spire | up spire-server")["ansible.builtin.command"]["cmd"]
        self.assertIn("-f docker-compose.spire-bundle.yml up -d spire-server", cmd)
        self.assertIn("{{ ' spire-agent' if spire_agent_container.rc == 0 else '' }}", cmd)


class ReloadRestartsTheAgent(unittest.TestCase):
    """server-conf-reload.yml restarts spire-server with `docker restart`; the
    agent then restarts into the server's new namespace, if it exists.
    Runs the tasks on localhost with a stand-in docker that logs each call."""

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
            "if [ \"$1 $2\" = \"container inspect\" ]; then exit \"$AGENT_INSPECT_RC\"; fi\n")
        docker.chmod(0o755)
        (self.tmp / "server.conf").write_text("server {}\n")

    def run_reload(self, conf_changed, agent_exists):
        log = self.tmp / "docker.log"
        log.write_text("")
        play = self.tmp / "play.yml"
        play.write_text(textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars:
                spire_config_dir: {self.tmp}
                spire_server_conf: {json.dumps({"changed": conf_changed})}
              tasks:
                - ansible.builtin.import_tasks: {TASKS / 'server-conf-reload.yml'}
            """))
        env = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1",
                   FAKE_LOG=str(log), AGENT_INSPECT_RC="0" if agent_exists else "1")
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)],
                           env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return [l for l in log.read_text().splitlines() if l.startswith("restart ")]

    def test_server_restart_restarts_the_agent_after_it(self):
        self.assertEqual(self.run_reload(True, True), ["restart spire-server", "restart spire-agent"])

    def test_no_agent_container_restarts_only_the_server(self):
        self.assertEqual(self.run_reload(True, False), ["restart spire-server"])

    def test_no_server_restart_restarts_nothing(self):
        self.assertEqual(self.run_reload(False, True), [])


if __name__ == "__main__":
    unittest.main()
