#!/usr/bin/env python3
"""netbird-pq-mlkem-floor.yml sets the account's ML-KEM floor from the
goatnet's settings (ADR 1303 decision 3), against a stand-in NetBird API.

Each case runs the play with ansible-playbook against a local HTTP server
that answers GET /api/accounts, GET /api/peers and PUT /api/accounts/<id>
the way NetBird v0.85.0 does, and checks what the play wrote and refused.

Run: python3 ops/ansible/tests/netbird-pq-mlkem-floor/test_netbird_pq_mlkem_floor.py
GOAT_TEST_REQUIRE_ANSIBLE=1 turns a missing ansible-playbook into a failure.
"""
import copy
import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import unittest

ANSIBLE = Path(__file__).resolve().parents[2]
PLAY = ANSIBLE / "netbird-pq-mlkem-floor.yml"

SETTINGS = {
    "peer_login_expiration_enabled": False,
    "peer_login_expiration": 86400,
    "peer_inactivity_expiration_enabled": False,
    "peer_inactivity_expiration": 600,
    "regular_users_view_blocked": True,
    "peer_expose_enabled": False,
    "peer_expose_groups": [],
    "pq_mlkem_mode": "off",
}


class FakeNetBird(http.server.BaseHTTPRequestHandler):
    state = {}

    def log_message(self, *args):
        pass

    def _send(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        assert self.headers["Authorization"] == "Token t0ken"
        if self.path == "/api/accounts":
            self._send([{"id": "acc1", "settings": self.state["settings"]}])
        elif self.path == "/api/peers":
            self._send(self.state["peers"])
        else:
            self.send_error(404)

    def do_PUT(self):
        assert self.path == "/api/accounts/acc1"
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.state["puts"].append(body)
        self.state["settings"] = body["settings"]
        self._send({"id": "acc1", "settings": body["settings"]})


class FloorPlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                raise AssertionError("ansible-playbook not found")
            raise unittest.SkipTest("ansible-playbook not found")
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), FakeNetBird)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def run_play(self, settings, peers, **gv):
        FakeNetBird.state = {"settings": copy.deepcopy(settings), "peers": peers, "puts": []}
        extra = dict({"target": "localhost", "site_id": "zagros",
                      "public_mgmt_fqdn": "netbird.zagros.example.org",
                      "nb_api": "http://127.0.0.1:%d/api" % self.server.server_port}, **gv)
        env = dict(os.environ, ZAGROS_NB_API_TOKEN="t0ken", ANSIBLE_NOCOLOR="1",
                   ANSIBLE_LOCALHOST_WARNING="False",
                   ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
        p = subprocess.run(
            ["ansible-playbook", "-i", "localhost,", "-c", "local", str(PLAY),
             "-e", json.dumps(extra)],
            capture_output=True, text=True, env=env, cwd=ANSIBLE)
        return p, FakeNetBird.state

    def test_off_on_an_off_account_writes_nothing(self):
        p, st = self.run_play(SETTINGS, [])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(st["puts"], [])

    def test_permissive_writes_the_mode_and_keeps_the_other_settings(self):
        p, st = self.run_play(SETTINGS, [], pq_mlkem_enabled=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(st["puts"], [{"settings": dict(SETTINGS, pq_mlkem_mode="permissive")}])

    def test_lowering_strict_to_off_writes_off(self):
        p, st = self.run_play(dict(SETTINGS, pq_mlkem_mode="strict"), [])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(st["puts"][0]["settings"]["pq_mlkem_mode"], "off")

    def test_strict_with_every_peer_on_085_writes_strict(self):
        peers = [{"hostname": "a", "version": "0.85.0"}, {"hostname": "b", "version": "0.86.1"}]
        p, st = self.run_play(SETTINGS, peers, pq_mlkem_enabled=True, pq_mlkem_strict=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(st["puts"][0]["settings"]["pq_mlkem_mode"], "strict")

    def test_strict_alone_implies_enabled(self):
        peers = [{"hostname": "a", "version": "0.85.0"}]
        p, st = self.run_play(SETTINGS, peers, pq_mlkem_strict=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(st["puts"][0]["settings"]["pq_mlkem_mode"], "strict")

    def test_strict_refused_while_a_peer_runs_an_older_client(self):
        peers = [{"hostname": "a", "version": "0.85.0"},
                 {"hostname": "old", "version": "0.71.4"},
                 {"hostname": "dev", "version": "development"}]
        p, st = self.run_play(SETTINGS, peers, pq_mlkem_strict=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("GB-670", p.stdout)
        self.assertIn("old (0.71.4)", p.stdout)
        self.assertIn("dev (development)", p.stdout)
        self.assertEqual(st["puts"], [])

    def test_management_without_the_setting_is_refused(self):
        old = {k: v for k, v in SETTINGS.items() if k != "pq_mlkem_mode"}
        p, st = self.run_play(old, [], pq_mlkem_enabled=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("GB-669", p.stdout)
        self.assertEqual(st["puts"], [])

    def test_rosenpass_with_ml_kem_is_refused(self):
        p, st = self.run_play(SETTINGS, [], pq_mlkem_enabled=True, rosenpass_enabled=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("ML-KEM replaces Rosenpass", p.stdout)
        self.assertEqual(st["puts"], [])


if __name__ == "__main__":
    unittest.main()
