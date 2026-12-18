#!/usr/bin/env python3
"""Execute the eviction engine against versioned, mutable fixture state."""
import contextlib
import copy
import io
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("evict", ROOT / "ops/ansible/roles/audit-fifo-evict/files/evict.py")
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)
MIB = 2**20


def version(site, hour, size, identity):
    return {"status": "success", "key": f"{site}/2026/01/01/{hour:02d}/event.ndjson",
            "versionId": identity, "size": size}


class Backend:
    def __init__(self, rows, used=972 * MIB):
        self.rows = copy.deepcopy(rows)
        self.ballast = used - sum(row["size"] for row in rows)
        self.removed = []
        self.trails = []
        self.measure_error = self.delete_error = self.trail_error = False
        # The number of trail uploads the store refuses as over quota before it
        # has room again; each deletion frees room in a real store.
        self.quota_refusals = 0
        self.events = []
        self.listings = []

    def used(self, target):
        if self.measure_error:
            raise engine.Failure("fixture measurement failed")
        return self.ballast + sum(row["size"] for row in self.rows)

    def versions(self, target, prefix=""):
        self.listings.append(prefix)
        return copy.deepcopy([row for row in self.rows if row["key"].startswith(prefix)])

    def children(self, target, prefix=""):
        level = {}
        for row in self.rows:
            if row["key"].startswith(prefix):
                rest = row["key"][len(prefix):]
                name, _, deeper = rest.partition("/")
                level[name + "/" if deeper else name] = "folder" if deeper else "file"
        return [{"status": "success", "type": kind, "key": key} for key, kind in sorted(level.items())]

    def remove(self, target, identity):
        if self.delete_error:
            raise engine.Failure("fixture removal failed")
        matches = [row for row in self.rows if row["versionId"] == identity]
        if len(matches) != 1 or target != getattr(self, "remove_target", "fixture/audit-integrity/") + matches[0]["key"]:
            raise engine.Failure("wrong version target")
        self.removed.append(matches[0])
        self.rows.remove(matches[0])
        self.events.append(("remove", identity))

    def trail(self, source, target):
        if self.trail_error:
            raise engine.Failure("fixture trail failed")
        if self.quota_refusals:
            self.quota_refusals -= 1
            raise engine.QuotaRefused("fixture bucket at quota")
        self.trails.append((json.loads(source.read_text()), target))
        self.events.append(("trail", len(self.trails) - 1))


# A pass the full store refuses throughout: the plan, then the record and its
# retries at the end of the pass.
REFUSED_PASS = 2 + engine.QUOTA_RETRIES


