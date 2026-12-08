#!/usr/bin/env python3
"""The goat release a goatnet serves, and tutorial 0 installs, reads the portal's
liveness with a context that holds no portal key.

Tutorial 0 section 8 says the founder identity's `goat status` portal row "checks
only that the portal answers (`liveness only`)". That keyless /api/health probe
first shipped in goat-cli-v0.5.18; an older goat fails the row with "portal client
disabled". Tutorial 0 installs the release goat_get_release_tag names, so the pin
is at least that release, and the download surfaces that serve the same goat
(onboard-runner, goat-docs) declare digests for the pinned tag.

A joining site's context records that the site runs no portal (`portal_absent`,
written by ops/scripts/create-founder-identity.sh), and `goat status` reads that
row as N/A instead of probing a portal the site does not run. That first ships in
goat-cli-v0.5.21; an older goat fails the row with "portal returned 404 Not Found"
at every joining site.

Run: python3 -m pytest tests/test_served_goat_reads_portal_liveness_without_a_key.py
"""
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "ops/ansible/roles"
FIRST_KEYLESS = (0, 5, 18)
FIRST_PORTAL_ABSENT = (0, 5, 21)


def defaults(role):
    return yaml.safe_load((ROLES / role / "defaults/main.yml").read_text())


def version(tag):
    m = re.fullmatch(r"goat-cli-v(\d+)\.(\d+)\.(\d+)", tag)
    assert m, tag
    return tuple(int(x) for x in m.groups())


class ServedGoat(unittest.TestCase):
    def test_the_pinned_goat_has_the_keyless_portal_probe(self):
        tag = defaults("goat-get")["goat_get_release_tag"]
        self.assertGreaterEqual(version(tag), FIRST_KEYLESS, f"{tag} predates the keyless portal probe")
        self.assertIn("liveness only", (ROOT / "docs/tutorials/00-goatlite.md").read_text())

    def test_the_pinned_goat_reads_a_portal_the_site_declares_absent_as_not_applicable(self):
        tag = defaults("goat-get")["goat_get_release_tag"]
        self.assertGreaterEqual(version(tag), FIRST_PORTAL_ABSENT, f"{tag} predates goat status reading portal_absent")
        self.assertIn('profile_field("portal_absent")', (ROOT / "crates/goat-cli/src/cmd/status.rs").read_text())

    def test_every_surface_serving_that_goat_declares_its_digests(self):
        tag = defaults("goat-get")["goat_get_release_tag"]
        served = defaults("goat-get")["goat_get_release_sha256"][tag]
        for asset in defaults("goat-get")["goat_get_assets"]:
            self.assertRegex(served.get(asset, ""), r"^[0-9a-f]{64}$", asset)
        runner = defaults("onboard-runner")["onboard_runner_goat_release_sha256"][tag]
        for asset in ("goat-linux-amd64", "goat-linux-arm64"):
            self.assertEqual(runner[asset], served[asset], asset)
        docs = defaults("goat-docs")
        self.assertEqual(docs["goat_docs_release_tag"], tag, "goat-docs serves the docs of the goat get.<site> serves")
        self.assertRegex(str(docs["goat_docs_release_sha256"][tag]), r"[0-9a-f]{64}")


if __name__ == "__main__":
    unittest.main()
