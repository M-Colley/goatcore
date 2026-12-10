#!/usr/bin/env python3
"""An acceptance row with `severity: warn` that fails records WARN and does not fail
the gate (docs/design/goatnet-acceptance-suite.md, "severity: gate | warn"). A failing
`severity: gate` row, or one with no severity, still fails it."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "ops/validation/run-acceptance.py"


def row(rid, ok, severity=None):
    sev = f"\n    severity: {severity}" if severity else ""
    return (f"  - id: {rid}\n    aspect: test/severity\n    probe: cmd-assert\n"
            f"    params: {{host: localhost, cmd: \"echo {'yes' if ok else 'no'}\", expect: \"yes\"}}{sev}\n")


class SeverityWarn(unittest.TestCase):
    def run_rows(self, *rows):
        with tempfile.TemporaryDirectory() as d:
            manifest = Path(d) / "rows.yaml"
            manifest.write_text("tests:\n" + "".join(rows))
            p = subprocess.run(["python3", str(RUNNER), "--env", "zagros", "--manifest", str(manifest),
                                "--vantage", "here", "--all-eligible"],
                               capture_output=True, text=True, timeout=60,
                               env={k: v for k, v in os.environ.items() if k != "GOAT_ROWS_VANTAGE"})
        return p

    def test_a_failing_warn_row_records_warn_and_the_gate_passes(self):
        p = self.run_rows(row("passes", True), row("warns", False, "warn"))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertRegex(p.stdout, r"\n  WARN  warns ")
        self.assertIn("WARN=1", p.stdout)
        self.assertIn("GATE: PASS", p.stdout)
        self.assertIn("1 WARN", p.stdout)

    def test_a_failing_gate_row_still_fails_the_gate(self):
        for sev in ("gate", None):
            p = self.run_rows(row("passes", True), row("warns", False, "warn"), row("fails", False, sev))
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            self.assertRegex(p.stdout, r"\n  FAIL  fails ")
            self.assertRegex(p.stdout, r"\n  WARN  warns ")
            self.assertIn("GATE: FAIL — 1 failing row(s)", p.stdout)

    def test_a_passing_warn_row_is_a_pass(self):
        p = self.run_rows(row("warn-but-ok", True, "warn"))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertRegex(p.stdout, r"\n  PASS  warn-but-ok ")

    def test_the_by_layer_table_has_a_warn_column(self):
        with tempfile.TemporaryDirectory() as d:
            manifest = Path(d) / "rows.yaml"
            manifest.write_text("tests:\n" + row("passes", True) + row("warns", False, "warn"))
            p = subprocess.run(["python3", str(RUNNER), "--env", "zagros", "--manifest", str(manifest),
                                "--vantage", "here", "--all-eligible", "--by-layer"],
                               capture_output=True, text=True, timeout=60)
        head = next(l for l in p.stdout.splitlines() if l.startswith("by layer:"))
        self.assertIn("WARN", head.split())


if __name__ == "__main__":
    unittest.main()
