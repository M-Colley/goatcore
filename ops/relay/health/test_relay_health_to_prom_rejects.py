"""relay-health-to-prom.py writes the relay handshake-reject reasons and the
distinct-source count (docs/design/intrusion-and-probing-observability.md E8),
and writes no sample for a reason an older publisher did not send."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
BRIDGE = HERE / "relay-health-to-prom.py"


def render(doc):
    out = subprocess.run([sys.executable, str(BRIDGE)], input=json.dumps(doc),
                         capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


GENERATED = 1797000000


def relay(auth_reject):
    return {"generated": GENERATED, "deep": 1, "relays": [
        {"name": "relay-a", "region": "r1", "goatnet": "zagros",
         "deep": {"auth_reject": auth_reject}}]}


FULL = {"expired_token": 1, "ws_upgrade_timeout": 0, "ws_handoff_eof": 0,
        "bad_signature": 40, "bad_token": 0, "malformed_frame": 0,
        "ws_upgrade_failed": 0, "tls_failed": 0, "tls_closed_early": 0, "reject_sources": 12,
        "window_min": 5, "top_offenders": []}


class RejectReasons(unittest.TestCase):
    def test_new_reasons_and_sources_are_written(self):
        lines = render(relay({
            "expired_token": 1, "ws_upgrade_timeout": 0, "ws_handoff_eof": 2,
            "bad_signature": 40, "bad_token": 3, "malformed_frame": 5,
            "ws_upgrade_failed": 7, "tls_failed": 9, "tls_closed_early": 20, "reject_sources": 12,
            "window_min": 5, "top_offenders": []}))
        for reason, value in [("bad_signature", "40"), ("bad_token", "3"),
                              ("malformed_frame", "5"), ("ws_upgrade_failed", "7"),
                              ("tls_failed", "9"), ("tls_closed_early", "20"),
                              ("expired_token", "1")]:
            self.assertIn(f'goat_relay_auth_reject_5m{{relay="relay-a",reason="{reason}"}} {value}', lines)
        self.assertIn('goat_relay_reject_sources_5m{relay="relay-a"} 12', lines)

    def test_older_publisher_writes_no_false_zero(self):
        lines = render(relay({"expired_token": 0, "ws_upgrade_timeout": 0,
                              "ws_handoff_eof": 0, "window_min": 5, "top_offenders": []}))
        joined = "\n".join(lines)
        self.assertIn('reason="expired_token"', joined)
        self.assertNotIn('reason="bad_signature"', joined)
        self.assertNotIn("goat_relay_reject_sources_5m{", joined)


class MeasuredAt(unittest.TestCase):
    def test_counts_measured_within_the_window_are_written(self):
        joined = "\n".join(render(relay(dict(FULL, measured_at=GENERATED - 20))))
        self.assertIn('goat_relay_auth_reject_5m{relay="relay-a",reason="bad_signature"} 40', joined)
        self.assertIn('goat_relay_reject_sources_5m{relay="relay-a"} 12', joined)

    def test_counts_older_than_their_window_write_no_sample(self):
        joined = "\n".join(render(relay(dict(FULL, measured_at=GENERATED - 301))))
        self.assertNotIn("goat_relay_auth_reject_5m{", joined)
        self.assertNotIn("goat_relay_reject_sources_5m{", joined)

    def test_a_publisher_without_measured_at_is_written(self):
        joined = "\n".join(render(relay(FULL)))
        self.assertIn('goat_relay_reject_sources_5m{relay="relay-a"} 12', joined)


if __name__ == "__main__":
    unittest.main()
