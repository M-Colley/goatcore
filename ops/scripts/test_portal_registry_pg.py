#!/usr/bin/env python3
"""Tests for portal_registry_pg.py and the Postgres path of its callers.

No database is needed: subprocess.run is replaced by a fake psql.

Run: python3 ops/scripts/test_portal_registry_pg.py
"""
from __future__ import annotations

import importlib.util
import io
import json
import sys
import unittest
import unittest.mock
from contextlib import redirect_stderr
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import portal_registry_pg as prp  # noqa: E402


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


reap = load("reap_orphans", HERE / "reap-orphans.py")
sync = load("sync_slot_anchors", HERE / "sync-slot-anchors.py")
backfill = load("slot_identity_backfill",
                HERE.parent / "goat-id-console" / "scripts" / "slot-identity-backfill.py")


def fake_psql(rows=None, rc=0, stdout=None):
    calls = []

    def run(argv, input=None, **kw):
        calls.append((argv, input))
        out = stdout if stdout is not None else json.dumps(rows or [])
        return unittest.mock.Mock(returncode=rc, stdout=out, stderr="" if rc == 0 else "boom")
    return calls, run


class TestQuery(unittest.TestCase):
    def test_read_only_session_and_bound_parameters(self):
        calls, run = fake_psql([{"slot_id": "a", "n": None}])
        with unittest.mock.patch.object(prp.subprocess, "run", side_effect=run):
            rows = prp.query("SELECT slot_id FROM slots WHERE slot_id = :'s'", {"s": "x'; DROP"})
        self.assertEqual(rows, [{"slot_id": "a", "n": None}])
        argv, stmt = calls[0]
        self.assertEqual(argv[:3], ["docker", "exec", "-i"])
        self.assertIn("PGOPTIONS=-c default_transaction_read_only=on", argv)
        self.assertEqual(argv[argv.index("-U") + 1], "portal")
        self.assertEqual(argv[argv.index("-d") + 1], "portal_registry")
        self.assertIn("s=x'; DROP", argv)
        self.assertNotIn("DROP", stmt)
        self.assertTrue(stmt.startswith("SELECT coalesce(json_agg(t)"))

    def test_old_layout_argv_unchanged(self):
        # admin_stores_shared_database false: the registry is its own database,
        # tables in public; the command is the one it always was.
        calls, run = fake_psql([])
        with unittest.mock.patch.object(prp.subprocess, "run", side_effect=run):
            prp.query("SELECT 1 AS x")
            prp.query("SELECT 1 AS x", schema="public")
        want = ["docker", "exec", "-i", "-e", "PGOPTIONS=-c default_transaction_read_only=on",
                "postgres-a", "psql", "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1",
                "-U", "portal", "-d", "portal_registry"]
        self.assertEqual(calls[0][0], want)
        self.assertEqual(calls[1][0], want)

    def test_shared_database_reads_the_store_schema(self):
        # admin_stores_shared_database true: goat_admin, the registry's tables in
        # schema portal_registry, found through the session's search_path.
        calls, run = fake_psql([])
        with unittest.mock.patch.object(prp.subprocess, "run", side_effect=run):
            prp.query("SELECT 1 AS x", db="goat_admin", schema="portal_registry")
        argv, _ = calls[0]
        self.assertEqual(argv[argv.index("-d") + 1], "goat_admin")
        self.assertIn("PGOPTIONS=-c default_transaction_read_only=on -c search_path=portal_registry", argv)

    def test_schema_must_be_a_plain_name(self):
        for bad in ("Portal", "portal_registry,public", "x; drop", ""):
            with self.assertRaises(prp.RegistryUnreadable, msg=bad):
                prp.query("SELECT 1 AS x", db="goat_admin", schema=bad)

    def test_arguments_carry_the_schema(self):
        import argparse
        ap = argparse.ArgumentParser()
        prp.add_arguments(ap, "--db")
        self.assertEqual((prp.kwargs(ap.parse_args([]))["db"], prp.kwargs(ap.parse_args([]))["schema"]),
                         ("portal_registry", "public"))
        a = ap.parse_args(["--pg-db", "goat_admin", "--pg-schema", "portal_registry"])
        self.assertEqual((prp.kwargs(a)["db"], prp.kwargs(a)["schema"]), ("goat_admin", "portal_registry"))


