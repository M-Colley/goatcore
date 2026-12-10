#!/usr/bin/env python3
"""ops/e2e/vm/two-goatnets.sh and founder.sh's FOUNDER_NET and FOUNDER_BOX_WIRE.

two-goatnets.sh runs founder.sh twice, one goatnet each, on separate ports and LAN
segments, with one wire between the two boxes whose ports mirror each other. A stand-in
founder records what each run was given, so the arithmetic is checked without VMs.
founder.sh refuses a goatnet name or a wire it cannot use before it touches anything."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TWO = ROOT / "ops/e2e/vm/two-goatnets.sh"
FOUNDER = ROOT / "ops/e2e/vm" / ("found" + "er.sh")

STUB = """#!/usr/bin/env bash
# stand-in founder: records its settings, prints the kept line, exits as told
args="$*"; rec=""; while [ $# -gt 0 ]; do [ "$1" = --record ] && rec="$2"; shift; done
mkdir -p "$rec"
printf '%s\n' "$args" > "$rec/args"
printf 'net=%s ssh=%s seg=%s wire=%s\\n' "$FOUNDER_NET" "$FOUNDER_SSH_PORT" "$FOUNDER_SEGMENT_PORT" "$FOUNDER_BOX_WIRE" > "$rec/settings"
echo "kept: ssh -p $FOUNDER_SSH_PORT lab@127.0.0.1 (pids 999990 999991)"
[ "$FOUNDER_NET" != "${STUB_FAIL:-}" ]
"""


class TwoGoatnets(unittest.TestCase):
    def run_two(self, *extra, fail=""):
        d = Path(self.tmpdir())
        work = d / "work"; work.mkdir()
        for f in ("laptop-key", "laptop-key.pub", "laptop-admin.pub", "laptop-commit"):
            (work / f).write_text("x\n")
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", str(work / "laptop.qcow2"), "1M"], check=True)
        image = d / "goatlite.qcow2"; image.write_text("image")
        stub = d / "founder-stub.sh"; stub.write_text(STUB); stub.chmod(0o755)
        env = dict(os.environ, FOUNDER_SH=str(stub), STUB_FAIL=fail)
        p = subprocess.run(["bash", str(TWO), "--work", str(work), "--image", str(image),
                            "--record", str(d / "record"), *extra],
                           capture_output=True, text=True, env=env, timeout=60)
        return p, d / "record"

    def tmpdir(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        return t.name

    def settings(self, record, name):
        return dict(kv.split("=", 1) for kv in
                    (record / name / "settings").read_text().replace(" 192", "_192").split())

    def test_each_goatnet_has_its_own_ports_and_the_wire_ends_mirror(self):
        if not shutil.which("qemu-img"):
            self.skipTest("qemu-img is not installed")
        p, record = self.run_two("--port-base", "2460", "--keep", fail="pasture")
        a, b = self.settings(record, "zagros"), self.settings(record, "pasture")
        self.assertEqual((a["ssh"], a["seg"]), ("2461", "24601"))
        self.assertEqual((b["ssh"], b["seg"]), ("2462", "24602"))
        self.assertEqual(a["wire"], "24620:24621_192.0.2.1/24")
        self.assertEqual(b["wire"], "24621:24620_192.0.2.2/24")
        # each goatnet's node is the first core of a joined site: a second core at the
        # founder's own site is refused (GB-440)
        for n in ("zagros", "pasture"):
            self.assertIn("--phase-11-stand-in --joiner-site beta --keep", (record / n / "args").read_text())
        # one founder failed: no wire check, the run fails, and the record says so
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("FAIL founder pasture (exit 1)", p.stdout)
        self.assertFalse((record / "wire-zagros.log").exists())
        result = json.loads((record / "result.json").read_text())
        self.assertFalse(result["passed"])
        self.assertEqual([g["founder_exit"] for g in result["goatnets"]], [0, 1])
        self.assertIn("not two standing goatnets", result["fallback"])
        self.assertIn("pasture: ssh -i", (record / "kept.txt").read_text())

    def test_names_must_be_two_different_goatnet_names(self):
        for names in ("zagros,zagros", "Zagros,pasture", "zagros"):
            p = subprocess.run(["bash", str(TWO), "--work", "/nonexistent", "--image", "/x", "--record", "/x",
                                "--names", names], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 2)


class FounderSettings(unittest.TestCase):
    def founder(self, **env):
        return subprocess.run(["bash", str(FOUNDER)], capture_output=True, text=True, timeout=30,
                              env=dict(os.environ, **env))

    def test_a_bad_goatnet_name_is_refused_first(self):
        p = self.founder(FOUNDER_NET="Pasture")
        self.assertEqual(p.returncode, 2)
        self.assertIn("FOUNDER_NET is lowercase letters and digits", p.stderr)

    def test_a_bad_wire_is_refused_first(self):
        p = self.founder(FOUNDER_BOX_WIRE="24620 192.0.2.1")
        self.assertEqual(p.returncode, 2)
        self.assertIn("FOUNDER_BOX_WIRE is", p.stderr)

    def test_the_two_ends_of_a_wire_have_different_macs(self):
        text = FOUNDER.read_text()
        line = next((l for l in text.splitlines() if "WIRE_MAC=" in l and "WIRE_HOST=" in l), None)
        self.assertIsNotNone(line, "founder.sh derives the wire NIC's MAC from its address")
        macs = [subprocess.run(["bash", "-c", line.split("   # ")[0] + '; printf %s "$WIRE_MAC"'],
                               env=dict(os.environ, WIRE_ADDR=addr), capture_output=True, text=True).stdout
                for addr in ("192.0.2.1/24", "192.0.2.2/24")]
        self.assertEqual(macs, ["52:54:00:01:00:01", "52:54:00:01:00:02"])  # opsec-allow: synthetic QEMU MACs of the test VMs
        # the NIC and the box's netplan match on that MAC
        self.assertIn('netdev=wire,mac=$WIRE_MAC"', text)
        self.assertIn('set-name: wire0\\n    addresses: [%s]\\n\' "$WIRE_MAC" "$WIRE_ADDR"', text)

    def test_a_phase_11_answer_needs_a_joining_site(self):
        # the node would be a second core at the founder's own site, its streaming
        # standby, which join-node phase 13 refuses (GB-440): refused before any VM
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "laptop.qcow2").write_bytes(b"")
            (Path(d) / "img").write_bytes(b"")
            for answer in ("--phase-11-stand-in", "--phase-11-self"):
                p = subprocess.run(["bash", str(FOUNDER), "--work", d, "--image", f"{d}/img", "--record", f"{d}/rec", answer],
                                   capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertIn("need --joiner-site <site>", p.stderr)
                self.assertFalse((Path(d) / "rec").exists(), "nothing written before the refusal")

    def test_unset_is_the_goatnet_it_always_was(self):
        text = FOUNDER.read_text()
        self.assertIn('NET="${FOUNDER_NET:-zagros}"', text)
        self.assertIn("NODE=$NET-node-2", text)
        p = self.founder()
        self.assertEqual(p.returncode, 2)
        self.assertIn("--work holds laptop.qcow2", p.stderr)


if __name__ == "__main__":
    unittest.main()
