#!/usr/bin/env python3
"""Counting a network tap's recording leaves its recorder running: the VM type
(ops/e2e/vm/types/network-tap.sh), the founder harness's tap leg (ops/e2e/vm/founder.sh)
and the bench run (ops/e2e/bench/tap-run.sh).

Before it counts, the harness has tcpdump write out what it holds with SIGUSR2. A
goatrope recorder is two processes: tcpdump, and `goatrope record`, which writes
tcpdump's stream into the ring and sets no action for SIGUSR2, so that signal ends it.
`systemctl kill -s USR2 goatrope-record@*` signals every process in the unit, so it
ended the recorder, and systemd started it again 3 s later (Restart=always,
RestartSec=3). A `doctor --target network-tap --live` read in those seconds found
nothing recording the ports. The harness signals tcpdump alone."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TYPE = ROOT / "ops/e2e/vm/types/network-tap.sh"
COUNTERS = [TYPE, ROOT / "ops/e2e/vm/founder.sh", ROOT / "ops/e2e/bench/tap-run.sh"]


class CountingLeavesTheRecorderRunning(unittest.TestCase):
    def setUp(self):
        self.text = TYPE.read_text()

    def test_no_signal_goes_to_the_whole_recorder_unit(self):
        for f in COUNTERS:
            with self.subTest(f.name):
                self.assertIsNone(re.search(r"systemctl kill[^\n]*goatrope-record", f.read_text()))

    def test_every_counter_flushes_tcpdump_alone(self):
        for f in COUNTERS:
            with self.subTest(f.name):
                self.assertIn("pkill -USR2 -x tcpdump", f.read_text())

    def test_each_count_signals_tcpdump_alone(self):
        counts = [l for l in self.text.splitlines() if "tap-count.py" in l or "python3 - $run" in l]
        self.assertGreaterEqual(len(counts), 2, counts)
        for line in counts:
            if "python3 - $run" in line:
                self.assertIn("pkill -USR2 -x tcpdump", line)


if __name__ == "__main__":
    unittest.main()
