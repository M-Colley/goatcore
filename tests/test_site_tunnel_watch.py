#!/usr/bin/env python3
"""site-tunnel-watch.sh against a fake `netbird status --json`.

The guard of roles/site-tunnel-watch (docs/design/live-state-guard-scheduling.md
section 4): per declared host-site peer, whether this founder has a tunnel to
it and since when it has not, as node_exporter textfile metrics and a report.

- a Connected peer reads 1 and 0 seconds down; a peer that is not Connected,
  and a peer netbird does not list, read 0 and keep their first-seen-down time
  across runs; the run exits 1 (the finding, not a crash)
- a peer that reconnects drops its down time, and a run with every peer
  Connected exits 0
- when netbird status cannot be read the run exits 2 and leaves the last
  metrics and report as they were (no new timestamp: the stale alert fires)
- each run writes last-run.txt in the state directory, the same lines as the
  journal

Run: python3 -m pytest -q tests/test_site_tunnel_watch.py
"""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "ops/ansible/roles/site-tunnel-watch/files/site-tunnel-watch.sh"

FAKE_NETBIRD = """#!/bin/sh
[ "$1 $2" = "status --json" ] || exit 64
[ -f "$FAKE_NETBIRD_FAIL" ] && exit 1
cat "$FAKE_NETBIRD_JSON"
"""


def status(**peers):
    return {"peers": {"details": [{"fqdn": f"{name}.netbird.example.org", "status": st} for name, st in peers.items()]}}


def metrics(text):
    out = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            name, value = line.rsplit(" ", 1)
            out[name] = float(value)
    return out


class SiteTunnelWatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.bin, self.textfile, self.state = root / "bin", root / "textfile", root / "state"
        for d in (self.bin, self.textfile):
            d.mkdir()
        fake = self.bin / "netbird"
        fake.write_text(FAKE_NETBIRD)
        fake.chmod(0o755)
        self.json = root / "status.json"
        self.fail = root / "fail"

    def tearDown(self):
        self.tmp.cleanup()

    def run_watch(self, doc, peers="site-b site-c site-d"):
        self.json.write_text(json.dumps(doc))
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", FAKE_NETBIRD_JSON=str(self.json),
                   FAKE_NETBIRD_FAIL=str(self.fail), STW_PEERS=peers, STW_TEXTFILE_DIR=str(self.textfile),
                   STW_STATE_DIR=str(self.state))
        return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)

    def prom(self):
        return metrics((self.textfile / "site_tunnel_watch.prom").read_text())

    def test_a_peer_without_a_tunnel_is_the_finding_and_keeps_its_first_down_time(self):
        r = self.run_watch(status(**{"site-b": "Connected", "site-c": "Idle"}))
        self.assertEqual(r.returncode, 1, r.stderr)
        m = self.prom()
        self.assertEqual(m['goat_site_peer_tunnel_connected{peer="site-b",status="Connected"}'], 1)
        self.assertEqual(m['goat_site_peer_tunnel_down_seconds{peer="site-b"}'], 0)
        self.assertEqual(m['goat_site_peer_tunnel_connected{peer="site-c",status="Idle"}'], 0)
        self.assertEqual(m['goat_site_peer_tunnel_connected{peer="site-d",status="absent"}'], 0)
        self.assertIn("goat_site_tunnel_watch_last_run_timestamp_seconds", m)
        self.assertFalse((self.state / "site-b.down-since").exists())
        first = (self.state / "site-c.down-since").read_text()
        self.assertTrue((self.state / "site-d.down-since").exists())

        # The next run keeps the first time it saw site-c down.
        (self.state / "site-c.down-since").write_text(str(int(first) - 600))
        r = self.run_watch(status(**{"site-b": "Connected", "site-c": "Idle"}))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertGreaterEqual(self.prom()['goat_site_peer_tunnel_down_seconds{peer="site-c"}'], 600)

        report = (self.state / "last-run.txt").read_text()
        self.assertTrue(report.startswith("site-tunnel-watch "), report)
        self.assertIn("site-tunnel-watch: site-c Idle down_s=", report)
        self.assertIn("site-tunnel-watch: site-c Idle down_s=", r.stdout, "the journal carries the report's lines")

    def test_a_reconnected_peer_drops_its_down_time_and_all_connected_is_clean(self):
        self.run_watch(status(**{"site-b": "Idle"}), peers="site-b")
        self.assertTrue((self.state / "site-b.down-since").exists())
        r = self.run_watch(status(**{"site-b": "Connected"}), peers="site-b")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.state / "site-b.down-since").exists())
        self.assertEqual(self.prom()['goat_site_peer_tunnel_down_seconds{peer="site-b"}'], 0)

    def test_an_unreadable_netbird_status_exits_2_and_leaves_the_last_run_as_it_was(self):
        self.run_watch(status(**{"site-b": "Connected"}), peers="site-b")
        before = ((self.textfile / "site_tunnel_watch.prom").read_text(), (self.state / "last-run.txt").read_text())
        self.fail.write_text("")
        r = self.run_watch(status(**{"site-b": "Connected"}), peers="site-b")
        self.assertEqual(r.returncode, 2, r.stderr)
        after = ((self.textfile / "site_tunnel_watch.prom").read_text(), (self.state / "last-run.txt").read_text())
        self.assertEqual(before, after)
        self.assertEqual([p.name for p in self.textfile.iterdir()], ["site_tunnel_watch.prom"], "no temp file left")


if __name__ == "__main__":
    unittest.main()
