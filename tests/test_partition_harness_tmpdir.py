#!/usr/bin/env python3
"""No partition-harness scenario points TMPDIR into its scratch directory.

Every ansible-playbook run of ansible-core 2.22 starts an in-process
multiprocessing RPC host whose unix socket is made under TMPDIR, at TMPDIR plus
32 characters. On Python 3.12 a socket path over 107 bytes does not bind, and
the run stops with "Local RPC server did not start". A scenario's scratch
directory is already about 54 characters in CI ($WORK is a mktemp directory,
$SCRATCH is $WORK/<scenario>.d), so a TMPDIR under it passes or fails by the
length of the names under it. A scenario separates concurrent runs with
ANSIBLE_LOCAL_TEMP instead, which holds no socket."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "ops/postgres/spock/tests/partition-harness/scenarios"
# TMPDIR assigned a value that starts with a harness variable or a local built from one
TMPDIR_SET = re.compile(r'\bTMPDIR=("?)\$\{?(SCRATCH|WORK|base)\b')


class ScenarioTmpdir(unittest.TestCase):
    def test_no_scenario_points_tmpdir_into_its_scratch(self):
        hits = []
        for f in sorted(SCENARIOS.glob("*.sh")):
            for n, line in enumerate(f.read_text().splitlines(), 1):
                if TMPDIR_SET.search(line):
                    hits.append(f"{f.relative_to(ROOT)}:{n}")
        self.assertEqual(hits, [], "TMPDIR under the scratch directory makes ansible's RPC socket path too long")


if __name__ == "__main__":
    unittest.main()
