"""Inventory S2, class 5: retro-backfill.py runs at the hub only.

The real script runs against a real Spock site (ops/identity/spock_site_fixture.py):
its kratos database is the node site_b_kratos. With the hub recorded as site_a
the script refuses with GB-567 before it opens the onboarding store, which is
then byte for byte as it was; with the hub recorded as site_b its
--fix-handles --apply repairs the retroactive row's handle. Whether it is at
the hub is read from the site's own record by ory-site-is-hub.sh; nothing the
caller passes decides it. --self-test opens no store and runs anywhere.

    python3 -m unittest ops/goat-id-console/scripts/test_retro_backfill_hub.py
"""
import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "retro-backfill.py")
sys.path.insert(0, os.path.join(HERE, "..", "..", "identity"))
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
        d = self.dir.name
        self.db = os.path.join(d, "onboard.db")
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE onboard_proposals (id TEXT PRIMARY KEY, handle TEXT, email TEXT, "
                    "status TEXT, retroactive INTEGER)")
        con.execute("INSERT INTO onboard_proposals VALUES ('prop-retro-1', 'guessed', 'person@example.org', "
                    "'enrolled', 1)")
        con.commit()
        con.close()
        self.roster = os.path.join(d, "roster.txt")
        with open(self.roster, "w") as f:
            f.write("real-handle\n")
        self.handle_map = os.path.join(d, "handle-map.txt")
        with open(self.handle_map, "w") as f:
            f.write("person@example.org,real-handle\n")

    def tearDown(self):
        self.dir.cleanup()

    def run_script(self, *args):
        env = self.site.env()
        return subprocess.run([sys.executable, SCRIPT, *args], env=env, capture_output=True, text=True)

    def test_refused_away_from_the_hub_and_runs_at_the_hub(self):
        fix = ("--db", self.db, "--roster", self.roster, "--handle-map", self.handle_map, "--fix-handles", "--apply")
        self.site.set_hub("site_a")
        before = digest(self.db)
        r = self.run_script(*fix)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("retro-backfill refuses (GB-567)", r.stderr)
        self.assertEqual(digest(self.db), before, "the refused run changed the onboarding store")
        self.assertEqual(self.run_script("--self-test").returncode, 0, "--self-test opens no store")

        self.site.set_hub("site_b")
        r = self.run_script(*fix)
        self.assertEqual(r.returncode, 0, r.stderr)
        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute("SELECT handle FROM onboard_proposals").fetchone(), ("real-handle",))
        con.close()


if __name__ == "__main__":
    unittest.main()
