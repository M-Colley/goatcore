"""dashboard-oidc-client-at-hub.yml: a joining site's NetBird dashboard OAuth2
client is written only at the goatnet's hub, under the site's own id, with the
joining site's management audience (write inventory K15;
docs/design/mesh-change-control.md §2, a site that is not the hub).

Each case writes an inventory of a hub group and a joining site's group (both on
localhost, connection local, no privilege), runs the play against a stand-in
Hydra admin API on a loopback port that records every request, and checks
whether the play wrote the client, with what, or refused before any write.

Skipped, and saying so, when ansible-playbook is not on PATH.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

# The hub-only gate each Hydra client writer runs first (roles/ory/tasks/hub-only.yml)
# reads the site's hub record through docker, with become; a stand-in answers as
# the hub, and a pass-through become keeps it on PATH.
HUB_RECORD_PATH = f"{Path(__file__).resolve().parents[1] / 'hub-record'}{os.pathsep}{os.environ.get('PATH', '')}"
HUB_RECORD_SUDO = str(Path(__file__).resolve().parents[1] / 'hub-record' / 'sudo')
PLAY = Path(__file__).resolve().parents[2] / "dashboard-oidc-client-at-hub.yml"
SITE_URL = "https://dashboard.zagros-b.zagros.example.org"


class Hydra(BaseHTTPRequestHandler):
    """Hydra's admin API as the play and the netbird-dashboard role's client
    tasks call it: ready, a client store, and every request recorded. Like
    Hydra, a GET of a client never returns its secret."""
    seen = []
    clients = {}

    def log_message(self, *args):
        pass

    def _reply(self, code, body=b"{}"):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        Hydra.seen.append(("GET", self.path, None))
        if self.path == "/health/ready":
            self._reply(200)
            return
        cid = self.path.rsplit("/", 1)[-1]
        if cid not in Hydra.clients:
            self._reply(404)
            return
        shown = {k: v for k, v in Hydra.clients[cid].items() if k != "client_secret"}
        self._reply(200, json.dumps(shown).encode())

    def _write(self, method, code):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Hydra.seen.append((method, self.path, body))
        Hydra.clients[body["client_id"]] = body
        self._reply(code, json.dumps(body).encode())

    def do_POST(self):
        self._write("POST", 201)

    def do_PUT(self):
        self._write("PUT", 200)


def writes():
    return [s for s in Hydra.seen if s[0] in ("POST", "PUT")]


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class DashboardClientAtHub(unittest.TestCase):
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

    def run_play(self, hub=None, joining=None, all_vars=None, target="zagros_hosts",
                 joining_group="zagros_b_hosts", hub_hosts=None, extra_groups=None, extra=(), joiner_host=None, expected_hub=None, inv_group_vars=None):
        hub_vars = {"site_id": "zagros", "site_dns_zone": "zagros.example.org",
                    "auth_audience": "zagros-mgmt"}
        hub_vars.update(hub or {})
        joining_vars = {"site_id": "zagros-b", "site_dns_zone": "zagros.example.org",
                        "auth_audience": "zagros-b-mgmt"}
        joining_vars.update(joining or {})
        local = {"ansible_connection": "local", "ansible_python_interpreter": shutil.which("python3")}
        inv = {"all": {"vars": dict({"goatnet_hub_site": "zagros"}, **(all_vars or {})),
                       "children": {
                           "zagros_hosts": {"hosts": {name: dict(local, **hv) for name, hv in (hub_hosts or {"hub-1": {}}).items()},
                                            "vars": hub_vars},
                           "zagros_b_hosts": {"hosts": {"joiner-1": dict(local, **(joiner_host or {}))}, "vars": joining_vars}}}}
        for name, (host, gvars) in (extra_groups or {}).items():
            inv["all"]["children"][name] = {"hosts": {host: local}, "vars": gvars}
        if (all_vars or {}).get("goatnet_hub_site") == "":
            del inv["all"]["vars"]["goatnet_hub_site"]
        if expected_hub is None:
            expected_hub = inv["all"]["vars"].get("goatnet_hub_site") or "zagros"
        env = dict(os.environ, PATH=HUB_RECORD_PATH, ANSIBLE_BECOME_EXE=HUB_RECORD_SUDO, ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0",
                   ANSIBLE_LOCALHOST_WARNING="False", ANSIBLE_INVENTORY_ENABLED="yaml,ini",
                   ANSIBLE_ROLES_PATH=str(PLAY.parent / "roles"))
        with tempfile.TemporaryDirectory() as tmp:
            yml = Path(tmp) / "inventory.yml"
            yml.write_text(json.dumps(inv))
            for group, gvars in (inv_group_vars or {}).items():
                (Path(tmp) / "group_vars").mkdir(exist_ok=True)
                (Path(tmp) / "group_vars" / f"{group}.yml").write_text(json.dumps(gvars))
            # The play derives Hydra's admin URL from the hub's
            # hydra_admin_host_port, set here to the stand-in's port.
            p = subprocess.run(["ansible-playbook", "-i", str(yml), str(PLAY),
                                "-e", f"target={target}", "-e", f"joining_site_group={joining_group}",
                                *([] if expected_hub == "" else ["-e", f"expected_goatnet_hub={expected_hub}"]),
                                "-e", f"hydra_admin_host_port={self.server.server_address[1]}", *extra],
                               capture_output=True, text=True, env=env, cwd=PLAY.parent)
        return p.returncode, p.stdout + p.stderr


    def test_every_host_of_both_groups_names_the_hub_join_node_expects(self):
        for kw, words in (({"joiner_host": {"goatnet_hub_site": "zagros_b"}}, ("joiner-1", "zagros_b")),
                          ({"joining": {"goatnet_hub_site": "zagros_b"}}, ("joiner-1", "zagros_b")),
                          ({"inv_group_vars": {"zagros_b_hosts": {"goatnet_hub_site": "zagros_b"}}}, ("joiner-1", "zagros_b")),
                          ({"expected_hub": "zagros_c"}, ("hub-1", "zagros_c")),
                          ({"expected_hub": ""}, ("expected_goatnet_hub",)),
                          ({"all_vars": {"goatnet_hub_site": ""}, "expected_hub": "zagros"}, ("hub-1", "nothing"))):
            with self.subTest(**kw):
                Hydra.seen = []
                rc, out = self.run_play(**kw)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("Every host of both groups names the hub join-node expects", out)
                for w in words:
                    self.assertIn(w, out)
                self.assertIn("Nothing was written", out)
                self.assertEqual(Hydra.seen, [], out)
        Hydra.seen = []
        rc, out = self.run_play(joiner_host={"goatnet_hub_site": "zagros"}, expected_hub="zagros")
        self.assertEqual(rc, 0, out)

    def test_the_hub_writes_the_sites_own_client_with_its_audience(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        (method, path, body), = writes()
        self.assertEqual((method, path), ("POST", "/admin/clients"))
        self.assertEqual(body["client_id"], "netbird-dashboard-zagros-b")
        self.assertEqual(body["client_name"], "netbird-dashboard (zagros-b)")
        # A public client: no secret, PKCE (Hydra enforces it for public
        # clients), no refresh grant and no offline_access.
        self.assertNotIn("client_secret", body)
        self.assertEqual(body["token_endpoint_auth_method"], "none")
        self.assertEqual(body["grant_types"], ["authorization_code"])
        self.assertNotIn("offline_access", body["scope"].split())
        self.assertEqual(body["metadata"], {"goat_site": "zagros-b"})
        # The joining site's management checks its own audience, never the hub's.
        self.assertEqual(body["audience"], ["zagros-b-mgmt"])
        self.assertEqual(body["redirect_uris"], [SITE_URL + "/peers", SITE_URL + "/access-control",
                                                 SITE_URL + "/silent-auth"])
        self.assertEqual(body["post_logout_redirect_uris"], [SITE_URL + "/"])
        self.assertIs(body["skip_consent"], True)
        self.assertEqual(body["access_token_strategy"], "jwt")
        self.assertIn("created", out)
        # The hub's management does not read this client: nothing restarts.
        self.assertNotIn("RUNNING HANDLER", out)

    def test_a_rerun_writes_nothing_and_a_field_change_is_rewritten(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        Hydra.seen = []
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        self.assertEqual(writes(), [], out)
        self.assertIn("no change", out)
        Hydra.clients["netbird-dashboard-zagros-b"]["audience"] = ["zagros-mgmt"]
        Hydra.seen = []
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        (method, _, body), = writes()
        self.assertEqual((method, body["audience"]), ("PUT", ["zagros-b-mgmt"]))
        self.assertIn("updated (drift)", out)
        self.assertNotIn("RUNNING HANDLER", out)

    def test_the_client_is_written_at_the_hubs_admin_writer_not_its_first_host(self):
        rc, out = self.run_play(hub={"intra_site_pair": True}, all_vars={"goatnet_hub_site": "zagros_a"},
                                hub_hosts={"hub-b": {"router_role": "B"}, "hub-a": {"router_role": "A"}})
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(writes()), 1, out)
        self.assertRegex(out, r"ok: \[hub-a\]")
        self.assertNotRegex(out, r"(ok|changed|skipping): \[hub-b\]")

    def test_a_hub_group_with_no_single_admin_writer_is_refused_before_any_write(self):
        for hosts in ({"hub-1": {}, "hub-2": {}},
                      {"hub-b": {"router_role": "B"}, "hub-c": {"router_role": "C"}},
                      {"hub-a": {"router_role": "A"}, "hub-a2": {"router_role": "A"}}):
            with self.subTest(hosts=sorted(hosts)):
                Hydra.seen = []
                rc, out = self.run_play(hub_hosts=hosts)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("admin writer", out)
                self.assertEqual(Hydra.seen, [])

    def test_a_target_that_is_not_the_hub_is_refused_before_any_write(self):
        for all_vars in ({"goatnet_hub_site": "zagros_c"}, {"goatnet_hub_site": ""}):
            with self.subTest(all_vars=all_vars):
                Hydra.seen = []
                rc, out = self.run_play(all_vars=all_vars)
                self.assertNotEqual(rc, 0, out)
                # With no hub named, the hub's hosts resolve none: the first check refuses.
                self.assertIn("written only at the goatnet's hub" if all_vars["goatnet_hub_site"]
                              else "hub-1 resolves goatnet_hub_site to nothing", out)
                self.assertEqual(Hydra.seen, [])

    def test_the_hubs_own_site_is_refused(self):
        rc, out = self.run_play(joining_group="zagros_hosts")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("the hub's own site", out)
        self.assertEqual(Hydra.seen, [])

    def test_a_joining_site_with_no_audience_or_zone_is_refused(self):
        for joining in ({"auth_audience": ""}, {"site_dns_zone": ""}):
            with self.subTest(joining=joining):
                Hydra.seen = []
                rc, out = self.run_play(joining=joining)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("declares no site_id, site_dns_zone or", out)
                self.assertEqual(Hydra.seen, [])

    def test_a_client_of_this_id_another_site_owns_is_not_rewritten(self):
        for metadata in ({"goat_site": "zagros-c"}, {}, None):
            with self.subTest(metadata=metadata):
                Hydra.seen = []
                Hydra.clients = {"netbird-dashboard-zagros-b": {
                    "client_id": "netbird-dashboard-zagros-b", "metadata": metadata,
                    "redirect_uris": ["https://dashboard.zagros-c.zagros.example.org/peers"]}}
                rc, out = self.run_play()
                self.assertNotEqual(rc, 0, out)
                self.assertIn("No client was written", out)
                self.assertEqual(writes(), [], out)

    def test_a_site_id_another_group_declares_is_refused(self):
        rc, out = self.run_play(extra_groups={"zagros_b2_hosts": (
            "other-1", {"site_id": "zagros-b", "site_dns_zone": "zagros.example.org",
                        "auth_audience": "zagros-b2-mgmt"})})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("is declared by another site", out)
        self.assertEqual(writes(), [], out)

    def test_an_audience_another_site_declares_is_refused(self):
        for audience in ("zagros-mgmt", "zagros-c-mgmt"):
            with self.subTest(audience=audience):
                Hydra.seen = []
                rc, out = self.run_play(joining={"auth_audience": audience}, extra_groups={"zagros_c_hosts": (
                    "other-1", {"site_id": "zagros-c", "site_dns_zone": "zagros.example.org",
                                "auth_audience": "zagros-c-mgmt"})})
                self.assertNotEqual(rc, 0, out)
                self.assertIn("is declared by another site", out)
                self.assertEqual(writes(), [], out)

    def test_check_only_runs_the_checks_and_makes_no_call_to_hydra(self):
        rc, out = self.run_play(extra=("-e", "dashboard_oidc_client_check_only=true"))
        self.assertEqual(rc, 0, out)
        self.assertIn("Check only", out)
        self.assertIn("no client was written", out)
        self.assertNotIn("Write the client", out)
        self.assertEqual(Hydra.seen, [], out)

    def test_check_only_refuses_another_sites_audience_with_no_call_to_hydra(self):
        rc, out = self.run_play(joining={"auth_audience": "zagros-mgmt"},
                                extra=("-e", "dashboard_oidc_client_check_only=true"))
        self.assertNotEqual(rc, 0, out)
        self.assertIn("is declared by another site", out)
        self.assertEqual(Hydra.seen, [], out)

    def test_check_only_fails_when_the_hub_does_not_answer(self):
        # A port nothing listens on: ssh is refused at once.
        unreachable = {"ansible_connection": "ssh", "ansible_host": "127.0.0.1", "ansible_port": 1,
                       "ansible_ssh_common_args": "-o ConnectTimeout=3 -o BatchMode=yes"}
        rc, out = self.run_play(hub_hosts={"hub-1": unreachable},
                                extra=("-e", "dashboard_oidc_client_check_only=true"))
        self.assertNotEqual(rc, 0, out)
        self.assertIn("UNREACHABLE", out)
        self.assertEqual(Hydra.seen, [], out)

    def test_a_check_only_switch_in_the_inventory_is_overridden_by_the_write_run(self):
        # join-node's phase 13 passes the switch false, so a group_vars value
        # cannot turn the write into a check.
        rc, out = self.run_play(all_vars={"dashboard_oidc_client_check_only": True},
                                extra=("-e", "dashboard_oidc_client_check_only=false"))
        self.assertEqual(rc, 0, out)
        self.assertEqual([w[1] for w in writes()], ["/admin/clients"], out)

    def test_a_site_id_or_zone_that_is_not_a_dns_name_is_refused(self):
        for joining in ({"site_id": "zagros-b/x"}, {"site_id": "Zagros_B"}, {"site_id": "a@b"},
                        {"site_dns_zone": "evil.example.org/#"}, {"site_dns_zone": "zagros.example.org?x"},
                        {"site_dns_zone": "org"}, {"site_id": "zagros-b\n"},
                        {"site_dns_zone": "zagros.example.org\n"}):
            with self.subTest(joining=joining):
                Hydra.seen = []
                rc, out = self.run_play(joining=joining)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("must be one DNS label", out)
                self.assertEqual(writes(), [], out)

if __name__ == "__main__":
    unittest.main()
