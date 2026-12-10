#!/usr/bin/env python3
"""The relay and site-host publishers send valid JSON on their first run.

Each publisher keeps a rate history ring under STATE_DIR. On the first run
there is no ring yet; the history field must still be a JSON array. Runs
metrics-publish.sh and host-net-publish.sh with an empty STATE_DIR and a curl
stand-in that keeps the posted body and answers 204."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CURL = """#!/bin/sh
case "$*" in
  *-ingest*)
    while [ $# -gt 0 ]; do
      [ "$1" = --data-binary ] && printf '%s' "$2" > "$PAYLOAD"
      shift
    done
    printf 204 ;;
  *) exit 7 ;;
esac
"""


class FirstRun(unittest.TestCase):
    def run_publisher(self, script, env):
        with tempfile.TemporaryDirectory() as tmp:
            shim = Path(tmp, "bin")
            shim.mkdir()
            (shim / "curl").write_text(CURL)
            (shim / "curl").chmod(0o755)
            payload = Path(tmp, "payload")
            full = dict(os.environ, PATH=f"{shim}:{os.environ['PATH']}", PAYLOAD=str(payload),
                        STATE_DIR=str(Path(tmp, "state")), RELAY_METRICS_BEARER_TOKEN="t", **env)
            subprocess.run(["bash", str(script)], env=full, capture_output=True, timeout=120)
            self.assertTrue(payload.exists(), f"{script.name} posted nothing")
            return json.loads(payload.read_text())

    def test_metrics_publish(self):
        doc = self.run_publisher(HERE.parent / "metrics-publish.sh", {
            "RELAY_NAME": "relay-a",
            "RELAY_METRICS_INGEST_URL": "http://ingest.example.test:443/relay-metrics-ingest"})
        self.assertIsInstance(doc["deep"]["history"], list)

    def test_host_net_publish(self):
        doc = self.run_publisher(HERE / "host-net-publish.sh", {
            "HOSTNET_NAME": "host-a", "HOSTNET_GOATNET": "site",
            "HOSTNET_INGEST_URLS": "http://127.0.0.1:443/host-net-ingest"})
        self.assertIsInstance(doc["host_net"]["history"], list)


if __name__ == "__main__":
    unittest.main()
