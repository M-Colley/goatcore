"""Tests for ops/scripts/phone-node-h8.py (gate row H8's record)."""
import contextlib
import datetime as dt
import importlib.util
import io
import json
import shlex
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("phone_node_h8", ROOT / "ops/scripts/phone-node-h8.py")
h8 = importlib.util.module_from_spec(spec)
sys.modules["phone_node_h8"] = h8
spec.loader.exec_module(h8)

NODE = "delta-phone"
NODE_SSH = "deploy@100.127.0.40"
SITES = ["alpha-core", "beta-core"]
T0 = dt.datetime(2026, 12, 9, 6, 0, tzinfo=dt.timezone.utc)


def status_json(states):
    """`goatbuilder status -o json` with the node's rows in the given states, and one other host's row."""
    machines = [{"environment": "dev", "host": NODE, "component": c, "state": s, "reason": "declared",
                 "check": f"dev/{NODE}/{c}"} for c, s in states.items()]
    machines.append({"environment": "dev", "host": "alpha-core", "component": "portal", "state": "pending",
                     "reason": "other-ref", "check": "dev/alpha-core/portal"})
    return json.dumps({"schema": "goatbuilder.output/v1", "verb": "status", "machines": machines})


def slot_out(at, lsn, phone_active=True, cap="1GB"):
    return (f"now\t{at}\t{lsn}\t{cap}\n"
            f"slot\tspk_goat_alpha_delta\t{'t' if phone_active else 'f'}\treserved\t1073741824\t4096\n"
            f"slot\tspk_goat_alpha_beta\tt\treserved\t1073741824\t2048\n")


class Fake:
    """Stands in for ssh, goatbuilder and adb; each answer list is used in order, the last repeated."""

    def __init__(self, integrity=(0, "integrity: ok. kernel 6.12.116+deb13-cloud-arm64\n"),
                 statuses=None, answers=None, slots=None):
        self.integrity = integrity
        self.statuses = list(statuses or [(0, status_json({"router": "converged", "postgres": "converged"}))])
        self.answers = list(answers or [0])
        self.slots = slots or {}
        self.calls = []

    @staticmethod
    def _next(seq):
        return seq.pop(0) if len(seq) > 1 else seq[0]

    def run(self, cmd, stdin=None, timeout=900):
        self.calls.append(cmd)
        if cmd[0] == "goatbuilder":
            return self._next(self.statuses)
        if cmd[:2] == ["adb", "reboot"]:
            return 0, ""
        assert cmd[0] == "ssh", cmd
        host, rest = cmd[5], cmd[6:]
        if rest == ["bash", "-s"]:
            assert stdin and b"integrity" in stdin
            return self.integrity
        if rest == ["true"]:
            return self._next(self.answers), ""
        if len(rest) == 1 and rest[0].startswith("psql "):
            # One line for the remote shell, which splits it back into the query.
            assert shlex.split(rest[0]) == h8.PSQL + ["-c", h8.SLOT_SQL], rest
            return self._next(self.slots[host])
        raise AssertionError(cmd)


class Clock:
    def __init__(self):
        self.t = T0
        self.mono = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += dt.timedelta(seconds=s)
        self.mono += s

    def monotonic(self):
        return self.mono


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.rec = self.dir / "h8"
        self.clock = Clock()
        self.saved = (h8.run, h8.now, h8.time.sleep, h8.time.monotonic)
        h8.now, h8.time.sleep, h8.time.monotonic = self.clock.now, self.clock.sleep, self.clock.monotonic

    def tearDown(self):
        h8.run, h8.now, h8.time.sleep, h8.time.monotonic = self.saved
        shutil.rmtree(self.dir)

    def go(self, fake, *argv):
        h8.run = fake.run
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = h8.main(list(argv))
        self.clock.sleep(1)  # each step keeps its own directory
        return code, out.getvalue()

    def day(self, fake):
        integrity = self.dir / "integrity.sh"
        integrity.write_text("echo integrity: ok\n")
        args = ["day", "--record", str(self.rec), "--env", "dev", "--node", NODE, "--node-ssh", NODE_SSH,
                "--integrity", str(integrity)]
        for s in SITES:
            args += ["--site-ssh", s]
        return self.go(fake, *args)

    def entries(self):
        return [json.loads(line) for line in (self.rec / "h8.jsonl").read_text().splitlines()]

    def slots(self, lsn="0/3000000", at=None):
        at = at or self.clock.now().isoformat()
        return {s: [(0, slot_out(at, lsn))] for s in SITES}


