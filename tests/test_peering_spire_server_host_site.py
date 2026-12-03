#!/usr/bin/env python3
"""goat-peering-spire refuses a SPIRE server host at a joining site (GB-493).

A partner federates with the founder's SPIRE server. A host whose own values
say it is at a joining site (goatnet_founder false, or join_founder_site set,
whichever the other says) is refused as peering_spire_server_host, before any
task reaches it. The edge half, which never reaches that host, is not judged.

Run: GOAT_TEST_REQUIRE_ANSIBLE=1 python3 -m pytest -q tests/test_peering_spire_server_host_site.py
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/goat-peering-spire/tasks/server-host-site.yml"
HAVE = shutil.which("ansible-playbook") is not None


@unittest.skipUnless(HAVE or os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE"), "ansible-playbook not installed")
class ServerHostSite(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def run_with(self, server_vars=None, group_vars=None, half="both", extra=None, server="core-b"):
        for d in ("host_vars", "group_vars"):
            shutil.rmtree(self.tmp / d, ignore_errors=True)
        (self.tmp / "inventory.ini").write_text(
            "[peering_edges]\nedge-a ansible_connection=local\n\n"
            "[zagros_b_hosts]\ncore-b ansible_connection=local\n")
        if server_vars is not None:
            (self.tmp / "host_vars").mkdir(exist_ok=True)
            (self.tmp / "host_vars/core-b.yml").write_text(yaml.safe_dump(server_vars))
        if group_vars is not None:
            (self.tmp / "group_vars").mkdir(exist_ok=True)
            (self.tmp / "group_vars/zagros_b_hosts.yml").write_text(yaml.safe_dump(group_vars))
        play = self.tmp / "play.yml"
        play.write_text(json.dumps([{
            "hosts": "edge-a", "gather_facts": False,
            "vars": {"peering_spire_server_host": server, "peering_spire_half": half},
            "tasks": [{"ansible.builtin.import_tasks": str(TASKS)}]}]))
        argv = ["ansible-playbook", "-i", str(self.tmp / "inventory.ini"), str(play)]
        if extra is not None:
            argv += ["-e", json.dumps(extra)]
        return subprocess.run(argv, capture_output=True, text=True, timeout=120,
                              env={**os.environ, "ANSIBLE_NOCOLOR": "1"})

    def passes(self, **kw):
        r = self.run_with(**kw)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def refused(self, *words, **kw):
        r = self.run_with(**kw)
        self.assertNotEqual(r.returncode, 0, f"not refused: {kw}")
        for w in ("GB-493", "core-b", *words):
            self.assertIn(w, r.stdout, r.stdout)

    def test_the_founders_server_passes(self):
        self.passes()
        self.passes(server_vars={"goatnet_founder": True})
        self.passes(server_vars={"goatnet_founder": "yes", "join_founder_site": ""})
        self.passes(group_vars={"join_founder_site": None})
        self.passes(server_vars={"goatnet_founder": None})

    def test_a_server_at_a_joining_site_is_refused(self):
        self.refused("goatnet_founder", server_vars={"goatnet_founder": False})
        self.refused("goatnet_founder", group_vars={"goatnet_founder": "no"})
        self.refused("join_founder_site", group_vars={"join_founder_site": "zagros"})
        self.refused("join_founder_site", server_vars={"goatnet_founder": True, "join_founder_site": "zagros"})
        self.refused("goatnet_founder", extra={"goatnet_founder": False})
        self.refused("goatnet_founder", half="core", server_vars={"goatnet_founder": False})

    def test_a_server_host_not_in_the_inventory_is_refused(self):
        r = self.run_with(server="core-z")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        for w in ("GB-493", "core-z", "is not in this inventory"):
            self.assertIn(w, r.stdout, r.stdout)

    def test_the_edge_half_is_not_judged(self):
        self.passes(half="edge", server_vars={"goatnet_founder": False})
        self.passes(half="edge", server="core-z")


if __name__ == "__main__":
    unittest.main()
