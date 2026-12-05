#!/usr/bin/env python3
"""ops/e2e/vm/platform-admin-web-hub-probe.sh: the away site's console is probed only where
the site has one.

A joining site gets its id console only once the goatnet opens a write class: join-node
builds the admin surfaces the end-state model marks present with no gap
(crates/goatbuilder/src/joinnode.rs, admin_surfaces). So the probe reads the away site's
end-state model first. With no console there it reports 'no console at <site> (write class
closed)', sends that site nothing and goes on to the hub. A console that is there but cannot
be reached is a FAIL for that site, and the hub is still probed. The consoles here are
stand-ins that serve the invites page as a signed-in session sees it."""
import http.server
import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "ops/e2e/vm/platform-admin-web-hub-probe.sh"
D10 = "a platform admin is made only at the goatnet's hub"
PAGE = '<form method="post" action="/invites"><input type="hidden" name="csrf" value="t"></form>'


def console(hub):
    """A console stand-in: GET /invites shows the form; POST /invites mints at the hub,
    and away from it refuses with 403 naming the hub. Counts the requests it gets."""
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, code, body):
            b = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            seen.append(("GET", self.path))
            self.reply(200, PAGE)

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append(("POST", self.path))
            self.reply(200, "invite minted") if hub else self.reply(403, "refused: " + D10)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, seen


def checkout(d, site, console_entry):
    """A checkout whose end-state model prints `console_entry` as the site's id-admin-console."""
    m = Path(d) / "co/ops/goatbuilder/endstate"
    m.mkdir(parents=True)
    services = {} if console_entry is None else {"id-admin-console": console_entry}
    (m / "endstate.py").write_text(
        "import json, sys\n"
        "assert sys.argv[1:3] == ['model', %r], sys.argv\n"
        "print(json.dumps({'services': %r}))\n" % (site, services))
    return str(Path(d) / "co")


class Probe(unittest.TestCase):
    def setUp(self):
        self.hub, self.hub_seen = console(hub=True)
        self.site, self.site_seen = console(hub=False)
        self.addCleanup(self.hub.shutdown)
        self.addCleanup(self.site.shutdown)
        self.addCleanup(self.hub.server_close)
        self.addCleanup(self.site.server_close)

    def run_probe(self, entry, site_url=None):
        with tempfile.TemporaryDirectory() as d:
            co = checkout(d, "beta", entry)
            seed = Path(d) / "seed.env"
            seed.write_text("\n".join([
                "HUB_CONSOLE_URL=http://127.0.0.1:%d" % self.hub.server_port,
                "SITE_CONSOLE_URL=" + (site_url or "http://127.0.0.1:%d" % self.site.server_port),
                "SITE_NAME=beta", "CHECKOUT=" + co,
                "ADMIN_EMAIL=probe-admin@example.org", "ADMIN_PASSWORD=x", ""]))
            env = dict(os.environ, SEED_FILE=str(seed))
            return subprocess.run(["bash", str(PROBE)], env=env, capture_output=True, text=True, timeout=60)

    def test_a_site_with_a_console_is_probed_and_refuses(self):
        p = self.run_probe({"present": True, "class": "mgmt", "gap": None})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("PASS web-site", p.stdout)
        self.assertIn("PASS web-hub", p.stdout)
        self.assertIn(("POST", "/invites"), self.site_seen)

    def test_a_site_without_a_console_while_no_class_is_open_is_named_and_the_hub_is_probed(self):
        p = self.run_probe({"present": True, "class": "mgmt", "gap": {"row": "I1, I4", "why": "no write class is open"}})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("no console at beta (write class closed)", p.stdout)
        self.assertEqual(self.site_seen, [], "nothing is sent to a site with no console")
        self.assertIn("PASS web-hub", p.stdout)

    def test_a_site_the_model_does_not_list_a_console_for_has_none(self):
        p = self.run_probe(None)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("no console at beta (write class closed)", p.stdout)
        self.assertEqual(self.site_seen, [])

    def test_a_console_that_cannot_be_reached_fails_that_site_and_the_hub_is_still_probed(self):
        # TLS to a plain-HTTP port fails the handshake, as a default certificate fails verification.
        p = self.run_probe({"present": True, "gap": None}, site_url="https://127.0.0.1:%d" % self.site.server_port)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("FAIL login SITE", p.stdout)
        self.assertNotIn("Traceback", p.stderr)
        self.assertIn("PASS web-hub", p.stdout)

    def test_an_unreadable_model_fails_rather_than_guessing(self):
        with tempfile.TemporaryDirectory() as d:
            seed = Path(d) / "seed.env"
            seed.write_text("HUB_CONSOLE_URL=http://127.0.0.1:%d\nSITE_CONSOLE_URL=http://127.0.0.1:%d\nSITE_NAME=beta\n"
                            "CHECKOUT=%s/none\nADMIN_EMAIL=probe-admin@example.org\nADMIN_PASSWORD=x\n"
                            % (self.hub.server_port, self.site.server_port, d))
            p = subprocess.run(["bash", str(PROBE)], env=dict(os.environ, SEED_FILE=str(seed)), capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("FAIL model SITE", p.stdout)
        self.assertEqual(self.site_seen, [])
        self.assertIn("PASS web-hub", p.stdout)


if __name__ == "__main__":
    unittest.main()
