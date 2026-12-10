"""Inventory S1, class 5: backfill-invite-recipients.py runs at the hub only.

The real script runs against a real Spock site (ops/identity/spock_site_fixture.py):
its kratos database is the node site_b_kratos. With the hub recorded as site_a
the script refuses with GB-566 before it opens the onboarding store, which is
then byte for byte as it was; with the hub recorded as site_b it fills the
invite's address. Whether it is at the hub is read from the site's own record
by ory-site-is-hub.sh; nothing the caller passes decides it.

    python3 -m unittest ops/scripts/test_backfill_invite_recipients_hub.py
"""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "backfill-invite-recipients.py")
sys.path.insert(0, os.path.join(HERE, "..", "identity"))
import spock_site_fixture  # noqa: E402


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


@unittest.skipUnless(spock_site_fixture.available(), "needs docker and the postgres-spock image")
class HubOnlyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = spock_site_fixture.SpockSite("site_b_kratos")

    @classmethod
    def tearDownClass(cls):
        cls.site.close()

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.dir.name, "onboard.db")
        self.audit = os.path.join(self.dir.name, "audit.jsonl")
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE onboard_invites (id TEXT PRIMARY KEY, status TEXT, candidate_email TEXT, "
                    "created_at INTEGER, sent_at INTEGER, sent_via TEXT)")
        con.execute("INSERT INTO onboard_invites VALUES ('inv-1', 'pending', '', 1, NULL, '')")
        con.commit()
        con.close()
        with open(self.audit, "w") as f:
            f.write(json.dumps({"ts": "2026-01-02T03:04:05.123456789Z", "action": "onboard_email_invite",
                                "result": "ok", "target": {"invite_token_prefix": "inv-1"},
                                "after": {"to": "person@example.org"}}) + "\n")

    def tearDown(self):
        self.dir.cleanup()

    def run_script(self):
        env = self.site.env()
        return subprocess.run([sys.executable, SCRIPT, "--db", self.db, "--audit", self.audit, "--apply"],
                              env=env, capture_output=True, text=True)

    def test_refused_away_from_the_hub_and_runs_at_the_hub(self):
        self.site.set_hub("site_a")
        before = digest(self.db)
        r = self.run_script()
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("backfill-invite-recipients refuses (GB-566)", r.stderr)
        self.assertEqual(digest(self.db), before, "the refused run changed the onboarding store")

        self.site.set_hub("site_b")
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stderr)
        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute("SELECT candidate_email, sent_via FROM onboard_invites").fetchone(),
                         ("person@example.org", "email"))
        con.close()


if __name__ == "__main__":
    unittest.main()
