#!/usr/bin/env python3
"""A failing goat-cli acceptance row says what failed, and the assay prints it whole.

`deploy-ledgers-match-main` runs `goatbuilder diff`, whose output starts with its
passing rows. Its FAIL row's text is the verb's own first FAIL line, not the head of
its output, and the report prints a FAIL or WARN row's text without cutting it."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops/validation"))
import probes  # noqa: E402

RUNNER = ROOT / "ops/validation/run-acceptance.py"
FAIL_LINE = ("FAIL alder/alder_hosts/inventory  inventory read FAILED — ansible-inventory exited 1; "
             "which hosts must answer is unknown")
DIFF = ("#!/bin/sh\n"
        "echo 'ok alder/transport read via mesh (the hosts answer on their mesh addresses, not the LAN)'\n"
        f"echo '{FAIL_LINE}'\n"
        "echo 'unknown alder/alder_hosts/zenoh-router  unknown: host unreachable'\n"
        "exit 3\n")


class FailingRowText(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "bin").mkdir()
        (self.d / "bin/goatbuilder").write_text(DIFF)
        (self.d / "bin/goatbuilder").chmod(0o755)
        self.path = f"{self.d / 'bin'}:{os.environ['PATH']}"

    def test_the_row_names_the_verbs_first_fail_line(self):
        old = os.environ["PATH"]
        os.environ["PATH"] = self.path
        try:
            v = probes.goat_cli({"via": "localhost", "bin": "goatbuilder",
                                 "verb": "diff --env alder --group alder_hosts", "expect_rc": 0})
        finally:
            os.environ["PATH"] = old
        self.assertEqual(v.status, probes.FAIL, v.evidence)
        self.assertEqual(v.evidence, f"rc=3: {FAIL_LINE}")

    def test_the_report_prints_a_failing_rows_text_whole(self):
        manifest = self.d / "rows.yaml"
        manifest.write_text(
            "tests:\n  - id: deploy-ledgers-match-main\n    aspect: deploy/ledgers\n    probe: goat-cli\n"
            "    params: {via: localhost, bin: goatbuilder, verb: \"diff --env alder --group alder_hosts\", expect_rc: 0}\n")
        env = {k: v for k, v in os.environ.items() if k != "GOAT_ROWS_VANTAGE"}
        env["PATH"] = self.path
        p = subprocess.run(["python3", str(RUNNER), "--env", "zagros", "--manifest", str(manifest),
                            "--vantage", "here", "--all-eligible"],
                           capture_output=True, text=True, timeout=60, env=env)
        self.assertIn(f"rc=3: {FAIL_LINE}\n", p.stdout, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
