#!/usr/bin/env python3
"""The bench feed of gate row J22 (ops/e2e/bench/tap-feed.py): a numbered UDP feed, its far-end
count and its pass reading; and the count of that feed in a tap machine's recording
(ops/e2e/vm/tap-count.py, which reads UDP datagrams as well as the VM type's own frames)."""
import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FEED = ROOT / "ops/e2e/bench/tap-feed.py"
COUNT = ROOT / "ops/e2e/vm/tap-count.py"


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


feed = load(FEED)


def udp_frame(payload, v6=False, vlan=False):
    eth = bytes.fromhex("020000000002020000000001")
    if vlan:
        eth += struct.pack(">HH", 0x8100, 7)
    udp = struct.pack(">HHHH", 40000, 40001, 8 + len(payload), 0) + payload
    if v6:
        ip = struct.pack(">IHBB", 6 << 28, len(udp), 17, 64) + bytes(16) + bytes(16)
        return eth + struct.pack(">H", 0x86DD) + ip + udp
    ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 0, 0, 64, 17, 0,
                     bytes([192, 0, 2, 1]), bytes([192, 0, 2, 2]))
    return eth + struct.pack(">H", 0x0800) + ip + udp


def pcap(path, frames):
    with open(path, "wb") as f:
        f.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1))
        for fr in frames:
            f.write(struct.pack("<IIII", 0, 0, len(fr), len(fr)) + fr)


def judge(mode, sent, received, recorded, *more):
    with tempfile.TemporaryDirectory() as d:
        s, r = Path(d) / "sent.json", Path(d) / "received.json"
        s.write_text(json.dumps(sent))
        r.write_text(json.dumps(received))
        return subprocess.run([sys.executable, str(FEED), "judge", "--mode", mode, "--sent", str(s),
                               "--received", str(r), "--recorded", recorded, *more],
                              capture_output=True, text=True)


RUN = "00112233445566ff"
SENT = {"run": RUN, "sent": 1000, "rate": 10.0}  # 100 s of feed


def received(*rs):
    return {"run": RUN, "ranges": [list(x) for x in rs]}


