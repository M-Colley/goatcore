#!/usr/bin/env python3
"""The input scan behind `goatbuilder doctor --site` asks a site for none of the
portal's keys when ops/pins/fleet-pins.yaml declares the portal absent for it.
The scan reads the phases of `goat-standup.sh <site> --plan`; a site whose pins
declare the portal absent plans no portal play, so the portal role's
`portal_cert_sign_ca_id` is not required there. A site that runs the portal is
still asked for it."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_goat_standup_joiner_signal_federation import REPO, tree  # noqa: E402

PINS = """goatnets:
  zagros:
    members: [alpha_hosts, beta_hosts]
components:
  portal:
    var: portal_image
    fleet: "ghcr.io/example-org/goat-zenoh-portal@sha256:0"
"""
ABSENT = """    deviations:
      alpha_hosts:
        absent: true
        reason: this site runs no portal
"""


def checkout(portal_absent: bool) -> Path:
    """tree()'s founder alpha, with the repository's roles and playbooks to scan,
    and fleet pins that may declare the portal absent at alpha."""
    root = tree()
    ans = root / "ops/ansible"
    for p in (REPO / "ops/ansible").iterdir():
        if not (ans / p.name).exists():
            (shutil.copytree if p.is_dir() else shutil.copy)(p, ans / p.name)
    (root / "ops/pins").mkdir(parents=True)
    (root / "ops/pins/fleet-pins.yaml").write_text(PINS + (ABSENT if portal_absent else ""))
    return root


def phase12_missing(root: Path):
    """The scan's JSON report for alpha's phase 12."""
    home = tempfile.mkdtemp()
    try:
        r = subprocess.run([sys.executable, str(root / "ops/scripts/standup-required-inputs.py"), "alpha",
                            "--json", "--no-secrets", "--from", "12", "--to", "12"],
                           capture_output=True, text=True, timeout=300,
                           env={"PATH": os.environ["PATH"], "HOME": home})
    finally:
        shutil.rmtree(home)
    assert r.returncode in (0, 1), r.stdout + r.stderr
    assert r.stdout.strip().startswith("{"), r.stdout + r.stderr
    return r.stdout


class ScanSkipsAPortalThePinsDeclareAbsent(unittest.TestCase):
    def test_a_site_that_declares_the_portal_absent_is_not_asked_for_its_key(self):
        root = checkout(portal_absent=True)
        try:
            self.assertNotIn("portal_cert_sign_ca_id", phase12_missing(root))
        finally:
            shutil.rmtree(root)

    def test_a_site_that_runs_the_portal_is_still_asked_for_its_key(self):
        root = checkout(portal_absent=False)
        try:
            self.assertIn("portal_cert_sign_ca_id", phase12_missing(root))
        finally:
            shutil.rmtree(root)


if __name__ == "__main__":
    unittest.main()
