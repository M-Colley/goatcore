#!/usr/bin/env python3
"""Tests for dormancy-report: the device-expiry count (ADR 1216) and the
last sign-in it reads from Kratos.

A NETWORK, CONTROL or EDGE-SERVER peer with a NetBird login or inactivity
expiration turned on drops off the mesh when the timer runs out. The fixture
fixtures/peers.json is shaped like NetBird's GET /api/peers answer and holds
one expirable peer of each class, a clean switch, a NETWORK-JUMP box and an
engineer laptop; the last two must never be counted.

Run: python3 -m unittest discover -s ops/compose/goat-obs/dormancy-report
"""
import contextlib
import http.server
import importlib.util
import io
import json
import os
import pathlib
import tempfile
import threading
import unittest
import unittest.mock
import urllib.parse

HERE = pathlib.Path(__file__).parent
_spec = importlib.util.spec_from_file_location("dormancy_report", HERE / "dormancy_report.py")
dr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dr)

PEERS = json.loads((HERE / "fixtures" / "peers.json").read_text())


class DeviceClassTest(unittest.TestCase):
    def test_suffix_match(self):
        self.assertEqual(dr.device_class({"groups": [{"name": "SITE_ONE-NETWORK"}]}), "NETWORK")
        self.assertEqual(dr.device_class({"groups": [{"name": "EDGE-SERVER"}]}), "EDGE-SERVER")
        self.assertEqual(dr.device_class({"groups": [{"name": "zagros-control"}]}), "CONTROL")

    def test_network_jump_and_people_are_not_device_classes(self):
        self.assertIsNone(dr.device_class({"groups": [{"name": "SITE_ONE-NETWORK-JUMP"}]}))
        self.assertIsNone(dr.device_class({"groups": [{"name": "SITE_ONE-NET-ENGINEER"}]}))
        self.assertIsNone(dr.device_class({"groups": []}))
        self.assertIsNone(dr.device_class({}))


class ExpirableTest(unittest.TestCase):
    def test_fixture_rows(self):
        self.assertEqual(
            sorted(dr.expirable_device_peers(PEERS)),
            [
                ("c2-console-a", "CONTROL", "inactivity"),
                ("c2-console-a", "CONTROL", "login"),
                ("edge-server-a", "EDGE-SERVER", "inactivity"),
                ("switch-a", "NETWORK", "login"),
            ],
        )

    def test_counts_cover_every_class_and_kind(self):
        counts = dr.expiry_counts(dr.expirable_device_peers(PEERS))
        self.assertEqual(len(counts), 6)
        self.assertEqual(counts[("NETWORK", "login")], 1)
        self.assertEqual(counts[("NETWORK", "inactivity")], 0)
        self.assertEqual(counts[("CONTROL", "login")], 1)
        self.assertEqual(counts[("CONTROL", "inactivity")], 1)
        self.assertEqual(counts[("EDGE-SERVER", "login")], 0)
        self.assertEqual(counts[("EDGE-SERVER", "inactivity")], 1)

    def test_missing_field_is_not_expirable(self):
        peer = {"name": "x", "groups": [{"name": "NETWORK"}]}
        self.assertEqual(dr.expirable_device_peers([peer]), [])


class RenderTest(unittest.TestCase):
    def test_series_written_with_zeros(self):
        body = dr.render_prom("zagros", 1, {}, {}, 0, 1, dr.expiry_counts([]))
        self.assertIn(
            'goat_device_peer_expiry_enabled{env="zagros",class="EDGE-SERVER",kind="login"} 0', body)
        self.assertEqual(body.count("goat_device_peer_expiry_enabled{"), 6)

    def test_not_written_when_peer_list_unread(self):
        body = dr.render_prom("zagros", 0, {}, {}, 0, 0)
        self.assertNotIn("goat_device_peer_expiry_enabled{", body)


