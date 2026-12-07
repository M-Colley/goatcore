"""site-oidc-client-at-hub.yml: a joining site's OAuth2 client for one of its
OIDC-gated surfaces (isitup, the consistency console, relay-health, the
compliance proxy, the id console) is written only at the goatnet's hub, under the id
`<surface>-<site_id>`, with an https redirect URI on the joining site's own
names (write inventory K15).

Each case writes an inventory of a hub group and a joining site's group (both
on localhost, connection local, no privilege), runs the play against a
stand-in Hydra (admin API and token endpoint) on a loopback port that records
every request, and checks whether the play wrote the client, with what, or
refused before any write.

Skipped, and saying so, when ansible-playbook is not on PATH.
"""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, unquote

# The hub-only gate each Hydra client writer runs first (roles/ory/tasks/hub-only.yml)
# reads the site's hub record through docker, with become; a stand-in answers as
# the hub, and a pass-through become keeps it on PATH.
HUB_RECORD_PATH = f"{Path(__file__).resolve().parents[1] / 'hub-record'}{os.pathsep}{os.environ.get('PATH', '')}"
HUB_RECORD_SUDO = str(Path(__file__).resolve().parents[1] / 'hub-record' / 'sudo')
PLAY = Path(__file__).resolve().parents[2] / "site-oidc-client-at-hub.yml"
ZONE = "zagros.example.org"
SECRET = "S" * 40
# Each surface: the variable the joining site's own play reads its client
# secret from (None: the play reads a fixed environment variable), and the
# host of its redirect URI.
SURFACES = {
    "isitup": ("isitup_oidc_client_secret", f"isitup.zagros-b.{ZONE}"),
    "consistency-console": ("consistency_console_oauth2_proxy_client_secret", f"consistency.zagros-b.{ZONE}"),
    "relay-health": ("relay_health_oauth2_proxy_client_secret", f"relay-health.zagros-b.{ZONE}"),
    "compliance-proxy": (None, f"compliance.zagros-b.{ZONE}"),
    "id-console": ("id_admin_console_oauth2_proxy_client_secret", f"admin.auth.zagros-b.{ZONE}"),
}


class Hydra(BaseHTTPRequestHandler):
    """Hydra's admin API and token endpoint as the role calls them: ready, a
    client store, every request recorded. Like Hydra, a GET of a client never
    returns its secret; the token endpoint answers 401 invalid_client to a
    wrong secret and 400 invalid_grant to the right one with a code it never
    issued."""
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
            return self._reply(200)
        cid = self.path.rsplit("/", 1)[-1]
        if cid not in Hydra.clients:
            return self._reply(404)
        shown = {k: v for k, v in Hydra.clients[cid].items() if k != "client_secret"}
        self._reply(200, json.dumps(shown).encode())

    def _write(self, method, code):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Hydra.seen.append((method, self.path, body))
        Hydra.clients[body["client_id"]] = body
        self._reply(code, json.dumps(body).encode())

    def do_POST(self):
        if self.path != "/oauth2/token":
            return self._write("POST", 201)
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Basic "):
            cid, _, secret = base64.b64decode(auth[6:]).decode().partition(":")
            cid, secret, how = unquote(cid), unquote(secret), "client_secret_basic"
        else:
            cid, secret, how = form.get("client_id"), form.get("client_secret"), "client_secret_post"
        Hydra.seen.append(("TOKEN", self.path, {"client_id": cid}))
        c = Hydra.clients.get(cid, {})
        if c.get("token_endpoint_auth_method", "client_secret_basic") != how or c.get("client_secret") != secret:
            return self._reply(401, b'{"error":"invalid_client"}')
        self._reply(400, b'{"error":"invalid_grant"}')

    def do_PUT(self):
        self._write("PUT", 200)


