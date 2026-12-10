#!/usr/bin/env python3
"""The docker-engine role's guard on moving containerd's root counts running
container shims. It runs its count through /bin/bash, as the role does; on a
machine with no containerd-shim the count must be 0, and with shims running it
is their number. With `pgrep -f` the shell running the command matched itself,
so a fresh host counted 1 or more and the role refused to move containerd's
root."""
from pathlib import Path
import platform
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/docker-engine/tasks/main.yml"


def shim_count_cmd():
    for t in yaml.safe_load(TASKS.read_text()):
        if t.get("name") == "Count running container shims":
            return t["ansible.builtin.shell"]["cmd"]
    raise AssertionError("the role counts running container shims")


def shims_by_name():
    """containerd-shim processes by process name, as pgrep without -f matches."""
    out = subprocess.run(["pgrep", "-c", "containerd-shim"], capture_output=True, text=True).stdout.strip()
    return out or "0"


class ShimCount(unittest.TestCase):
    def test_the_count_does_not_match_its_own_shell(self):
        if platform.system() != "Linux":
            self.skipTest("procps pgrep -c (Linux)")
        # Other tests on this machine (pytest-xdist workers) may start or stop
        # containers while this runs, so compare the role's count with a count by
        # name taken just before and just after it, not with 0. A count that
        # matched its own shell would be one more than both.
        for _ in range(5):
            before = shims_by_name()
            out = subprocess.run(["/bin/bash", "-c", shim_count_cmd()], capture_output=True, text=True).stdout.strip()
            if before == shims_by_name():
                self.assertEqual(out, before)
                return
        self.skipTest("container shims kept starting and stopping on this machine")


if __name__ == "__main__":
    unittest.main()
