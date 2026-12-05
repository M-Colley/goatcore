#!/usr/bin/env python3
"""Every host port the partition harness opens sits outside the kernel's
ephemeral range.

The harness binds ports on the runner itself: the NetBird API stand-in
(ops/postgres/spock/tests/partition-harness/netbird-api-standin) listens on one,
and each container it publishes with `docker run -p 127.0.0.1:<port>:...` takes
another. A port inside the kernel's ephemeral range (net.ipv4.ip_local_port_range,
32768-60999 on Ubuntu) can already be the local end of any outgoing connection
in the job; the bind then fails, and the scenario stops with "Failed to connect
to 127.0.0.1" or "address already in use". So every default sits below the range."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "ops/postgres/spock/tests/partition-harness"
RUN_SH = HARNESS / "run.sh"
EPHEMERAL = range(32768, 61000)
DEFAULT = re.compile(r'\$\{(HARNESS_PORT_[A-Z_]+):-(\d+)\}')


def defaults():
    found = {}
    for f in sorted(HARNESS.rglob("*.sh")):
        for var, port in DEFAULT.findall(f.read_text()):
            found.setdefault(var, set()).add(port)
    return found


class HarnessPorts(unittest.TestCase):
    def test_every_harness_port_is_outside_the_ephemeral_range(self):
        found = defaults()
        self.assertGreaterEqual(len(found), 11, sorted(found))
        inside = {k: sorted(v) for k, v in found.items() if any(int(p) in EPHEMERAL for p in v)}
        self.assertEqual(inside, {}, "a harness port the kernel can hand to an outgoing connection")

    def test_each_port_has_one_default(self):
        self.assertEqual({k: sorted(v) for k, v in defaults().items() if len(v) > 1}, {})

    def test_run_sh_documents_the_same_defaults(self):
        text = RUN_SH.read_text()
        for var, ports in defaults().items():
            self.assertIn(f"{var} ({next(iter(ports))})", text)


if __name__ == "__main__":
    unittest.main()
