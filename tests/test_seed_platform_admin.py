#!/usr/bin/env python3
"""ops/e2e/vm/seed-platform-admin.py: one synthetic platform administrator on a
lab goatnet's founder, with a password and an enrolled TOTP second factor, for
the drills that measure the web path at aal2 (gate rows I4 and I5). Exercised
against a stand-in for Kratos's admin and public APIs."""
import base64
import hashlib
import hmac
import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "ops/e2e/vm/seed-platform-admin.py"
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
CODE = "GB-556"  # the seed tool's refusal; ops/errors/catalog.d/<CODE>.yaml


def totp(secret, at=None):
    key = base64.b32decode(secret, casefold=True)
    mac = hmac.new(key, struct.pack(">Q", int(at or time.time()) // 30), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    return "%06d" % ((struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % 1000000)


class Kratos:
    """Identities, password logins and TOTP enrolment, as Kratos answers them."""

    def __init__(self, accept_totp=True, delete_fails=False, base="https://auth.zagros.zagros.lan", delete_drops=False):
        self.identities, self.sessions, self.accept_totp = {}, {}, accept_totp
        self.delete_fails, self.requests, self.writes, self.base = delete_fails, 0, 0, base
        self.groups_ever = []  # every metadata_public.groups value any identity here was given
        self.delete_drops = delete_drops  # a DELETE gets no answer: the connection is closed

    def by_email(self, email):
        return [i for i in self.identities.values() if i["traits"]["email"] == email]

    def handler(self):
        k = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def parse_request(self):
                ok = super().parse_request()
                k.requests += 1
                if self.command in ("POST", "PUT", "PATCH", "DELETE"):
                    k.writes += 1
                return ok

            def reply(self, code, body=None):
                data = json.dumps(body).encode() if body is not None else b""
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def body(self):
                return json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")

            def do_GET(self):
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if u.path == "/admin/identities":
                    return self.reply(200, k.by_email(q.get("credentials_identifier", [""])[0]))
                if u.path == "/self-service/login/api":
                    return self.reply(200, {"id": "login-flow", "ui": {"action": k.base + "/self-service/login?flow=login-flow"}})
                if u.path == "/sessions/whoami":
                    ident = k.sessions.get(self.headers.get("X-Session-Token"))
                    if not ident:
                        return self.reply(401, {"error": {"id": "session_inactive"}})
                    return self.reply(200, {"identity": {"id": ident}})
                if u.path == "/self-service/settings/api":
                    if self.headers.get("X-Session-Token") not in k.sessions:
                        return self.reply(401, {"error": {"id": "session_inactive"}})
                    return self.reply(200, {"id": "settings-flow", "ui": {"nodes": [
                        {"attributes": {"id": "totp_qr"}},
                        {"attributes": {"id": "totp_secret_key", "text": {"text": SECRET}}}]}})
                return self.reply(404, {})

            def do_POST(self):
                u = urlparse(self.path)
                b = self.body()
                if u.path == "/admin/identities":
                    if k.by_email(b["traits"]["email"]):
                        return self.reply(409, {"error": {"reason": "exists"}})
                    i = dict(b, id=str(uuid.uuid4()), credentials={"password": {}})
                    k.identities[i["id"]] = i
                    return self.reply(201, i)
                if u.path == "/self-service/login" and b.get("method") == "password":
                    for i in k.by_email(b.get("identifier")):
                        if i["credentials_in"]["password"]["config"]["password"] == b.get("password"):
                            tok = str(uuid.uuid4())
                            k.sessions[tok] = i["id"]
                            return self.reply(200, {"session_token": tok})
                    return self.reply(400, {"error": "bad credentials"})
                if u.path == "/self-service/settings" and b.get("method") == "totp":
                    ident = k.sessions.get(self.headers.get("X-Session-Token"))
                    # Kratos also takes the previous 30 s window's code, so a
                    # code made just before a window edge still enrols.
                    now = time.time()
                    codes = {totp(SECRET, now), totp(SECRET, now - 30)}
                    if not ident or not k.accept_totp or b.get("totp_code") not in codes:
                        return self.reply(400, {"ui": {"messages": [{"text": "code invalid"}]}})
                    k.identities[ident]["credentials"]["totp"] = {}
                    return self.reply(200, {"state": "success"})
                return self.reply(404, {})

            def do_PATCH(self):
                ident = urlparse(self.path).path.rsplit("/", 1)[-1]
                if ident not in k.identities:
                    return self.reply(404, {})
                for op in self.body():
                    if op.get("op") == "replace" and op.get("path") == "/metadata_public":
                        k.identities[ident]["metadata_public"] = op["value"]
                        k.groups_ever.append(list(op["value"].get("groups") or []))
                return self.reply(200, {k_: v for k_, v in k.identities[ident].items() if k_ != "credentials_in"})

            def do_DELETE(self):
                ident = urlparse(self.path).path.rsplit("/", 1)[-1]
                if k.delete_fails:
                    return self.reply(500, {"error": "the database is gone"})
                if k.delete_drops:
                    self.close_connection = True
                    self.connection.shutdown(2)
                    return
                if k.identities.pop(ident, None) is None:
                    return self.reply(404, {})
                return self.reply(204)

        return H


class Seed(unittest.TestCase):
    def serve(self, kratos):
        # Kratos's admin import keeps the plaintext it was given only to hash it;
        # the stand-in keeps it so its login can check it.
        orig = kratos.handler()

        class Keep(orig):
            def do_POST(self):
                if urlparse(self.path).path == "/admin/identities":
                    raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                    b = json.loads(raw)
                    if kratos.by_email(b["traits"]["email"]):
                        return self.reply(409, {})
                    i = dict(b, id=str(uuid.uuid4()), credentials={"password": {}}, credentials_in=b["credentials"])
                    kratos.identities[i["id"]] = i
                    kratos.groups_ever.append(list((b.get("metadata_public") or {}).get("groups") or []))
                    return self.reply(201, {k: v for k, v in i.items() if k != "credentials_in"})
                return orig.do_POST(self)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Keep)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_port}"

    def run_seed(self, url, *args, checkout=None, admin=None, env=None):
        """url serves both ports unless admin names another Kratos's admin port."""
        return subprocess.run([sys.executable, str(SEED), *args, "--checkout", str(checkout or self.lab),
                               "--goatnet", "zagros", "--kratos-admin", admin or url, "--kratos-public", url],
                              capture_output=True, text=True, timeout=30, env=env)

    def checkout(self, name, marker):
        gv = self.dir / name / "ops/ansible/group_vars/zagros_hosts"
        gv.mkdir(parents=True)
        if marker is not None:
            (gv / "zz-vm-founder.yml").write_text('mesh_enrollment_url: "https://netbird.zagros.lan:443"\n' + marker)
        return self.dir / name

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.lab = self.checkout("lab", "goat_lab_harness: vm-founder\ngoat_lab_harness_zone: zagros.lan\n")

    def test_seed_makes_a_platform_admin_with_totp_and_a_0600_file(self):
        k = Kratos()
        url = self.serve(k)
        out = self.dir / "admin.secret"
        p = self.run_seed(url, "seed", "--email", "drill-admin@example.org", "--out", str(out))
        self.assertEqual(p.returncode, 0, p.stderr)
        [ident] = k.by_email("drill-admin@example.org")
        self.assertEqual(ident["metadata_public"]["groups"], ["PLATFORM-ADMIN"])
        self.assertIn("totp", ident["credentials"])
        self.assertEqual(stat.S_IMODE(os.stat(out).st_mode), 0o600)
        rec = json.loads(out.read_text())
        self.assertEqual(rec["email"], "drill-admin@example.org")
        self.assertEqual(rec["totp_secret"], SECRET)
        self.assertGreaterEqual(len(rec["password"]), 20)
        self.assertEqual(rec["identity_id"], ident["id"])
        self.assertEqual(rec["seeded_by"], "seed-platform-admin")
        for secret in (rec["password"], SECRET):
            self.assertNotIn(secret, p.stdout + p.stderr)

    def test_seed_refuses_an_existing_identity_and_leaves_it(self):
        k = Kratos()
        url = self.serve(k)
        self.assertEqual(self.run_seed(url, "seed", "--email", "a@example.org", "--out", str(self.dir / "1")).returncode, 0)
        p = self.run_seed(url, "seed", "--email", "a@example.org", "--out", str(self.dir / "2"))
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("already", p.stderr)
        self.assertEqual(len(k.by_email("a@example.org")), 1)
        self.assertFalse((self.dir / "2").exists())

    def test_seed_refuses_to_write_over_a_file(self):
        k = Kratos()
        url = self.serve(k)
        out = self.dir / "taken"
        out.write_text("x")
        p = self.run_seed(url, "seed", "--email", "b@example.org", "--out", str(out))
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(out.read_text(), "x")
        self.assertEqual(k.by_email("b@example.org"), [])

    def test_a_refused_totp_code_removes_the_half_made_identity(self):
        k = Kratos(accept_totp=False)
        url = self.serve(k)
        out = self.dir / "c.secret"
        p = self.run_seed(url, "seed", "--email", "c@example.org", "--out", str(out))
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("TOTP", p.stderr)
        self.assertEqual(k.by_email("c@example.org"), [])
        self.assertFalse(out.exists())

    def test_remove_deletes_it_and_is_quiet_when_it_is_gone(self):
        k = Kratos()
        url = self.serve(k)
        self.assertEqual(self.run_seed(url, "seed", "--email", "d@example.org", "--out", str(self.dir / "d")).returncode, 0)
        p = self.run_seed(url, "remove", "--email", "d@example.org")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(k.by_email("d@example.org"), [])
        p = self.run_seed(url, "remove", "--email", "d@example.org")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("none", p.stderr)

    def test_a_goatnet_without_the_lab_marker_is_refused_before_any_request(self):
        for name, marker in (("no-file", None), ("no-key", "netbird_version: x\n"), ("other-value", "goat_lab_harness: yes\n")):
            with self.subTest(name):
                k = Kratos()
                url = self.serve(k)
                p = self.run_seed(url, "seed", "--email", "f@example.org", "--out", str(self.dir / name), checkout=self.checkout(name, marker))
                self.assertNotEqual(p.returncode, 0)
                self.assertIn(CODE, p.stderr)
                self.assertEqual(k.requests, 0)
                p = self.run_seed(url, "remove", "--email", "f@example.org", checkout=self.dir / name)
                self.assertIn(CODE, p.stderr)
                self.assertEqual(k.requests, 0)

    def test_a_kratos_url_off_loopback_is_refused_before_any_request(self):
        k = Kratos()
        url = self.serve(k)
        for admin in ("http://10.88.0.2:4434", "http://kratos:4434", "https://127.0.0.1.example.org:4434"):
            with self.subTest(admin):
                p = self.run_seed(url, "seed", "--email", "g@example.org", "--out", str(self.dir / "g"), admin=admin)
                self.assertNotEqual(p.returncode, 0)
                self.assertIn(CODE, p.stderr)
        self.assertEqual(k.requests, 0)

    def test_a_kratos_that_serves_another_goatnet_is_refused_before_any_write(self):
        for base in ("https://auth.pasture.pasture.lan", "https://auth.zagros.example.org", "https://login.zagros.zagros.lan"):
            with self.subTest(base):
                k = Kratos(base=base)
                url = self.serve(k)
                p = self.run_seed(url, "seed", "--email", "k@example.org", "--out", str(self.dir / "k"))
                self.assertNotEqual(p.returncode, 0)
                self.assertIn(CODE, p.stderr)
                self.assertIn("auth.zagros.zagros.lan", p.stderr)
                self.assertEqual((k.writes, k.identities), (0, {}))
                self.assertFalse((self.dir / "k").exists())
                p = self.run_seed(url, "remove", "--email", "k@example.org")
                self.assertIn(CODE, p.stderr)
                self.assertEqual(k.writes, 0)

    def test_the_identity_holds_its_group_only_after_the_public_port_signed_it_in(self):
        k = Kratos()
        url = self.serve(k)
        p = self.run_seed(url, "seed", "--email", "m@example.org", "--out", str(self.dir / "m"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(k.groups_ever, [[], ["PLATFORM-ADMIN"]])

    def test_admin_and_public_ports_of_two_kratos_are_refused_and_nothing_privileged_is_made(self):
        admin_side, public_side = Kratos(), Kratos()
        admin_url, public_url = self.serve(admin_side), self.serve(public_side)
        out = self.dir / "n"
        p = self.run_seed(public_url, "seed", "--email", "n@example.org", "--out", str(out), admin=admin_url)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn(CODE, p.stderr)
        self.assertIn("not one Kratos", p.stderr)
        self.assertNotIn(["PLATFORM-ADMIN"], admin_side.groups_ever + public_side.groups_ever)
        self.assertEqual((admin_side.identities, public_side.identities), ({}, {}))
        self.assertFalse(out.exists())

    def test_a_marker_without_its_zone_is_refused_before_any_request(self):
        k = Kratos()
        url = self.serve(k)
        p = self.run_seed(url, "seed", "--email", "l@example.org", "--out", str(self.dir / "l"),
                          checkout=self.checkout("nozone", "goat_lab_harness: vm-founder\n"))
        self.assertIn(CODE, p.stderr)
        self.assertEqual(k.requests, 0)

    def test_remove_leaves_an_identity_it_did_not_seed(self):
        k = Kratos()
        url = self.serve(k)
        k.identities["person"] = {"id": "person", "traits": {"email": "h@example.org"}, "metadata_admin": None}
        p = self.run_seed(url, "remove", "--email", "h@example.org")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("did not seed", p.stderr)
        self.assertIn("person", k.identities)

    def test_remove_deletes_the_file_too(self):
        k = Kratos()
        url = self.serve(k)
        out = self.dir / "i.secret"
        self.assertEqual(self.run_seed(url, "seed", "--email", "i@example.org", "--out", str(out)).returncode, 0)
        p = self.run_seed(url, "remove", "--email", "i@example.org", "--out", str(out))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(out.exists())
        self.assertEqual(k.by_email("i@example.org"), [])

    def test_a_failed_cleanup_delete_is_named(self):
        k = Kratos(accept_totp=False, delete_fails=True)
        url = self.serve(k)
        p = self.run_seed(url, "seed", "--email", "j@example.org", "--out", str(self.dir / "j"))
        self.assertNotEqual(p.returncode, 0)
        [ident] = k.by_email("j@example.org")
        self.assertIn("could not remove", p.stderr)
        self.assertIn(ident["id"], p.stderr)
        self.assertIn("HOLDS PLATFORM-ADMIN", p.stderr)

    def test_a_failed_cleanup_before_the_group_says_it_holds_none(self):
        admin_side, public_side = Kratos(delete_fails=True), Kratos()
        admin_url, public_url = self.serve(admin_side), self.serve(public_side)
        p = self.run_seed(public_url, "seed", "--email", "r@example.org", "--out", str(self.dir / "r"), admin=admin_url)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("could not remove", p.stderr)
        self.assertIn("holds no group", p.stderr)
        self.assertNotIn("HOLDS PLATFORM-ADMIN", p.stderr)

    def test_remove_refuses_an_out_file_that_is_not_its_own_and_deletes_nothing(self):
        k = Kratos()
        url = self.serve(k)
        good = self.dir / "s.json"
        self.assertEqual(self.run_seed(url, "seed", "--email", "s@example.org", "--out", str(good)).returncode, 0)
        other = self.dir / "other.json"
        self.assertEqual(self.run_seed(url, "seed", "--email", "t@example.org", "--out", str(other)).returncode, 0)
        cases = {"a text file": "not json at all\n", "json of another kind": '{"email": "s@example.org"}\n',
                 "the secrets of another address": other.read_text()}
        for name, body in cases.items():
            with self.subTest(name):
                f = self.dir / ("wrong-" + name.replace(" ", "-"))
                f.write_text(body)
                p = self.run_seed(url, "remove", "--email", "s@example.org", "--out", str(f))
                self.assertNotEqual(p.returncode, 0)
                self.assertIn("not this tool's secrets file", p.stderr)
                self.assertEqual(f.read_text(), body)
                self.assertEqual(len(k.by_email("s@example.org")), 1)
        self.assertTrue(good.exists())
        p = self.run_seed(url, "remove", "--email", "s@example.org", "--out", str(good))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(good.exists())
        self.assertEqual(k.by_email("s@example.org"), [])

    def test_a_proxy_in_the_environment_is_not_used(self):
        k = Kratos()
        url = self.serve(k)
        env = dict(os.environ, http_proxy="http://127.0.0.1:9", HTTP_PROXY="http://127.0.0.1:9",
                   https_proxy="http://127.0.0.1:9", no_proxy="", NO_PROXY="")
        p = self.run_seed(url, "seed", "--email", "o@example.org", "--out", str(self.dir / "o"), env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        p = self.run_seed(url, "remove", "--email", "o@example.org", "--out", str(self.dir / "o"), env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(k.by_email("o@example.org"), [])

    def test_a_cleanup_delete_that_gets_no_answer_is_reported_and_fails(self):
        k = Kratos(accept_totp=False, delete_drops=True)
        url = self.serve(k)
        p = self.run_seed(url, "seed", "--email", "q@example.org", "--out", str(self.dir / "q"))
        self.assertNotEqual(p.returncode, 0)
        [ident] = k.by_email("q@example.org")
        self.assertIn("could not remove", p.stderr)
        self.assertIn(ident["id"], p.stderr)
        self.assertIn("TOTP", p.stderr)  # the first failure is still the one named
        self.assertNotIn("Traceback", p.stderr)

    def test_only_the_lab_harness_writes_the_marker(self):
        out = subprocess.run(["git", "-C", str(ROOT), "grep", "-l", "goat_lab_harness"], capture_output=True, text=True).stdout.split()
        self.assertEqual(sorted(out), sorted(["ops/e2e/vm/founder.sh", "ops/e2e/vm/seed-platform-admin.py",
                                              "ops/errors/catalog.d/"+CODE+".yaml", "docs/reference/errors/"+CODE+".md",
                                              "tests/test_seed_platform_admin.py"]))
        founder = (ROOT / "ops/e2e/vm/founder.sh").read_text()
        self.assertIn("goat_lab_harness: vm-founder", founder)
        self.assertIn("goat_lab_harness_zone: $zone", founder)

    def test_only_example_org_addresses(self):
        k = Kratos()
        url = self.serve(k)
        p = self.run_seed(url, "seed", "--email", "someone@mail.test", "--out", str(self.dir / "e"))
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(k.identities, {})


if __name__ == "__main__":
    unittest.main()
