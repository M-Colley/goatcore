#!/usr/bin/env python3
"""The relay's auth secret is at least 14 bytes; signal-a keeps fips140=only.

relay-server.yml runs the netbird-relay-fips image, whose HMAC-SHA256 peer
authentication is approved use only with a key of at least 112 bits. The
play's first task refuses a shorter nb_relay_auth_secret, counted in UTF-8
bytes, before any task changes the host, and its message gives the length,
never the value. The play pulls the relay image before it removes the running
relay, so a failed pull leaves the old relay serving.

signal-server's image sets GODEBUG=fips140=only. A Compose GODEBUG replaces the
image's, so signal-a's GODEBUG in the mgmt-host Compose file carries
fips140=only beside its other settings.

Run: python3 -m unittest tests/test_relay_auth_secret_and_signal_fips.py -v
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAY = ROOT / "ops/ansible/relay-server.yml"
COMPOSE = ROOT / "ops/compose/mgmt-host/docker-compose.yml"
ASSERT = "Require an nb_relay_auth_secret of at least 14 bytes"


def first_task():
    return yaml.safe_load(PLAY.read_text())[0]["tasks"][0]


class RelaySecret(unittest.TestCase):
    def test_the_length_check_is_the_plays_first_task(self):
        first = first_task()
        self.assertEqual(first.get("name"), ASSERT)
        self.assertEqual(first.get("when"), "nb_relay_auth_secret is defined and nb_relay_auth_secret | length > 0")
        that = first["ansible.builtin.assert"]["that"]
        self.assertIn("(relay_secret_bytes | int) >= 14", that)
        self.assertIn("(nb_relay_auth_secret | string) is not search('[\\r\\n]')", that)

    def run_assert(self, secret):
        task = dict(first_task())
        play = [{"hosts": "localhost", "connection": "local", "gather_facts": False, "tasks": [task]}]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "play.yml"
            p.write_text(yaml.safe_dump(play))
            v = Path(d) / "vars.json"
            v.write_text(json.dumps({"nb_relay_auth_secret": secret}))
            env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="false")
            return subprocess.run(["ansible-playbook", "-i", "localhost,", str(p), "-e", f"@{v}"],
                                  capture_output=True, text=True, env=env)

    @unittest.skipUnless(shutil.which("ansible-playbook") or os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE"),
                         "ansible-playbook not installed")
    def test_13_bytes_is_refused_without_printing_it_and_14_passes(self):
        short = "Qz7Lp-relay13"
        self.assertEqual(len(short), 13)
        r = self.run_assert(short)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("is 13 bytes", r.stdout + r.stderr)
        self.assertNotIn(short, r.stdout + r.stderr)
        r = self.run_assert(short + "x")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    @unittest.skipUnless(shutil.which("ansible-playbook") or os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE"),
                         "ansible-playbook not installed")
    def test_the_length_is_counted_in_utf8_bytes(self):
        # 7 characters, 14 bytes: passes. 7 characters, 13 bytes: refused.
        fourteen = "\u00e9" * 7
        self.assertEqual(len(fourteen.encode("utf-8")), 14)
        r = self.run_assert(fourteen)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        thirteen = "\u00e9" * 6 + "Q"
        self.assertEqual(len(thirteen.encode("utf-8")), 13)
        r = self.run_assert(thirteen)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("is 13 bytes", r.stdout + r.stderr)
        self.assertNotIn(thirteen, r.stdout + r.stderr)

    @unittest.skipUnless(shutil.which("ansible-playbook") or os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE"),
                         "ansible-playbook not installed")
    def test_a_secret_with_a_line_break_is_refused_without_printing_it(self):
        for secret in ("Qz7Lp\nEXTRA=relay-padding", "Qz7Lp-relay-padding\r", "Qz7Lp-relay\r\nX=padding"):
            r = self.run_assert(secret)
            self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("holds a line break", r.stdout + r.stderr)
            self.assertNotIn("Qz7Lp", r.stdout + r.stderr)


def find_block(tasks, name):
    for t in tasks:
        if t.get("name") == name:
            return t
        for key in ("block", "rescue", "always"):
            found = find_block(t.get(key) or [], name)
            if found:
                return found
    return None


class RelayPullFirst(unittest.TestCase):
    def test_the_image_is_pulled_before_the_running_relay_is_removed(self):
        tasks = yaml.safe_load(PLAY.read_text())[0]["tasks"]
        deploy = find_block(tasks, "Deploy Netbird relay container, the auth secret from a 0600 env file")
        self.assertIsNotNone(deploy)
        image = deploy["vars"]["relay_image"]
        self.assertIn("/netbird-relay-fips:", image)
        self.assertIn("@sha256:", image)
        names = [t.get("name") for t in deploy["block"]]
        pull = deploy["block"][0]
        self.assertEqual(pull["ansible.builtin.command"]["argv"], ["docker", "pull", "{{ relay_image }}"])
        self.assertNotIn("ignore_errors", pull)
        self.assertNotIn("failed_when", pull)
        run = deploy["block"][names.index("Deploy Netbird relay container (with TLS cert from certbot)")]
        script = run["ansible.builtin.shell"]
        self.assertLess(script.index("docker rm -f netbird-relay"), script.index("docker run -d"))
        self.assertIn('"{{ relay_image }}"', script)
        self.assertNotIn("ghcr.io/", script)


class SignalFips(unittest.TestCase):
    def test_signal_a_godebug_keeps_the_images_fips140_only(self):
        self.assertIn("ENV GODEBUG=fips140=only", (ROOT / "signal-server/Dockerfile").read_text())
        env = yaml.safe_load(COMPOSE.read_text())["services"]["signal-a"]["environment"]
        godebug = [e.split("=", 1)[1] for e in env if isinstance(e, str) and e.startswith("GODEBUG=")]
        self.assertEqual(len(godebug), 1, env)
        self.assertIn("fips140=only", godebug[0].split(","))


if __name__ == "__main__":
    unittest.main()