class TestLocation(unittest.TestCase):
    """Where a goatnet's registry is, from its group_vars over the store role's
    defaults: the old database while admin_stores_shared_database is false,
    goat_admin and the registry's schema while it is true (ADR 1296)."""

    DEFAULTS = ("portal_db_name: portal_registry\nadmin_stores_shared_database: false\n"
                "admin_stores_database: goat_admin\nportal_db_schema: portal_registry\n"
                "portal_db_database: \"{{ admin_stores_database if x else portal_db_name }}\"\n")

    def setUp(self):
        import tempfile
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.repo = Path(self.t.name)
        d = self.repo / "ops/ansible/roles/goat-zenoh-portal-store/defaults"
        d.mkdir(parents=True)
        (d / "main.yml").write_text(self.DEFAULTS)
        (self.repo / "ops/ansible/group_vars/zagros_hosts").mkdir(parents=True)

    def gv(self, name, text):
        (self.repo / "ops/ansible/group_vars/zagros_hosts" / name).write_text(text)

    def test_flag_off_is_the_old_database(self):
        self.assertEqual(prp.location("zagros_hosts", self.repo), ("portal_registry", "public"))
        self.gv("portal.yml", "portal_db_name: registry_x\n")
        self.assertEqual(prp.location("zagros_hosts", self.repo), ("registry_x", "public"))

    def test_flag_on_is_goat_admin_and_the_schema(self):
        self.gv("a.yml", "admin_stores_shared_database: true\n")
        self.assertEqual(prp.location("zagros_hosts", self.repo), ("goat_admin", "portal_registry"))
        # Ansible merges a group's files in name order; the last that sets a key wins.
        self.gv("b.yml", "admin_stores_shared_database: false\n")
        self.assertEqual(prp.location("zagros_hosts", self.repo), ("portal_registry", "public"))

    def test_a_group_without_files_takes_the_role_defaults(self):
        self.assertEqual(prp.location("other_hosts", self.repo), ("portal_registry", "public"))

    def test_kwargs_fill_from_the_goatnet_unless_given(self):
        import argparse
        self.gv("a.yml", "admin_stores_shared_database: true\n")
        ap = argparse.ArgumentParser()
        prp.add_arguments(ap, "--db")
        k = prp.kwargs(ap.parse_args([]), group="zagros_hosts", repo=self.repo)
        self.assertEqual((k["db"], k["schema"]), ("goat_admin", "portal_registry"))
        k = prp.kwargs(ap.parse_args(["--pg-db", "x", "--pg-schema", "y"]), group="zagros_hosts", repo=self.repo)
        self.assertEqual((k["db"], k["schema"]), ("x", "y"))

    def test_this_repository_s_store_role_carries_the_names(self):
        # The defaults read here are goat-zenoh-portal-store's own, as plain values.
        db, schema = prp.location("no_such_group_hosts")
        self.assertEqual((db, schema), ("portal_registry", "public"))
        d = prp.store_defaults()
        for key in ("admin_stores_database", "portal_db_schema"):
            self.assertRegex(str(d.get(key)), r"^[a-z_][a-z0-9_]*$", key)
        self.assertIs(d.get("admin_stores_shared_database"), False)

    def test_ssh_wraps_the_same_command(self):
        calls, run = fake_psql([])
        with unittest.mock.patch.object(prp.subprocess, "run", side_effect=run):
            prp.query("SELECT 1 AS x", ssh="mgmt-host")
        argv, _ = calls[0]
        self.assertEqual(argv[:2], ["ssh", "mgmt-host"])
        self.assertTrue(argv[2].startswith("sudo -n docker exec -i -e "))
        self.assertIn("'PGOPTIONS=-c default_transaction_read_only=on'", argv[2])

    def test_failures_are_unreadable_not_empty(self):
        for kw in ({"rc": 2}, {"stdout": "not json"}, {"stdout": "{}"}):
            _, run = fake_psql(**kw)
            with unittest.mock.patch.object(prp.subprocess, "run", side_effect=run):
                with self.assertRaises(prp.RegistryUnreadable, msg=str(kw)):
                    prp.query("SELECT 1 AS x")
        with unittest.mock.patch.object(prp.subprocess, "run", side_effect=FileNotFoundError("docker")):
            with self.assertRaises(prp.RegistryUnreadable):
                prp.query("SELECT 1 AS x")


class TestCallers(unittest.TestCase):
    def test_reap_orphans_reads_slots(self):
        slots = [{"slot_id": "s1", "assigned_to": "alice", "assigned_at": 1, "cert_minted_at": 2}]
        calls, run = fake_psql(slots)
        with unittest.mock.patch.object(prp.subprocess, "run", side_effect=run):
            self.assertEqual(reap.read_slots_pg({"container": "c", "db": "d", "user": "u", "ssh": ""}), slots)
        self.assertIn("revoked_at IS NULL", calls[0][1])

    def test_sync_slot_anchors_sorted_and_unreadable_is_exit_2(self):
        _, run = fake_psql([{"slot_id": "b"}, {"slot_id": "a"}])
        with unittest.mock.patch.object(prp.subprocess, "run", side_effect=run):
            self.assertEqual(sync.live_anchors_pg({}), ["a", "b"])
        _, run = fake_psql(rc=2)
        with unittest.mock.patch.object(prp.subprocess, "run", side_effect=run), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                sync.live_anchors_pg({})
        self.assertEqual(cm.exception.code, 2, "an unreadable registry is never a drift verdict")

    def test_slot_identity_backfill_reads_unlinked_slots(self):
        calls, run = fake_psql([{"slot_id": "s1", "assigned_to": "alice"}])
        with unittest.mock.patch.object(prp.subprocess, "run", side_effect=run):
            rows = backfill.unlinked_slots_pg({})
        self.assertEqual(rows, [{"slot_id": "s1", "assigned_to": "alice"}])
        self.assertIn("cert_minted_at IS NOT NULL", calls[0][1])


if __name__ == "__main__":
    unittest.main()