class Eviction(unittest.TestCase):
    def setUp(self):
        delay = engine.QUOTA_RETRY_SECONDS
        engine.QUOTA_RETRY_SECONDS = 0
        self.addCleanup(setattr, engine, "QUOTA_RETRY_SECONDS", delay)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.config = dict(bucket="audit-integrity", alias="fixture", quota_gib=1,
                           high_pct=90, low_pct=80, batch_hours=6, max_pass_pct=25,
                           trail_prefix="ops/eviction", textfile_dir=tmp.name,
                           state_dir=tmp.name, env_file=tmp.name + "/fixture.env",
                           mc_image="fixture/mc")

    def test_probe_never_lists_or_deletes_at_high_usage(self):
        # Over high-water with eviction disabled: still no listing and no
        # deletion, but the run must now FAIL LOUDLY (exit 4) and raise the
        # over_high_water gauge instead of printing a clean result. The prior
        # contract, returning 0 here, is the silence that let a full bucket
        # refuse every upload while the timer reported success.
        backend = Backend([version("site", 1, 300 * MIB, "v1")])
        backend.versions = lambda target: self.fail("measurement probe must not list versions")
        self.assertEqual(engine.run(self.config, backend), 4)
        self.assertEqual(backend.removed, [])
        self.assertEqual(backend.trails, [])
        prom = (self.directory / "audit_fifo_evict.prom").read_text()
        self.assertIn('goat_audit_evict_over_high_water{bucket="audit-integrity"} 1', prom)
        self.assertIn('goat_audit_evict_last_result{bucket="audit-integrity"} 4', prom)

    def test_transient_metrics_failure_publishes_operation_failure(self):
        original = engine.metrics
        calls = []

        def publish(*args, **kwargs):
            calls.append(args)
            if len(calls) == 1:
                raise OSError("synthetic metrics write failure")
            return original(*args, **kwargs)

        with patch.object(engine, "metrics", side_effect=publish):
            with self.assertRaises(OSError):
                engine.run(self.config, Backend([]))
        prom = (self.directory / "audit_fifo_evict.prom").read_text()
        self.assertIn('goat_audit_evict_last_result{bucket="audit-integrity"} 3', prom)
        self.assertEqual(len(calls), 2)

    def test_probe_below_high_water_stays_quiet(self):
        backend = Backend([version("site", 1, 300 * MIB, "v1")], used=800 * MIB)
        backend.versions = lambda target: self.fail("measurement probe must not list versions")
        self.assertEqual(engine.run(self.config, backend), 0)
        prom = (self.directory / "audit_fifo_evict.prom").read_text()
        self.assertIn('goat_audit_evict_over_high_water{bucket="audit-integrity"} 0', prom)
        self.assertIn('goat_audit_evict_last_result{bucket="audit-integrity"} 0', prom)

    def test_all_snapshotted_versions_deleted_with_quota_relief(self):
        backend = Backend([version("site", 1, 40 * MIB, "v1"),
                           version("site", 1, 40 * MIB, "v2"),
                           version("site", 2, 80 * MIB, "v3")])
        self.assertEqual(engine.run(self.config, backend, evict=True), 0)
        self.assertEqual({row["versionId"] for row in backend.removed}, {"v1", "v2", "v3"})
        self.assertEqual(backend.used("fixture/audit-integrity"), 812 * MIB)
        self.assertTrue(all(row["confirmed"] for row in backend.trails[-1][0]["attempts"]))

    def test_concurrent_uploads_during_pass_do_not_falsely_fail_when_versions_are_gone(self):
        backend = Backend([version("site", 1, 80 * MIB, "v1"),
                           version("site", 2, 80 * MIB, "v2")])
        original_remove = backend.remove

        def remove_with_concurrent_upload(target, identity):
            original_remove(target, identity)
            if identity == "v1":
                # Live audit writer uploads 90 MiB to a newer hour while hour 01 is evicted,
                # so post-group `used` (982 MiB) exceeds `before` (972 MiB) even though v1 is gone.
                backend.rows.append(version("site", 12, 90 * MIB, "live-upload"))

        backend.remove = remove_with_concurrent_upload
        self.assertEqual(engine.run(self.config, backend, evict=True), 2)
        self.assertEqual([row["versionId"] for row in backend.removed], ["v1", "v2"])

    def test_noop_removal_still_fails_when_target_version_remains(self):
        backend = Backend([version("site", 1, 80 * MIB, "v1")])
        backend.remove = lambda target, identity: None
        with self.assertRaisesRegex(engine.Failure, "no measured quota relief"):
            engine.run(self.config, backend, evict=True)

    def test_journal_flushes_batch_per_hour_group_and_preserve_partial_crash_state(self):
        rows = [
            {"status": "success", "key": f"site/2026/01/01/01/event-{i}.ndjson",
             "versionId": f"v{i}", "size": 10 * MIB}
            for i in range(8)
        ]
        backend = Backend(rows)
        pending_writes = []
        original_atomic = engine.atomic_json

        def counting_atomic(path, value):
            if Path(path).name == "pending-pass.json":
                pending_writes.append(copy.deepcopy(value))
            return original_atomic(path, value)

        with patch.object(engine, "atomic_json", side_effect=counting_atomic):
            self.assertEqual(engine.run(self.config, backend, evict=True), 2)
        # Pre-group unconfirmed flush + post-group confirmed flush + final trail flush = 3 (not 2*8 + 1 = 17).
        self.assertEqual(len(pending_writes), 3)
        self.assertTrue(all(not a["confirmed"] for a in pending_writes[0]["attempts"]))
        self.assertTrue(all(a["confirmed"] for a in pending_writes[1]["attempts"]))

        # Mid-group failure still records confirmed=True for completed versions and False for remaining ones.
        fail_backend = Backend(rows[:3])
        orig_remove = fail_backend.remove

        def fail_on_second(target, identity):
            if identity == "v1":
                raise engine.Failure("synthetic delete failure")
            orig_remove(target, identity)

        fail_backend.remove = fail_on_second
        with self.assertRaises(engine.Failure):
            engine.run(self.config, fail_backend, evict=True)
        saved = fail_backend.trails[-1][0]
        self.assertEqual([a["confirmed"] for a in saved["attempts"]], [True, False, False])

    def test_oversized_oldest_hour_is_not_deleted(self):
        backend = Backend([version("z-site", 1, 300 * MIB, "old"),
                           version("a-site", 2, MIB, "new")])
        self.assertEqual(engine.run(self.config, backend, evict=True), 2)
        self.assertEqual(backend.removed, [])

    def test_preflight_budget_limits_next_irreversible_hour(self):
        backend = Backend([version("site", hour, 150 * MIB, str(hour)) for hour in (1, 2, 3)])
        self.assertEqual(engine.run(self.config, backend, evict=True), 2)
        self.assertEqual([row["versionId"] for row in backend.removed], ["1"])
        self.assertLessEqual(sum(row["size"] for row in backend.removed), 972 * MIB * 25 // 100)

    def test_batch_limit_is_independent_of_byte_limit(self):
        self.config["batch_hours"] = 1
        backend = Backend([version("site", 1, 80 * MIB, "old"), version("site", 2, 80 * MIB, "new")])
        self.assertEqual(engine.run(self.config, backend, evict=True), 2)
        self.assertEqual([row["versionId"] for row in backend.removed], ["old"])

    def test_chronological_order_across_site_prefixes(self):
        self.config["batch_hours"] = 1
        backend = Backend([version("a-site", 2, 80 * MIB, "new"), version("z-site", 1, 80 * MIB, "old")])
        engine.run(self.config, backend, evict=True)
        self.assertEqual([row["versionId"] for row in backend.removed], ["old"])

    def test_oversized_oldest_hour_is_deleted_in_part_oldest_first(self):
        # 300 MiB in the oldest hour, a 243 MiB pass budget: its two oldest
        # versions go, and nothing of the newer hour.
        rows = [dict(version("site", 1, 100 * MIB, f"v{n}"), key=f"site/2026/01/01/01/e{n}",
                     lastModified=f"2026-01-01T01:0{n}:00Z") for n in (3, 1, 2)]
        backend = Backend(rows + [version("site", 2, MIB, "newer")])
        self.assertEqual(engine.run(self.config, backend, evict=True), 0)
        self.assertEqual([row["versionId"] for row in backend.removed], ["v1", "v2"])

    def test_a_pass_lists_only_the_hours_it_reads(self):
        self.config["batch_hours"] = 1
        backend = Backend([version("site", hour, 80 * MIB, str(hour)) for hour in range(10)])
        engine.run(self.config, backend, evict=True)
        self.assertEqual([row["versionId"] for row in backend.removed], ["0"])
        # Never the whole bucket: the oldest hour only, before and after its delete.
        self.assertEqual(set(backend.listings), {"site/2026/01/01/00/"})

    def test_unexpected_shape_at_any_level_deletes_nothing(self):
        for key in ("stray.json", "site/2026/notamonth/01/01/e", "site/2026/01/01/01"):
            with self.subTest(key=key):
                backend = Backend([version("site", 1, 300 * MIB, "a"),
                                   {"status": "success", "key": key, "versionId": "x", "size": 1}])
                with self.assertRaisesRegex(engine.Failure, "unexpected audit object shape"):
                    engine.run(self.config, backend, evict=True)
                self.assertEqual(backend.removed, [])

    def test_object_date_bucket_goes_by_version_time_and_records_in_the_audit_bucket(self):
        self.config.update(bucket="telemetry-otlp", trail_bucket="audit-integrity",
                           layout="object-date", metrics_file="audit_fifo_evict_telemetry-otlp.prom")
        rows = [{"status": "success", "key": "otel/any/shape/b.parquet", "versionId": "new",
                 "size": 80 * MIB, "lastModified": "2026-01-02T05:00:00Z"},
                {"status": "success", "key": "z/a.parquet", "versionId": "old",
                 "size": 80 * MIB, "lastModified": "2026-01-01T05:59:59.123Z"}]
        backend = Backend(rows)
        backend.remove_target = "fixture/telemetry-otlp/"
        self.config["batch_hours"] = 1
        self.assertEqual(engine.run(self.config, backend, evict=True), 2)
        self.assertEqual([row["versionId"] for row in backend.removed], ["old"])
        self.assertTrue(backend.trails[-1][1].startswith("fixture/audit-integrity/ops/eviction/"))
        self.assertTrue((self.directory / "audit_fifo_evict_telemetry-otlp.prom").exists())

    def test_a_full_trail_bucket_lets_no_other_bucket_delete(self):
        # The audit bucket, where telemetry's record goes, refuses every write.
        # Deleting telemetry frees nothing there, so the quota exception does
        # not apply: no delete, on the first pass or on any later one.
        self.config.update(bucket="telemetry-otlp", trail_bucket="audit-integrity",
                           layout="object-date", metrics_file="t.prom")
        rows = [{"status": "success", "key": "x/" + str(h) + ".parquet", "versionId": "v" + str(h),
                 "size": 40 * MIB, "lastModified": "2026-01-01T0" + str(h) + ":00:00Z"} for h in (1, 2, 3)]
        backend = Backend(rows, used=1024 * MIB)
        backend.remove_target = "fixture/telemetry-otlp/"
        for _ in range(3):
            backend.quota_refusals = 100
            with self.assertRaises(engine.Failure):
                engine.run(self.config, backend, evict=True)
        self.assertEqual(backend.removed, [])
        self.assertTrue((self.directory / "pending-pass.json").exists())

    def test_object_date_needs_a_version_time(self):
        self.config.update(bucket="telemetry-otlp", trail_bucket="audit-integrity", layout="object-date")
        backend = Backend([{"status": "success", "key": "a", "versionId": "v", "size": 300 * MIB}])
        with self.assertRaisesRegex(engine.Failure, "modification time"):
            engine.run(self.config, backend, evict=True)
        self.assertEqual(backend.removed, [])

    def test_an_empty_bucket_is_marked_and_a_bucket_with_data_never(self):
        marker = self.directory / engine.EMPTY_MARKER
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(engine.run(self.config, Backend([], used=MIB), mark_empty=True), 0)
            self.assertFalse(marker.exists())
            self.assertEqual(engine.run(self.config, Backend([], used=0)), 0)
            self.assertFalse(marker.exists())
            self.assertEqual(engine.run(self.config, Backend([], used=0), mark_empty=True), 0)
        self.assertEqual(json.loads(marker.read_text())["bucket"], "audit-integrity")

    def test_unknown_layout_is_refused(self):
        self.config["layout"] = "by-guess"
        with self.assertRaisesRegex(engine.Failure, "layout must be one of"):
            engine.run(self.config, Backend([]), evict=True)

    def test_measurement_error_is_distinct_from_incomplete(self):
        backend = Backend([])
        backend.measure_error = True
        with self.assertRaises(engine.Failure) as caught:
            engine.run(self.config, backend, evict=True)
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(backend.removed, [])

    def test_delete_error_is_operational_failure(self):
        backend = Backend([version("site", 1, MIB, "v1")])
        backend.delete_error = True
        with self.assertRaises(engine.Failure) as caught:
            engine.run(self.config, backend, evict=True)
        self.assertEqual(caught.exception.code, 3)
        metrics = (self.directory / "audit_fifo_evict.prom").read_text()
        self.assertIn('goat_audit_evict_last_result{bucket="audit-integrity"} 3', metrics)

    def test_failed_trail_blocks_further_destructive_passes(self):
        backend = Backend([version("site", 1, 80 * MIB, "v1"), version("site", 2, 80 * MIB, "v2")])
        self.config["batch_hours"] = 1
        backend.trail_error = True
        with self.assertRaises(engine.Failure):
            engine.run(self.config, backend, evict=True)
        self.assertTrue((self.directory / "pending-pass.json").exists())
        # A pass that cannot write its trail deletes nothing.
        self.assertEqual(backend.removed, [])
        with self.assertRaises(engine.Failure):
            engine.run(self.config, backend, evict=True)
        self.assertEqual(backend.removed, [])
        backend.trail_error = False
        self.assertEqual(engine.run(self.config, backend, evict=True), 2)
        self.assertEqual([row["versionId"] for row in backend.removed], ["v1"])

    def test_plan_is_in_the_bucket_before_each_hour_is_deleted(self):
        backend = Backend([version("site", 1, 40 * MIB, "v1"), version("site", 1, 40 * MIB, "v2"),
                           version("site", 2, 80 * MIB, "v3")])
        self.assertEqual(engine.run(self.config, backend, evict=True), 0)
        kinds = [kind for kind, _ in backend.events]
        self.assertEqual(kinds, ["trail", "remove", "remove", "trail", "remove", "trail"])
        first_plan = backend.trails[0][0]["attempts"]
        self.assertEqual({(a["version"], a["confirmed"]) for a in first_plan},
                         {("v1", False), ("v2", False)})
        # One key per pass: each upload is a newer version of the same record.
        self.assertEqual(len({target for _, target in backend.trails}), 1)
        self.assertTrue(all(a["confirmed"] for a in backend.trails[-1][0]["attempts"]))

    def test_full_store_frees_only_the_oldest_hour_until_its_record_lands(self):
        backend = Backend([version("site", hour, 40 * MIB, f"v{hour}") for hour in (1, 2, 3)],
                          used=1024 * MIB)
        # The plan, and the record at the end of the pass, are both refused.
        backend.quota_refusals = REFUSED_PASS
        with self.assertRaises(engine.QuotaRefused):
            engine.run(self.config, backend, evict=True)
        self.assertEqual([row["versionId"] for row in backend.removed], ["v1"])
        pending = json.loads((self.directory / "pending-pass.json").read_text())
        self.assertEqual([(a["version"], a["confirmed"]) for a in pending["attempts"]], [("v1", True)])
        self.assertEqual(pending["quota_refused_passes"], 1)
        # Still full at the next pass: it frees one more hour under the same record.
        backend.quota_refusals = REFUSED_PASS
        with self.assertRaises(engine.QuotaRefused):
            engine.run(self.config, backend, evict=True)
        self.assertEqual([row["versionId"] for row in backend.removed], ["v1", "v2"])
        again = json.loads((self.directory / "pending-pass.json").read_text())
        self.assertEqual(again["trail_key"], pending["trail_key"])
        self.assertEqual(again["quota_refused_passes"], 2)
        # Room again: the record lands first, with both hours, before anything else.
        backend.ballast -= 200 * MIB
        self.assertEqual(engine.run(self.config, backend, evict=True), 0)
        self.assertFalse((self.directory / "pending-pass.json").exists())
        landed, target = backend.trails[0]
        self.assertTrue(target.endswith(pending["trail_key"]))
        self.assertEqual([a["version"] for a in landed["attempts"]], ["v1", "v2"])

    def test_record_lands_in_the_same_pass_once_the_store_accepts_again(self):
        backend = Backend([version("site", hour, 40 * MIB, f"v{hour}") for hour in (1, 2, 3)],
                          used=1024 * MIB)
        # The plan is refused, then the record twice more after the delete.
        backend.quota_refusals = 3
        self.assertEqual(engine.run(self.config, backend, evict=True), 2)
        self.assertEqual([row["versionId"] for row in backend.removed], ["v1"])
        self.assertFalse((self.directory / "pending-pass.json").exists())
        self.assertEqual([a["version"] for a in backend.trails[-1][0]["attempts"]], ["v1"])

    def test_a_refused_plan_is_never_retried_before_a_delete(self):
        # Retries follow a delete only: with nothing freed, one refusal is final.
        backend = self.held_record()
        backend.quota_refusals = 1
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(engine.run(self.config, backend), 3)
        self.assertEqual(backend.quota_refusals, 0)

    def held_record(self):
        """Leave a record held on the host by a pass the full store refused."""
        backend = Backend([version("site", hour, 40 * MIB, f"v{hour}") for hour in (1, 2, 3)],
                          used=1024 * MIB)
        backend.quota_refusals = REFUSED_PASS
        with self.assertRaises(engine.QuotaRefused):
            engine.run(self.config, backend, evict=True)
        self.assertTrue((self.directory / "pending-pass.json").exists())
        return backend

    def last_result(self):
        prom = (self.directory / "audit_fifo_evict.prom").read_text()
        line = next(l for l in prom.splitlines() if l.startswith("goat_audit_evict_last_result"))
        return int(line.rsplit(" ", 1)[1])

    def test_a_held_record_uploads_before_the_usage_read(self):
        # The store has room again but cannot be measured: the record still lands.
        backend = self.held_record()
        backend.ballast -= 200 * MIB
        backend.measure_error = True
        with self.assertRaises(engine.Failure) as caught:
            engine.run(self.config, backend)
        self.assertEqual(caught.exception.code, 1)
        self.assertFalse((self.directory / "pending-pass.json").exists())
        self.assertEqual(len(backend.trails), 1)
        # Still refused and unmeasurable: the record stays held and the run exits 3.
        backend = self.held_record()
        backend.quota_refusals = 1
        backend.measure_error = True
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(engine.Failure) as caught:
            engine.run(self.config, backend)
        self.assertEqual(caught.exception.code, 3)
        self.assertTrue((self.directory / "pending-pass.json").exists())
        self.assertEqual(self.last_result(), 3)

    def test_only_a_quota_refusal_lets_a_held_record_continue(self):
        # Condition 1: any other upload failure deletes nothing, held record or not.
        backend = self.held_record()
        deleted = list(backend.removed)
        backend.trail_error = True
        with self.assertRaises(engine.Failure) as caught:
            engine.run(self.config, backend, evict=True)
        self.assertNotIsInstance(caught.exception, engine.QuotaRefused)
        self.assertEqual(backend.removed, deleted)

    def test_held_record_is_retried_first_on_every_run(self):
        # Condition 2: the host keeps the record until its upload succeeds, and
        # each run, measure-only included, uploads it before anything else.
        backend = self.held_record()
        key = json.loads((self.directory / "pending-pass.json").read_text())["trail_key"]
        backend.quota_refusals = 1
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(engine.run(self.config, backend), 3)
        self.assertTrue((self.directory / "pending-pass.json").exists())
        backend.events.clear()
        backend.ballast -= 200 * MIB
        self.assertEqual(engine.run(self.config, backend), 0)
        self.assertEqual(backend.events, [("trail", 0)])
        self.assertTrue(backend.trails[0][1].endswith(key))
        self.assertFalse((self.directory / "pending-pass.json").exists())

    def test_held_record_logs_an_error_and_raises_the_failed_operation_alert(self):
        # Condition 3: an error line on every run and last_result 3, which
        # AuditEvictorOperationFailed alerts on, while the record is held.
        for evict in (True, False):
            with self.subTest(evict=evict):
                self.setUp()
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    backend = self.held_record()
                self.assertIn("ERROR the eviction record is held on this host", out.getvalue())
                self.assertEqual(self.last_result(), 3)
                backend.quota_refusals = REFUSED_PASS
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    try:
                        result = engine.run(self.config, backend, evict=evict)
                    except engine.QuotaRefused:
                        result = 3
                self.assertEqual(result, 3)
                self.assertIn("ERROR the eviction record is held on this host", out.getvalue())
                self.assertEqual(self.last_result(), 3)
        rules = yaml.safe_load((ROOT / "ops/compose/goat-obs/prometheus/rules/audit-fifo-evict.yml").read_text())
        exprs = {rule["alert"]: rule["expr"] for group in rules["groups"] for rule in group["rules"]}
        self.assertEqual(exprs["AuditEvictorOperationFailed"], "goat_audit_evict_last_result == 3")

    def test_quota_refusal_after_room_was_made_stops_the_pass(self):
        backend = Backend([version("site", hour, 40 * MIB, f"v{hour}") for hour in (1, 2, 3)])
        calls = []
        original = backend.trail

        def refuse_second_plan(source, target):
            calls.append(target)
            if len(calls) == 2:
                raise engine.QuotaRefused("fixture bucket at quota")
            return original(source, target)

        backend.trail = refuse_second_plan
        self.assertEqual(engine.run(self.config, backend, evict=True), 2)
        self.assertEqual([row["versionId"] for row in backend.removed], ["v1"])
        self.assertEqual([a["version"] for a in backend.trails[-1][0]["attempts"]], ["v1"])

    def test_duplicate_or_unversioned_listing_refused(self):
        for rows in ([version("site", 1, MIB, "")],
                     [version("site", 1, MIB, "v1")] * 2):
            with self.subTest(rows=rows):
                backend = Backend(rows)
                with self.assertRaises(engine.Failure):
                    engine.run(self.config, backend, evict=True)
                self.assertEqual(backend.removed, [])

    def test_trail_is_excluded_from_data_deletion(self):
        row = {"status": "success", "key": "ops/eviction/2026/01/01/trail.json", "size": MIB,
               "versionId": "trail"}
        backend = Backend([row, version("site", 1, MIB, "data")])
        engine.run(self.config, backend, evict=True)
        self.assertNotIn("trail", [row["versionId"] for row in backend.removed])

    def test_counter_does_not_recount_when_scraped_or_measured(self):
        backend = Backend([version("site", 1, 80 * MIB, "v1"), version("site", 2, 80 * MIB, "v2")])
        engine.run(self.config, backend, evict=True)
        for _ in range(3):
            engine.run(self.config, backend)
        self.assertEqual(json.loads((self.directory / "state.json").read_text())["prefixes_total"], 2)

    def test_invalid_cli_never_returns_bounded_incomplete_status(self):
        result = subprocess.run([sys.executable, str(ROOT / "ops/ansible/roles/audit-fifo-evict/files/evict.py"),
                                 "--unknown-option"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 3)

    def test_command_output_budget_refuses_partial_listing(self):
        command = self.directory / "docker"
        command.write_text("#!/usr/bin/env python3\nprint('x' * 4096)\n")
        command.chmod(0o755)
        with patch.dict(os.environ, {"PATH": str(self.directory) + os.pathsep + os.environ["PATH"]}), \
                patch.object(engine.MC, "OUTPUT_LIMIT", 128):
            with self.assertRaisesRegex(engine.Failure, "bounded output budget"):
                engine.MC(self.config).command("ls", "fixture/audit-integrity")

    def test_a_listing_is_bounded_in_rows_not_bytes(self):
        command = self.directory / "docker"
        command.write_text("#!/usr/bin/env python3\nimport json\n"
                           "row = json.dumps({'status': 'success', 'key': 'k', 'size': 1, 'versionId': 'v',"
                           " 'etag': 'x' * 1000})\nfor _ in range(300):\n    print(row)\n")
        command.chmod(0o755)
        with patch.dict(os.environ, {"PATH": str(self.directory) + os.pathsep + os.environ["PATH"]}), \
                patch.object(engine.MC, "OUTPUT_LIMIT", 64 * 1024):
            # 300 KB of output, more than the byte budget: a listing keeps the
            # fields it reads, line by line, and is held to the row limit instead.
            rows = engine.MC(self.config).versions("fixture/audit-integrity", "site/")
            self.assertEqual(len(rows), 300)
            self.assertEqual(rows[0], {"status": "success", "key": "site/k", "size": 1, "versionId": "v"})
            with patch.object(engine.MC, "ROW_LIMIT", 100), \
                    self.assertRaisesRegex(engine.Failure, "row limit"):
                engine.MC(self.config).versions("fixture/audit-integrity")

    def test_installation_probe_precedes_timer_and_only_measures(self):
        tasks = yaml.safe_load((ROOT / "ops/ansible/roles/audit-fifo-evict/tasks/main.yml").read_text())
        probe_index = next(i for i, task in enumerate(tasks) if task["name"] ==
                           "Prove the evictor identity can measure the bucket")
        timer_index = next(i for i, task in enumerate(tasks) if task["name"] ==
                           "Enable and start the evictor timer")
        self.assertLess(probe_index, timer_index)
        self.assertIn("--measure-only", tasks[probe_index]["ansible.builtin.command"]["argv"])
        # rc 4 proves the credential too: the bucket measured over high-water.
        # The converge must not die before the timer task, or an over-water
        # bucket loses its metrics and alerts exactly when they matter.
        self.assertEqual(tasks[probe_index]["failed_when"], "_evict_probe.rc not in [0, 4]")
        # Over high-water with eviction disabled warns and never fails the
        # converge: disabled is the default and enabling is irreversible, so
        # a red converge would have no way back to green. The alert carries
        # the condition between converges.
        warn_index = next(i for i, task in enumerate(tasks) if task["name"] ==
                          "Warn when over high-water while eviction is disabled")
        self.assertLess(timer_index, warn_index)
        self.assertIn("ansible.builtin.debug", tasks[warn_index])
        self.assertEqual(tasks[warn_index]["when"],
                         ["_evict_probe.rc == 4", "_evict_measure_only | length > 0"])
        self.assertFalse(any("ansible.builtin.fail" in task for task in tasks),
                         "no task may fail the converge on a measurement")
        defaults = yaml.safe_load((ROOT / "ops/ansible/roles/audit-fifo-evict/defaults/main.yml").read_text())
        # Unset by default, so an explicit false can be told from no choice.
        self.assertNotIn("audit_fifo_evict_enabled", defaults)


class Client(unittest.TestCase):
    """The mc wrapper, with a stand-in docker that prints what mc prints."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.config = dict(env_file=tmp.name + "/fixture.env", mc_image="fixture/mc")

    def docker(self, line, code):
        command = self.directory / "docker"
        command.write_text("#!/bin/sh\ncat <<'EOF'\n" + line + "\nEOF\nexit " + str(code) + "\n")
        command.chmod(0o755)
        return patch.dict(os.environ, {"PATH": str(self.directory) + os.pathsep + os.environ["PATH"]})

    # What the pinned mc client printed when the pinned MinIO server refused a
    # write to a bucket at its hard quota.
    QUOTA = ('{"status":"error","error":{"message":"Unable to write to one or more targets.","cause":'
             '{"message":"Bucket quota exceeded","error":{"Code":"XMinioAdminBucketQuotaExceeded",'
             '"Message":"Bucket quota exceeded","BucketName":"audit-integrity"}}},"type":"error"}')
    DENIED = ('{"status":"error","error":{"message":"Unable to write to one or more targets.","cause":'
              '{"message":"Access Denied.","error":{"Code":"AccessDenied"}}},"type":"error"}')

    def test_quota_refusal_is_told_apart(self):
        journal = self.directory / "pending-pass.json"
        journal.write_text("{}")
        with self.docker(self.QUOTA, 1):
            with self.assertRaises(engine.QuotaRefused):
                engine.MC(self.config).trail(journal, "fixture/audit-integrity/ops/eviction/x.json")
        with self.docker(self.DENIED, 1):
            with self.assertRaises(engine.Failure) as caught:
                engine.MC(self.config).trail(journal, "fixture/audit-integrity/ops/eviction/x.json")
            self.assertNotIsInstance(caught.exception, engine.QuotaRefused)

    def test_trail_streams_a_private_journal_on_stdin(self):
        # The pinned client image runs as uid 65532; the journal stays 0600 and
        # reaches mc on standard input, never as a mounted host file.
        journal = self.directory / "pending-pass.json"
        engine.atomic_json(journal, {"attempts": ["v1"]})
        received = self.directory / "received"
        argv = self.directory / "argv"
        command = self.directory / "docker"
        command.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > '" + str(argv) + "'\ncat > '" + str(received)
                           + "'\necho '{\"status\":\"success\"}'\n")
        command.chmod(0o755)
        with patch.dict(os.environ, {"PATH": str(self.directory) + os.pathsep + os.environ["PATH"]}):
            engine.MC(self.config).trail(journal, "fixture/audit-integrity/ops/eviction/x.json")
        self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
        self.assertEqual(received.read_bytes(), journal.read_bytes())
        words = argv.read_text().split("\n")
        self.assertIn("--interactive", words)
        self.assertNotIn("-v", words)
        # mc pipe prints a progress bar on stdout, --json or not, unless the
        # command itself is given --quiet.
        self.assertEqual(words[-4:-1], ["pipe", "--quiet", "fixture/audit-integrity/ops/eviction/x.json"])


class StorageTLS(unittest.TestCase):
    """GHSA-9qmp follow-up: the evictor reaches the object store over HTTPS and trusts the site CA."""

    def argv_for(self, config):
        seen = {}
        def fake_popen(argv, **kwargs):
            seen["argv"] = argv
            raise OSError("stop after capturing argv")
        with patch.object(engine.subprocess, "Popen", side_effect=fake_popen):
            with self.assertRaises(engine.Failure):
                engine.MC(config).command("du", "--versions", "evictor/audit-integrity")
        return seen["argv"]

    def base(self, **extra):
        config = dict(env_file="/opt/audit-fifo-evict/evictor.env", mc_image="fixture/mc")
        config.update(extra)
        return config

    def test_https_client_trusts_the_site_ca(self):
        argv = self.argv_for(self.base(ca_path="/etc/goat/storage-ca/ca.crt"))
        self.assertIn("/etc/goat/storage-ca/ca.crt:/mc-config/certs/CAs/storage-ca.crt:ro", argv)
        # measured against a real TLS MinIO: without a writable config dir mc fails "Unable to save new mc config"
        self.assertIn("/mc-config:rw,mode=1777", argv)
        self.assertEqual(argv[argv.index("/mc-config:rw,mode=1777") - 1], "--tmpfs")
        image = argv.index("fixture/mc")
        self.assertEqual(argv[image + 1:image + 4], ["--config-dir", "/mc-config", "--json"])
        self.assertNotIn("--insecure", argv)

    def test_plain_http_client_mounts_no_ca(self):
        argv = self.argv_for(self.base())
        self.assertFalse(any("/mc-config" in a for a in argv))
        self.assertNotIn("--insecure", argv)

    def test_validate_refuses_a_relative_ca_path(self):
        config = dict(bucket="audit-integrity", alias="evictor", quota_gib=1, high_pct=90, low_pct=80,
                      batch_hours=6, max_pass_pct=25, trail_prefix="ops/eviction", ca_path="ca.crt")
        with self.assertRaises(engine.Failure):
            engine.validate(config)

    def render(self, name, **values):
        import jinja2
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(ROOT / "ops/ansible/roles/audit-fifo-evict/templates")),
                                 undefined=jinja2.StrictUndefined)
        return env.get_template(name).render(ansible_managed="managed", **values)

    def scratch(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)

    def run_script(self, buckets, *args, codes=None):
        """Run the rendered timer script with a stand-in engine that logs its
        arguments and exits with the code given for its bucket."""
        codes = codes or {}
        stub = self.directory / "evict.py"
        stub.write_text("import json, os, sys\n"
                        "config = sys.argv[sys.argv.index('--config') + 1]\n"
                        "name = os.path.basename(os.path.dirname(config))\n"
                        "open(os.path.join(os.path.dirname(stub), 'calls'), 'a').write(name + ' ' + ' '.join(sys.argv[3:]) + '\\n')\n"
                        "sys.exit(json.loads(os.environ['CODES']).get(name, 0))\n".replace("stub", "__file__"))
        script = self.directory / "goat-audit-fifo-evict.sh"
        script.write_text(self.render("goat-audit-fifo-evict.sh.j2", audit_fifo_evict_dir=str(self.directory),
                                      _evict_buckets=buckets))
        done = subprocess.run(["bash", str(script), *args], env={**os.environ, "CODES": json.dumps(codes)},
                              capture_output=True, text=True)
        calls = (self.directory / "calls").read_text().splitlines()
        (self.directory / "calls").unlink()
        return done.returncode, calls

    def test_each_bucket_evicts_only_when_accepted_or_found_empty(self):
        self.scratch()
        buckets = []
        for name, mode in (("live", "empty"), ("fresh", "empty"), ("accepted", "evict"), ("off", "measure")):
            (self.directory / name).mkdir()
            buckets.append({"name": name, "dir": str(self.directory / name), "mode": mode})
        # A live bucket with data nobody accepted only measures; a bucket a
        # measurement found empty (a new stand-up) evicts with no step; a
        # bucket switched off only measures, even when found empty.
        (self.directory / "fresh" / "evict-from-empty.json").write_text("{}")
        (self.directory / "off" / "evict-from-empty.json").write_text("{}")
        rc, calls = self.run_script(buckets)
        self.assertEqual(rc, 0)
        self.assertEqual(calls, ["live --measure-only", "fresh --evict", "accepted --evict", "off --measure-only"])
        # The converge's probe measures every bucket, whatever its mode, and
        # never marks a bucket switched off: removing the switch later must
        # not turn eviction on over data nobody accepted.
        rc, calls = self.run_script(buckets, "--measure-only", "--mark-empty")
        self.assertEqual(calls, ["live --measure-only --mark-empty", "fresh --measure-only --mark-empty",
                                 "accepted --measure-only --mark-empty", "off --measure-only"])
        rc, calls = self.run_script([buckets[3]], "--mark-empty")
        self.assertEqual(calls, ["off --measure-only"])
        # Every bucket runs even after one fails, and the worst status is the script's.
        for codes, worst in (({"live": 4, "fresh": 2}, 4), ({"live": 2, "fresh": 1, "accepted": 4}, 1),
                             ({"live": 3, "fresh": 1}, 3), ({"fresh": 2}, 2)):
            with self.subTest(codes=codes):
                rc, calls = self.run_script(buckets, codes=codes)
                self.assertEqual((rc, len(calls)), (worst, 4))

    def test_an_explicit_audit_switch_wins_and_unset_follows_the_rules(self):
        # The role's own set_fact expression, rendered as Ansible would.
        import jinja2
        tasks = yaml.safe_load((ROOT / "ops/ansible/roles/audit-fifo-evict/tasks/main.yml").read_text())
        task = next(t for t in tasks if t["name"] == "Work out each bucket's directory and whether this site accepted it")
        expression = task["ansible.builtin.set_fact"]["_evict_buckets"]
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        env.filters["bool"] = lambda value: value in (True, 1, "1", "true", "True", "yes", "on")
        env.filters["combine"] = lambda left, right: {**left, **right}

        def mode(name, **flags):
            values = dict(audit_fifo_evict_bucket="audit-integrity", audit_fifo_evict_dir="/d",
                          audit_fifo_evict_accepted=["audit-integrity", "telemetry-otlp"], bucket={"name": name},
                          **flags)
            return env.from_string(expression).render(**values)

        for flags, audit in (({}, "evict"), ({"audit_fifo_evict_enabled": True}, "evict"),
                             ({"audit_fifo_evict_enabled": False}, "measure")):
            with self.subTest(flags=flags):
                self.assertIn("'mode': '" + audit + "'", mode("audit-integrity", **flags))
                self.assertIn("'mode': 'evict'", mode("telemetry-otlp", **flags))
                self.assertIn("'mode': 'empty'", mode("fabric-replay", **flags))
        # Unset and not accepted: the audit bucket follows the empty rule.
        values = dict(audit_fifo_evict_bucket="audit-integrity", audit_fifo_evict_dir="/d",
                      audit_fifo_evict_accepted=[], bucket={"name": "audit-integrity"})
        self.assertIn("'mode': 'empty'", env.from_string(expression).render(**values))

    def test_credential_file_carries_the_https_endpoint(self):
        out = self.render("evictor.env.j2", audit_fifo_evict_alias="evictor",
                          audit_fifo_evict_endpoint="https://storage.example.test:9000",
                          audit_fifo_evict_access_key="goat-audit-evictor", audit_fifo_evict_secret="s3cr3t")
        self.assertIn("MC_HOST_evictor=https://goat-audit-evictor:s3cr3t@storage.example.test:9000", out)
        self.assertNotIn("http://", out.split("MC_HOST_evictor=", 1)[1])

    def test_credential_file_keeps_plain_http_when_tls_is_off(self):
        out = self.render("evictor.env.j2", audit_fifo_evict_alias="evictor",
                          audit_fifo_evict_endpoint="http://127.0.0.1:9000",
                          audit_fifo_evict_access_key="goat-audit-evictor", audit_fifo_evict_secret="s3cr3t")
        self.assertIn("MC_HOST_evictor=http://goat-audit-evictor:s3cr3t@127.0.0.1:9000", out)

    def test_defaults_follow_minio_tls_enabled(self):
        import jinja2
        defaults = yaml.safe_load((ROOT / "ops/ansible/roles/audit-fifo-evict/defaults/main.yml").read_text())
        env = jinja2.Environment()
        env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).strip().lower() in ("true", "yes", "1")
        def resolve(key, **facts):
            return env.from_string(str(defaults[key])).render(**facts)
        on = dict(minio_tls_enabled=True, minio_s3_endpoint="https://storage.example.test:9000",
                  minio_client_ca_path="/etc/goat/storage-ca/ca.crt")
        self.assertEqual(resolve("audit_fifo_evict_endpoint", **on), "https://storage.example.test:9000")
        self.assertEqual(resolve("audit_fifo_evict_ca_path", **on), "/etc/goat/storage-ca/ca.crt")
        off = dict(minio_tls_enabled=False, minio_s3_endpoint="https://storage.example.test:9000")
        self.assertEqual(resolve("audit_fifo_evict_endpoint", **off), "http://127.0.0.1:9000")
        self.assertEqual(resolve("audit_fifo_evict_ca_path", **off), "")


if __name__ == "__main__":
    unittest.main()
