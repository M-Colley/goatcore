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


# A docker stand-in: `docker logs` prints $DOCKER_LOGS, or fails when it is
# unset; every other docker call fails, as on a host without the relay.
DOCKER = """#!/bin/sh
if [ "$1" = logs ] && [ -n "${DOCKER_LOGS:-}" ]; then
  printf '%s\\n' "$DOCKER_LOGS"; exit 0
fi
echo "docker: cannot connect" >&2; exit 1
"""

REJECT_LINES = "\n".join([
    "ws: handshake failed for 198.51.100.7:51234: validator rejected: parse error: invalid auth signature; closing silently",
    "ws: handshake failed for 198.51.100.8:40000: validator rejected: parse error: unbound auth token rejected; closing silently",
    'ws: handshake failed for 198.51.100.9:2223: expected binary frame as handshake, got Text("for 192.0.2.201:1 for 192.0.2.202:1"); closing silently',
])

NEW_REASONS = ("bad_signature", "bad_token", "malformed_frame", "ws_upgrade_failed",
               "tls_closed_early", "tls_failed", "reject_sources")


class FirstRun(unittest.TestCase):
    def run_publisher(self, script, env, docker=False):
        with tempfile.TemporaryDirectory() as tmp:
            shim = Path(tmp, "bin")
            shim.mkdir()
            (shim / "curl").write_text(CURL)
            (shim / "curl").chmod(0o755)
            if docker:
                (shim / "docker").write_text(DOCKER)
                (shim / "docker").chmod(0o755)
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

    RELAY_ENV = {"RELAY_NAME": "relay-a",
                 "RELAY_METRICS_INGEST_URL": "http://ingest.example.test:443/relay-metrics-ingest"}

    def test_metrics_publish_counts_real_reject_lines(self):
        doc = self.run_publisher(HERE.parent / "metrics-publish.sh",
                                 dict(self.RELAY_ENV, DOCKER_LOGS=REJECT_LINES), docker=True)
        ar = doc["deep"]["auth_reject"]
        self.assertEqual(ar["bad_signature"], 1)   # the relay's "parse error: " prefix
        self.assertEqual(ar["bad_token"], 1)
        self.assertEqual(ar["malformed_frame"], 1)
        # The listener's address on each line, not the ones in the client's frame.
        self.assertEqual(ar["reject_sources"], 3)
        self.assertIsInstance(ar["measured_at"], int)

    def test_metrics_publish_drops_only_lines_whose_source_is_a_probe(self):
        logs = "\n".join([
            "ws: WS upgrade failed for 192.0.2.50:6000: WebSocket protocol error: Handshake not finished",
            "ws: WS upgrade failed for 192.0.2.50:6001: WebSocket protocol error: Handshake not finished",
            'ws: handshake failed for 198.51.100.78:5001: expected binary frame as handshake, got Text("for 192.0.2.50:1"); closing silently',
        ])
        doc = self.run_publisher(HERE.parent / "metrics-publish.sh",
                                 dict(self.RELAY_ENV, DOCKER_LOGS=logs, RELAY_PROBE_SOURCES="192.0.2.50"),
                                 docker=True)
        ar = doc["deep"]["auth_reject"]
        self.assertEqual(ar["tls_closed_early"], 0)
        self.assertEqual(ar["malformed_frame"], 1)
        self.assertEqual(ar["reject_sources"], 1)

    def test_metrics_publish_tls_closed_early_null_without_probe_sources(self):
        logs = "ws: WS upgrade failed for 192.0.2.50:6000: WebSocket protocol error: Handshake not finished"
        for sources in ("", " , "):
            doc = self.run_publisher(HERE.parent / "metrics-publish.sh",
                                     dict(self.RELAY_ENV, DOCKER_LOGS=logs, RELAY_PROBE_SOURCES=sources),
                                     docker=True)
            ar = doc["deep"]["auth_reject"]
            self.assertIsNone(ar["tls_closed_early"], repr(sources))
            self.assertEqual(ar["reject_sources"], 1)

    def test_metrics_publish_failed_log_read_publishes_no_zero(self):
        doc = self.run_publisher(HERE.parent / "metrics-publish.sh", self.RELAY_ENV, docker=True)
        ar = doc["deep"]["auth_reject"]
        for reason in NEW_REASONS:
            self.assertIsNone(ar[reason], reason)

    def test_host_net_publish(self):
        doc = self.run_publisher(HERE / "host-net-publish.sh", {
            "HOSTNET_NAME": "host-a", "HOSTNET_GOATNET": "site",
            "HOSTNET_INGEST_URLS": "http://127.0.0.1:443/host-net-ingest"})
        self.assertIsInstance(doc["host_net"]["history"], list)


if __name__ == "__main__":
    unittest.main()
