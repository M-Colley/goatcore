#!/usr/bin/env python3
"""A joining site's standup takes the founder's bootstrap NetBird token (ADR 1274:
NetBird's users and tokens replicate from the founder, so a joiner never logs in first
and never mints one). ops/scripts/goat-standup.sh plans phase 11 for a joiner as one
step that names the founder's token, only while neither that token nor the joiner's own
is available, on either profile; a founder keeps its own phase 11. With GOATBUILDER_BIN
set to a built goatbuilder, the binary's phase-11 rows for the same tree are compared
too (the standup parity gate)."""
import json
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
JOINER_LABEL = "[joiner] the founder's bootstrap NetBird token"


def joiner_cmd(resume: str) -> str:
    return ("a joining site takes the founder's bootstrap NetBird token (ADR 1274): NetBird's users and tokens "
            "replicate from the founder, so this site never logs in first and never mints one. Store "
            "ALPHA_NB_API_TOKEN under the declared secrets posture (goatbuilder secrets hint ALPHA_NB_API_TOKEN "
            "says where); the founder site's standup made it in its phase 11. Each later phase of this run reads "
            f"it as BETA_NB_API_TOKEN, in its own environment only. THEN resume: {resume} --from 12")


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


def binary_phase11(root: Path, site: str, profile: str, extra=None):
    """The same rows from the binary's JSON plan, or None without GOATBUILDER_BIN."""
    gb = os.environ.get("GOATBUILDER_BIN")
    if not gb:
        return None
    r = subprocess.run([gb, "-C", str(root), "-o", "json", "standup", "zagros", "--site", site, "--profile", profile,
                        "--dry-run"], capture_output=True, text=True, env=env(extra), timeout=180)
    doc = json.loads(r.stdout)
    assert "checks" in doc, f"the binary's dry run failed: {doc.get('code')}: {doc.get('error')}\n{r.stderr[-800:]}"
    checks = doc["checks"]
    rows = []
    for i, c in enumerate(checks):
        d = c.get("detail", "")
        if c.get("name") == "phase" and d.startswith("=== Phase 11 ["):
            kind, label = d[len("=== Phase 11 ["):-len(" ===")].split("] ", 1)
            rows.append((kind, label, checks[i + 1]["detail"]))
    return rows


class JoinerTakesTheFoundersToken(unittest.TestCase):
    def setUp(self):
        self.root = checkout()

    def tearDown(self):
        shutil.rmtree(self.root)

    def test_a_joiner_without_the_token_is_asked_for_the_founders(self):
        for profile in ("lan", "internet"):
            rows = script_phase11(self.root, "beta", profile)
            self.assertEqual(rows, [("MANUAL", JOINER_LABEL, joiner_cmd(f"ops/scripts/{SCRIPT} beta"))], profile)
            binary = binary_phase11(self.root, "beta", profile)
            if binary is not None:
                self.assertEqual(binary, [("MANUAL", JOINER_LABEL, joiner_cmd("goatbuilder standup zagros --site beta"))])

    def test_a_joiner_with_the_founders_token_has_no_phase_11(self):
        for profile in ("lan", "internet"):
            self.assertEqual(script_phase11(self.root, "beta", profile, {"ALPHA_NB_API_TOKEN": "founder-value"}), [], profile)
            binary = binary_phase11(self.root, "beta", profile, {"ALPHA_NB_API_TOKEN": "founder-value"})
            if binary is not None:
                self.assertEqual(binary, [], profile)

    def test_a_joiner_that_holds_its_own_token_has_no_phase_11(self):
        self.assertEqual(script_phase11(self.root, "beta", "lan", {"BETA_NB_API_TOKEN": "own"}), [])

    def test_a_founder_keeps_its_own_phase_11(self):
        rows = script_phase11(self.root, "alpha", "lan", {"BETA_NB_API_TOKEN": "", "ALPHA_NB_API_TOKEN": ""})
        self.assertEqual([(k, l) for k, l, _ in rows], [("MANUAL", "[lan] first login, admin-promote, the bootstrap NetBird token")])


if __name__ == "__main__":
    unittest.main()
