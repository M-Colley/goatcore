#!/usr/bin/env python3
"""The admit door's sign-in starts: oauth2-proxy accepts the configuration
external-service.yml gives it.

ADR 1254. door-admit decides from the claims of the ID token the sign-in
passes in the Authorization header (oauth2_proxy_surface_pass_id_token), so
the session must keep the token. oauth2-proxy refuses to start with
OAUTH2_PROXY_PASS_AUTHORIZATION_HEADER and OAUTH2_PROXY_SESSION_COOKIE_MINIMAL
together ("id_token claim for header "Authorization" requires oauth tokens in
sessions").

The test takes the sign-in task's vars from the admit-door play itself, renders
the role's env file with them, and starts the image the role runs on that env
file with no network: the configuration passes when oauth2-proxy logs
"OAuthProxy configured", and fails when it exits with "invalid configuration".

Run: python3 ops/ansible/tests/admit-door-signin/test_admit_door_signin.py
GOAT_TEST_REQUIRE_ANSIBLE=1 and GOAT_TEST_REQUIRE_DOCKER=1 turn a missing tool
into a failure instead of a skip.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid

import yaml

ANSIBLE = Path(__file__).resolve().parents[2]
PLAY = ANSIBLE / "external-service.yml"
ROLE = ANSIBLE / "roles/oauth2-proxy-surface"
ENV = ROLE / "templates/oauth2-proxy-surface.env.j2"
DEFAULTS = ROLE / "defaults/main.yml"

# An admit-door declaration in the example goatnet, as a service owner writes it.
EXT = {
    "name": "wiki",
    "door": "admit",
    "door_secrets": {"client_secret_env": "PROBE_WIKI_CLIENT_SECRET",
                     "cookie_secret_env": "PROBE_WIKI_COOKIE_SECRET"},
}
SECRETS = {"PROBE_WIKI_CLIENT_SECRET": "c" * 32, "PROBE_WIKI_COOKIE_SECRET": "k" * 32}
GOATNET = {"site_id": "zagros-b", "site_dns_zone": "zagros.example.org", "mesh_ip_a": "100.127.0.1"}


def signin_task_vars():
    """The vars the admit-door play gives the oauth2-proxy-surface role."""
    plays = yaml.safe_load(PLAY.read_text())
    for play in plays:
        for task in play.get("tasks", []):
            inc = task.get("ansible.builtin.include_role", {})
            if inc.get("name") == "oauth2-proxy-surface" and "ext.name" in str(task.get("vars", {})):
                return task["vars"]
    raise AssertionError("external-service.yml has no task including oauth2-proxy-surface for an admit door")


def render_env(task_vars):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        play = Path(tmp) / "render.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False, "connection": "local",
            "vars_files": [str(DEFAULTS)],
            "vars": dict(GOATNET, ext=EXT,
                         admit_door_hostname="wiki.%s.%s" % (GOATNET["site_id"], GOATNET["site_dns_zone"])),
            # Task vars, as include_role vars, outrank the role defaults.
            "tasks": [{"ansible.builtin.copy": {
                "content": "{{ lookup('ansible.builtin.template', '%s') }}" % ENV,
                "dest": str(out), "mode": "0644"}, "vars": task_vars}],
        }]))
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False",
                   ANSIBLE_INVENTORY_UNPARSED_WARNING="False", **SECRETS)
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)],
                           capture_output=True, text=True, env=env, cwd=ANSIBLE)
        if p.returncode != 0:
            raise AssertionError(p.stdout + p.stderr)
        return out.read_text()


def env_lines(text):
    return dict(l.split("=", 1) for l in text.splitlines() if l and not l.startswith("#") and "=" in l)


def role_image():
    return yaml.safe_load(DEFAULTS.read_text())["oauth2_proxy_surface_image"]


def oauth2_proxy_accepts(image, env_text, wait=30):
    """Start image on the env file with no network; (accepted, log)."""
    with tempfile.TemporaryDirectory() as tmp:
        env_file = Path(tmp) / "door.env"
        env_file.write_text(env_text)
        name = "admit-door-signin-test-%s" % uuid.uuid4().hex[:8]
        # Without discovery the provider is configured from these three URLs and
        # nothing is fetched at start.
        run = subprocess.run(
            ["docker", "run", "-d", "--name", name, "--network", "none", "--env-file", str(env_file),
             "-e", "OAUTH2_PROXY_SKIP_OIDC_DISCOVERY=true",
             "-e", "OAUTH2_PROXY_LOGIN_URL=https://issuer.invalid/authorize",
             "-e", "OAUTH2_PROXY_REDEEM_URL=https://issuer.invalid/token",
             "-e", "OAUTH2_PROXY_OIDC_JWKS_URL=https://issuer.invalid/jwks", image],
            capture_output=True, text=True)
        if run.returncode != 0:
            raise AssertionError("docker run failed: " + run.stderr)
        def logs():
            p = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
            return p.stdout + p.stderr

        try:
            deadline = time.time() + wait
            while time.time() < deadline:
                running = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", name],
                                         capture_output=True, text=True).stdout.strip() == "true"
                log = logs()
                if "OAuthProxy configured" in log:
                    return True, log
                if not running:
                    return False, logs()
                time.sleep(0.5)
            return False, logs()
        finally:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def require(tool, flag):
    if shutil.which(tool):
        return
    if os.environ.get(flag) == "1":
        raise AssertionError("%s=1 but %s is not on PATH" % (flag, tool))
    raise unittest.SkipTest("%s is not on PATH" % tool)


class AdmitDoorSignin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require("ansible-playbook", "GOAT_TEST_REQUIRE_ANSIBLE")
        cls.env_text = render_env(signin_task_vars())
        cls.env = env_lines(cls.env_text)

    def test_the_sign_in_passes_the_id_token_and_keeps_it_in_the_session(self):
        self.assertEqual(self.env.get("OAUTH2_PROXY_PASS_AUTHORIZATION_HEADER"), "true")
        self.assertNotEqual(self.env.get("OAUTH2_PROXY_SESSION_COOKIE_MINIMAL"), "true")

    def test_oauth2_proxy_accepts_the_rendered_configuration(self):
        require("docker", "GOAT_TEST_REQUIRE_DOCKER")
        ok, log = oauth2_proxy_accepts(role_image(), self.env_text)
        self.assertTrue(ok, "oauth2-proxy did not accept the admit door's configuration:\n" + log[-2000:])


if __name__ == "__main__":
    unittest.main()