@contextlib.contextmanager
def kratos(sessions, names_identity=True):
    """GET /admin/sessions as Kratos v1.3.1 answers it: two sessions a page, a
    relative rel="next" link that keeps the query, and the identity only when
    the request says expand=identity. names_identity=False leaves it out of
    every answer."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            q = dict(urllib.parse.parse_qsl(u.query))
            at = int(q.get("page_token", 0))
            rows = []
            for ident, ts in sessions[at:at + 2]:
                row = {"id": "s", "authenticated_at": ts}
                if names_identity and q.get("expand") == "identity":
                    row["identity"] = {"id": ident}
                rows.append(row)
            self.send_response(200)
            if at + 2 < len(sessions):
                nxt = urllib.parse.urlencode({**q, "page_token": at + 2})
                self.send_header("Link", f'<{u.path}?{nxt}>; rel="next"')
            self.end_headers()
            self.wfile.write(json.dumps(rows).encode())

        def log_message(self, *a):
            pass

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as srv:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{srv.server_port}"
        finally:
            srv.shutdown()


class SessionsTest(unittest.TestCase):
    SESSIONS = [("a", "2026-01-01T00:00:00Z"), ("b", "2026-01-02T00:00:00Z"),
                ("a", "2026-01-03T00:00:00Z")]

    def test_newest_sign_in_of_each_person_over_every_page(self):
        with kratos(self.SESSIONS) as url:
            self.assertEqual(dr.fetch_latest_sessions(url), (1, {
                "a": dr.parse_ts("2026-01-03T00:00:00Z"), "b": dr.parse_ts("2026-01-02T00:00:00Z")}))

    def test_sessions_that_name_no_identity_fail_the_check(self):
        err = io.StringIO()
        with kratos(self.SESSIONS, names_identity=False) as url, \
                unittest.mock.patch("sys.stderr", err):
            self.assertEqual(dr.fetch_latest_sessions(url), (0, {}))
        self.assertIn("none of 3 sessions names an identity", err.getvalue())

    def test_sessions_left_unread_after_the_last_page_fail_the_check(self):
        err = io.StringIO()
        ts = "2026-01-01T00:00:00Z"
        with kratos([("a", ts)] * 80) as url:  # 40 pages of two, all read
            self.assertEqual(dr.fetch_latest_sessions(url), (1, {"a": dr.parse_ts(ts)}))
        with kratos([("a", ts)] * 81) as url, unittest.mock.patch("sys.stderr", err):
            self.assertEqual(dr.fetch_latest_sessions(url), (0, {}))
        self.assertIn("more sessions remain after the 80 read", err.getvalue())

    def test_no_session_at_all_is_not_a_failure(self):
        with kratos([]) as url:
            self.assertEqual(dr.fetch_latest_sessions(url), (1, {}))


class MainTest(unittest.TestCase):
    """End to end: main() against the fixture, no network."""

    def test_main_writes_counts_and_names(self):
        out = io.StringIO()
        env = {"NETBIRD_MGMT_URL": "http://mgmt.invalid", "NETBIRD_API_TOKEN": "t",
               "GOAT_ENV": "site-one"}
        with tempfile.TemporaryDirectory() as d, \
                unittest.mock.patch.object(dr, "fetch_peers", return_value=PEERS), \
                unittest.mock.patch.object(dr, "fetch_identities", return_value=[]), \
                unittest.mock.patch.dict(os.environ, env), \
                unittest.mock.patch("sys.argv", ["dormancy_report.py", d]), \
                unittest.mock.patch("sys.stdout", out):
            self.assertEqual(dr.main(), 0)
            body = pathlib.Path(d, "goat_dormancy_report.prom").read_text()
        printed = out.getvalue()
        self.assertIn(
            'goat_device_peer_expiry_enabled{env="site-one",class="NETWORK",kind="login"} 1', body)
        self.assertIn(
            'goat_device_peer_expiry_enabled{env="site-one",class="CONTROL",kind="inactivity"} 1', body)
        self.assertIn("EXPIRABLE-DEVICE switch-a class=NETWORK expiry=login", printed)
        self.assertNotIn("jump-box-a", printed)
        self.assertNotIn("engineer-laptop-a", printed)
        # Names never reach the metrics file.
        self.assertNotIn("switch-a", body)


if __name__ == "__main__":
    unittest.main()
