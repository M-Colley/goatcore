#!/usr/bin/env python3
"""The sensor at the far end of a scapegoat machine's wired link (ops/e2e/vm/types/scapegoat.sh).

`tap-farend.py BASE sensor` stands in for a sensor that sends nothing until a C2 system
speaks to it first, on the open toy protocol scapegoat's release carries. Here this test
plays QEMU's side of the hub (the machine's interface): it asks for the sensor's
hardware address, stays quiet a while, then sends one toy keepalive, and holds the
sensor to what such a sensor does: it answers ARP, sends no toy message before the
keepalive, then answers at the keepalive's sender with keepalives and data, and its
report counts both directions. The vm-types workflow runs the type on amd64 and arm64."""
import json
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAREND = ROOT / "ops/e2e/vm/tap-farend.py"
TYPE = ROOT / "ops/e2e/vm/types/scapegoat.sh"
WORKFLOW = ROOT / ".github/workflows/vm-types.yml"

MACHINE_MAC = bytes.fromhex("525400123456")
MACHINE_IP = bytes([198, 51, 100, 1])
SENSOR_IP = bytes([198, 51, 100, 2])
PORT = 47001


def free_base():
    for base in range(52000, 60000, 100):
        try:
            ss = []
            for p in (base + 10, base + 11):
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.bind(("127.0.0.1", p))
                ss.append(s)
        except OSError:
            continue
        for s in ss:
            s.close()
        return base
    raise RuntimeError("no free loopback ports")


def with_sum(body):
    return body + bytes([sum(body) % 256])


def toy_keepalive(tx, action=0):
    return with_sum(b"KA" + bytes([10]) + struct.pack(">HHBB", tx, 0, action, 0))