class Feed(unittest.TestCase):
    def test_a_payload_is_ours_only_for_its_run(self):
        run, other = os.urandom(8), os.urandom(8)
        p = feed.payload(run, 41, 123)
        self.assertEqual(feed.parse(p, run), (41, 123))
        self.assertIsNone(feed.parse(p, other))
        self.assertIsNone(feed.parse(p[:10], run))

    def test_ranges_round_trip(self):
        rs = feed.ranges([5, 1, 2, 3, 9, 10])
        self.assertEqual(rs, [[1, 3], [5, 5], [9, 10]])
        self.assertEqual(feed.ranges_text(rs), "1-3,5,9-10")
        self.assertEqual(feed.parse_ranges("1-3,5,9-10"), {1, 2, 3, 5, 9, 10})
        self.assertEqual(feed.parse_ranges("none"), set())

    def test_a_feed_on_the_loopback_arrives_whole_and_the_sink_names_no_gap(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "recv.json"
            port = 47000 + os.getpid() % 1000
            sink = subprocess.Popen([sys.executable, str(FEED), "sink", "--listen", f"127.0.0.1:{port}",
                                     "--run", RUN, "--out", str(out), "--seconds", "20"],
                                    stdout=subprocess.PIPE, text=True)
            try:
                self.assertIn("counting run", sink.stdout.readline())
                p = subprocess.run([sys.executable, str(FEED), "send", "--to", f"127.0.0.1:{port}", "--rate", "200",
                                    "--seconds", "1", "--run", RUN, "--out", str(Path(d) / "sent.json")],
                                   capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
                time.sleep(0.5)
            finally:
                sink.terminate()
                sink.wait(timeout=10)
            got = json.loads(out.read_text())
            self.assertEqual(got["received"], 200)
            self.assertEqual(got["ranges"], [[0, 199]])
            self.assertEqual(got["gaps"], [])
            sent = json.loads((Path(d) / "sent.json").read_text())
            self.assertEqual((sent["run"], sent["sent"]), (RUN, 200))

    def test_the_sink_names_each_gap(self):
        seen = {0: 0, 1: 10**9, 5: 3 * 10**9, 6: 4 * 10**9}
        r = feed.report(bytes.fromhex(RUN), seen)
        self.assertEqual(r["gaps"], [{"after": 1, "before": 5, "missing": 3, "seconds": 2.0}])

    def test_the_sink_gives_each_gap_the_send_time_of_the_datagram_before_it(self):
        seen = {0: 0, 1: 10**9, 5: 3 * 10**9, 6: 4 * 10**9}
        r = feed.report(bytes.fromhex(RUN), seen, {0: 5, 1: 900, 5: 2000, 6: 3000})
        self.assertEqual(r["gaps"], [{"after": 1, "before": 5, "missing": 3, "seconds": 2.0, "after_sent_ns": 900}])


class Judge(unittest.TestCase):
    def test_inline_passes_when_every_received_datagram_is_recorded_across_an_outage(self):
        p = judge("inline", SENT, received((0, 399), (500, 999)), "0-399,500-999")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("outage of 100 datagrams (10.0 s of feed)", p.stdout)
        self.assertTrue(p.stdout.rstrip().endswith("PASS"))

    def test_inline_fails_when_a_received_datagram_is_not_recorded(self):
        p = judge("inline", SENT, received((0, 399), (500, 999)), "0-399,500-900,902-999")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("1 not, 901", p.stdout)

    # The power cut: 0.1 s between datagrams (10/s), the far end's last before its outage is
    # 399, so 400, the first it lost, was due at 40.0 s on the sender's clock.
    TIMED = dict(SENT, first_ns=0)

    def cut(self, after_sent_ns, recorded, *args, **more):
        r = received((0, 399), (500, 999))
        r["gaps"] = [{"after": 399, "before": 500, "missing": 100, "seconds": 10.0, "after_sent_ns": after_sent_ns}]
        return judge("inline", more.get("sent", self.TIMED), r, recorded, *args)

    def test_inline_allows_the_one_datagram_in_flight_at_the_power_cut(self):
        p = self.cut(399 * 10**8 + 3 * 10**5, "0-398,500-999")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("recorded but 399, the one in flight at the power cut", p.stdout)
        self.assertIn("sent 99.7 ms before 400, the first it lost, was due", p.stdout)

    def test_inline_allows_none_sent_outside_the_cut_window(self):
        # Sent two intervals before 400 was due: not the datagram crossing the machine at the cut.
        p = self.cut(398 * 10**8, "0-398,500-999")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("1 not, 399", p.stdout)

    def test_inline_allows_none_that_is_not_the_last_before_the_outage(self):
        p = self.cut(399 * 10**8, "0-200,202-399,500-999")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("1 not, 201", p.stdout)

    def test_inline_allows_one_only(self):
        p = self.cut(399 * 10**8, "0-397,500-999")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("2 not, 398-399", p.stdout)

    # A cut window: the recorder holds the last frames it was given until its sync ends, so a
    # power cut can take a run of them. 300 ms at 10/s covers 397-399.
    def test_inline_allows_a_run_in_flight_within_the_cut_window(self):
        p = self.cut(399 * 10**8, "0-396,500-999", "--cut-window-ms", "300")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("recorded but 397-399, the 3 in flight at the power cut", p.stdout)
        self.assertIn("397, the first of them, due 300.0 ms before it (window 300 ms)", p.stdout)

    def test_inline_allows_no_run_reaching_back_past_the_cut_window(self):
        p = self.cut(399 * 10**8, "0-395,500-999", "--cut-window-ms", "300")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("4 not, 396-399", p.stdout)

    def test_inline_allows_no_run_that_ends_before_the_last_before_the_outage(self):
        p = self.cut(399 * 10**8, "0-396,399,500-999", "--cut-window-ms", "300")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("2 not, 397-398", p.stdout)

    def test_inline_allows_no_broken_run(self):
        p = self.cut(399 * 10**8, "0-396,398,500-999", "--cut-window-ms", "300")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("2 not, 397,399", p.stdout)

    def test_inline_allows_none_without_the_send_times(self):
        r = received((0, 399), (500, 999))
        r["gaps"] = [{"after": 399, "before": 500, "missing": 100, "seconds": 10.0}]
        p = judge("inline", self.TIMED, r, "0-398,500-999")
        self.assertEqual(p.returncode, 1, p.stdout)
        p = self.cut(399 * 10**8, "0-398,500-999", sent=SENT)  # no first_ns
        self.assertEqual(p.returncode, 1, p.stdout)

    def test_inline_allows_none_across_a_short_outage(self):
        r = received((0, 399), (420, 999))
        r["gaps"] = [{"after": 399, "before": 420, "missing": 20, "seconds": 2.0, "after_sent_ns": 399 * 10**8}]
        p = judge("inline", self.TIMED, r, "0-398,420-999")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("1 not, 399", p.stdout)

    def test_inline_fails_with_no_outage(self):
        p = judge("inline", SENT, received((0, 999)), "0-999")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("no gap", p.stdout)

    def test_inline_fails_when_the_link_did_not_return(self):
        p = judge("inline", SENT, received((0, 399), (500, 600)), "0-399,500-600")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("FAIL far end: the link returned by itself: last datagram 600", p.stdout)

    def test_inline_fails_when_the_recording_did_not_return(self):
        p = judge("inline", SENT, received((0, 399), (500, 999)), "0-399")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("FAIL recording: it returned by itself", p.stdout)

    def test_listen_passes_with_no_loss_and_a_gap_in_the_recording(self):
        p = judge("listen", SENT, received((0, 999)), "0-399,500-999")
        self.assertEqual(p.returncode, 0, p.stdout)

    def test_listen_fails_when_the_far_end_lost_any(self):
        p = judge("listen", SENT, received((0, 499), (501, 999)), "0-399,500-999")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("(1 lost)", p.stdout)

    def test_listen_fails_when_the_recording_has_no_gap(self):
        p = judge("listen", SENT, received((0, 999)), "0-999")
        self.assertEqual(p.returncode, 1, p.stdout)

    def test_a_short_outage_does_not_count(self):
        p = judge("listen", SENT, received((0, 999)), "0-399,420-999", "--min-outage", "5")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("2.0 s of feed", p.stdout)

    def test_another_run_is_refused(self):
        p = judge("listen", SENT, {"run": "ff" * 8, "ranges": [[0, 999]]}, "0-999")
        self.assertEqual(p.returncode, 2)


class Recorded(unittest.TestCase):
    def test_udp_datagrams_of_the_feed_are_counted_per_port_with_their_ranges(self):
        run, other = os.urandom(8), os.urandom(8)
        frames = [udp_frame(feed.payload(run, i, 0)) for i in range(3)]
        frames += [udp_frame(feed.payload(run, 7, 0), v6=True), udp_frame(feed.payload(run, 8, 0), vlan=True),
                   udp_frame(feed.payload(other, 9, 0)), udp_frame(b"not the feed at all, just bytes")]
        with tempfile.TemporaryDirectory() as d:
            pcap(Path(d) / "eth0.pcap0", frames)
            with open(COUNT) as script:
                p = subprocess.run([sys.executable, "-", run.hex(), "eth0", "eth1"], stdin=script,
                                   capture_output=True, text=True, env={**os.environ, "TAP_COUNT_ROOT": d})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("port eth0: 5 frames of run", p.stdout)
        self.assertIn("port eth0 seqs: 0-2,7-8", p.stdout)
        self.assertIn("port eth1 seqs: none", p.stdout)


if __name__ == "__main__":
    unittest.main()
