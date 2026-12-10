"""grafana-oidc-client-at-hub.yml: a joining site's Grafana OAuth2 client is
written only at the goatnet's hub, under the site's own id (write inventory K15;
docs/design/goatbuilder.md, Grafana at a single-host joining site).

Each case writes an inventory of a hub group and a joining site's group (both on
localhost, connection local, no privilege), runs the play against a stand-in
Hydra (admin API and token endpoint) on a loopback port that records every
request, and checks whether the play wrote the client, with what, or refused
before any write.

Skipped, and saying so, when ansible-playbook is not on PATH.
"""
import base64
import hashlib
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
PLAY = Path(__file__).resolve().parents[2] / "grafana-oidc-client-at-hub.yml"
SECRET = "s" * 40


class Hydra(BaseHTTPRequestHandler):
    """Hydra as the play and the grafana-oidc-client role call it: the admin
    API (ready, a client store) and the public token endpoint, every request
    recorded. Like Hydra, a GET of a client never returns its secret, and the
    token endpoint authenticates the client by the method it declares before it
    looks at the grant: a wrong secret is 401 invalid_client, the right one with
    a code Hydra never issued is 400 invalid_grant."""
    seen = []
    clients = {}
    token_status = None  # set to force the token endpoint's answer
    token_error = "server_error"  # the error a forced answer carries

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

    def _token(self, raw):
        form = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Basic "):
            cid, _, sec = base64.b64decode(auth[6:]).decode().partition(":")
            cid, sec, method = unquote(cid), unquote(sec), "client_secret_basic"
        else:
            cid, sec, method = form.get("client_id"), form.get("client_secret"), "client_secret_post"
        # Recorded without the secret, so a test can look for it anywhere.
        Hydra.seen.append(("TOKEN", self.path, {"client_id": cid, "method": method,
                                                "grant_type": form.get("grant_type")}))
        if Hydra.token_status:
            self._reply(Hydra.token_status, json.dumps({"error": Hydra.token_error}).encode())
            return
        c = Hydra.clients.get(cid)
        if (c is None or c.get("token_endpoint_auth_method", "client_secret_basic") != method
                or c.get("client_secret") != sec):
            self._reply(401, b'{"error":"invalid_client"}')
            return
        self._reply(400, b'{"error":"invalid_grant"}')

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/oauth2/token":
            self._token(raw)
            return
        body = json.loads(raw)
        Hydra.seen.append(("POST", self.path, body))
        Hydra.clients[body["client_id"]] = body
        self._reply(201, json.dumps(body).encode())

    def do_PUT(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Hydra.seen.append(("PUT", self.path, body))
        Hydra.clients[body["client_id"]] = body
        self._reply(200, json.dumps(body).encode())


def writes():
    return [s for s in Hydra.seen if s[0] in ("POST", "PUT")]


def token_checks():
    return [s for s in Hydra.seen if s[0] == "TOKEN"]


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class GrafanaClientAtHub(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Hydra)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.admin = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        Hydra.seen = []
        Hydra.clients = {}
        Hydra.token_status = None
        Hydra.token_error = "server_error"

    def run_play(self, hub=None, joining=None, all_vars=None, target="zagros_hosts",
                 joining_group="zagros_b_hosts", secret=SECRET, hub_hosts=None, ref_prefix=None,
                 admin_override=True, public=None, extra=(), joiner_host=None, extra_groups=None,
                 joining_site_id=None, expected_hub=None, inv_group_vars=None):
        hub_vars = {"site_id": "zagros", "site_dns_zone": "zagros.example.org"}
        hub_vars.update(hub or {})
        joining_vars = {"site_id": "zagros-b", "site_dns_zone": "zagros.example.org"}
        joining_vars.update(joining or {})
        local = {"ansible_connection": "local", "ansible_python_interpreter": shutil.which("python3")}
        inv = {"all": {"vars": dict({"goatnet_hub_site": "zagros"}, **(all_vars or {})),
                       "children": {
                           "zagros_hosts": {"hosts": {name: dict(local, **hv) for name, hv in (hub_hosts or {"hub-1": {}}).items()},
                                            "vars": hub_vars},
                           "zagros_b_hosts": {"hosts": {"joiner-1": dict(local, **(joiner_host or {}))}, "vars": joining_vars}}}}
        for name, (host, gvars) in (extra_groups or {}).items():
            inv["all"]["children"][name] = {"hosts": {host: local}, "vars": gvars}
        if joining_site_id is None:
            joining_site_id = joining_vars["site_id"]
        if (all_vars or {}).get("goatnet_hub_site") == "":
            del inv["all"]["vars"]["goatnet_hub_site"]
        if expected_hub is None:
            expected_hub = inv["all"]["vars"].get("goatnet_hub_site") or "zagros"
        env = dict(os.environ, PATH=HUB_RECORD_PATH, ANSIBLE_BECOME_EXE=HUB_RECORD_SUDO, ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0",
                   ANSIBLE_LOCALHOST_WARNING="False", ANSIBLE_INVENTORY_ENABLED="yaml,ini",
                   ANSIBLE_ROLES_PATH=str(PLAY.parent / "roles"))
        env.pop("ZAGROS_B_GRAFANA_OIDC_CLIENT_SECRET", None)
        env.pop("GOAT_SECRET_REF_PREFIX", None)
        if ref_prefix is not None:
            env["GOAT_SECRET_REF_PREFIX"] = ref_prefix
        if secret is not None:
            env["ZAGROS_B_GRAFANA_OIDC_CLIENT_SECRET"] = secret
        with tempfile.TemporaryDirectory() as tmp:
            yml = Path(tmp) / "inventory.yml"
            yml.write_text(json.dumps(inv))
            for group, gvars in (inv_group_vars or {}).items():
                (Path(tmp) / "group_vars").mkdir(exist_ok=True)
                (Path(tmp) / "group_vars" / f"{group}.yml").write_text(json.dumps(gvars))
            # Without the override the play derives Hydra's admin and public
            # URLs from the hub's hydra_admin_host_port and
            # hydra_public_host_port, set here to the stand-in's port.
            port = self.server.server_address[1]
            admin = (["-e", f"grafana_oidc_hydra_admin={self.admin}",
                      "-e", f"grafana_oidc_hydra_public={public or self.admin}"] if admin_override
                     else ["-e", f"hydra_admin_host_port={port}", "-e", f"hydra_public_host_port={port}"])
            p = subprocess.run(["ansible-playbook", "-i", str(yml), str(PLAY),
                                "-e", f"target={target}", "-e", f"joining_site_group={joining_group}",
                                *([] if expected_hub == "" else ["-e", f"expected_goatnet_hub={expected_hub}"]),
                                "-e", f"joining_site_id={joining_site_id}"] + admin + list(extra),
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

    def test_the_hub_writes_the_sites_own_client(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        (method, path, body), = writes()
        self.assertEqual((method, path), ("POST", "/admin/clients"))
        self.assertEqual(body["client_id"], "grafana-zagros-b")
        self.assertEqual(body["redirect_uris"], ["https://grafana.zagros-b.zagros.example.org/login/generic_oauth"])
        self.assertEqual(body["client_secret"], SECRET)
        self.assertEqual(body["audience"], ["grafana-zagros-b"])
        self.assertEqual(body["metadata"], {"goat_site": "zagros-b", "goat_surface": "grafana", "goat_zone": "zagros.example.org"})
        self.assertIn(("GET", "/admin/clients/grafana-zagros-b", None), Hydra.seen)
        self.assertNotIn(SECRET, out, "the secret is never printed")

    def test_a_rerun_with_the_same_secret_writes_nothing(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        Hydra.seen = []
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        self.assertEqual(writes(), [], out)
        self.assertIn("action:       no change", out)
        # The secret was checked by signing in at Hydra's token endpoint.
        self.assertEqual([t[2] for t in token_checks()],
                         [{"client_id": "grafana-zagros-b", "method": "client_secret_post",
                           "grant_type": "authorization_code"}], out)

    def test_no_hash_of_the_secret_is_written(self):
        # Client metadata replicates to every site and any admin-API reader
        # sees it: a fast hash of the secret there could be guessed offline.
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        rc, out = self.run_play(secret="t" * 40)
        self.assertEqual(rc, 0, out)
        for method, _, body in writes():
            with self.subTest(method=method):
                self.assertEqual(sorted(body["metadata"]), ["goat_site", "goat_surface", "goat_zone"])
                text = json.dumps(body)
                for value in ("s" * 40, "t" * 40):
                    for algo in ("sha256", "sha512", "sha1", "md5"):
                        self.assertNotIn(hashlib.new(algo, value.encode()).hexdigest(), text)

    def test_a_token_endpoint_answer_that_is_neither_is_refused_without_a_write(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        Hydra.seen = []
        Hydra.token_status = 500
        rc, out = self.run_play()
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(writes(), [], out)
        self.assertIn("token endpoint", out)
        self.assertNotIn(SECRET, out, "the secret is never printed")

    def test_a_401_that_is_not_invalid_client_is_refused_without_a_write(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        Hydra.seen = []
        Hydra.token_status, Hydra.token_error = 401, "access_denied"
        rc, out = self.run_play()
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(writes(), [], out)
        self.assertIn("answered 401 access_denied", out)
        self.assertNotIn(SECRET, out, "the secret is never printed")

    def test_an_unreachable_token_endpoint_is_retried_then_refused_without_a_write(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        Hydra.seen = []
        # Nothing listens on port 9 of the loopback: the check gets no answer.
        rc, out = self.run_play(public="http://127.0.0.1:9")
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(writes(), [], out)
        self.assertIn("answered -1", out)
        self.assertIn("retries left", out)
        self.assertNotIn(SECRET, out, "the secret is never printed")

    def test_a_5xx_from_the_token_endpoint_is_retried(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        Hydra.seen = []
        Hydra.token_status = 503
        rc, out = self.run_play()
        self.assertNotEqual(rc, 0, out)
        self.assertGreater(len(token_checks()), 1, out)
        self.assertEqual(writes(), [], out)

    def test_old_secret_metadata_is_drift_and_is_written_away(self):
        # A client written by an earlier version of the role kept a hash of
        # its secret in its metadata; the next run rewrites it without one.
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        Hydra.clients["grafana-zagros-b"]["metadata"]["goat_secret_sha256"] = "0" * 64
        Hydra.seen = []
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        (method, _, body), = writes()
        self.assertEqual(method, "PUT")
        self.assertNotIn("goat_secret_sha256", body["metadata"])
        self.assertIn("updated (drift)", out)
        self.assertNotIn("re-minted", out)

    def test_a_client_that_signs_in_by_another_method_is_rewritten_unchecked(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        Hydra.clients["grafana-zagros-b"]["token_endpoint_auth_method"] = "none"
        Hydra.seen = []
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        self.assertEqual(token_checks(), [], out)
        (method, _, body), = writes()
        self.assertEqual((method, body["token_endpoint_auth_method"]), ("PUT", "client_secret_post"))
        self.assertIn("a method the secret check cannot use", out)

    def test_a_client_that_signs_in_by_basic_auth_is_checked_that_way(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        Hydra.clients["grafana-zagros-b"]["token_endpoint_auth_method"] = "client_secret_basic"
        Hydra.seen = []
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        self.assertEqual([t[2]["method"] for t in token_checks()], ["client_secret_basic"], out)
        (method, _, body), = writes()
        self.assertEqual(body["token_endpoint_auth_method"], "client_secret_post")
        self.assertIn("updated (drift)", out)
        self.assertNotIn("re-minted", out)

    def test_a_re_minted_secret_is_written_and_said(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        Hydra.seen = []
        rc, out = self.run_play(secret="t" * 40)
        self.assertEqual(rc, 0, out)
        (method, _, body), = writes()
        self.assertEqual((method, body["client_secret"]), ("PUT", "t" * 40))
        self.assertIn("secret re-minted", out)
        self.assertNotIn("t" * 40, out, "the secret is never printed")

    def test_a_field_change_alone_is_not_called_a_new_secret(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        Hydra.clients["grafana-zagros-b"]["redirect_uris"] = ["https://elsewhere.example.org/"]
        Hydra.seen = []
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        (method, _, body), = writes()
        self.assertEqual(body["redirect_uris"], ["https://grafana.zagros-b.zagros.example.org/login/generic_oauth"])
        self.assertIn("updated (drift)", out)
        self.assertNotIn("re-minted", out)

    def test_a_client_written_with_another_secret_by_hand_is_rewritten_and_said(self):
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        Hydra.clients["grafana-zagros-b"]["client_secret"] = "h" * 40
        Hydra.seen = []
        rc, out = self.run_play()
        self.assertEqual(rc, 0, out)
        (method, _, body), = writes()
        self.assertEqual((method, body["client_secret"]), ("PUT", SECRET))
        self.assertIn("secret re-minted", out)

    def test_an_intra_site_pair_hub_is_its_a_node(self):
        rc, out = self.run_play(hub={"intra_site_pair": True}, all_vars={"goatnet_hub_site": "zagros_a"})
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(writes()), 1, out)

    def test_the_client_is_written_at_the_hubs_admin_writer_not_its_first_host(self):
        # The standby (router_role B) is listed first; Hydra runs, and Spock
        # replicates, only from the admin writer (router_role A).
        rc, out = self.run_play(hub={"intra_site_pair": True}, all_vars={"goatnet_hub_site": "zagros_a"},
                                hub_hosts={"hub-b": {"router_role": "B"}, "hub-a": {"router_role": "A"}})
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(writes()), 1, out)
        self.assertRegex(out, r"ok: \[hub-a\]")
        self.assertNotRegex(out, r"(ok|changed|skipping): \[hub-b\]")

    def test_a_moved_admin_writer_is_followed(self):
        rc, out = self.run_play(hub={"intra_site_pair": True, "admin_write_role": "B"},
                                all_vars={"goatnet_hub_site": "zagros_a"},
                                hub_hosts={"hub-a": {"router_role": "A"}, "hub-b": {"router_role": "B"}})
        self.assertEqual(rc, 0, out)
        self.assertRegex(out, r"ok: \[hub-b\]")
        self.assertNotRegex(out, r"(ok|changed|skipping): \[hub-a\]")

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
        rc, out = self.run_play(all_vars={"goatnet_hub_site": "zagros_c"})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("written only at the goatnet's hub", out)
        self.assertEqual(Hydra.seen, [])

    def test_a_pair_site_named_without_its_a_node_is_not_the_hub(self):
        rc, out = self.run_play(hub={"intra_site_pair": True})
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(Hydra.seen, [])

    def test_no_hub_declared_is_refused(self):
        rc, out = self.run_play(all_vars={"goatnet_hub_site": ""})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("hub-1 resolves goatnet_hub_site to nothing", out)
        self.assertEqual(Hydra.seen, [])

    def test_the_hubs_own_site_is_refused(self):
        rc, out = self.run_play(joining_group="zagros_hosts")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("the hub's own site", out)
        self.assertEqual(Hydra.seen, [])

    def test_the_hydra_admin_url_is_the_hubs_loopback_port(self):
        rc, out = self.run_play(admin_override=False)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(writes()), 1, out)

    def test_every_store_reference_is_refused(self):
        for secret, prefix in (("bao://kv/grafana/" + "x" * 32, None), ("bw://item/" + "x" * 32, None),
                               ("op://vault/item/" + "x" * 32, "vault+ref:"),
                               ("vault+ref:" + "x" * 32, "vault+ref:")):
            with self.subTest(secret=secret[:6], prefix=prefix):
                Hydra.seen = []
                rc, out = self.run_play(secret=secret, ref_prefix=prefix)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("ZAGROS_B_GRAFANA_OIDC_CLIENT_SECRET", out)
                self.assertEqual(Hydra.seen, [])

    def test_a_missing_short_or_unresolved_secret_is_refused(self):
        for secret in (None, "short", "op://vault/item/" + "x" * 32):
            with self.subTest(secret=secret and secret[:5]):
                Hydra.seen = []
                rc, out = self.run_play(secret=secret)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("ZAGROS_B_GRAFANA_OIDC_CLIENT_SECRET", out)
                self.assertEqual(Hydra.seen, [])

    def test_a_joining_site_with_no_zone_is_refused(self):
        rc, out = self.run_play(joining={"site_dns_zone": ""})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("declares no site_id or site_dns_zone", out)
        self.assertEqual(Hydra.seen, [])

    def test_a_client_id_other_than_the_sites_own_is_refused_before_any_call(self):
        for cid in ("grafana", "grafana-zagros-c", "isitup"):
            with self.subTest(cid=cid):
                Hydra.seen = []
                rc, out = self.run_play(extra=("-e", f"grafana_oidc_client_id={cid}"))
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
            "other-1", {"site_id": "zagros-b", "site_dns_zone": "zagros.example.org"})})
        self.assertNotEqual(rc, 0, out)
        self.assertIn("is declared by another site", out)
        self.assertEqual(Hydra.seen, [])

    def test_a_client_of_this_id_with_other_metadata_is_refused(self):
        for metadata in ({"goat_site": "zagros-c"}, {"goat_surface": "isitup"},
                         {"goat_site": "zagros-b", "goat_surface": "grafana", "goat_zone": "other.example.org"}):
            with self.subTest(metadata=metadata):
                Hydra.seen = []
                Hydra.clients = {"grafana-zagros-b": {"client_id": "grafana-zagros-b", "metadata": metadata,
                                                      "client_secret": SECRET,
                                                      "token_endpoint_auth_method": "client_secret_post"}}
                rc, out = self.run_play()
                self.assertNotEqual(rc, 0, out)
                self.assertIn("No client was written", out)
                self.assertEqual(writes(), [], out)
                self.assertFalse(token_checks(), out)

    def test_a_zone_or_redirect_host_that_is_not_the_sites_own_is_refused_before_any_call(self):
        for joining, extra in (({"site_dns_zone": "zagros.example.org@evil.example"}, ()),
                               ({"site_dns_zone": "zagros.example.org:8443"}, ()),
                               ({"site_dns_zone": "zagros.example.org/x"}, ()),
                               ({"site_dns_zone": "org"}, ()),
                               ({}, ("-e", "grafana_oidc_redirect_uri=https://evil.example/login/generic_oauth")),
                               ({}, ("-e", "grafana_oidc_redirect_uri=https://grafana.zagros-b.zagros.example.org@evil.example/login/generic_oauth")),
                               ({}, ("-e", "grafana_oidc_redirect_uri=https://grafana.zagros-b.zagros.example.org:8443/login/generic_oauth")),
                               ({}, ("-e", "grafana_oidc_redirect_uri=http://grafana.zagros-b.zagros.example.org/login/generic_oauth"))):
            with self.subTest(joining=joining, extra=extra):
                Hydra.seen, Hydra.clients = [], {}
                rc, out = self.run_play(joining=joining, extra=extra)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("Nothing was written", out)
                self.assertEqual(Hydra.seen, [], out)

    def test_a_client_of_this_id_with_no_metadata_is_not_rewritten(self):
        for metadata in (None, {}):
            with self.subTest(metadata=metadata):
                Hydra.seen = []
                Hydra.clients = {"grafana-zagros-b": {"client_id": "grafana-zagros-b", "metadata": metadata,
                                                      "redirect_uris": ["https://evil.example/login/generic_oauth"],
                                                      "client_secret": SECRET,
                                                      "token_endpoint_auth_method": "client_secret_post"}}
                rc, out = self.run_play()
                self.assertNotEqual(rc, 0, out)
                self.assertIn("No client was written", out)
                self.assertIn("by hand", out)
                self.assertEqual(writes(), [], out)

    def test_a_group_with_no_host_is_refused(self):
        rc, out = self.run_play(joining_group="nowhere_hosts")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("each a group with a host in this inventory", out)
        self.assertEqual(Hydra.seen, [])


if __name__ == "__main__":
    unittest.main()
