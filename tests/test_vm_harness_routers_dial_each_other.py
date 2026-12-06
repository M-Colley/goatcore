#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh: a joining site's data router and the founder's dial each other.

A joining site that declares no goat_zenoh_connect_endpoints runs a router that only
listens, so no sample crosses between the sites, and join-node phase 0 refuses it
(GB-602, ops/scripts/join-readiness.py). The founder lists the joining site's router
too: goat-zenoh renders the router-peer ACL subject only on a router whose own list is
non-empty (GB-508). Under --joiner-site the harness declares both, each naming the other
router's mesh address by reference (its recorded mesh_ip_a), as tutorial 2 ("Before the
real run", step 1) has an operator do, and redeploys the founder's router to take its
entry once join-node has recorded the joining site's mesh address."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
TUTORIAL = ROOT / "docs/tutorials/02-first-federated-node.md"


class RoutersDialEachOther(unittest.TestCase):
    def setUp(self):
        self.text = SCRIPT.read_text()
        self.lines = self.text.splitlines()

    def at(self, pred, what):
        for i, line in enumerate(self.lines):
            if pred(line):
                return i
        self.fail(f"founder.sh has no {what}")

    def test_the_joining_site_dials_the_founder(self):
        m = re.search(r"""^goat_zenoh_connect_endpoints:\n  - "tls/\{\{ hostvars\['mgmt-\$NET-01'\]\.mesh_ip_a \}\}:7447"$""", self.text, re.M)
        self.assertIsNotNone(m, "the joining site's vars name the founder router's mesh address")

    def test_the_founder_dials_the_joining_site_and_is_redeployed_before_it_joins(self):
        decl = self.at(lambda l: "zz-vm-router-peers.yml" in l and "on_laptop" in l, "founder router-peer declaration")
        self.assertIn("group_vars/${NET}_hosts/", self.lines[decl])
        self.assertEqual(self.lines[decl + 2].strip(), "- \"tls/{{ hostvars['$NODE'].mesh_ip_a }}:7447\"")
        join = self.at(lambda l: 'step "join-$n"' in l, "join-node step")
        deploy = self.at(lambda l: l.lstrip().startswith("step founder-router-peers "), "founder router redeploy step")
        self.assertIn("zenoh-deploy.yml -e target=${NET}_hosts -l mgmt-$NET-01", self.lines[deploy])
        # The play's preflight refuses an empty zenoh_slot_pool_salt, a secret-store value.
        self.assertIn('step founder-router-peers "ops/scripts/with-secrets ', self.lines[deploy])
        self.assertLess(decl, join)
        self.assertLess(join, deploy)
        self.assertIn('[ "$n" = 12 ]', self.lines[deploy - 1], "once the joining site's mesh address is recorded")

    def test_the_tutorial_has_the_operator_declare_both(self):
        t = TUTORIAL.read_text()
        self.assertIn("group_vars/<joiner node>_hosts/zenoh.yml", t)
        self.assertIn("group_vars/<founder node>_hosts/zenoh.yml", t)
        self.assertIn("GB-602", t)
        self.assertIn("hostvars['<founder host>'].mesh_ip_a", t)

    def test_the_tutorial_redeploys_the_founder_router_between_phase_12_and_13(self):
        # join-node never redeploys the founder's router, so the tutorial's run stops
        # after phase 12 (the joiner's mesh address is recorded), redeploys it, and
        # resumes at phase 13, the order founder.sh runs.
        t = TUTORIAL.read_text()
        to12 = t.find("--yes --to 12")
        deploy = t.find("(cd ops/ansible && ../scripts/with-secrets ansible-playbook -i inventory/mgmt-hosts.ini zenoh-deploy.yml -e target=<founder node>_hosts -l <founder host>)", to12)
        from13 = t.find("--yes --from 13", deploy)
        self.assertTrue(0 <= to12 < deploy < from13, (to12, deploy, from13))
        # A person's laptop may be a Mac, whose env has no -C.
        self.assertNotIn("env -C", t[to12:from13])


if __name__ == "__main__":
    unittest.main()