def csum(b):
    if len(b) % 2:
        b += b"\0"
    s = sum(struct.unpack(">%dH" % (len(b) // 2), b))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return ~s & 0xFFFF


def machine_udp(payload, sport=47000):
    udp = struct.pack(">HHHH", sport, PORT, 8 + len(payload), 0) + payload
    ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 0, 0x4000, 64, 17, 0, MACHINE_IP, SENSOR_IP)
    ip = ip[:10] + struct.pack(">H", csum(ip)) + ip[12:]
    return b"\xff" * 6 + MACHINE_MAC + b"\x08\x00" + ip + udp


def arp_request():
    body = struct.pack(">HHBBH", 1, 0x0800, 6, 4, 1) + MACHINE_MAC + MACHINE_IP + b"\0" * 6 + SENSOR_IP
    return b"\xff" * 6 + MACHINE_MAC + b"\x08\x06" + body


def toy_messages(frame):
    """The toy messages in an IPv4 UDP frame from the sensor to the machine, else None."""
    if frame[12:14] != b"\x08\x00" or frame[23] != 17 or frame[26:30] != SENSOR_IP or frame[30:34] != MACHINE_IP:
        return None
    ihl = (frame[14] & 0x0F) * 4
    sport, dport, length = struct.unpack(">HHH", frame[14 + ihl:20 + ihl])
    data = frame[22 + ihl:14 + ihl + length]
    out, o = [], 0
    while o + 4 <= len(data) and data[o + 2] >= 4:
        out.append((data[o:o + 2], dport, frame[0:6]))
        o += data[o + 2]
    return out


class Sensor(unittest.TestCase):
    def setUp(self):
        self.base = free_base()
        # This test is QEMU's port of hub 1 (end a's peer): what it sends reaches the sensor.
        self.hub = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.hub.bind(("127.0.0.1", self.base + 10))
        self.hub.settimeout(0.2)
        self.tmp = tempfile.TemporaryDirectory()
        self.report = Path(self.tmp.name) / "sensor.json"
        self.proc = subprocess.Popen(
            [sys.executable, str(FAREND), str(self.base), "sensor", "--from", "1a", "--port", str(PORT),
             "--seconds", "6", "--interval", "0.5", "--data-every", "0.5", "--report", str(self.report)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(0.5)

    def tearDown(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.communicate()
        self.hub.close()
        self.tmp.cleanup()

    def frames(self, seconds):
        got, until = [], time.time() + seconds
        while time.time() < until:
            try:
                got.append(self.hub.recvfrom(2048)[0])
            except socket.timeout:
                pass
        return got

    def send(self, frame):
        self.hub.sendto(frame, ("127.0.0.1", self.base + 11))

    def test_silent_until_spoken_to_then_answers_the_speaker(self):
        self.send(arp_request())
        before = self.frames(1.5)
        arp = [f for f in before if f[12:14] == b"\x08\x06"]
        self.assertTrue(arp, "the sensor answers ARP for its address")
        self.assertEqual(arp[0][0:6], MACHINE_MAC)
        self.assertEqual(arp[0][28:32], SENSOR_IP, "the ARP reply names the sensor's address")
        toy_before = [m for f in before for m in (toy_messages(f) or [])]
        self.assertEqual(toy_before, [], "the sensor sends no toy message before it is spoken to")

        self.send(machine_udp(toy_keepalive(1)))
        after = [m for f in self.frames(2.0) for m in (toy_messages(f) or [])]
        tags = {m[0] for m in after}
        self.assertIn(b"KA", tags, "after a keepalive the sensor sends keepalives")
        self.assertIn(b"DT", tags, "and data")
        self.assertTrue(all(m[1] == 47000 and m[2] == MACHINE_MAC for m in after),
                        "it answers at the keepalive's sender")

        out, _ = self.proc.communicate(timeout=15)
        self.assertEqual(self.proc.returncode, 0, out)
        report = json.loads(self.report.read_text())
        self.assertGreaterEqual(report["keepalives_rx"], 1)
        self.assertGreaterEqual(report["keepalives_tx"], 1)
        self.assertGreaterEqual(report["data_tx"], 1)
        self.assertEqual(report["spoken_to_by"], "198.51.100.1:47000")

    def test_stopped_it_still_reports_what_it_saw(self):
        self.send(machine_udp(toy_keepalive(1)))
        self.frames(1.0)
        self.proc.terminate()
        out, _ = self.proc.communicate(timeout=15)
        self.assertEqual(self.proc.returncode, 0, out)
        report = json.loads(self.report.read_text())
        self.assertEqual(report["spoken_to_by"], "198.51.100.1:47000")
        self.assertGreaterEqual(report["keepalives_tx"], 1)

    def test_never_spoken_to_is_a_failure_and_sends_nothing(self):
        frames = self.frames(2.0)
        self.assertEqual([m for f in frames for m in (toy_messages(f) or [])], [])
        out, _ = self.proc.communicate(timeout=15)
        self.assertNotEqual(self.proc.returncode, 0, out)
        report = json.loads(self.report.read_text())
        self.assertEqual(report["keepalives_rx"], 0)
        self.assertIsNone(report["spoken_to_by"])


def scenario(*names, host=""):
    """The values the type's file sets, as run.sh sources it (on amd64; RUN_HOST=host)."""
    script = 'VM_ARCH=amd64; NODE=vm-node-1; SITE=zagros; RUN_HOST="$3"; HERE="$1"; . "$1/vm.sh"; . "$2"; ' + \
        "; ".join('printf "%%s\\0" "$%s"' % n for n in names)
    out = subprocess.run(["bash", "-c", script, "-", str(FAREND.parent), str(TYPE), host],
                         capture_output=True, text=True, check=True).stdout
    return out.split("\0")[:len(names)]


class Declaration(unittest.TestCase):
    def test_the_machine_declares_its_session_to_the_far_end_sensor(self):
        import tomllib
        import yaml
        host_vars, port = scenario("HOST_VARS", "SG_SENSOR_PORT")
        toml = yaml.safe_load(host_vars)["scapegoat_toml"]
        s = tomllib.loads(toml)["sessions"]["sensor"]
        self.assertTrue(s["enabled"])
        self.assertEqual(s["protocol"], "toy")
        self.assertEqual(s["local"].split(":")[0], socket.inet_ntoa(MACHINE_IP))
        self.assertEqual(s["peer"], "%s:%s" % (socket.inet_ntoa(SENSOR_IP), port))
        self.assertTrue(s["forward"] and all(f.startswith("127.0.0.1:") for f in s["forward"]))

    def test_on_a_real_host_the_session_is_on_its_loopback(self):
        import tomllib
        import yaml
        host_vars, port = scenario("HOST_VARS", "SG_SENSOR_PORT", host="ubuntu@192.0.2.40")
        hv = yaml.safe_load(host_vars)
        self.assertEqual(hv["platform_family"], "host-class")
        s = tomllib.loads(hv["scapegoat_toml"])["sessions"]["sensor"]
        self.assertEqual(s["local"].split(":")[0], "127.0.0.1")
        self.assertEqual(s["peer"], "127.0.0.1:%s" % port)
        self.assertIn("scapegoat sim toy --bind 127.0.0.1:", TYPE.read_text())

    def test_the_scenario_parses_and_is_clean(self):
        subprocess.run(["bash", "-n", str(TYPE)], check=True)
        subprocess.run(["shellcheck", "-x", str(TYPE)], check=True)


class Workflow(unittest.TestCase):
    def test_the_type_runs_in_the_vm_types_workflow_on_amd64_and_arm64(self):
        import yaml
        self.assertTrue(TYPE.is_file(), TYPE)
        jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
        for job in ("amd64", "arm64"):
            self.assertIn("scapegoat", jobs[job]["strategy"]["matrix"]["type"], job)
            runs = [st.get("run", "") for st in jobs[job]["steps"]]
            self.assertTrue(any("ops/e2e/vm/run.sh \"${{ matrix.type }}\"" in r for r in runs), job)

if __name__ == "__main__":
    unittest.main()
