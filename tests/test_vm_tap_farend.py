#!/usr/bin/env python3
"""The far ends of the network-tap VM's links (ops/e2e/vm/vm.sh VM_TAP_FAREND,
ops/e2e/vm/tap-farend.py) and the count of a feed in the machine's recording
(ops/e2e/vm/tap-count.py). Where qemu-system-x86_64 is installed, a QEMU hub with the
two far ends and no machine passes a whole feed from one end to the other."""
import importlib.util
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VM = ROOT / "ops/e2e/vm"


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), VM / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


farend = load("tap-farend")


def pcap(path, frames, big=False):
    e = ">" if big else "<"
    with open(path, "wb") as f:
        f.write(struct.pack(e + "IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1))
        for fr in frames:
            f.write(struct.pack(e + "IIII", 0, 0, len(fr), len(fr)) + fr)


class Farend(unittest.TestCase):
    def test_a_frame_is_ours_only_for_its_run(self):
        run, other = os.urandom(8), os.urandom(8)
        f = farend.frame(run, 41)
        self.assertEqual(len(f), 60)
        self.assertEqual(farend.ours(f, run), 41)
        self.assertIsNone(farend.ours(f, other))
        self.assertIsNone(farend.ours(f[:12] + b"\x08\x00" + f[14:], run), "another EtherType is not the feed")

    def test_a_udp_frame_is_the_datagram_two_hosts_on_the_link_would_exchange(self):
        payload = bytes.fromhex("01000c4b5837000001518060")
        f = farend.udp_frame(40100, payload)
        self.assertEqual(len(f), 60)
        self.assertEqual(f[:12], bytes.fromhex("020000000002020000000001"))
        self.assertEqual(struct.unpack(">H", f[12:14])[0], 0x0800)
        ip = f[14:34]
        self.assertEqual((ip[0], ip[9]), (0x45, 17))
        self.assertEqual(farend.checksum(ip), 0, "the IPv4 header checksum holds")
        self.assertEqual((ip[12:16], ip[16:20]), (bytes([198, 51, 100, 1]), bytes([198, 51, 100, 2])))
        total = struct.unpack(">H", ip[2:4])[0]
        udp = f[34:14 + total]
        sport, dport, length, _ = struct.unpack(">HHHH", udp[:8])
        self.assertEqual((dport, length, udp[8:]), (40100, 8 + len(payload), payload))
        pseudo = ip[12:20] + struct.pack(">BBH", 0, 17, length)
        self.assertEqual(farend.checksum(pseudo + udp), 0, "the UDP checksum holds")

    def test_end_ports(self):
        self.assertEqual(farend.end_ports(41000, "1a"), (41010, 41011))
        self.assertEqual(farend.end_ports(41000, "2b"), (41022, 41023))
        with self.assertRaises(SystemExit):
            farend.end_ports(41000, "1c")

    def test_the_recording_is_counted_per_port_once_per_frame(self):
        run, other = os.urandom(8), os.urandom(8)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "tap1").mkdir()
            pcap(Path(d) / "tap0.pcap0", [farend.frame(run, i) for i in range(3)] + [farend.frame(other, 9)])
            pcap(Path(d) / "tap0.pcap1", [farend.frame(run, 2), farend.frame(run, 3)], big=True)  # a frame in two ring files counts once
            pcap(Path(d) / "tap1" / "ring", [farend.frame(run, 7)])
            (Path(d) / "state.json").write_text("{}")
            with open(VM / "tap-count.py") as script:
                p = subprocess.run(["python3", "-", run.hex(), "tap0", "tap1"], stdin=script,
                                   env={**os.environ, "TAP_COUNT_ROOT": d}, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(f"port tap0: 4 frames of run {run.hex()}", p.stdout)
        self.assertIn(f"port tap1: 1 frames of run {run.hex()}", p.stdout)
        self.assertIn("file state.json: 0 frames of the feed, names no port", p.stdout)

    def test_vm_sh_puts_two_far_ends_on_each_hub_only_when_asked(self):
        def args(env):
            return subprocess.run(["bash", "-c", f". {VM / 'vm.sh'}; vm_tap_net 2"], env={**os.environ, **env},
                                  capture_output=True, text=True, timeout=30).stdout.split("\n")
        plain = args({})
        self.assertEqual([a for a in plain if a], ["-netdev", "hubport,id=t2,hubid=2", "-device", "e1000,netdev=t2,mac=" + ":".join(["52", "54", "00", "00", "00", "02"])])
        far = args({"VM_TAP_FAREND": "41000"})
        self.assertIn("hubport,id=h20,hubid=2,netdev=f20", far)
        self.assertIn("hubport,id=h22,hubid=2,netdev=f22", far)
        self.assertIn("dgram,id=f20,local.type=inet,local.host=127.0.0.1,local.port=41020,remote.type=inet,remote.host=127.0.0.1,remote.port=41021", far)
        self.assertIn("dgram,id=f22,local.type=inet,local.host=127.0.0.1,local.port=41022,remote.type=inet,remote.host=127.0.0.1,remote.port=41023", far)

    @unittest.skipUnless(shutil.which("qemu-system-x86_64"), "no qemu-system-x86_64")
    def test_a_qemu_hub_passes_the_whole_feed_between_its_far_ends(self):
        base = int(subprocess.run(["python3", "-c", "import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(('127.0.0.1', 0)); print(s.getsockname()[1] // 100 * 100 - 1000)"],
                                  capture_output=True, text=True).stdout)
        net = subprocess.run(["bash", "-c", f". {VM / 'vm.sh'}; vm_tap_net 1 | tail -n +5"], env={**os.environ, "VM_TAP_FAREND": str(base)},
                             capture_output=True, text=True, timeout=30).stdout.split()
        q = subprocess.Popen(["qemu-system-x86_64", "-machine", "none", "-nodefaults", "-display", "none", *net],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            time.sleep(1)
            p = subprocess.run(["python3", str(VM / "tap-farend.py"), str(base), "feed", "--from", "1a", "--to", "1b", "--count", "300", "--wait", "1"],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("received 300 of them at end 1b", p.stdout)
            p = subprocess.run(["python3", str(VM / "tap-farend.py"), str(base), "feed", "--from", "1a", "--to", "2a", "--count", "20", "--expect", "0", "--wait", "0.5"],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        finally:
            q.terminate()
            q.wait(timeout=10)

    def test_the_type_counts_the_feed_inline_and_listening_and_with_the_tap_stopped(self):
        src = (VM / "types/network-tap.sh").read_text()
        cases = src[src.index("type_cases() {"):]
        for line in ('step feed-inline-1-to-2 0 "received 500 of them at end 2a"',
                     'step recorded-inline-1-to-2 0 "port tap0: 500 frames"',
                     'step recorded-listen-1 0 "port tap0: 500 frames" "port tap1: 0 frames"',
                     'step feed-listen-not-across 0 "received 0 of them at end 2a"',
                     'step feed-listen-tap-stopped 0 "received 500 of them at end 1b"'):
            self.assertIn(line, cases)
        self.assertLess(cases.index("step listen-tap-stopped"), cases.index("step feed-listen-tap-stopped"))
        self.assertGreater(cases.index("step listen-tap-stopped"), cases.index("step doctor-live-listen"), "the tap stops last")
        self.assertNotIn("not_run", cases)


class Steady(unittest.TestCase):
    """`tap-farend.py BASE steady`: a feed at a steady rate for a set time, counted at
    the far end with every gap, written as ops/e2e/bench/tap-feed.py's sent and received
    files, so its `judge` reads a VM run as it reads a bench run."""

    def hub(self, base, cut):
        """A stand-in for QEMU's hub 1 between ends 1a and 1b that drops every frame
        while the file `cut` exists, as the link does while an inline tap is off."""
        qa, _ = farend.end_ports(base, "1a")
        qb, mb = farend.end_ports(base, "1b")
        a = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        a.bind(("127.0.0.1", qa))
        a.settimeout(0.2)
        b = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        b.bind(("127.0.0.1", qb))
        stop = threading.Event()

        def run():
            while not stop.is_set():
                try:
                    data, _ = a.recvfrom(65535)
                except socket.timeout:
                    continue
                if not cut.exists():
                    b.sendto(data, ("127.0.0.1", mb))

        th = threading.Thread(target=run, daemon=True)
        th.start()

        def done():
            stop.set()
            th.join(timeout=5)
            a.close()
            b.close()
        self.addCleanup(done)

    def free_base(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        base = s.getsockname()[1] // 100 * 100 - 1000
        s.close()
        return base

    def test_a_steady_feed_across_an_outage_is_judged_as_a_bench_run_is(self):
        base = self.free_base()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            cut = d / "cut"
            self.hub(base, cut)
            p = subprocess.Popen(["python3", str(VM / "tap-farend.py"), str(base), "steady", "--from", "1a", "--to", "1b",
                                  "--rate", "100", "--seconds", "3", "--wait", "0.5",
                                  "--sent", str(d / "sent.json"), "--received", str(d / "received.json")],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            time.sleep(1.0)
            cut.touch()
            time.sleep(0.8)
            cut.unlink()
            out, _ = p.communicate(timeout=30)
            self.assertEqual(p.returncode, 0, out)
            self.assertRegex(out, r"run [0-9a-f]{16}: 300 frames from end 1a at 100/s, counted at end 1b")
            sent = json.loads((d / "sent.json").read_text())
            recv = json.loads((d / "received.json").read_text())
            self.assertEqual((sent["sent"], sent["rate"], sent["run"]), (300, 100.0, recv["run"]))
            self.assertEqual(len(recv["ranges"]), 2, recv)
            self.assertEqual(len(recv["gaps"]), 1, recv)
            self.assertGreater(recv["gaps"][0]["missing"], 50, recv)
            self.assertEqual(recv["ranges"][-1][1], 299, "the feed's last frame arrived")
            got = ",".join(f"{x}-{y}" for x, y in recv["ranges"])
            judge = ["python3", str(ROOT / "ops/e2e/bench/tap-feed.py"), "judge", "--sent", str(d / "sent.json"),
                     "--received", str(d / "received.json"), "--min-outage", "0.5", "--tail", "0.5"]
            j = subprocess.run(judge + ["--mode", "inline", "--recorded", got], capture_output=True, text=True, timeout=30)
            self.assertEqual(j.returncode, 0, j.stdout + j.stderr)
            self.assertIn("PASS", j.stdout)
            # The power cut takes the record of the frame crossing the machine: the far end's
            # last before the outage, unrecorded, is the one in flight, read from the feed's
            # own send times. One earlier is not.
            (x, y), (u, v) = recv["ranges"]
            self.assertIn("after_sent_ns", recv["gaps"][0])
            j = subprocess.run(judge + ["--mode", "inline", "--recorded", f"{x}-{y - 1},{u}-{v}"],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(j.returncode, 0, j.stdout + j.stderr)
            self.assertIn(f"recorded but {y}, the one in flight at the power cut", j.stdout)
            j = subprocess.run(judge + ["--mode", "inline", "--recorded", f"{x}-{y - 2},{y},{u}-{v}"],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(j.returncode, 1, j.stdout)
            self.assertIn(f"1 not, {y - 1}", j.stdout)
            j = subprocess.run(judge + ["--mode", "listen", "--recorded", got], capture_output=True, text=True, timeout=30)
            self.assertEqual(j.returncode, 1, "the far end lost frames: a listening tap would have failed open")
            self.assertIn("FAIL far end lost no datagram", j.stdout)

    def test_the_type_cuts_the_power_mid_feed_inline_and_listening(self):
        src = (VM / "types/network-tap.sh").read_text()
        cases = src[src.index("type_cases() {"):]
        self.assertIn('step power-cycle-inline 0 "PASS" -- tap_power_cycle inline 1a 2a tap0', cases)
        self.assertIn('step power-cycle-listen 0 "PASS" -- tap_power_cycle listen 1a 1b tap0', cases)
        self.assertGreater(cases.index("step power-cycle-inline"), cases.index("step recorded-inline-2-to-1"))
        self.assertLess(cases.index("step power-cycle-inline"), cases.index("step declared-listen"))
        self.assertGreater(cases.index("step power-cycle-listen"), cases.index("step recorded-listen-2"))
        self.assertLess(cases.index("step power-cycle-listen"), cases.index("step listen-tap-stopped"))
        fn = src[src.index("tap_power_cycle() {"):]
        fn = fn[:fn.index("\n}\n")]
        self.assertIn("/proc/sysrq-trigger", fn, "the cut is a reset with no sync, as a pulled plug")
        self.assertIn("tap-feed.py", fn)
        self.assertIn("judge --mode", fn)
        self.assertIn("--cut-window-ms 100", fn, "the cut may take the frames of its last 100 ms (#2809)")


if __name__ == "__main__":
    unittest.main()
