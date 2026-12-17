#!/usr/bin/env python3
"""rosenpass_revoke_and_reinvite.py selects the peers that run Rosenpass.

--apply deletes every selected peer, so a peer that only has extra DNS labels
must not be selected. The script's own main() runs here as a dry run, with the
API, the containers and the database replaced by fixtures.
"""
import contextlib
import importlib.util
import io
from pathlib import Path
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "ops/scripts/rosenpass_revoke_and_reinvite.py"


def peer(who, **fields):
    name = f"peer-{who}-site-a-2026-01-02-laptop"
    return {"id": who, "name": name, "connected": True, "groups": [], "extra_dns_labels": [], **fields}


class RosenpassSelection(unittest.TestCase):
    def dry_run(self, peers, db_names=()):
        spec = importlib.util.spec_from_file_location("rosenpass_revoke_and_reinvite", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        with mock.patch.dict("os.environ", {"GOATNET": "site-a", "NB_API": "https://netbird.site-a.example"}), \
             mock.patch("sys.argv", [str(SCRIPT)]):
            spec.loader.exec_module(mod)
        calls = []

        def api(path, method="GET", body=None, token=""):
            calls.append((method, path))
            return peers if path == "/api/peers" else []

        def sh(*args):
            return "\n".join(db_names) if any("RosenpassEnabled" in a for a in args) else ""

        out = io.StringIO()
        with mock.patch.multiple(
                mod, api=api, sh=sh, notify=mock.Mock(side_effect=AssertionError("a dry run sent mail")),
                container_env=lambda name, key: "false" if key == "NOTIFY_ROSENPASS" else "synthetic",
                enrolling_key_by_peer_name=lambda: {}, handle_email_map=lambda: {},
                kratos_identities=lambda: {}), contextlib.redirect_stdout(out):
            self.assertEqual(mod.main(), 0)
        self.assertEqual({m for m, _ in calls}, {"GET"})
        return out.getvalue()

    def test_extra_dns_labels_alone_select_nobody(self):
        out = self.dry_run([peer("labels", extra_dns_labels=["printer"]), peer("plain")])
        self.assertIn("No peer reports Rosenpass enabled", out)
        self.assertNotIn("peer-labels-", out)

    def test_only_the_rosenpass_peers_are_listed_each_with_its_state(self):
        out = self.dry_run([
            peer("labels", extra_dns_labels=["printer"]),
            peer("top", rosenpass_enabled=True),
            peer("meta", meta={"rosenpass_enabled": True}),
            peer("off", rosenpass_enabled=False, meta={"rosenpass_enabled": False}),
        ])
        self.assertIn("2 peer(s) still on Rosenpass", out)
        self.assertRegex(out, r"peer-top-\S+ +rosenpass_enabled=true")
        self.assertRegex(out, r"peer-meta-\S+ +meta\.rosenpass_enabled=true")
        self.assertNotIn("peer-labels-", out)
        self.assertNotIn("peer-off-", out)

    def test_a_labelled_peer_does_not_hide_the_peers_the_database_names(self):
        on = peer("db")
        out = self.dry_run([peer("labels", extra_dns_labels=["printer"]), on], db_names=[on["name"]])
        self.assertIn("1 peer(s) still on Rosenpass", out)
        self.assertRegex(out, r"peer-db-\S+ +RosenpassEnabled=true in the management database")
        self.assertNotIn("peer-labels-", out)


if __name__ == "__main__":
    unittest.main()
