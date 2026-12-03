#!/usr/bin/env python3
"""The peering fixture images build from one ubuntu base, named by digest.

When Ubuntu's mirror does not answer, .github/actions/apt-failover serves apt from
the CI apt cache, which holds the packages of the day it was built. A floating
ubuntu:24.04 moves on and then needs newer packages than the cache holds, and apt
stops with unmet dependencies. So the peering-forwarder and peering-host-firewall
fixtures name the release the cache was built from, by digest
(docs/design/ci-apt-failover.md). The fixtures' Dockerfiles are
ops/ci/peering-fixtures/*.Dockerfile."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILES = sorted((ROOT / "ops/ci/peering-fixtures").glob("*.Dockerfile"))
PINNED = re.compile(r"ubuntu:[\w.-]+@sha256:[0-9a-f]{64}")
FROM = re.compile(r"^FROM\s+(\S+)", re.M)


def bases(path):
    return FROM.findall(path.read_text())


class PeeringFixtureBasePinned(unittest.TestCase):
    def test_the_three_fixtures_have_dockerfiles(self):
        self.assertEqual([p.stem for p in DOCKERFILES], ["forwarder-e2e", "forwarder-role", "host-firewall"])

    def test_each_fixture_names_its_ubuntu_base_by_digest(self):
        for path in DOCKERFILES:
            with self.subTest(dockerfile=path.name):
                found = bases(path)
                self.assertTrue(found, f"{path.name} names no base")
                for base in found:
                    self.assertRegex(base, PINNED, f"{path.name} builds from {base}, not a digest")

    def test_the_fixtures_share_one_base(self):
        found = {b for path in DOCKERFILES for b in bases(path)}
        self.assertEqual(len(found), 1, f"the peering fixtures name more than one base: {sorted(found)}")


if __name__ == "__main__":
    unittest.main()
