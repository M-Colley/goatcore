#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --phase-11-self: the run with no stand-in (gate row J7).

Phase 11 is the standup's own step, and its log must hold no MANUAL row. After the
standup the run checks the bootstrap token through the API, runs phase 11 again and
requires the service user's token count to stay the same, and counts the files of the
record and the laptop's state that hold the stored token (none). The token is never
read by the harness: the count and the search run on the laptop under the posture,
and only numbers come back."""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
COUNT = ROOT / "ops/e2e/vm/nb-token-count.py"


def run(*args):
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "laptop.qcow2").write_bytes(b"")
        img = Path(d) / "box.qcow2"
        img.write_bytes(b"")
        return subprocess.run(["bash", str(SCRIPT), "--work", d, "--image", str(img), "--record", f"{d}/rec", *args],
                              capture_output=True, text=True, timeout=60)


class PhaseElevenSelf(unittest.TestCase):
    src = SCRIPT.read_text()

    def test_it_is_one_answer_to_phase_11(self):
        p = run("--phase-11-self", "--phase-11-stand-in")
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("give one", p.stderr)

    def test_phase_11_runs_as_the_standups_own_step_between_10_and_12(self):
        for avenue in ("cli", "scripts"):
            line = next(l for l in self.src.splitlines() if l.strip().startswith(f"{avenue}) TO10="))
            self.assertRegex(line, r'P11="[^"]*--from 11 --to 11')
        body = self.src[self.src.index('if [ -z "$STOPPED" ] && [ "$SELF11" = 1 ]; then'):]
        self.assertLess(body.index('step founder-11 "$P11"'), body.index('step founder-from-12 "$FROM12"'))
        self.assertIn("grep -q 'MANUAL' \"$RECORD/founder-11.log\"", body)
        self.assertNotIn("laptop-phase11.sh", body[:body.index('if [ -z "$STOPPED" ] && [ "$ANSWER11" = 1 ] && [ "$SELF11" = 0 ]')])

    def test_the_j7_checks_read_numbers_only(self):
        body = self.src[self.src.index("# Gate row J7's checks"):]
        self.assertIn("--live --only netbird-infra", body)
        self.assertEqual(body.count("posture.py exec -- python3 ops/e2e/vm/nb-token-count.py"), 2, "a count before and after")
        self.assertLess(body.index("before="), body.index('step j7-phase-11-again "$P11"'))
        self.assertLess(body.index('step j7-phase-11-again "$P11"'), body.index("after="))
        search = next(l for l in body.splitlines() if l.strip().startswith('hits="$('))
        self.assertIn("grep -rlF", search)
        self.assertIn("| wc -l", search, "only a count of files comes back")

    def test_the_count_helper_prints_a_number_and_nothing_else(self):
        src = COUNT.read_text()
        prints = re.findall(r"print\((.*)\)", src)
        self.assertEqual(prints, ["len(held)"])
        p = subprocess.run(["python3", str(COUNT), "zagros", "zagros_hosts"], capture_output=True, text=True, timeout=60,
                           env={k: v for k, v in os.environ.items() if not k.endswith("_NB_API_TOKEN")})
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("not in the environment", p.stderr)

    def test_the_help_and_the_record_name_it(self):
        p = subprocess.run(["bash", str(SCRIPT), "--help"], capture_output=True, text=True, timeout=30)
        self.assertIn("--phase-11-self", p.stdout)
        self.assertNotIn("set -euo pipefail", p.stdout)
        self.assertIn("phase 11 is the standup's own step", self.src)


if __name__ == "__main__":
    unittest.main()
