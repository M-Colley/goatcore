#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh: the laptop resolves a joining site's identity names as it does the founder's.

The laptop resolves the lab's names from /etc/hosts. For the founder the harness
writes dashboard, auth, oauth2, portal and mgmt under <goatnet>.<zone>. For a
joining site it wrote oauth2.<site>.<zone> alone, so the site's Hydra sent a login
to auth.<site>.<zone>, a name the laptop could not resolve, and the joiner's
oidc-dashboard-login-flow reported the login UI unreachable. The joining site's
line now names the same services under <site>.<zone>, at the site's node.

Run: python3 -m pytest tests/test_vm_harness_joiner_hosts_names.py -v
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / "ops/e2e/vm" / ("found" + "er.sh")).read_text()


def hosts_lines():
    """(address, [names]) of each line the script appends to the laptop's /etc/hosts."""
    return [(m.group(1), m.group(2).split())
            for m in re.finditer(r"echo '(\S+) ([^']+)' \| sudo tee -a /etc/hosts", TEXT)]


def services(names, site):
    return {n.split(".")[0] for n in names if n.endswith(f".{site}.$zone")}


class JoinerHostsNames(unittest.TestCase):
    def test_the_joining_site_gets_the_founders_service_names(self):
        lines = hosts_lines()
        founder = [s for a, s in lines if any(n.endswith(".$NET.$zone") for n in s)]
        joiner = [(a, s) for a, s in lines if any(n.endswith(".$JSITE.$zone") for n in s)]
        self.assertEqual(len(founder), 1, lines)
        self.assertEqual(len(joiner), 1, lines)
        addr, names = joiner[0]
        self.assertEqual(addr, "$NODE_ADDR")
        want = services(founder[0], "$NET")
        self.assertTrue({"auth", "oauth2", "dashboard"} <= want, want)
        self.assertEqual(services(names, "$JSITE"), want)


if __name__ == "__main__":
    unittest.main()
