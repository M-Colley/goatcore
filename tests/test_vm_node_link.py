#!/usr/bin/env python3
"""ops/e2e/vm/node-link.py: a real machine on the founder lab's LAN segment.

founder.sh's VMs share one Ethernet segment: QEMU socket netdevs on a loopback
multicast group, one frame a datagram. node-link.py's segment end joins that group on
the run's host and carries each frame to and from one UDP peer, the real machine,
whose tap end puts the frames on a tap device there. Here the segment end runs against
a multicast member that stands in for a VM and a UDP socket that stands in for the
machine, and the tap end's relay against a socket pair that stands in for the tap
device (making a real one needs root)."""
import importlib.util
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm/node-link.py"
LAB_MAC = "52:54:00:00:09:02"  # opsec-allow: QEMU's own prefix


def load():
    spec = importlib.util.spec_from_file_location("node_link", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


link = load()


def free_udp_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def vm_member(group, port):
    """A segment member as QEMU's socket,mcast= netdev makes one."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((group, port))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                 struct.pack("4s4s", socket.inet_aton(group), socket.inet_aton("127.0.0.1")))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton("127.0.0.1"))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
    s.settimeout(0.2)
    return s


def frame(dst, src, n):
    return dst + src + b"\x88\xb5" + b"lab-frame-%d" % n


def drain(sock, want, seconds=3):
    got, end = [], time.time() + seconds
    while time.time() < end:
        try:
            data, _ = sock.recvfrom(65535)
        except socket.timeout:
            continue
        if want(data):
            got.append(data)
    return got


class Addresses(unittest.TestCase):
    def test_an_endpoint_is_an_ipv4_address_and_a_port(self):
        self.assertEqual(link.endpoint("192.0.2.7:23510"), ("192.0.2.7", 23510))
        for bad in ("192.0.2.7", "host:23510", "192.0.2.7:0", "192.0.2.7:70000", "192.0.2:1", ""):
            with self.assertRaises(SystemExit, msg=bad):
                link.endpoint(bad)

    def test_a_tap_end_takes_a_mac_and_an_address_with_its_prefix(self):
        self.assertEqual(link.mac(LAB_MAC), LAB_MAC)
        for bad in ("52:54:00:00:09", "52:54:00:00:09:zz", ""):
            with self.assertRaises(SystemExit, msg=bad):
                link.mac(bad)
        self.assertEqual(link.cidr("10.88.0.9/24"), "10.88.0.9/24")
        for bad in ("10.88.0.9", "10.88.0.9/33", "lan/24"):
            with self.assertRaises(SystemExit, msg=bad):
                link.cidr(bad)


class SegmentEnd(unittest.TestCase):
    """The run's host: the lab segment's multicast group <-> one UDP peer."""

    def setUp(self):
        self.group, self.seg = "230.0.0.1", free_udp_port()
        self.vm = vm_member(self.group, self.seg)
        self.node = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.node.bind(("127.0.0.1", 0))
        self.node.settimeout(0.2)
        self.listen = free_udp_port()
        self.proc = subprocess.Popen(
            [sys.executable, str(SCRIPT), "segment", "--group", f"{self.group}:{self.seg}",
             "--node", "127.0.0.1:%d" % self.node.getsockname()[1], "--listen", f"127.0.0.1:{self.listen}"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(0.5)

    def tearDown(self):
        self.proc.terminate()
        self.proc.wait(timeout=5)
        self.vm.close()
        self.node.close()

    def test_a_frame_on_the_segment_reaches_the_machine(self):
        f = frame(b"\xff" * 6, b"\x52\x54\x00\x00\x02\x02", 1)
        self.vm.sendto(f, (self.group, self.seg))
        self.assertEqual(drain(self.node, lambda d: d == f), [f])

    def test_a_frame_from_the_machine_reaches_the_segment_once(self):
        f = frame(b"\xff" * 6, b"\x52\x54\x00\x00\x09\x02", 2)
        self.node.sendto(f, ("127.0.0.1", self.listen))
        self.assertEqual(drain(self.vm, lambda d: d == f), [f])
        # The relay hears its own copy on the group: it does not send it back.
        self.assertEqual(drain(self.node, lambda d: d == f, 1), [])

    def test_a_datagram_from_another_sender_is_dropped(self):
        other = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        other.bind(("127.0.0.2", 0))
        f = frame(b"\xff" * 6, b"\x52\x54\x00\x00\x07\x07", 3)
        other.sendto(f, ("127.0.0.1", self.listen))
        other.close()
        self.assertEqual(drain(self.vm, lambda d: d == f, 1), [])
        self.assertIn("dropped 1 datagram(s) from 127.0.0.2", self.stop())

    def stop(self):
        self.proc.terminate()
        out, _ = self.proc.communicate(timeout=5)
        return out


class TapEnd(unittest.TestCase):
    """The machine: a tap device <-> the run's host. A socket pair stands in for the tap."""

    def test_frames_cross_both_ways_and_only_the_peer_is_heard(self):
        dev, far = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.bind(("127.0.0.1", 0))
        peer = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        peer.bind(("127.0.0.1", 0))
        peer.settimeout(0.2)
        far.settimeout(0.2)
        stop = threading.Event()
        counts = {}
        t = threading.Thread(target=link.relay_tap, args=(dev.fileno(), udp, peer.getsockname(), stop, counts))
        t.start()
        try:
            out = frame(b"\xff" * 6, b"\x52\x54\x00\x00\x09\x02", 4)
            far.send(out)
            self.assertEqual(drain(peer, lambda d: d == out), [out])
            back = frame(b"\x52\x54\x00\x00\x09\x02", b"\x52\x54\x00\x00\x02\x02", 5)
            peer.sendto(back, udp.getsockname())
            self.assertEqual(drain(far, lambda d: d == back), [back])
            other = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            other.bind(("127.0.0.2", 0))
            other.sendto(frame(b"\xff" * 6, b"\x52\x54\x00\x00\x07\x07", 6), udp.getsockname())
            other.close()
            self.assertEqual(drain(far, lambda d: True, 1), [])
        finally:
            stop.set()
            t.join(timeout=5)
            for s in (dev, far, udp, peer):
                s.close()
        self.assertEqual(counts.get("dropped"), 1)

    def test_the_tap_end_needs_root_and_says_so(self):
        if os.geteuid() == 0:
            self.skipTest("run as root: the refusal is for a user")
        p = subprocess.run([sys.executable, str(SCRIPT), "tap", "--dev", "lan0", "--mac", LAB_MAC,
                            "--address", "10.88.0.9/24", "--peer", "127.0.0.1:23510", "--listen", "127.0.0.1:23510"],
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 2)
        self.assertIn("needs root", p.stderr)


class Unit(unittest.TestCase):
    def test_the_unit_runs_the_tap_end_and_restarts_it(self):
        u = link.unit("/usr/local/lib/goat-lab-link/node-link.py", "lan0", LAB_MAC, "10.88.0.9/24",
                      "192.0.2.1:23510", 23510)
        self.assertIn("ExecStart=/usr/bin/python3 /usr/local/lib/goat-lab-link/node-link.py tap --dev lan0 "
                      f"--mac {LAB_MAC} --address 10.88.0.9/24 --peer 192.0.2.1:23510 --listen 0.0.0.0:23510", u)
        self.assertIn("Restart=always", u)
        self.assertIn("WantedBy=multi-user.target", u)
        self.assertIn("After=network-online.target", u)

    def test_the_unit_subcommand_prints_the_same_unit(self):
        args = ["--script", "/usr/local/lib/goat-lab-link/node-link.py", "--dev", "lan0", "--mac", LAB_MAC,
                "--address", "10.88.0.9/24", "--peer", "192.0.2.1:23510", "--port", "23510"]
        p = subprocess.run([sys.executable, str(SCRIPT), "unit", *args], capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, link.unit("/usr/local/lib/goat-lab-link/node-link.py", "lan0", LAB_MAC,
                                             "10.88.0.9/24", "192.0.2.1:23510", 23510))
        bad = list(args)
        bad[bad.index("--peer") + 1] = "192.0.2.1"
        p = subprocess.run([sys.executable, str(SCRIPT), "unit", *bad], capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
