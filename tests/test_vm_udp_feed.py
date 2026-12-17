#!/usr/bin/env python3
"""ops/e2e/vm/udp-feed.py, without a VM: it counts at a [[send]]'s destination only the
datagrams of its own run that the machine forwarded (ops/e2e/vm/types/goatrope.sh)."""
import contextlib
import importlib.util
import io
import socket
import struct
import threading
import unittest
from pathlib import Path

FEED = Path(__file__).resolve().parents[1] / "ops/e2e/vm/udp-feed.py"


def load():
    spec = importlib.util.spec_from_file_location("udp_feed", FEED)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class UdpFeed(unittest.TestCase):
    """udp-feed.py sends numbered UDP datagrams onto a hub's end and counts them at the
    send's destination. Here a stand-in for goatrope reads the hub's end as the machine's
    tap port would and forwards each matching payload, as a [[send]] does."""

    def run_feed(self, forward, count=50):
        """The feed's exit code and output. The kernel picks each port, and each socket stays
        bound from then on: the feed is handed its own two, so no other test can take them."""
        feed = load()
        hub, tx, sink = (feed.bound(0) for _ in range(3))  # hub: QEMU's port for end 1a
        self.addCleanup(hub.close)
        self.addCleanup(tx.close)
        self.addCleanup(sink.close)
        ports = {s.getsockname()[1]: s for s in (tx, sink)}
        tx_port, sink_port = ports
        farend = feed.tap_farend()
        farend.end_ports = lambda base, name: (hub.getsockname()[1], tx_port)
        feed.tap_farend = lambda: farend
        feed.bound = ports.pop
        hub.settimeout(0.2)
        stop = threading.Event()

        def machine():
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
                while not stop.is_set():
                    try:
                        f = hub.recv(65535)
                    except socket.timeout:
                        continue
                    for payload in forward(f):
                        out.sendto(payload, ("127.0.0.1", sink_port))

        t = threading.Thread(target=machine)
        t.start()
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                rc = feed.main(["0", "--from", "1a", "--port", "40200", "--sink", str(sink_port),
                                "--count", str(count), "--wait", "1"])
        finally:
            stop.set()
            t.join()
        self.assertEqual(ports, {}, "the feed did not take both sockets")
        return rc, out.getvalue()

    @staticmethod
    def udp_payload(f, port=40200):
        """What a [[send]] matching udp dst_port 40200 forwards: the datagram's payload."""
        if f[12:14] != b"\x08\x00" or f[23] != 17:
            return []
        ihl = (f[14] & 0x0F) * 4
        u = 14 + ihl
        if int.from_bytes(f[u + 2:u + 4], "big") != port:
            return []
        return [f[u + 8:u + int.from_bytes(f[u + 4:u + 6], "big")]]

    def test_every_datagram_forwarded_is_counted(self):
        rc, out = self.run_feed(self.udp_payload)
        self.assertEqual(rc, 0, out)
        self.assertIn("received 50 of them at the send's destination, in 50 arrivals", out)
        self.assertRegex(out, r"run [0-9a-f]{16}: 50 UDP datagrams to 198\.51\.100\.2:40200 from end 1a")

    def test_a_machine_that_forwards_nothing_fails(self):
        rc, out = self.run_feed(lambda f: [])
        self.assertEqual(rc, 1)
        self.assertIn("received 0 of them", out)

    def test_a_machine_that_drops_some_fails(self):
        n = [0]

        def every_other(f):
            n[0] += 1
            return self.udp_payload(f) if n[0] % 2 else []
        rc, out = self.run_feed(every_other)
        self.assertEqual(rc, 1)
        self.assertIn("received 25 of them", out)

    def test_a_machine_that_forwards_each_twice_fails(self):
        rc, out = self.run_feed(lambda f: self.udp_payload(f) * 2)
        self.assertEqual(rc, 1)
        self.assertIn("received 50 of them at the send's destination, in 100 arrivals", out)

    def test_the_whole_frame_or_another_run_is_not_counted(self):
        another = b"goatudp1" + bytes(8) + struct.pack(">I", 1)
        rc, out = self.run_feed(lambda f: [f, another])
        self.assertEqual(rc, 1)
        self.assertIn("received 0 of them", out)


if __name__ == "__main__":
    unittest.main()
