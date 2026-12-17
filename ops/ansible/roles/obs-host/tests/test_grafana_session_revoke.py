#!/usr/bin/env python3
"""Run the obs-host role's Grafana password tasks against a stand-in Grafana.

After a password reset the admin's old sessions must be revoked before a run is
green, also when an earlier run reset the password and failed on the revoke."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
import yaml

TASKS = Path(__file__).resolve().parents[1] / "tasks/main.yml"
AFTER = "Wait for Grafana ready"
BEFORE = "obs-host | textfile collector dir for host-side probes"
PASSWORD = "configured-value"


def password_tasks(port):
    """The role's own tasks between AFTER and BEFORE, on the stand-in's port."""
    tasks = yaml.safe_load(TASKS.read_text())
    names = [t.get("name") for t in tasks]
    part = tasks[names.index(AFTER) + 1:names.index(BEFORE)]
    return json.loads(json.dumps(part).replace("localhost:3000", "127.0.0.1:%d" % port))


class Grafana(BaseHTTPRequestHandler):
    def answer(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def handle_call(self):
        s = self.server
        login = "admin:" + s.stored.read_text()
        if self.headers.get("Authorization") != "Basic " + base64.b64encode(login.encode()).decode():
            return self.answer(401, {})
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if s.broken and s.broken in self.path:
            return self.answer(500, {})
        if self.path.endswith("/auth-tokens"):
            return self.answer(200, [{"id": i} for i in sorted(s.sessions)])
        if self.path.endswith("/revoke-auth-token"):
            s.sessions.discard(json.loads(body)["authTokenId"])
            return self.answer(200, {})
        return self.answer(200, {"id": 1})

    do_GET = do_POST = handle_call

    def log_message(self, *args):
        pass


class SessionRevoke(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "compose").mkdir()
        (self.root / "bin").mkdir()
        self.grafana = ThreadingHTTPServer(("127.0.0.1", 0), Grafana)
        self.grafana.stored = self.root / "stored-password"
        self.grafana.stored.write_text("earlier-value")
        self.grafana.sessions = {11, 12}
        self.grafana.broken = None
        # The role resets the password with `docker exec ... --password-from-stdin`.
        docker = self.root / "bin/docker"
        docker.write_text('#!/bin/sh\necho reset >> "%s/resets"\nprintf %%s "$(cat)" > "%s"\n'
                          % (self.root, self.grafana.stored))
        docker.chmod(0o755)
        worker = threading.Thread(target=self.grafana.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.grafana.server_close)
        self.addCleanup(self.grafana.shutdown)

    def resets(self):
        log = self.root / "resets"
        return len(log.read_text().splitlines()) if log.exists() else 0

    def run_role(self):
        play = [{"hosts": "localhost", "connection": "local", "gather_facts": False,
                 "vars": {"obs_compose_dir": str(self.root / "compose"),
                          "grafana_admin_user": "admin", "grafana_admin_password": PASSWORD},
                 "tasks": password_tasks(self.grafana.server_port)}]
        path = self.root / "play.yml"
        path.write_text(yaml.safe_dump(play))
        env = dict(os.environ, PATH="%s:%s" % (self.root / "bin", os.environ["PATH"]),
                   ANSIBLE_LOCAL_TEMP=str(self.root / "local"),
                   ANSIBLE_REMOTE_TEMP=str(self.root / "remote"), ANSIBLE_NOCOLOR="1",
                   ANSIBLE_LOCALHOST_WARNING="False", ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
        return subprocess.run(["ansible-playbook", "-i", "localhost,", str(path)],
                              capture_output=True, text=True, env=env, timeout=120)

    def assert_green(self, p):
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_a_reset_revokes_every_session_and_the_next_run_changes_nothing(self):
        self.assert_green(self.run_role())
        self.assertEqual(self.grafana.sessions, set())
        self.grafana.sessions = {21}
        p = self.run_role()
        self.assert_green(p)
        self.assertIn("changed=0", p.stdout)
        self.assertEqual(self.grafana.sessions, {21}, "a session from after the revoke stays")
        self.assertEqual(self.resets(), 1)

    def test_a_failed_revoke_is_retried_until_it_succeeds(self):
        for broken in ("/auth-tokens", "/revoke-auth-token"):
            with self.subTest(broken=broken):
                self.grafana.stored.write_text("earlier-value")
                self.grafana.sessions = {11, 12}
                self.grafana.broken = broken
                before = self.resets()
                for attempt in ("the run that resets", "a re-run while it still fails"):
                    p = self.run_role()
                    self.assertNotEqual(p.returncode, 0, attempt + p.stdout)
                self.assertIn("run the role again", p.stdout)
                self.grafana.broken = None
                self.assert_green(self.run_role())
                self.assertEqual(self.grafana.sessions, set())
                self.assertEqual(self.resets() - before, 1, "the password is reset once")
                p = self.run_role()
                self.assert_green(p)
                self.assertIn("changed=0", p.stdout)

    def test_a_matching_password_with_nothing_owed_changes_nothing(self):
        self.grafana.stored.write_text(PASSWORD)
        p = self.run_role()
        self.assert_green(p)
        self.assertIn("changed=0", p.stdout)
        self.assertEqual(self.grafana.sessions, {11, 12})
        self.assertEqual(self.resets(), 0)


if __name__ == "__main__":
    unittest.main()
