#!/usr/bin/env python3
"""A joining site's standup takes the values every site shares from its founder
(docs/design/join-node-site-secrets.md): phase 3 at a joiner runs join-node's step,
join-site-secrets.py <site> --founder <founder>, and never newsite-secrets.sh alone,
which would mint new values for NetBird's datastore key, the replicator, the Kratos
cipher and Ory's network id. A founder's phase 3 stays newsite-secrets.sh. Both
drivers plan the same: ops/scripts/goat-standup.sh here, and, with GOATBUILDER_BIN set
to a built goatbuilder, the binary's rows for the same tree (the standup parity gate).
A joiner that names no join_founder_site is refused before any phase (GB-250)."""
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
JOINER_LABEL = ("the site's secrets: the values every site shares (newsite-secrets.sh --cluster-json: NetBird's "
                "datastore key, the replicator, the relay secret, the relays' metrics bearer, Ory's network id, the "
                "Kratos cipher, the Hydra system secret) are taken from alpha's, as references or under a value "
                "store; newsite-secrets.sh mints the site's own; each shared value is compared with the founder's, "
                "by digest. Nothing is overwritten: a joiner value that differs is refused (GB-353)")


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

    def test_a_joiners_phase_3_is_join_nodes_step(self):
        want = [("T", JOINER_LABEL, f"python3 '{self.root}/ops/scripts/join-site-secrets.py' beta --founder alpha")]
        got = script_phase3(self.root, "beta")
        self.assertEqual(got, want)
        self.assertFalse(any("newsite-secrets.sh'" in c for _, _, c in got), "a joiner mints no shared value")
        b = binary_phase3(self.root, "beta")
        if b is not None:
            self.assertEqual(norm(self.root, b), norm(self.root, want), "the binary plans the same phase 3")

    def test_a_founders_phase_3_is_newsite_secrets(self):
        want = [("T", "generate per-instance secrets", f"'{self.root}/ops/scripts/newsite-secrets.sh' alpha")]
        self.assertEqual(script_phase3(self.root, "alpha"), want)
        b = binary_phase3(self.root, "alpha")
        if b is not None:
            self.assertEqual(norm(self.root, b), norm(self.root, want), "the binary plans the same phase 3")

    def test_a_joiner_that_names_no_founder_is_refused_with_gb_250(self):
        gv = self.root / "ops/ansible/group_vars/beta_hosts/vars.yml"
        gv.write_text("".join(l + "\n" for l in gv.read_text().splitlines() if not l.startswith("join_founder_site:")))
        r = script_plan(self.root, "beta")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("GB-250", r.stderr)
        self.assertIn("join_founder_site", r.stderr)
        self.assertNotIn("=== Phase", r.stdout)


if __name__ == "__main__":
    unittest.main()
