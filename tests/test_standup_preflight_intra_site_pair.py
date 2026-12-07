#!/usr/bin/env python3
"""A site that declares intra_site_pair: true has its standby before a run.

The pair play (postgres streaming replication) reads mesh_ip_b and the
router_role=B host. Declared ahead of the second machine, the run stopped
deep in phase 6 on 'mesh_ip_b' is undefined. The config preflight refuses it
first and names both ways out.
"""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("preflight", ROOT / "ops/scripts/standup-config-preflight.py")
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)

ONE = "[zagros_hosts]\nmgmt-zagros-01a ansible_host=192.0.2.10 router_role=A\n"
TWO = ONE + "mgmt-zagros-01b ansible_host=192.0.2.11 router_role=B\n"


class IntraSitePair(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        self.inv = self.repo / "ops/ansible/inventory/mgmt-hosts.ini"
        self.inv.parent.mkdir(parents=True)
        self._saved = (preflight.REPO, list(preflight.FAILS))
        preflight.REPO = self.repo

    def tearDown(self):
        preflight.REPO = self._saved[0]
        preflight.FAILS[:] = self._saved[1]
        self._tmp.cleanup()

    def check(self, inv, v, before_enrolment=False):
        self.inv.write_text(inv)
        preflight.FAILS.clear()
        preflight.check_intra_site_pair("zagros_hosts", v, before_enrolment)
        return list(preflight.FAILS)

    def test_a_pair_with_no_standby_is_refused_naming_both_ways_out(self):
        fails = self.check(ONE, {"intra_site_pair": True})
        self.assertEqual(len(fails), 1, fails)
        for needle in ("GB-625: ", "intra_site_pair", "mesh_ip_b", "router_role=B", "intra_site_pair: false", "join"):
            self.assertIn(needle, fails[0])

    def test_the_refusal_is_a_catalogued_code(self):
        # goatbuilder explain answers for the code the refusal prints.
        entry = (ROOT / "ops/errors/catalog.d/GB-625.yaml").read_text()
        self.assertIn("code: GB-625", entry)
        self.assertIn("intra_site_pair: false", entry)
        self.assertTrue(self.check(ONE, {"intra_site_pair": True})[0].startswith("GB-625: "))

    def test_a_b_host_without_mesh_ip_b_is_refused(self):
        self.assertEqual(len(self.check(TWO, {"intra_site_pair": True})), 1)
        self.assertEqual(len(self.check(TWO, {"intra_site_pair": True, "mesh_ip_b": "TBD_ZAGROS_MESH_IP_B"})), 1)

    def test_mesh_ip_b_without_a_b_host_is_refused(self):
        self.assertEqual(len(self.check(ONE, {"intra_site_pair": True, "mesh_ip_b": "100.127.0.22"})), 1)

    def test_a_declared_standby_passes(self):
        self.assertEqual(self.check(TWO, {"intra_site_pair": True, "mesh_ip_b": "100.127.0.22"}), [])

    def test_before_enrolment_a_mesh_placeholder_stands_for_mesh_ip_b(self):
        # join-node phases 3 and 7 run before the standby has its mesh address.
        pair = {"intra_site_pair": True, "mesh_ip_b": "TBD_ZAGROS_MESH_IP_B"}
        self.assertEqual(self.check(TWO, pair, before_enrolment=True), [])
        self.assertEqual(len(self.check(ONE, pair, before_enrolment=True)), 1, "the B host line is still required")
        self.assertEqual(len(self.check(TWO, {"intra_site_pair": True, "mesh_ip_b": "TBD_STANDBY"}, before_enrolment=True)), 1)

    def test_router_role_is_read_in_either_case(self):
        lower = ONE + "mgmt-zagros-01b ansible_host=192.0.2.11 router_role=b\n"
        self.assertEqual(self.check(lower, {"intra_site_pair": True, "mesh_ip_b": "100.127.0.22"}), [])

    def test_no_pair_is_not_judged(self):
        self.assertEqual(self.check(ONE, {"intra_site_pair": False}), [])
        self.assertEqual(self.check(ONE, {}), [])


if __name__ == "__main__":
    unittest.main()
