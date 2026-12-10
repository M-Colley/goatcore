#!/usr/bin/env python3
"""ops/e2e/vm/types/simple-boundary.sh: the far side's WireGuard key is where wg may read it.

From Ubuntu 26.04 AppArmor confines /usr/bin/wg (/etc/apparmor.d/wg): it reads and
writes key files under /etc/wireguard only. `wg set ... private-key <file>` opens the
file itself, so a key elsewhere is refused (fopen: Permission denied), even as root.
Every file the harness hands wg by path is under /etc/wireguard."""
import re
import unittest
from pathlib import Path

SRC = (Path(__file__).resolve().parents[1] / "ops/e2e/vm/types/simple-boundary.sh").read_text()


class FarSideKey(unittest.TestCase):
    def test_every_key_wg_opens_is_under_etc_wireguard(self):
        paths = re.findall(r"\bwg\b[^\n]*?private-key\s+(\S+)", SRC)
        self.assertTrue(paths, "the far side sets a private key")
        for p in paths:
            self.assertTrue(p.startswith("/etc/wireguard/"), p)

    def test_the_key_is_made_where_wg_reads_it_and_the_public_half_is_read_from_there(self):
        key = re.search(r"private-key\s+(\S+)", SRC).group(1)
        self.assertIn(f"wg genkey > {key}", SRC)
        self.assertIn("mkdir -p /etc/wireguard", SRC)
        pub = re.search(r"wg pubkey < \S+ > (\S+)", SRC).group(1)
        self.assertIn(f"sudo cat {pub}", SRC)


if __name__ == "__main__":
    unittest.main()
