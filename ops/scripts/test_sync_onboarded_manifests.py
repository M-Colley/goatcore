#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""sync-onboarded-manifests.py reads every page of Kratos identities, and stops
when a page cannot be read. Run: python3 ops/scripts/test_sync_onboarded_manifests.py
(needs PyYAML, which the script imports)."""

import http.server
import importlib.util
import json
import threading
import unittest
import urllib.parse
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "sync_onboarded", Path(__file__).resolve().with_name("sync-onboarded-manifests.py"))
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


class Kratos(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        second = "page_token" in query
        self.send_response(self.server.second_page_status if second else 200)
        if not second:
            # A link that names another host is still asked of the admin URL.
            self.send_header("Link", '<http://kratos.invalid/admin/identities?page_token=p2>; rel="next"')
        self.end_headers()
        email = "tomas@example.org" if second else "Amira@example.org"
        self.wfile.write(json.dumps([{"traits": {"email": email}}]).encode())


class FetchLiveEmails(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Kratos)
        self.server.second_page_status = 200
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = "http://127.0.0.1:%d" % self.server.server_port

    def test_both_pages_are_read(self):
        self.assertEqual(sync.fetch_live_emails(self.url), {"amira@example.org", "tomas@example.org"})

    def test_an_unreadable_second_page_stops_the_run(self):
        self.server.second_page_status = 500
        with self.assertRaises(SystemExit) as stop:
            sync.fetch_live_emails(self.url)
        self.assertIn("page 2", str(stop.exception.code))


if __name__ == "__main__":
    unittest.main()
