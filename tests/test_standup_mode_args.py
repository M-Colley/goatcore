#!/usr/bin/env python3
"""ops/scripts/goat-standup.sh takes the run's mode (docs/design/goatbuilder-run-graph.md):
--mode max-speed (the default) or --mode sequential, with --parallel kept for one
release as --mode max-speed. A mode it does not know, and --parallel with --mode
sequential, are refused before anything is read."""
import subprocess
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "ops/scripts/goat-standup.sh"


def run(*args):
    return subprocess.run(["bash", str(SCRIPT), "zagros", *args], capture_output=True, text=True, timeout=60)


class ModeArgs(unittest.TestCase):
    def test_an_unknown_mode_is_refused(self):
        r = run("--mode", "fast")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--mode is sequential or max-speed, not 'fast'", r.stdout)

    def test_parallel_with_sequential_is_refused(self):
        r = run("--mode", "sequential", "--parallel")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--parallel is --mode max-speed; it cannot be given with --mode sequential", r.stdout)

    def test_max_speed_is_the_default(self):
        # No --mode runs as --mode max-speed: PARALLEL is set after the
        # refusals and the --parallel note, so neither changes meaning.
        text = SCRIPT.read_text()
        note = text.index("is kept for one release; use --mode max-speed")
        default = text.index('[ -n "$MODE" ] || PARALLEL=1')
        self.assertLess(note, default)

    def test_the_script_joins_legs_where_they_start_unless_max_speed(self):
        text = SCRIPT.read_text()
        self.assertIn('[ "$PARALLEL" = 1 ] || leg_join "$leg" "$(leg_join_phase "$leg")"', text)
        self.assertIn('[ "$PARALLEL" = 1 ] || pull_join 5', text)


if __name__ == "__main__":
    unittest.main()
