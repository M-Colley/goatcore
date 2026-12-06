#!/usr/bin/env python3
"""NetBird management starts only once the Hydra it names as its issuer answers.

management-a fetches its OIDCConfigEndpoint's discovery document at start and
exits when it cannot. A site whose management.json names its own Hydra
(auth_oidc_config_endpoint http://hydra:4444/..., a founder, and a joiner since
it keeps its own issuer) deploys the management stack (mgmt-host.yml, standup
phase 5, join-node pass 1) before Ory (ory-deploy.yml). Started then,
management-a restarts in a loop and has not migrated its schema when the next
step reads it.

Now:
- mgmt-host.yml asks, before it brings the stack up, whether management-a is
  running and whether its own Hydra's discovery document answers. When the
  endpoint is the in-compose Hydra, management-a is not running and the
  document does not answer, the stack comes up with management-a created and
  not started (compose up with management-a scaled to 0, then compose create
  management-a; the compose watcher leaves a created container alone); a
  management-a that already runs is brought up as before, so a
  converge of a live site never stops it;
- the restart after a trust-file change does not start a management-a that was
  left created;
- ory-deploy.yml, after the ory role (whose last check waits for that discovery
  document), starts a management-a that is created and not started, and waits
  until it stays running.

Reads the two plays and renders the bring-up commands.
"""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
MGMT = ROOT / "ops/ansible/mgmt-host.yml"
ORY = ROOT / "ops/ansible/ory-deploy.yml"


def deploy_block():
    plays = yaml.safe_load(MGMT.read_text())
    play = next(p for p in plays if p.get("name") == "Deploy management-plane compose stack")
    return play["tasks"][0]["block"]


def by_name(tasks, name):
    found = [t for t in tasks if t.get("name") == name]
    if len(found) != 1:
        raise AssertionError(f"one task named {name!r}, found {len(found)}")
    return found[0]


def cmd(t):
    c = t.get("ansible.builtin.command", t.get("ansible.builtin.shell"))
    return c["cmd"] if isinstance(c, dict) else c


def render(text, **v):
    env = jinja2.Environment()
    env.filters["bool"] = lambda x: x is True or str(x).lower() in ("true", "yes", "1")
    return " ".join(env.from_string(text).render(**v).split())


BASE = dict(phase2=False, _mgmt_acme_overlay={"stat": {"exists": False}},
            _mgmt_lan_tls_overlay={"stat": {"exists": False}})


class TheStackWaitsForTheIssuer(unittest.TestCase):
    def setUp(self):
        self.b = deploy_block()
        self.names = [t.get("name", "") for t in self.b]
        self.up = self.names.index("Bring up stack")

    def test_the_issuer_and_management_a_are_read_before_the_bring_up(self):
        probe = by_name(self.b, "Read whether management-a's own issuer answers")
        running = by_name(self.b, "Read whether management-a is running")
        self.assertLess(self.b.index(probe), self.up)
        self.assertLess(self.b.index(running), self.up)
        uri = probe["ansible.builtin.uri"]
        self.assertIn("/.well-known/openid-configuration", uri["url"])
        self.assertIn("hydra_public_host_port", uri["url"])
        self.assertIn("http://hydra:", str(probe.get("when")))

    def test_the_bring_up_leaves_management_a_created_while_its_issuer_is_down(self):
        up = cmd(self.b[self.up])
        waiting = render(up, _mgmt_wait_for_issuer=True, **BASE)
        self.assertEqual(waiting, "docker compose -f docker-compose.yml up -d --scale management-a=0")
        normal = render(up, _mgmt_wait_for_issuer=False, **BASE)
        self.assertEqual(normal, "docker compose -f docker-compose.yml up -d")
        create = by_name(self.b, "Create management-a, not started, while its issuer does not answer")
        self.assertEqual(self.b.index(create), self.up + 1)
        self.assertEqual(render(cmd(create), **BASE), "docker compose -f docker-compose.yml create management-a")
        self.assertIn("_mgmt_wait_for_issuer", str(create.get("when")))

    def test_the_wait_is_decided_from_the_endpoint_the_issuer_and_the_container(self):
        fact = by_name(self.b, "Decide whether management-a waits for its issuer")
        expr = str(fact["ansible.builtin.set_fact"]["_mgmt_wait_for_issuer"])
        for word in ("auth_oidc_config_endpoint", "http://hydra:", "_mgmt_issuer_probe", "_mgmt_management_running"):
            self.assertIn(word, expr)
        # Only the A node waits. A pair's B node keeps Ory stopped until failover and its
        # management-a restarts in a loop until it is promoted, then runs: left created,
        # nothing would start it at promotion.
        self.assertIn("router_role", expr)
        self.assertLess(self.b.index(fact), self.up)

    def test_the_trust_restart_does_not_start_a_waiting_management_a(self):
        t = by_name(self.b, "Restart management-a after its trusted CA files changed")
        self.assertIn("_mgmt_wait_for_issuer", str(t.get("when")))


class OryStartsManagementOnceTheIssuerAnswers(unittest.TestCase):
    def play(self):
        return next(p for p in yaml.safe_load(ORY.read_text()) if p.get("name") == "Deploy Ory (Kratos + Hydra) to mgmt-host")

    def test_post_tasks_start_a_created_management_a_and_wait_for_it(self):
        post = self.play().get("post_tasks", [])
        start = by_name(post, "Start management-a now that its issuer answers")
        self.assertEqual(cmd(start).split(), ["docker", "start", "management-a"])
        self.assertIn("created", str(start.get("when")))
        wait = by_name(post, "Wait until management-a stays running")
        self.assertLess(post.index(start), post.index(wait))
        self.assertIn("_ory_is_primary", str(start.get("when")))

    def run_wait(self, inspect_out):
        wait = by_name(self.play().get("post_tasks", []), "Wait until management-a stays running")
        script = jinja2.Environment().from_string(cmd(wait)).render()
        with tempfile.TemporaryDirectory() as t:
            docker = Path(t) / "docker"
            docker.write_text(
                "#!/bin/sh\n"
                f'[ "$1" = inspect ] && {{ echo "{inspect_out}"; exit 0; }}\n'
                '[ "$1" = logs ] && { echo \'level=fatal msg="failed to fetch the OIDC configuration"\'; exit 0; }\n'
                "exit 2\n")
            docker.chmod(0o755)
            env = dict(os.environ, PATH=f"{t}:{os.environ['PATH']}")
            return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)

    def test_a_failed_start_names_the_state_and_the_last_log_lines(self):
        r = self.run_wait("restarting 1")
        self.assertNotEqual(r.returncode, 0)
        out = r.stdout + r.stderr
        self.assertIn("restarting 1", out)
        self.assertIn("failed to fetch the OIDC configuration", out)

    def test_a_start_that_holds_passes(self):
        self.assertEqual(self.run_wait("running 0").returncode, 0)


if __name__ == "__main__":
    unittest.main()
