#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for ops/ci/check-ceremony-runbooks.py, on small trees made per test.

Run: python3 -m pytest ops/ci/test_check_ceremony_runbooks.py
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECK = Path(__file__).resolve().parent / "check-ceremony-runbooks.py"
SCRIPT = "#!/usr/bin/env bash\nset -euo pipefail\necho step 1\nca-init --mode dev\n"


def block(body, script="ops/ceremonies/demo.sh"):
    return f"# Runbook\n\n<!-- ceremony: {script} -->\n```bash\n{body}```\n\nAfter.\n"


class CeremonyRunbooks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "ops/ceremonies").mkdir(parents=True)
        (self.root / "docs/design").mkdir(parents=True)
        (self.root / "ops/ceremonies/demo.sh").write_text(SCRIPT)
        self.doc = self.root / "docs/design/demo.md"

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, *extra):
        return subprocess.run([sys.executable, str(CHECK), "--root", str(self.root), *extra],
                              capture_output=True, text=True)

    def test_a_verbatim_block_passes(self):
        self.doc.write_text(block(SCRIPT))
        r = self.check()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_changed_flag_in_the_block_is_refused_with_the_difference(self):
        self.doc.write_text(block(SCRIPT.replace("--mode dev", "--mode prod")))
        r = self.check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("differs from ops/ceremonies/demo.sh", r.stderr)
        self.assertIn("-ca-init --mode dev", r.stderr)
        self.assertIn("+ca-init --mode prod", r.stderr)

    def test_a_changed_script_is_refused(self):
        self.doc.write_text(block(SCRIPT))
        (self.root / "ops/ceremonies/demo.sh").write_text(SCRIPT + "echo step 2\n")
        self.assertEqual(self.check().returncode, 1)

    def test_a_ceremony_no_runbook_shows_is_refused(self):
        self.doc.write_text("# Runbook\n\nNo block.\n")
        r = self.check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("no runbook under docs/ shows this ceremony", r.stderr)

    def test_a_marker_naming_a_missing_script_is_refused(self):
        self.doc.write_text(block(SCRIPT) + block("x\n", script="ops/ceremonies/gone.sh"))
        r = self.check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("ops/ceremonies/gone.sh, which does not exist", r.stderr)

    def test_a_marker_with_no_block_is_refused(self):
        self.doc.write_text(block(SCRIPT) + "<!-- ceremony: ops/ceremonies/demo.sh -->\n\nprose\n")
        r = self.check()
        self.assertEqual(r.returncode, 1)
        self.assertIn("has no fenced bash block", r.stderr)

    def test_write_copies_the_script_in_and_keeps_the_rest(self):
        self.doc.write_text(block("old\n") + block("older\n"))
        r = self.check("--write")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.doc.read_text(), block(SCRIPT) + block(SCRIPT))
        self.assertEqual(self.check().returncode, 0)

    def test_a_script_below_ops_ceremonies_is_not_a_ceremony(self):
        (self.root / "ops/ceremonies/image").mkdir()
        (self.root / "ops/ceremonies/image/tokens-smoke.sh").write_text("true\n")
        self.doc.write_text(block(SCRIPT))
        self.assertEqual(self.check().returncode, 0)


if __name__ == "__main__":
    unittest.main()