class DayTest(Base):
    def test_a_day_passes_when_the_vm_checks_pass_and_every_row_of_the_node_converged(self):
        code, out = self.day(Fake(slots=self.slots()))
        self.assertEqual(code, 0, out)
        self.assertIn("h8 day 1: PASS", out)
        self.assertIn("2 of 2 status rows of delta-phone converged", out)
        e = self.entries()[0]
        self.assertTrue(e["pass"])
        self.assertEqual(e["integrity"]["exit"], 0)
        self.assertEqual(sorted(e["slots"]), SITES)
        self.assertEqual(e["slots"]["alpha-core"]["cap"], "1GB")
        kept = next(self.rec.glob("day-*"))
        self.assertTrue((kept / "status.json").exists() and (kept / "integrity.txt").exists())
        self.assertTrue((kept / "slots-alpha-core.txt").exists())

    def test_a_failed_integrity_check_fails_the_day_with_its_line(self):
        code, out = self.day(Fake(integrity=(1, "integrity: a 512 MiB write does not read back the same\n"),
                                  slots=self.slots()))
        self.assertEqual(code, 1)
        self.assertIn("h8 day 1: FAIL. integrity: a 512 MiB write does not read back the same", out)
        self.assertFalse(self.entries()[0]["pass"])

    def test_a_pending_row_of_the_node_fails_the_day_and_another_hosts_row_does_not(self):
        fake = Fake(statuses=[(3, status_json({"router": "converged", "postgres": "pending"}))], slots=self.slots())
        code, out = self.day(fake)
        self.assertEqual(code, 1)
        self.assertEqual(self.entries()[0]["status"]["not_converged"], ["postgres: pending"])
        code, out = self.day(Fake(slots=self.slots()))  # alpha-core's own pending row is not the node's
        self.assertEqual(code, 0, out)

    def test_a_node_with_no_status_rows_fails_the_day(self):
        code, out = self.day(Fake(statuses=[(0, status_json({}))], slots=self.slots()))
        self.assertEqual(code, 1)
        self.assertIn("0 of 0 status rows", out)

    def test_days_are_numbered_from_the_record(self):
        self.day(Fake(slots=self.slots()))
        code, out = self.day(Fake(slots=self.slots()))
        self.assertIn("h8 day 2:", out)

    def test_a_site_that_cannot_be_read_is_kept_as_an_error_and_does_not_fail_the_day(self):
        slots = self.slots()
        slots["beta-core"] = [(255, "ssh: connect to host beta-core port 22: Connection timed out\n")]
        code, out = self.day(Fake(slots=slots))
        self.assertEqual(code, 0, out)
        self.assertIn("slots read on 1 of 2 sites", out)
        self.assertIn("Connection timed out", self.entries()[0]["slots"]["beta-core"]["error"])


class RebootTest(Base):
    def reboot(self, fake, *extra):
        args = ["reboot", "--record", str(self.rec), "--env", "dev", "--node", NODE, "--node-ssh", NODE_SSH,
                "--poll", "5", "--timeout", "600", *extra]
        for s in SITES:
            args += ["--site-ssh", s]
        return self.go(fake, *args)

    def test_the_three_times_and_the_phones_slots_are_kept(self):
        away = {s: [(0, slot_out(T0.isoformat(), "0/3000000", phone_active=False))] for s in SITES}
        fake = Fake(answers=[0, 255, 255, 255, 0],
                    statuses=[(3, status_json({"router": "pending"})), (0, status_json({"router": "converged"}))],
                    slots=away)
        code, out = self.reboot(fake, "--adb-reboot")
        self.assertEqual(code, 0, out)
        self.assertIn(["adb", "reboot"], fake.calls)
        self.assertIn("h8 reboot: PASS. The node answered on the mesh 15 s after the reboot", out)
        self.assertIn("converged 20 s after it", out)
        e = self.entries()[0]
        self.assertEqual(e["went_away"], (T0 + dt.timedelta(seconds=5)).isoformat())
        self.assertEqual(h8.phone_slots([e]), {s: {"spk_goat_alpha_delta"} for s in SITES})

    def test_a_node_that_never_went_away_is_not_a_reboot(self):
        code, out = self.reboot(Fake(answers=[0], slots=self.slots()))
        self.assertEqual(code, 1)
        self.assertIn("never stopped answering on the mesh", out)
        self.assertEqual(self.entries()[0]["away"], {})

    def test_a_node_that_does_not_come_back_fails(self):
        code, out = self.reboot(Fake(answers=[0, 255], slots=self.slots()))
        self.assertEqual(code, 1)
        self.assertIn("did not answer on the mesh again within 600 s", out)


