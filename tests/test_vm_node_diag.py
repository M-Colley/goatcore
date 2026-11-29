#!/usr/bin/env python3
"""ops/e2e/vm/node-diag.sh: a joining node's data plane, read for the record when a
late join-node phase fails, with no credential in what it writes.

The script runs against stand-ins for sudo, docker, curl, systemctl, journalctl and
ss (tests/fixtures/vm-node-diag-bin): a router whose log, /config body and journal
carry secret-shaped values, and a probe that fails. It must finish with exit 0,
write each section, record the failed probe and go on, and redact every value
whose key names a password, token, secret, private key or authorization, and any
private-key block."""
import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm/node-diag.sh"
STUBS = ROOT / "tests/fixtures/vm-node-diag-bin"
SECRETS = ["FAKE-SECRET-ONE", "FAKE-SECRET-TWO", "FAKE-SECRET-THREE", "FAKE-SECRET-FOUR",
           "FAKE-SECRET-FIVE", "FAKE-SECRET-PEM-BODY"]


def run():
    env = dict(os.environ, PATH=f"{STUBS}:{os.environ['PATH']}")
    return subprocess.run(["bash", str(SCRIPT), "8000"], capture_output=True, text=True, env=env, timeout=120)


class NodeDiag(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = run()
        cls.out = cls.p.stdout + cls.p.stderr

    def test_it_finishes_and_writes_every_section(self):
        self.assertEqual(self.p.returncode, 0, self.out)
        for s in ("=== containers ===", "=== router zagros-zenoh-router: state ===",
                  "=== router zagros-zenoh-router: log, last 150 lines ===",
                  "=== REST probes (curl, 5 s each) ===", "=== zenoh units: journal ===", "=== listeners ==="):
            self.assertIn(s, self.out)
        self.assertIn("restarts=0", self.out)
        self.assertIn("Spawning storage 'slot-aa'", self.out, "plain log lines are kept")

    def test_a_failed_probe_is_recorded_and_the_script_goes_on(self):
        self.assertIn("(exit 3: sudo ss -ltnp)", self.out)

    def test_no_secret_reaches_the_record(self):
        for secret in SECRETS:
            self.assertNotIn(secret, self.out)
        self.assertIn('"password": <redacted>', self.out)
        self.assertIn('"private_key": <redacted>', self.out)
        self.assertIn("ADMIN_TOKEN=<redacted>", self.out)
        self.assertIn("<redacted private key block>", self.out)


if __name__ == "__main__":
    unittest.main()
