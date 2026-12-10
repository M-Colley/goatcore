#!/usr/bin/env python3
"""tap_deploy_was (ops/e2e/vm/types/network-tap.sh) reads Ansible's verdict on the
goatrope deploy task from phase 13's log and exits at the first line after the task's
header. It runs under `set -euo pipefail` (ops/e2e/vm/run.sh). When the log was read
through `cat | awk`, awk's early exit left cat writing to a closed pipe on a log longer
than the pipe buffer: cat died of SIGPIPE ("cat: write error: Broken pipe") and the
step failed although awk had printed the verdict. awk reads the log itself.

uutils cat (Ubuntu 26.04's default) stops quietly on a closed pipe, so where GNU cat is
installed beside it as gnucat, the test runs GNU cat as cat."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TYPE = ROOT / "ops/e2e/vm/types/network-tap.sh"
HEADER = "TASK [goatrope-tap : goatrope-tap | goatrope deploy] ****"


def function(name, text):
    m = re.search(rf"^{name}\(\) {{\n.*?^}}\n", text, re.M | re.S)
    assert m, name
    return m.group(0)


def run(fn, home):
    path = os.environ["PATH"]
    gnucat = shutil.which("gnucat")
    if gnucat:
        (home / "bin").mkdir(exist_ok=True)
        (home / "bin/cat").symlink_to(gnucat)
        path = f"{home / 'bin'}:{path}"
    script = f"set -euo pipefail\n{fn}\ntap_deploy_was\n"
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                          env={**os.environ, "HOME": str(home), "PATH": path})


class DeployVerdictOnALongLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        logs = home / ".goat/state/runs/20261208T000000Z/logs"
        logs.mkdir(parents=True)
        # Ten times a 64 KiB pipe buffer after the verdict line, so cat is still
        # writing when awk exits.
        tail = "".join(f"ok: [vm-node-1] => line {i} {'x' * 60}\n" for i in range(10000))
        (logs / "join-13.log").write_text(f"PLAY [tap]\n\n{HEADER}\nchanged: [vm-node-1]\n\n{tail}")
        self.home = home

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_verdict_is_read_and_the_step_exits_0(self):
        p = run(function("tap_deploy_was", TYPE.read_text()), self.home)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, "goatrope deploy task: changed:\n")

    def test_the_log_is_not_piped_from_cat(self):
        self.assertNotRegex(function("tap_deploy_was", TYPE.read_text()), r"\bcat\b[^\n]*\|")


if __name__ == "__main__":
    unittest.main()
