#!/usr/bin/env python3
"""A founder's phase 3 is newsite-secrets.sh, in both drivers: ops/scripts/goat-standup.sh
here and, with GOATBUILDER_BIN set to a built goatbuilder, the binary (the standup parity
gate). A joining site takes the values every site shares from its founder with
join-node's step (docs/design/join-node-site-secrets.md); standup refuses a joiner
(GB-611, test_goat_standup_joiner_signal_federation.py)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_goat_standup_joiner_signal_federation import tree  # noqa: E402

SCRIPT = "goat-" + "standup.sh"
def env():
    return {"PATH": os.environ["PATH"], "HOME": tempfile.mkdtemp(), "GOAT_SECRET_STORE": "env"}


def script_plan(root: Path, site: str):
    return subprocess.run(["bash", str(root / "ops/scripts" / SCRIPT), site, "--plan", "--profile", "lan"],
                          capture_output=True, text=True, env=env(), timeout=180)


def script_phase3(root: Path, site: str):
    """(kind, label, command) of every phase-3 row of the script's --plan."""
    r = script_plan(root, site)
    assert r.returncode == 0, r.stdout + r.stderr
    rows, lines = [], r.stdout.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("=== Phase 3 [") and line.endswith(" ==="):
            kind, label = line[len("=== Phase 3 ["):-len(" ===")].split("] ", 1)
            rows.append((kind, label, lines[i + 1].strip() if i + 1 < len(lines) else ""))
    return rows


def binary_phase3(root: Path, site: str):
    """The same rows from the binary's JSON plan, or None without GOATBUILDER_BIN."""
    gb = os.environ.get("GOATBUILDER_BIN")
    if not gb:
        return None
    r = subprocess.run([gb, "-C", str(root), "-o", "json", "standup", "zagros", "--site", site, "--profile", "lan",
                        "--dry-run"], capture_output=True, text=True, env=env(), timeout=180)
    checks = json.loads(r.stdout)["checks"]
    rows = []
    for i, c in enumerate(checks):
        d = c.get("detail", "")
        if c.get("name") == "phase" and d.startswith("=== Phase 3 ["):
            kind, label = d[len("=== Phase 3 ["):-len(" ===")].split("] ", 1)
            rows.append((kind, label, checks[i + 1]["detail"]))
    return rows


def norm(root: Path, rows):
    """Rows with the checkout path written as <repo>, as either driver may print it."""
    return [(k, l, c.replace(str(root), "<repo>")) for k, l, c in rows]


class JoinerTakesTheFoundersSharedSecrets(unittest.TestCase):
    def setUp(self):
        self.root = tree()

    def test_a_founders_phase_3_is_newsite_secrets(self):
        want = [("T", "generate per-instance secrets", f"'{self.root}/ops/scripts/newsite-secrets.sh' alpha")]
        self.assertEqual(script_phase3(self.root, "alpha"), want)
        b = binary_phase3(self.root, "alpha")
        if b is not None:
            self.assertEqual(norm(self.root, b), norm(self.root, want), "the binary plans the same phase 3")

if __name__ == "__main__":
    unittest.main()
