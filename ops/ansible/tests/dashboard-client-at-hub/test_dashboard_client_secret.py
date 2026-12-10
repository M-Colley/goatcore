"""The netbird-dashboard role's client tasks (roles/netbird-dashboard/tasks/
oidc-client.yml) for a confidential client, the hub's own site's: Hydra never
returns a client's secret, so a rerun checks it at Hydra's token endpoint and
writes a new one.

Runs the tasks on localhost against a stand-in Hydra (admin API and token
endpoint) on a loopback port. Skipped, and saying so, when ansible-playbook is
not on PATH.
"""
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
import base64
from urllib.parse import parse_qs, unquote

import yaml

from test_dashboard_client_at_hub import Hydra as AdminHydra, writes

# The hub-only gate each Hydra client writer runs first (roles/ory/tasks/hub-only.yml)
# reads the site's hub record through docker, with become; a stand-in answers as
# the hub, and a pass-through become keeps it on PATH.
HUB_RECORD_PATH = f"{Path(__file__).resolve().parents[1] / 'hub-record'}{os.pathsep}{os.environ.get('PATH', '')}"
HUB_RECORD_SUDO = str(Path(__file__).resolve().parents[1] / 'hub-record' / 'sudo')
ANSIBLE = Path(__file__).resolve().parents[2]
SECRET = "s" * 40
URL = "https://dashboard.zagros.zagros.example.org"


