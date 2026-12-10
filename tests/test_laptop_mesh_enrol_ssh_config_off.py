#!/usr/bin/env python3
"""ops/e2e/vm/laptop-mesh-enrol.sh turns NetBird's SSH client configuration off on
the operator machine once it has joined the mesh, and checks it is off.

With it on, every ssh from the operator machine to a peer first opened a bare
connection to the peer's port 22 (`netbird ssh detect`, from the Match exec in
/etc/ssh/ssh_config.d/99-netbird.conf): about 420 in one join-node phase 13, and a
phone node's Debian 13 sshd (OpenSSH 10, PerSourcePenalties) then dropped the
next login."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm/laptop-mesh-enrol.sh"


class SshConfigOff(unittest.TestCase):
    src = SCRIPT.read_text()

    def test_it_is_turned_off_after_the_machine_joins(self):
        lines = [l.strip() for l in self.src.splitlines() if not l.strip().startswith("#")]
        up = next(i for i, l in enumerate(lines) if l.startswith("sudo netbird up "))
        off = next(i for i, l in enumerate(lines) if "netbird service reconfigure --service-env NB_DISABLE_SSH_CONFIG=true" in l)
        self.assertLess(up, off, "after the machine joins the mesh")

    def test_the_script_checks_it_is_off(self):
        self.assertIn("/etc/ssh/ssh_config.d/99-netbird.conf", self.src)
        self.assertIn("grep -q 'netbird ssh detect'", self.src)


if __name__ == "__main__":
    unittest.main()
