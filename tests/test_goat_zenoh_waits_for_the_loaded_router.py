#!/usr/bin/env python3
"""goat-zenoh's start waits for the router itself, not only its config.

After a start, the REST plugin answers /@/local/router/config for a few seconds
and then nothing until the storage manager has spawned every storage; at a
joining site with about a thousand slot storages that is 45-60 s. A wait that
polled /config passed in that first window, so the phase ended with the router
still loading and the acceptance row zenoh-router-answers, which reads
/@/local/router, timed out in the next phase. The wait polls the path the row
reads, each try bounded, over several minutes."""
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = yaml.safe_load((ROOT / "ops/ansible/roles/goat-zenoh/tasks/main.yml").read_text())
ROWS = yaml.safe_load((ROOT / "ops/validation/acceptance-tests.yaml").read_text())["tests"]


class GoatZenohWaitsForTheLoadedRouter(unittest.TestCase):
    def setUp(self):
        waits = [t for t in TASKS if isinstance(t, dict) and t.get("name") == "Wait for zenoh REST endpoint"]
        self.assertEqual(len(waits), 1)
        self.wait = waits[0]

    def test_the_wait_reads_the_path_the_acceptance_row_reads(self):
        url = self.wait["ansible.builtin.uri"]["url"]
        self.assertTrue(url.endswith("/@/local/router"), url)
        row = next(t for t in ROWS if t["id"] == "zenoh-router-answers")
        self.assertTrue(row["params"]["cmd"].endswith("/@/local/router"), row["params"]["cmd"])

    def test_each_try_is_bounded_and_the_tries_cover_minutes(self):
        self.assertLessEqual(int(self.wait["ansible.builtin.uri"]["timeout"]), 15)
        self.assertGreaterEqual(int(self.wait["retries"]) * int(self.wait["delay"]), 150)


if __name__ == "__main__":
    unittest.main()
