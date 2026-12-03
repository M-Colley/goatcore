#!/usr/bin/env python3
"""The peering fixture images build from one ubuntu base, named by digest.

When Ubuntu's mirror does not answer, .github/actions/apt-failover serves apt from
the CI apt cache, which holds the packages of the day it was built. A floating
ubuntu:24.04 moves on and then needs newer packages than the cache holds, and apt
stops with unmet dependencies. So the peering-forwarder and peering-host-firewall
fixtures name the release the cache was built from, by digest
(docs/design/ci-apt-failover.md)."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = (
    "ops/ci/test-peering-forwarder-role.sh",
    "ops/ci/test-peering-forwarder-e2e.sh",
    "ops/ci/test-host-firewall-role.sh",
)
PINNED = re.compile(r"ubuntu:[\w.-]+@sha256:[0-9a-f]{64}")
# A FROM line, or the e2e script's IMAGE default, that names an ubuntu image.
BASE = re.compile(r'^(?:FROM\s+(ubuntu:\S+)|IMAGE="\$\{PF_E2E_IMAGE:-(ubuntu:[^}]+)\}")$', re.M)


def bases(path):
    return [a or b for a, b in BASE.findall((ROOT / path).read_text())]


class PeeringFixtureBasePinned(unittest.TestCase):
    def test_each_fixture_names_its_ubuntu_base_by_digest(self):
        for path in SCRIPTS:
            with self.subTest(script=path):
                found = bases(path)
                self.assertTrue(found, f"{path} names no ubuntu base")
                for base in found:
                    self.assertRegex(base, PINNED, f"{path} builds from {base}, not a digest")

    def test_the_fixtures_share_one_base(self):
        found = {b for path in SCRIPTS for b in bases(path)}
        self.assertEqual(len(found), 1, f"the peering fixtures name more than one base: {sorted(found)}")


if __name__ == "__main__":
    unittest.main()