class SummaryTest(Base):
    def week(self, days=7, failed=()):
        rec = h8.Record(self.rec)
        for n in range(1, days + 1):
            at = T0 + dt.timedelta(hours=12 * (n - 1))
            # 12 MiB of WAL every 12 hours: 1 MiB an hour.
            reading = {"time": at.isoformat(), "lsn": f"0/{(n * 12 * 1024 ** 2):X}", "cap": "1GB", "slots": []}
            rec.add({"kind": "day", "day": n, "time": at.isoformat(), "pass": n not in failed,
                     "integrity": {"exit": 0, "line": "integrity: ok"},
                     "status": {"rows": 2, "converged": 2, "not_converged": []},
                     "slots": {"alpha-core": reading}})
        rec.add({"kind": "reboot", "rebooted": T0.isoformat(), "went_away": T0.isoformat(),
                 "answered": (T0 + dt.timedelta(seconds=40)).isoformat(),
                 "converged": (T0 + dt.timedelta(seconds=90)).isoformat(),
                 "away": {"alpha-core": h8.parse_slots(slot_out(T0.isoformat(), "0/0", phone_active=False))}})

    def summary(self, *extra):
        return self.go(Fake(), "summary", "--record", str(self.rec), *extra)

    def test_seven_passing_days_a_reboot_and_no_person_meet_h8_with_the_budget(self):
        self.week()
        code, out = self.summary("--person-acted", "no")
        self.assertEqual(code, 0, out)
        self.assertIn("site alpha-core: WAL 1.00 MiB an hour over 72.0 h; cap 1GB", out)
        self.assertIn("the phone's slots spk_goat_alpha_delta: off for up to 1024.0 h", out)
        self.assertIn("budget: 1024.0 h (42.7 days), the cap 1GB over 1.00 MiB an hour on alpha-core", out)
        self.assertIn("reboot 2026-12-09T06:00:00+00:00: answered 40 s, converged 90 s", out)
        self.assertTrue(out.rstrip().endswith("h8: met as written"))

    def test_h8_is_not_met_without_seven_passing_days_or_with_a_person(self):
        self.week(days=6, failed=(3,))
        code, out = self.summary("--person-acted", "yes")
        self.assertEqual(code, 1)
        self.assertIn("h8: not met: 6 of 7 days recorded; day 3 did not pass; a person acted in the reboot", out)

    def test_an_unstated_person_is_not_met(self):
        self.week()
        code, out = self.summary()
        self.assertEqual(code, 1)
        self.assertIn("whether a person acted in the reboot is not stated", out)

    def test_an_empty_record_is_an_error(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, _ = self.summary()
        self.assertEqual(code, 2)


class RunTest(unittest.TestCase):
    def test_a_missing_tool_is_an_exit_code_not_a_traceback(self):
        self.assertEqual(h8.run(["goatbuilder-not-installed-here", "status"]), (127, "goatbuilder-not-installed-here: not found on this computer"))


class ParseTest(unittest.TestCase):
    def test_lsn_and_cap(self):
        self.assertEqual(h8.lsn("1/0"), 1 << 32)
        self.assertEqual(h8.lsn("0/3000000"), 0x3000000)
        self.assertEqual(h8.size_bytes("1GB"), 1024 ** 3)
        self.assertEqual(h8.size_bytes("6144MB"), 6 * 1024 ** 3)
        self.assertIsNone(h8.size_bytes("-1"))
        with self.assertRaises(h8.RecordError):
            h8.size_bytes("lots")

    def test_a_reading_without_a_wal_position_is_refused(self):
        with self.assertRaises(h8.RecordError):
            h8.parse_slots("slot\tx\tt\treserved\t1\t2\n")


if __name__ == "__main__":
    unittest.main()
