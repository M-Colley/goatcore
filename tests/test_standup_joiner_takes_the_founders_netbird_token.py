#!/usr/bin/env python3
"""A founder site's standup keeps its own phase 11, the bootstrap NetBird token
(ADR 1274). A joining site's machines are join-node's, which reads the founder's token;
standup refuses a joiner (GB-611, test_goat_standup_joiner_signal_federation.py)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_goat_standup_joiner_signal_federation import REPO, tree  # noqa: E402

SCRIPT = "goat-" + "standup.sh"
def checkout() -> Path:
    root = tree()
    shutil.copytree(REPO / "ops/secrets", root / "ops/secrets")
    # The founder names its management, which a joiner's mesh DNS step registers through (GB-497).
    with open(root / "ops/ansible/group_vars/alpha_hosts/vars.yml", "a") as f:
        f.write("site_dns_zone: alpha.example\n")
    # A joining internet site serves the goatnet's mesh zone (ADR 1235; GB-280 without it).
    (root / "ops/dns/alpha").mkdir(parents=True)
    (root / "ops/dns/alpha/mesh-hosts").write_text("192.0.2.20 isitup.beta.example\n")
    return root


def env(extra=None):
    e = {"PATH": os.environ["PATH"], "HOME": tempfile.mkdtemp(), "GOAT_SECRET_STORE": "env"}
    e.update(extra or {})
    return e


def script_phase11(root: Path, site: str, profile: str, extra=None):
    """(kind, label, command) of every phase-11 row of the script's --plan."""
    r = subprocess.run(["bash", str(root / "ops/scripts" / SCRIPT), site, "--plan", "--profile", profile],
                       capture_output=True, text=True, env=env(extra), timeout=180)
    assert r.returncode == 0, r.stdout + r.stderr
    rows, lines = [], r.stdout.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("=== Phase 11 [") and line.endswith(" ==="):
            kind, label = line[len("=== Phase 11 ["):-len(" ===")].split("] ", 1)
            rows.append((kind, label, lines[i + 1].strip() if i + 1 < len(lines) else ""))
    return rows


class JoinerTakesTheFoundersToken(unittest.TestCase):
    def setUp(self):
        self.root = checkout()

    def tearDown(self):
        shutil.rmtree(self.root)

    def test_a_founder_keeps_its_own_phase_11(self):
        rows = script_phase11(self.root, "alpha", "lan", {"BETA_NB_API_TOKEN": "", "ALPHA_NB_API_TOKEN": ""})
        self.assertEqual([(k, l) for k, l, _ in rows], [("MANUAL", "[lan] first login, admin-promote, the bootstrap NetBird token")])


if __name__ == "__main__":
    unittest.main()