class Hydra(AdminHydra):
    """Adds the token endpoint: a wrong secret is 401 invalid_client, the
    right one with a code Hydra never issued 400 invalid_grant. The client
    signs in by its declared method: the secret in the form
    (client_secret_post) or in an Authorization header (client_secret_basic,
    each part form-encoded). token_status answers that many times, first."""
    token_status = None
    token_status_times = 0

    def do_POST(self):
        if self.path != "/oauth2/token":
            super().do_POST()
            return
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Basic "):
            cid, _, secret = base64.b64decode(auth[6:]).decode().partition(":")
            cid, secret, how = unquote(cid), unquote(secret), "client_secret_basic"
        else:
            cid, secret, how = form.get("client_id"), form.get("client_secret"), "client_secret_post"
        AdminHydra.seen.append(("TOKEN", self.path, {"client_id": cid, "how": how}))
        if Hydra.token_status and Hydra.token_status_times != 0:
            Hydra.token_status_times -= 1
            self._reply(Hydra.token_status, b'{"error":"server_error"}')
            return
        c = AdminHydra.clients.get(cid, {})
        if c.get("token_endpoint_auth_method", "client_secret_basic") != how or c.get("client_secret") != secret:
            self._reply(401, b'{"error":"invalid_client"}')
            return
        self._reply(400, b'{"error":"invalid_grant"}')


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class ConfidentialClientSecret(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Hydra)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        AdminHydra.seen = []
        AdminHydra.clients = {}
        Hydra.token_status = None
        Hydra.token_status_times = 0

    def tokens(self):
        return [s for s in AdminHydra.seen if s[0] == "TOKEN"]

    def run_tasks(self, secret=SECRET, method="client_secret_post", public_url=None):
        play = [{"hosts": "localhost", "gather_facts": False, "connection": "local",
                 "tasks": [{"ansible.builtin.include_role": {"name": "netbird-dashboard",
                                                             "tasks_from": "oidc-client.yml"}}]}]
        extra = {"site_id": "zagros", "site_dns_zone": "zagros.example.org",
                 "netbird_dashboard_read_only": False,
                 "netbird_dashboard_oidc_client_secret": secret,
                 "netbird_dashboard_oidc_token_endpoint_auth_method": method,
                 "netbird_dashboard_hydra_admin_url": self.url,
                 "netbird_dashboard_hydra_public_url": public_url or self.url,
                 "netbird_dashboard_oidc_redirect_uris_effective": [URL + "/peers"],
                 "netbird_dashboard_post_logout_redirect_uris": [URL + "/"]}
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "play.yml").write_text(yaml.safe_dump(play))
            (Path(tmp) / "extra.yml").write_text(yaml.safe_dump(extra))
            env = dict(os.environ, PATH=HUB_RECORD_PATH, ANSIBLE_BECOME_EXE=HUB_RECORD_SUDO, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False",
                       ANSIBLE_ROLES_PATH=str(ANSIBLE / "roles"))
            p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(Path(tmp) / "play.yml"),
                                "-e", f"@{Path(tmp) / 'extra.yml'}"],
                               capture_output=True, text=True, env=env, cwd=ANSIBLE)
        return p.returncode, p.stdout + p.stderr

    def test_a_rerun_with_the_same_secret_writes_nothing(self):
        rc, out = self.run_tasks()
        self.assertEqual(rc, 0, out)
        (method, _, body), = writes()
        self.assertEqual((method, body["client_secret"]), ("POST", SECRET))
        AdminHydra.seen = []
        rc, out = self.run_tasks()
        self.assertEqual(rc, 0, out)
        self.assertEqual(writes(), [], out)
        self.assertEqual([s[0] for s in AdminHydra.seen if s[0] == "TOKEN"], ["TOKEN"], out)

    def test_a_new_secret_reaches_hydra(self):
        rc, out = self.run_tasks()
        self.assertEqual(rc, 0, out)
        AdminHydra.seen = []
        rc, out = self.run_tasks(secret="t" * 40)
        self.assertEqual(rc, 0, out)
        (method, _, body), = writes()
        self.assertEqual((method, body["client_secret"]), ("PUT", "t" * 40))
        self.assertNotIn("t" * 40, out, "the secret is never printed")

    def test_no_answer_about_the_secret_stops_before_a_write(self):
        rc, out = self.run_tasks()
        self.assertEqual(rc, 0, out)
        AdminHydra.seen = []
        Hydra.token_status, Hydra.token_status_times = 403, -1
        rc, out = self.run_tasks(secret="t" * 40)
        self.assertNotEqual(rc, 0, out)
        self.assertIn("Nothing was", out)
        self.assertEqual(writes(), [], out)

    def test_basic_auth_checks_the_secret_in_the_header(self):
        rc, out = self.run_tasks(method="client_secret_basic")
        self.assertEqual(rc, 0, out)
        AdminHydra.seen = []
        rc, out = self.run_tasks(method="client_secret_basic")
        self.assertEqual(rc, 0, out)
        self.assertEqual(writes(), [], out)
        self.assertEqual([t[2]["how"] for t in self.tokens()], ["client_secret_basic"], out)
        AdminHydra.seen = []
        rc, out = self.run_tasks(secret="t" * 40, method="client_secret_basic")
        self.assertEqual(rc, 0, out)
        (method, _, body), = writes()
        self.assertEqual((method, body["client_secret"]), ("PUT", "t" * 40))

    def test_a_5xx_is_asked_again_and_the_answer_after_it_decides(self):
        rc, out = self.run_tasks()
        self.assertEqual(rc, 0, out)
        AdminHydra.seen = []
        Hydra.token_status, Hydra.token_status_times = 503, 2
        rc, out = self.run_tasks()
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.tokens()), 3, out)
        self.assertEqual(writes(), [], out)

    def test_a_5xx_every_time_stops_before_a_write(self):
        rc, out = self.run_tasks()
        self.assertEqual(rc, 0, out)
        AdminHydra.seen = []
        Hydra.token_status, Hydra.token_status_times = 503, -1
        rc, out = self.run_tasks(secret="t" * 40)
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(len(self.tokens()), 6, out)
        self.assertIn("Nothing was", out)
        self.assertEqual(writes(), [], out)

    def test_no_answer_from_the_token_endpoint_stops_before_a_write(self):
        rc, out = self.run_tasks()
        self.assertEqual(rc, 0, out)
        AdminHydra.seen = []
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            closed = f"http://127.0.0.1:{s.getsockname()[1]}"
        rc, out = self.run_tasks(secret="t" * 40, public_url=closed)
        self.assertNotEqual(rc, 0, out)
        self.assertIn("Nothing was", out)
        self.assertEqual(writes(), [], out)

    def test_a_field_hydra_holds_that_the_body_never_sets_is_drift(self):
        rc, out = self.run_tasks()
        self.assertEqual(rc, 0, out)
        for key, value in (("allowed_cors_origins", ["https://elsewhere.example.org"]),
                           ("frontchannel_logout_uri", "https://elsewhere.example.org/out"),
                           ("authorization_code_grant_access_token_lifespan", "720h0m0s")):
            with self.subTest(key=key):
                AdminHydra.clients["netbird-dashboard"][key] = value
                AdminHydra.seen = []
                rc, out = self.run_tasks()
                self.assertEqual(rc, 0, out)
                (method, _, body), = writes()
                self.assertEqual(method, "PUT")
                self.assertNotIn(key, AdminHydra.clients["netbird-dashboard"])

    def test_hydras_empty_values_for_those_fields_are_not_drift(self):
        rc, out = self.run_tasks()
        self.assertEqual(rc, 0, out)
        # As Hydra v2 returns them for a client that never set them.
        AdminHydra.clients["netbird-dashboard"].update(
            allowed_cors_origins=[], jwks={}, authorization_code_grant_access_token_lifespan=None)
        AdminHydra.seen = []
        rc, out = self.run_tasks()
        self.assertEqual(rc, 0, out)
        self.assertEqual(writes(), [], out)


if __name__ == "__main__":
    unittest.main()
