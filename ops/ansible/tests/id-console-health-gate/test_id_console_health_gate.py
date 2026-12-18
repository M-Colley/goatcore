"""id-admin-console and oauth2-proxy-id-console: an unhealthy service fails the deploy.

Each role probes its service after it starts it and then promotes its rollback
ledger row. The probe task is taken out of the role's tasks/main.yml by its
register name and run in a play on localhost: the console's against a stand-in
HTTP server, the proxy's with a stand-in `docker` on PATH. Only the delay and
the retry count are changed. The play must stop at a service that never
answers, and go on once it does. Also checks that the ledger promotion comes
after the probe.

Run: python3 ops/ansible/tests/id-console-health-gate/test_id_console_health_gate.py
Skipped, and saying so, when ansible-playbook is not on PATH;
GOAT_TEST_REQUIRE_ANSIBLE=1 turns a missing ansible-playbook into a failure.
"""
import http.server
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import textwrap
import threading
import unittest

import yaml

ROLES = Path(__file__).resolve().parents[2] / "roles"
CONSOLE = ("id-admin-console", "id_console_ping")
PROXY = ("oauth2-proxy-id-console", "id_console_proxy_ping")
RETRIES = 2  # so a probe asks three times


def role_tasks(role):
    return yaml.safe_load((ROLES / role / "tasks/main.yml").read_text())


def probe_index(role, register):
    found = [i for i, t in enumerate(role_tasks(role)) if t.get("register") == register]
    if len(found) != 1:
        raise AssertionError(f"{role}: {len(found)} tasks register {register}, expected 1")
    return found[0]


def run_probe(role, register, path=None, **play_vars):
    """Run the role's own probe task, then a task that shows the play went on."""
    probe = dict(role_tasks(role)[probe_index(role, register)], delay=0, retries=RETRIES)
    with tempfile.TemporaryDirectory() as tmp:
        play = Path(tmp) / "play.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "connection": "local", "gather_facts": False, "vars": play_vars,
            "tasks": [probe, {"ansible.builtin.debug": {"msg": "PAST THE PROBE"}}],
        }]))
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0",
                   ANSIBLE_LOCALHOST_WARNING="False", no_proxy="127.0.0.1")
        if path:
            env["PATH"] = f"{path}:{env['PATH']}"
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)],
                           capture_output=True, text=True, env=env, cwd=tmp)
    out = p.stdout + p.stderr
    return p.returncode, "PAST THE PROBE" in out, out


class Console:
    """A stand-in console: answers /healthz with each status in turn, then the last one again."""

    def __init__(self, *statuses):
        self.asked = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                status = statuses[min(len(outer.asked), len(statuses) - 1)]
                outer.asked.append(self.path)
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


class NeedsAnsible(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                raise AssertionError("ansible-playbook not found")
            raise unittest.SkipTest("ansible-playbook is not on PATH")


class ConsoleHealthGate(NeedsAnsible):
    def probe(self, port):
        return run_probe(*CONSOLE, id_admin_console_host_port=port)

    def test_a_console_that_answers_200_passes(self):
        with Console(200) as c:
            rc, past, out = self.probe(c.port)
        self.assertEqual(rc, 0, out)
        self.assertTrue(past, out)
        self.assertEqual(c.asked, ["/healthz"])

    def test_a_console_that_becomes_healthy_passes(self):
        with Console(503, 200) as c:
            rc, past, out = self.probe(c.port)
        self.assertEqual(rc, 0, out)
        self.assertTrue(past, out)
        self.assertEqual(len(c.asked), 2, out)

    def test_a_console_that_never_answers_200_fails_the_play(self):
        with Console(500) as c:
            rc, past, out = self.probe(c.port)
        self.assertEqual(len(c.asked), RETRIES + 1, out)
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(past, out)

    def test_a_console_that_does_not_listen_fails_the_play(self):
        with socket.socket() as s:  # bound, never listening: the connection is refused
            s.bind(("127.0.0.1", 0))
            rc, past, out = self.probe(s.getsockname()[1])
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(past, out)


class ProxyHealthGate(NeedsAnsible):
    def probe(self, fails):
        """The stand-in docker fails the first `fails` probes. Returns also the number of probes."""
        with tempfile.TemporaryDirectory() as tmp:
            calls = Path(tmp) / "calls"
            calls.touch()
            fake = Path(tmp) / "docker"
            fake.write_text(textwrap.dedent(f"""\
                #!/bin/sh
                case "$*" in
                  "exec traefik wget "*" http://oauth2-proxy-id-console:4180/ping") ;;
                  *) echo "unexpected: $*" >&2; exit 2 ;;
                esac
                echo asked >> '{calls}'
                [ "$(wc -l < '{calls}')" -gt {fails} ]
                """))
            fake.chmod(0o755)
            rc, past, out = run_probe(*PROXY, path=tmp)
            return rc, past, out, len(calls.read_text().splitlines())

    def test_a_proxy_that_answers_passes(self):
        rc, past, out, asked = self.probe(fails=0)
        self.assertEqual((rc, past, asked), (0, True, 1), out)

    def test_a_proxy_that_becomes_healthy_passes(self):
        rc, past, out, asked = self.probe(fails=1)
        self.assertEqual((rc, past, asked), (0, True, 2), out)

    def test_a_proxy_that_never_answers_fails_the_play(self):
        rc, past, out, asked = self.probe(fails=99)
        self.assertEqual(asked, RETRIES + 1, out)
        self.assertNotEqual(rc, 0, out)
        self.assertFalse(past, out)


class LedgerAfterHealth(unittest.TestCase):
    def test_the_ledger_is_promoted_after_the_probe(self):
        for role, register in (CONSOLE, PROXY):
            with self.subTest(role=role):
                promotes = [i for i, t in enumerate(role_tasks(role))
                            if t.get("ansible.builtin.include_role", {}).get("tasks_from") == "promote"]
                self.assertEqual(len(promotes), 1)
                self.assertGreater(promotes[0], probe_index(role, register))


if __name__ == "__main__":
    unittest.main()