def writes():
    return [s for s in Hydra.seen if s[0] in ("POST", "PUT")]


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class SiteOidcClientAtHub(unittest.TestCase):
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

    def run_play(self, surface="isitup", joining=None, all_vars=None, target="zagros_hosts",
                 joining_group="zagros_b_hosts", hub_hosts=None, extra_groups=None, env=None, extra=(), secret=SECRET,
                 joiner_host=None, joining_site_id=None, expected_hub=None, inv_group_vars=None):
        port = self.server.server_address[1]
        hub_vars = {"site_id": "zagros", "site_dns_zone": ZONE,
                    "hydra_admin_host_port": port, "hydra_public_host_port": port}
        joining_vars = {"site_id": "zagros-b", "site_dns_zone": ZONE}
        for var, _ in SURFACES.values():
            if var:
                joining_vars[var] = secret
        joining_vars.update(joining or {})
        local = {"ansible_connection": "local", "ansible_python_interpreter": shutil.which("python3")}
        inv = {"all": {"vars": dict({"goatnet_hub_site": "zagros"}, **(all_vars or {})),
                       "children": {
                           "zagros_hosts": {"hosts": {n: dict(local, **hv) for n, hv in (hub_hosts or {"hub-1": {}}).items()},
                                            "vars": hub_vars},
                           "zagros_b_hosts": {"hosts": {"joiner-1": dict(local, **(joiner_host or {}))}, "vars": joining_vars}}}}
        if joining_site_id is None:
            joining_site_id = joining_vars["site_id"]
        for name, (host, gvars) in (extra_groups or {}).items():
            inv["all"]["children"][name] = {"hosts": {host: local}, "vars": gvars}
        if (all_vars or {}).get("goatnet_hub_site") == "":
            del inv["all"]["vars"]["goatnet_hub_site"]
        if expected_hub is None:
            expected_hub = inv["all"]["vars"].get("goatnet_hub_site") or "zagros"
        run_env = dict(os.environ, PATH=HUB_RECORD_PATH, ANSIBLE_BECOME_EXE=HUB_RECORD_SUDO, ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0",
                       ANSIBLE_LOCALHOST_WARNING="False", ANSIBLE_INVENTORY_ENABLED="yaml,ini",
                       ANSIBLE_ROLES_PATH=str(PLAY.parent / "roles"),
                       COMPLIANCE_PROXY_OIDC_CLIENT_SECRET=secret)
        run_env.update(env or {})
        with tempfile.TemporaryDirectory() as tmp:
            yml = Path(tmp) / "inventory.yml"
            yml.write_text(json.dumps(inv))
            for group, gvars in (inv_group_vars or {}).items():
                (Path(tmp) / "group_vars").mkdir(exist_ok=True)
                (Path(tmp) / "group_vars" / f"{group}.yml").write_text(json.dumps(gvars))
            p = subprocess.run(["ansible-playbook", "-i", str(yml), str(PLAY),
                                "-e", f"target={target}", "-e", f"joining_site_group={joining_group}",
                                *([] if expected_hub == "" else ["-e", f"expected_goatnet_hub={expected_hub}"]),
                                "-e", f"site_oidc_surface={surface}", "-e", f"joining_site_id={joining_site_id}", *extra],
                               capture_output=True, text=True, env=run_env, cwd=PLAY.parent)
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

    def test_the_hub_writes_each_surfaces_own_client_for_the_site(self):
        for surface, (_, host) in SURFACES.items():
            with self.subTest(surface=surface):
                Hydra.seen, Hydra.clients = [], {}
                rc, out = self.run_play(surface=surface)
                self.assertEqual(rc, 0, out)
                (method, path, body), = writes()
                self.assertEqual((method, path), ("POST", "/admin/clients"))
                cid = f"{surface}-zagros-b"
                self.assertEqual(body["client_id"], cid)
                self.assertEqual(body["client_secret"], SECRET)
                self.assertEqual(body["redirect_uris"], [f"https://{host}/oauth2/callback"])
                self.assertEqual(body["metadata"], {"goat_site": "zagros-b", "goat_surface": surface, "goat_zone": ZONE})
                # As the surface's own client step writes it, for its oauth2-proxy.
                self.assertEqual(body["grant_types"], ["authorization_code", "refresh_token"])
                self.assertEqual(body["response_types"], ["code"])
                self.assertEqual(body["scope"], "openid profile email groups offline_access")
                self.assertEqual(body["token_endpoint_auth_method"], "client_secret_post")
                self.assertIs(body["skip_consent"], True)
                self.assertEqual(body["access_token_strategy"], "jwt")
                self.assertEqual(body["audience"], [cid])
                self.assertIn("created", out)
                self.assertNotIn(SECRET, out)

    def test_a_rerun_writes_nothing_and_a_new_secret_is_written(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        Hydra.seen = []
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        self.assertEqual(writes(), [], out)
        self.assertIn("no change", out)
        Hydra.seen = []
        rc, out = self.run_play(secret="T" * 40)
        self.assertEqual(rc, 0, out)
        (method, _, body), = writes()
        self.assertEqual((method, body["client_secret"]), ("PUT", "T" * 40))
        self.assertIn("secret re-minted", out)
        self.assertNotIn("T" * 40, out)

    def test_a_surface_not_on_the_list_is_refused_before_any_call(self):
        for surface in ("grafana", "portal", "isitup-x", "", "../isitup"):
            with self.subTest(surface=surface):
                Hydra.seen = []
                rc, out = self.run_play(surface=surface)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("is not one of", out)
                self.assertEqual(Hydra.seen, [])

    def test_an_http_redirect_is_refused_before_any_call(self):
        rc, out = self.run_play(joining={"isitup_oidc_redirect_uri": f"http://isitup.zagros-b.{ZONE}/oauth2/callback"})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("is not an https URI", out)
        self.assertEqual(Hydra.seen, [])

    def test_a_redirect_host_outside_the_sites_names_is_refused_before_any_call(self):
        for joining in ({"isitup_fqdn": f"isitup.zagros.{ZONE}"},
                        {"isitup_fqdn": "isitup.zagros-b.evil.example.net"},
                        {"isitup_fqdn": f"isitup.zagros-b.{ZONE}.evil.example.net"},
                        {"isitup_oidc_redirect_uri": f"https://isitup.zagros-b.{ZONE}@evil.example.net/oauth2/callback"},
                        {"isitup_oidc_redirect_uri": f"https://evil.example.net/x/isitup.zagros-b.{ZONE}/oauth2/callback"}):
            with self.subTest(joining=joining):
                Hydra.seen = []
                rc, out = self.run_play(joining=joining)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("redirect URI", out)
                self.assertEqual(Hydra.seen, [])

    def test_the_id_consoles_client_takes_the_host_its_sign_in_proxy_redirects_to(self):
        # id_admin_console_oauth2_proxy_fqdn is the host in the proxy's
        # OAUTH2_PROXY_REDIRECT_URL (roles/oauth2-proxy-id-console).
        host = f"console.zagros-b.{ZONE}"
        rc, out = self.run_play(surface="id-console", joining={"id_admin_console_oauth2_proxy_fqdn": host})
        self.assertEqual(rc, 0, out)
        (_, _, body), = writes()
        self.assertEqual(body["client_id"], "id-console-zagros-b")
        self.assertEqual(body["redirect_uris"], [f"https://{host}/oauth2/callback"])
        Hydra.seen, Hydra.clients = [], {}
        rc, out = self.run_play(surface="id-console", joining={"id_admin_console_oauth2_proxy_fqdn": f"admin.auth.zagros.{ZONE}"})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("redirect URI", out)
        self.assertEqual(Hydra.seen, [], out)

    def test_relay_health_on_a_management_name_outside_the_sites_names_is_refused(self):
        rc, out = self.run_play(surface="relay-health", joining={"public_mgmt_fqdn": "netbird.example.net"})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("redirect URI", out)
        self.assertEqual(Hydra.seen, [])

    def test_a_client_of_this_id_with_other_or_no_metadata_is_refused(self):
        for metadata in ({"goat_site": "zagros-c", "goat_surface": "isitup"},
                         {"goat_site": "zagros-b", "goat_surface": "relay-health"}, {}, None):
            with self.subTest(metadata=metadata):
                Hydra.seen = []
                Hydra.clients = {"isitup-zagros-b": {
                    "client_id": "isitup-zagros-b", "metadata": metadata,
                    "redirect_uris": [f"https://isitup.zagros-c.{ZONE}/oauth2/callback"]}}
                rc, out = self.run_play()
                self.assertNotEqual(rc, 0, out)
                self.assertIn("No client was written", out)
                self.assertEqual(writes(), [], out)
                self.assertFalse([s for s in Hydra.seen if s[0] == "TOKEN"], out)

    def test_a_client_of_this_site_and_surface_in_another_zone_is_not_rewritten(self):
        # The client records the same site_id under another zone, or no
        # zone; that site is not in this inventory, so only the zone differs.
        for zone in ("other.example.org", "", None):
            with self.subTest(zone=zone):
                Hydra.seen = []
                metadata = {"goat_site": "zagros-b", "goat_surface": "isitup"}
                if zone is not None:
                    metadata["goat_zone"] = zone
                Hydra.clients = {"isitup-zagros-b": {
                    "client_id": "isitup-zagros-b", "metadata": metadata,
                    "redirect_uris": ["https://isitup.zagros-b.other.example.org/oauth2/callback"]}}
                rc, out = self.run_play()
                self.assertNotEqual(rc, 0, out)
                self.assertIn("No client was written", out)
                self.assertIn(ZONE, out)
                self.assertIn("correct site_dns_zone", out)
                self.assertEqual(writes(), [], out)
                self.assertFalse([s for s in Hydra.seen if s[0] == "TOKEN"], out)

    def test_a_client_id_other_than_the_sites_own_is_refused_before_any_call(self):
        for cid in ("isitup", "isitup-zagros-c", "oauth2-proxy-relay-health", "oauth2-proxy-id-console", "grafana"):
            with self.subTest(cid=cid):
                Hydra.seen = []
                rc, out = self.run_play(extra=("-e", f"site_oidc_client_id={cid}"))
                self.assertNotEqual(rc, 0, out)
                self.assertIn("Nothing was written", out)
                self.assertEqual(Hydra.seen, [], out)

    def test_a_joining_hosts_own_site_id_is_refused_before_any_call(self):
        # The joining host's host_vars name another site than its group does.
        rc, out = self.run_play(joiner_host={"site_id": "zagros-c"})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("joining_site_id", out)
        self.assertEqual(Hydra.seen, [], out)

    def test_a_site_id_another_group_declares_is_refused_before_any_call(self):
        rc, out = self.run_play(extra_groups={"zagros_c_hosts": (
            "other-1", {"site_id": "zagros-b", "site_dns_zone": ZONE})})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("is declared by another site", out)
        self.assertEqual(Hydra.seen, [])

    def test_a_missing_or_short_secret_is_refused_before_any_call(self):
        for secret in ("", "short", "op://vault/item/field" + "x" * 20):
            with self.subTest(secret=secret[:6]):
                Hydra.seen = []
                rc, out = self.run_play(secret=secret)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("isitup_oidc_client_secret", out)
                self.assertEqual(Hydra.seen, [])
        rc, out = self.run_play(surface="compliance-proxy", env={"COMPLIANCE_PROXY_OIDC_CLIENT_SECRET": ""})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("COMPLIANCE_PROXY_OIDC_CLIENT_SECRET", out)
        self.assertEqual(Hydra.seen, [])

    def test_a_target_that_is_not_the_hub_is_refused_before_any_call(self):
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

    def test_a_hub_group_with_no_single_admin_writer_is_refused_before_any_call(self):
        for hosts in ({"hub-1": {}, "hub-2": {}},
                      {"hub-b": {"router_role": "B"}, "hub-c": {"router_role": "C"}}):
            with self.subTest(hosts=sorted(hosts)):
                Hydra.seen = []
                rc, out = self.run_play(hub_hosts=hosts)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("admin writer", out)
                self.assertEqual(Hydra.seen, [])

    def test_a_site_id_or_zone_that_is_not_a_dns_name_is_refused(self):
        for joining in ({"site_id": "zagros-b/x"}, {"site_id": "Zagros_B"}, {"site_id": "zagros-b\n"},
                        {"site_dns_zone": "evil.example.org/#"}, {"site_dns_zone": "org"}):
            with self.subTest(joining=joining):
                Hydra.seen = []
                rc, out = self.run_play(joining=joining)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("must be one DNS label", out)
                self.assertEqual(Hydra.seen, [])

    def test_check_only_runs_the_checks_and_makes_no_call_to_hydra(self):
        rc, out = self.run_play(extra=("-e", "site_oidc_client_check_only=true"))
        self.assertEqual(rc, 0, out)
        self.assertIn("no client was written", out)
        self.assertEqual(Hydra.seen, [], out)
        rc, out = self.run_play(joining={"isitup_fqdn": "isitup.zagros.zagros.example.org"},
                                extra=("-e", "site_oidc_client_check_only=true"))
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(Hydra.seen, [], out)

    def test_a_check_only_switch_in_the_inventory_is_overridden_by_the_write_run(self):
        rc, out = self.run_play(all_vars={"site_oidc_client_check_only": True},
                                extra=("-e", "site_oidc_client_check_only=false"))
        self.assertEqual(rc, 0, out)
        self.assertEqual([w[1] for w in writes()], ["/admin/clients"], out)


if __name__ == "__main__":
    unittest.main()
