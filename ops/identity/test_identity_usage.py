#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
#
# identity-usage.py: a layer that was read only in part is unknown, never
# "never-used". A local HTTP server stands in for the portal and for Kratos.
#
# Run: python3 ops/identity/test_identity_usage.py

import contextlib
import http.server
import importlib.util
import io
import json
import os
import sys
import threading
import unittest
import urllib.parse
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("identity_usage", os.path.join(HERE, "identity-usage.py"))
iu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(iu)


class Stub(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, code, body, link=""):
        raw = json.dumps(body).encode()
        self.send_response(code)
        if link:
            self.send_header("Link", link)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        names = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["netbird_names"]
        if self.server.unread_peer in names:
            return self.answer(502, {})
        self.answer(200, {"peers": {n: {"handle": n.removeprefix("peer-")} for n in names}})

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path.endswith("/sessions"):
            return self.answer(200, [{"id": "s"}])
        token = urllib.parse.parse_qs(url.query).get("page_token", ["first"])[0]
        code, people, nxt = self.server.pages[token]
        link = '</admin/identities?page_size=500&page_token=%s>; rel="next"' % nxt if nxt else ""
        self.answer(code, [{"id": p, "traits": {"email": p + "@example.org"}} for p in people], link)


class IdentityUsage(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        self.server.unread_peer = ""
        self.server.pages = {"first": (200, ["amira"], "second"), "second": (200, ["tomas"], "")}
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def report(self, *flags):
        # 501 peers: the lookup asks for the first 500, then for peer-tomas.
        peers = [{"name": "peer-p%d" % i} for i in range(500)] + [{"name": "peer-tomas"}]
        rows = [{"id": h, "handle": h, "email": h + "@example.org", "status": "onboarded"}
                for h in ("amira", "tomas", "zoe")]
        base = "http://127.0.0.1:%d" % self.server.server_port
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.multiple(
                iu, NB_API="https://mgmt.example.org", KRATOS=base, PORTAL=base, MANIFEST_DIR="",
                proposals=lambda db: [dict(r) for r in rows],
                nb=lambda path, token: peers if path == "/api/peers" else []), \
             mock.patch.dict(os.environ, {"PORTAL_LOOKUP_TOKEN": "test"}), \
             mock.patch.object(sys, "argv", ["identity-usage.py", "--env", "zagros", "--json", *flags]), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(iu.main(), 0)
        return {r["handle"]: r for r in json.loads(out.getvalue())}, err.getvalue()

    def test_all_layers_read(self):
        rows, err = self.report("--archive-candidates")
        self.assertEqual(set(rows), {"amira", "zoe"})
        self.assertEqual(err, "")

    def test_one_unread_lookup_group_makes_the_peer_column_unknown(self):
        self.server.unread_peer = "peer-tomas"
        rows, err = self.report()
        self.assertEqual({r["peer"] for r in rows.values()}, {"unknown"})
        self.assertIn("1 of 501 peer(s) unread", err)
        self.assertEqual(self.report("--archive-candidates")[0], {})

    def test_identities_on_the_second_page_are_counted(self):
        rows, _ = self.report()
        self.assertEqual({h: r["login"] for h, r in rows.items()},
                         {"amira": "used", "tomas": "used", "zoe": "never-used"})

    def test_an_unreadable_second_page_makes_the_login_column_unknown(self):
        self.server.pages["second"] = (500, [], "")
        rows, err = self.report()
        self.assertEqual({r["login"] for r in rows.values()}, {"unknown"})
        self.assertIn("login column is UNKNOWN", err)

    def test_a_next_link_after_the_last_page_ends(self):
        self.server.pages["second"] = (200, ["tomas"], "third")
        self.server.pages["third"] = (200, [], "third")
        self.assertEqual(self.report()[0]["tomas"]["login"], "used")


if __name__ == "__main__":
    unittest.main()
