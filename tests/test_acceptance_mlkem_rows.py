#!/usr/bin/env python3
"""The ML-KEM acceptance rows (ADR 1303 decision 5) pass a host whose every
connected peer carries the post-quantum key, and fail one with any classical
tunnel, no connected peer, or the wrong local mode.

Each row's expect_jq runs over `netbird status --json` documents shaped like
NetBird v0.85.0's (client/status/status.go: mlkemEnabled, mlkemStrict,
peers.connected, peers.details[].status and .quantumResistance).
"""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in yaml.safe_load(
    (ROOT / "ops/validation/acceptance-tests.yaml").read_text())["tests"]}


def status(enabled=True, strict=False, peers=(("Connected", True),)):
    details = [{"fqdn": f"p{i}.zagros.example.org", "status": st, "quantumResistance": qr}
               for i, (st, qr) in enumerate(peers)]
    return {"mlkemEnabled": enabled, "mlkemStrict": strict,
            "peers": {"total": len(details),
                      "connected": sum(1 for d in details if d["status"] == "Connected"),
                      "details": details}}


def passes(row_id, doc):
    jq = ROWS[row_id]["params"]["expect_jq"]
    p = subprocess.run(["jq", "-e", jq], input=json.dumps(doc), capture_output=True, text=True)
    return p.returncode == 0


@unittest.skipUnless(shutil.which("jq"), "jq not on PATH")
class MlkemRows(unittest.TestCase):
    def test_rows_are_gated_on_their_settings(self):
        self.assertEqual(ROWS["mlkem-pq-negotiated"]["applies_when"], "pq_mlkem_enabled")
        self.assertEqual(ROWS["mlkem-pq-strict"]["applies_when"], "pq_mlkem_strict")
        for r in ("mlkem-pq-negotiated", "mlkem-pq-strict"):
            self.assertEqual(ROWS[r]["severity"], "gate")
            self.assertEqual(ROWS[r]["params"]["cmd"], "sudo netbird status --json")

    def test_every_connected_peer_with_the_key_passes(self):
        doc = status(peers=(("Connected", True), ("Connected", True), ("Idle", False)))
        self.assertTrue(passes("mlkem-pq-negotiated", doc))
        self.assertTrue(passes("mlkem-pq-strict", dict(doc, mlkemStrict=True)))

    def test_one_classical_tunnel_fails(self):
        doc = status(strict=True, peers=(("Connected", True), ("Connected", False)))
        self.assertFalse(passes("mlkem-pq-negotiated", doc))
        self.assertFalse(passes("mlkem-pq-strict", doc))

    def test_no_connected_peer_proves_nothing(self):
        doc = status(strict=True, peers=(("Idle", False),))
        self.assertFalse(passes("mlkem-pq-negotiated", doc))
        self.assertFalse(passes("mlkem-pq-strict", doc))

    def test_ml_kem_off_locally_fails(self):
        self.assertFalse(passes("mlkem-pq-negotiated", status(enabled=False)))

    def test_strict_row_fails_a_permissive_host(self):
        doc = status(strict=False)
        self.assertTrue(passes("mlkem-pq-negotiated", doc))
        self.assertFalse(passes("mlkem-pq-strict", doc))


if __name__ == "__main__":
    unittest.main()
