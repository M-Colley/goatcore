"""The OIDC-gated surfaces' own plays (isitup-deploy.yml,
consistency-console-deploy.yml, relay-health-deploy.yml,
id-admin-console-deploy.yml) write their OAuth2
client at the site's Hydra, under the id they always have, unless
`<surface>_oidc_client_at_hub` is true: then they write none, and the
client is the one site-oidc-client-at-hub.yml wrote at the goatnet's hub.

Each case runs the real play on localhost (connection local, no privilege)
from the surface's client step on, against a stand-in Hydra admin API on a
loopback port that records every request, and reads which client calls
reached it. The rest of each play needs a host it does not have and fails
after the client step; only the calls to Hydra are read.

Skipped, and saying so, when ansible-playbook is not on PATH.
"""
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_site_oidc_client_at_hub import Hydra  # noqa: E402

# The hub-only gate each Hydra client writer runs first (roles/ory/tasks/hub-only.yml)
# reads the site's hub record through docker, with become; a stand-in answers as
# the hub, and a pass-through become keeps it on PATH.
HUB_RECORD_PATH = f"{Path(__file__).resolve().parents[1] / 'hub-record'}{os.pathsep}{os.environ.get('PATH', '')}"
HUB_RECORD_SUDO = str(Path(__file__).resolve().parents[1] / 'hub-record' / 'sudo')
ANSIBLE = Path(__file__).resolve().parents[2]
SECRET = "S" * 40
# Each surface's play, the task its client step starts at (None: the play
# starts with it), the variables it needs, its switch, and the id its
# client step writes when the switch is off.
PLAYS = {
    "isitup": ("isitup-deploy.yml", "isitup-oidc-client | only at the hub (GB-562, GB-563, GB-564)",
               {"isitup_oidc_client_secret": SECRET}, "isitup_oidc_client_at_hub", "isitup"),
    "consistency-console": ("consistency-console-deploy.yml", None,
                            {"consistency_console_enabled": True,
                             "consistency_console_oauth2_proxy_client_secret": SECRET},
                            "consistency_console_oidc_client_at_hub", "consistency-console"),
    "relay-health": ("relay-health-deploy.yml", "relay-health | only at the hub (GB-562, GB-563, GB-564)",
                     {"relay_health_enabled": True, "relay_health_oauth2_proxy_client_secret": SECRET},
                     "relay_health_oidc_client_at_hub", "oauth2-proxy-relay-health"),
    "id-console": ("id-admin-console-deploy.yml", "oauth2-proxy-id-console-oidc-client | only at the hub (GB-562, GB-563, GB-564)",
                   {"id_admin_console_oauth2_proxy_client_secret": SECRET},
                   "id_admin_console_oidc_client_at_hub", "oauth2-proxy-id-console"),
}


def client_calls():
    return [s for s in Hydra.seen if s[1].startswith("/admin/clients")]


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class SurfaceClientAtHubSwitch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Hydra)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        Hydra.seen = []
        Hydra.clients = {}

    def run_play(self, surface, extra_vars):
        play, start, needs, _, _ = PLAYS[surface]
        port = self.server.server_address[1]
        local = {"ansible_connection": "local", "ansible_python_interpreter": shutil.which("python3")}
        gvars = dict({"site_id": "zagros-b", "site_dns_zone": "zagros.example.org",
                      "hydra_admin_host_port": port}, **needs)
        inv = {"all": {"children": {"zagros_b_hosts": {"hosts": {"joiner-1": local}, "vars": gvars}}}}
        env = dict(os.environ, PATH=HUB_RECORD_PATH, ANSIBLE_BECOME_EXE=HUB_RECORD_SUDO, ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0",
                   ANSIBLE_LOCALHOST_WARNING="False", ANSIBLE_INVENTORY_ENABLED="yaml,ini",
                   ANSIBLE_ROLES_PATH=str(ANSIBLE / "roles"))
        with tempfile.TemporaryDirectory() as tmp:
            yml = Path(tmp) / "inventory.yml"
            yml.write_text(json.dumps(inv))
            extra = Path(tmp) / "extra.json"
            extra.write_text(json.dumps(dict({"target": "zagros_b_hosts", "ansible_become": False}, **extra_vars)))
            argv = ["ansible-playbook", "-i", str(yml), str(ANSIBLE / play), "-e", f"@{extra}"]
            if start:
                argv += ["--start-at-task", start]
            p = subprocess.run(argv, capture_output=True, text=True, env=env, cwd=ANSIBLE)
        return p.returncode, p.stdout + p.stderr

    def test_without_the_switch_each_play_writes_its_client_as_before(self):
        for surface, (_, _, _, _, cid) in PLAYS.items():
            with self.subTest(surface=surface):
                Hydra.seen, Hydra.clients = [], {}
                _, out = self.run_play(surface, {})
                posts = [s for s in client_calls() if s[0] == "POST"]
                self.assertEqual([b["client_id"] for _, _, b in posts], [cid], out)
                self.assertNotIn("metadata", posts[0][2], out)

    def test_with_the_switch_no_play_calls_hydras_client_api(self):
        for surface, (_, _, _, switch, _) in PLAYS.items():
            with self.subTest(surface=surface):
                Hydra.seen, Hydra.clients = [], {}
                _, out = self.run_play(surface, {switch: True})
                self.assertEqual(client_calls(), [], out)

    def test_a_switch_set_to_false_writes_the_client_as_before(self):
        for surface, (_, _, _, switch, cid) in PLAYS.items():
            with self.subTest(surface=surface):
                Hydra.seen, Hydra.clients = [], {}
                _, out = self.run_play(surface, {switch: False})
                self.assertEqual([b["client_id"] for m, _, b in client_calls() if m == "POST"], [cid], out)


if __name__ == "__main__":
    unittest.main()
