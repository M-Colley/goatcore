#!/usr/bin/env python3
"""Checkpoint 3's signal federation row (tutorial 2): one test per case.

  * declared off: the joiner's group_vars set signal_federation_absent_reason;
    the row reads SKIP and prints the reason verbatim;
  * declared on (federation_peers_for_a set): signal-federation-verify.yml must
    pass; the row passes when the play does and fails when it does not;
  * declared neither: the row fails, naming both keys.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "ops/validation/run-acceptance.py"
EVIDENCE = ROOT / "ops/validation/signal-federation-proven.py"
ROW = "fed-signal-federation-proven"


def fake_repo(d, joiner_vars, play_rc=0):
    """A checkout holding the joiner's group_vars, the federation check it reads
    them with, and an ansible-preflight.sh that stands in for the play."""
    repo = Path(d)
    gv = repo / "ops/ansible/group_vars/meadow_b_hosts"
    gv.mkdir(parents=True)
    (gv / "vars.yml").write_text(textwrap.dedent(joiner_vars))
    (repo / "ops/ansible/inventory").mkdir(parents=True)
    (repo / "ops/ansible/inventory/mgmt-hosts.ini").write_text("[meadow_b_hosts]\n")
    scripts = repo / "ops/scripts"
    scripts.mkdir(parents=True)
    (scripts / "signal-federation-check.py").write_text((ROOT / "ops/scripts/signal-federation-check.py").read_text())
    pre = scripts / "ansible-preflight.sh"
    pre.write_text(f"#!/bin/sh\necho \"play: $*\"\nexit {play_rc}\n")
    pre.chmod(0o755)
    return repo


def evidence(repo):
    return subprocess.run(["python3", str(EVIDENCE), "meadow-b", "--repo", str(repo)],
                          capture_output=True, text=True, timeout=60)


class CheckpointThreeSignalFederation(unittest.TestCase):
    def test_declared_off_reads_skip_with_the_reason_verbatim(self):
        reason = "one LAN, no relays: peers home on the founder's signal"
        p = subprocess.run(["python3", str(RUNNER), "--env", "meadow-b", "--only", ROW, "--vantage", "here",
                            "--var", "spock_joiner=true", "--var", f"signal_federation_absent_reason={reason}"],
                           capture_output=True, text=True, timeout=60,
                           env={k: v for k, v in os.environ.items() if k != "GOAT_ROWS_VANTAGE"})
        line = next((l for l in p.stdout.splitlines() if ROW in l), "")
        self.assertRegex(line, r"^\s*SKIP\s", p.stdout + p.stderr)
        self.assertIn(reason, line, "the SKIP line does not print the declared reason verbatim")

    def test_declared_on_passes_only_when_the_verify_play_passes(self):
        on = """\
            join_founder_site: meadow
            federation_peers_for_a: federation-proxy:10001
            """
        with tempfile.TemporaryDirectory() as d:
            p = evidence(fake_repo(d, on, play_rc=0))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("signal-federation: PASS", p.stdout)
        self.assertIn("signal-federation-verify.yml", p.stdout)
        self.assertIn("federation_site=meadow-b", p.stdout)
        self.assertIn("federation_peer_site=meadow", p.stdout)
        with tempfile.TemporaryDirectory() as d:
            p = evidence(fake_repo(d, on, play_rc=2))
        self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertNotIn("signal-federation: PASS", p.stdout)

    def test_declared_both_runs_the_verify_play(self):
        # On wins, as in signal-federation-check.py: a joiner that turned
        # federation on and kept an old reason is proven, never skipped.
        p = subprocess.run(["python3", str(RUNNER), "--env", "meadow-b", "--only", ROW, "--vantage", "here",
                            "--var", "spock_joiner=true", "--var", "signal_federation_absent_reason=an old reason",
                            "--var", "federation_peers_for_a=federation-proxy:10001"],
                           capture_output=True, text=True, timeout=60,
                           env={k: v for k, v in os.environ.items() if k != "GOAT_ROWS_VANTAGE"})
        line = next((l for l in p.stdout.splitlines() if ROW in l), "")
        self.assertNotRegex(line, r"^\s*SKIP\s", p.stdout + p.stderr)
        both = """\
            join_founder_site: meadow
            federation_peers_for_a: federation-proxy:10001
            signal_federation_absent_reason: an old reason
            """
        with tempfile.TemporaryDirectory() as d:
            p = evidence(fake_repo(d, both, play_rc=2))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("signal-federation-verify.yml", p.stdout)
        self.assertNotIn("declared off", p.stdout)

    def test_declared_neither_fails_naming_both_keys(self):
        with tempfile.TemporaryDirectory() as d:
            p = evidence(fake_repo(d, "join_founder_site: meadow\n", play_rc=0))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertNotIn("signal-federation: PASS", p.stdout)
        for key in ("federation_peers_for_a", "signal_federation_absent_reason"):
            self.assertIn(key, p.stdout)


if __name__ == "__main__":
    unittest.main()
