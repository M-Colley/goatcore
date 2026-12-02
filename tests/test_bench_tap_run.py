#!/usr/bin/env python3
"""One bench session of gate row J22 (ops/e2e/bench/tap-run.sh), end to end on the loopback:
ssh is a stand-in that runs each command here, the far end counts on 127.0.0.1, and the tap
machine's recording is a pcap written before the run, read by ops/e2e/vm/tap-count.py."""
import importlib.util
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN_SH = ROOT / "ops/e2e/bench/tap-run.sh"
RUN_ID = "a1b2c3d4e5f60718"

spec = importlib.util.spec_from_file_location("tap_feed", ROOT / "ops/e2e/bench/tap-feed.py")
feed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feed)

# ssh <host> <command>: runs the command here, without sudo.
SSH_STAND_IN = """#!/usr/bin/env bash
shift
cmd="$*"
cmd="${cmd//sudo /}"
exec bash -c "$cmd"
"""


def udp_frame(payload):
    udp = struct.pack(">HHHH", 40000, 40001, 8 + len(payload), 0) + payload
    ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 0, 0, 64, 17, 0,
                     bytes([192, 0, 2, 1]), bytes([192, 0, 2, 2]))
    return bytes.fromhex("020000000002020000000001") + struct.pack(">H", 0x0800) + ip + udp


def pcap(path, seqs):
    run = bytes.fromhex(RUN_ID)
    with open(path, "wb") as f:
        f.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1))
        for s in seqs:
            fr = udp_frame(feed.payload(run, s, 0))
            f.write(struct.pack("<IIII", 0, 0, len(fr), len(fr)) + fr)


@unittest.skipUnless(shutil.which("bash"), "bash")
class TapRun(unittest.TestCase):
    def session(self, mode, recorded_seqs, record_name="record", extra=()):
        d = Path(self.tmp.name)
        ssh = d / "ssh"
        ssh.write_text(SSH_STAND_IN)
        ssh.chmod(0o755)
        rec_root = d / "goatrope"
        rec_root.mkdir(exist_ok=True)
        pcap(rec_root / "eth0.pcap0", recorded_seqs)
        port = 46000 + os.getpid() % 1000
        env = {**os.environ, "TAP_RUN_SSH": str(ssh), "TAP_RUN_ID": RUN_ID, "TAP_RUN_MARGIN": "2",
               "TAP_COUNT_ROOT": str(rec_root), "TMPDIR": str(d)}
        return subprocess.run(["bash", str(RUN_SH), "--mode", mode, "--tap", "tap@192.0.2.10",
                               "--far", "far@192.0.2.20", "--to", f"127.0.0.1:{port}",
                               "--record", str(d / record_name), "--minutes", "0.1", "--rate", "50",
                               "--min-outage", "1", *extra],
                              input="\n\n", capture_output=True, text=True, env=env, timeout=120)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_listen_session_passes_when_the_far_end_lost_none_and_the_recording_has_the_gap(self):
        p = self.session("listen", list(range(0, 100)) + list(range(200, 300)))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("POWER CYCLE NOW", p.stdout)
        self.assertIn("RESTORE", p.stdout)
        self.assertIn("far end lost no datagram while the machine was off (0 lost)", p.stdout)
        self.assertIn("tap-run: listen PASS", p.stdout)
        rec = Path(self.tmp.name) / "record"
        for f in ("sent.json", "received.json", "recorded.txt", "outage.txt", "judge.txt"):
            self.assertTrue((rec / f).is_file(), f)
        self.assertIn("power off ", (rec / "outage.txt").read_text())
        self.assertIn("port eth0 seqs: 0-99,200-299", (rec / "recorded.txt").read_text())

    def test_an_inline_session_with_no_outage_at_the_far_end_fails(self):
        p = self.session("inline", range(300))
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("far end: no gap", p.stdout)
        self.assertIn("tap-run: inline FAIL", p.stdout)

    def test_a_record_that_is_not_empty_is_refused(self):
        rec = Path(self.tmp.name) / "used"
        rec.mkdir()
        (rec / "judge.txt").write_text("PASS\n")
        p = self.session("listen", range(300), record_name="used")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("is not empty", p.stderr)

    def test_a_port_name_that_is_not_a_word_is_refused(self):
        p = self.session("listen", range(300), extra=("--ports", "eth0;reboot"))
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
