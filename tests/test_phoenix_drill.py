"""ops/e2e/phoenix-drill.py plan: the phoenix drill's record, each step runnable or blocked.

A stand-in goatbuilder prints clap-style help; the plan reads its commands and
flags and touches nothing else. Design: docs/design/phoenix-drill.md.
"""
import json
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "ops/e2e/phoenix-drill.py"
DESIGN = ROOT / "docs/design/phoenix-drill.md"

DRILL = """\
goatnet: zagros
mode: hygiene
hub: {site: zagros, node: zagros}
site: {site: beta, node: beta}
approvers:
  - {handle: alice, key: /nonexistent/a.pub}
  - {handle: bob, key: /nonexistent/b.pub}
"""


def stand_in(d, commands, flags):
    """A goatbuilder whose --help lists COMMANDS and whose '<cmd> --help' lists FLAGS[cmd]."""
    helpdir = Path(d) / "help"
    helpdir.mkdir(exist_ok=True)
    listing = "".join(f"  {c:<12} the {c} command\n" for c in commands)
    (helpdir / "top").write_text("Usage: goatbuilder <COMMAND>\n\nCommands:\n" + listing
                                 + "  help         Print this\n\nOptions:\n  -h, --help\n")
    for c in commands:
        (helpdir / c).write_text("Options:\n" + "".join(f"      {f}\n" for f in flags.get(c, [])))
    p = Path(d) / "goatbuilder"
    p.write_text(textwrap.dedent(f"""\
        #!/bin/bash
        h={helpdir}
        if [ "$1" = --help ]; then cat "$h/top"; exit 0; fi
        if [ "${{2:-}}" = --help ] && [ -f "$h/$1" ]; then cat "$h/$1"; exit 0; fi
        exit 2
        """))
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


BUILT_TODAY = (["extract", "teardown", "join-node"],
               {"extract": ["--site <SITE>", "--mode <MODE>", "--signer <HANDLE>", "--key <PATH>", "--at-site"]})
WITH_IMPORT = (BUILT_TODAY[0] + ["import"],
               dict(BUILT_TODAY[1], **{"import": ["--extract <FILE>", "--evidence <FILE>", "--hold"]}))


class Plan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.drill = self.d / "drill.yaml"
        self.drill.write_text(DRILL)

    def tearDown(self):
        self.tmp.cleanup()

    def run_plan(self, goatbuilder, drill=None):
        p = subprocess.run(["python3", str(TOOL), "plan", "--drill", str(drill or self.drill), "--record",
                            str(self.d / "rec"), "--goatbuilder", goatbuilder],
                           capture_output=True, text=True, timeout=60)
        rec = self.d / "rec/phoenix-drill.json"
        return p, (json.loads(rec.read_text()) if rec.exists() else None)

    def results(self, rec):
        return {s["step"]: s["result"] for s in rec["steps"]}

    def test_every_design_step_is_in_the_record_in_order(self):
        p, rec = self.run_plan(stand_in(self.d, *WITH_IMPORT))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual([s["step"] for s in rec["steps"]],
                         ["preflight", "plant", "sever", "site-extract", "hub-extract", "hold", "burn-down", "join",
                          "comb", "restore", "agree", "teardown"])
        self.assertEqual(len(rec["steps"]), 12, "docs/design/phoenix-drill.md §3 has twelve steps")

    def test_without_import_the_import_steps_are_blocked_and_name_it(self):
        p, rec = self.run_plan(stand_in(self.d, *BUILT_TODAY))
        self.assertEqual(p.returncode, 0, "report-only: a blocked step is a finding, not a failure")
        r = self.results(rec)
        for step in ("hold", "comb", "agree"):
            self.assertEqual(r[step], "blocked", step)
        comb = next(s for s in rec["steps"] if s["step"] == "comb")
        self.assertIn("goatbuilder import", comb["missing"])
        for step in ("site-extract", "hub-extract", "join", "burn-down", "sever", "restore"):
            self.assertEqual(r[step], "runnable", step)
        self.assertIn("9 of 12 steps runnable", p.stderr)

    def test_with_import_and_its_flags_every_step_is_runnable(self):
        p, rec = self.run_plan(stand_in(self.d, *WITH_IMPORT))
        self.assertEqual(set(self.results(rec).values()), {"runnable"}, rec["steps"])

    def test_a_missing_flag_blocks_its_step_alone(self):
        cmds, flags = WITH_IMPORT
        flags = dict(flags, **{"import": ["--extract <FILE>", "--hold"]})  # no --evidence
        p, rec = self.run_plan(stand_in(self.d, cmds, flags))
        r = self.results(rec)
        self.assertEqual(r["comb"], "blocked")
        self.assertEqual(r["hold"], "runnable")
        comb = next(s for s in rec["steps"] if s["step"] == "comb")
        self.assertEqual(comb["missing"], ["goatbuilder import --evidence"])

    def test_a_longer_flag_is_not_the_flag(self):
        # --hold-group is not --hold: the step stays blocked on the flag it lacks.
        cmds, flags = WITH_IMPORT
        flags = dict(flags, **{"import": ["--extract <FILE>", "--evidence <FILE>", "--hold-group <NAME>"]})
        p, rec = self.run_plan(stand_in(self.d, cmds, flags))
        hold = next(s for s in rec["steps"] if s["step"] == "hold")
        self.assertEqual(hold["missing"], ["goatbuilder import --hold"])

    def test_an_extract_without_mode_blocks_both_extract_steps(self):
        # ADR 1319: every extract is hygiene or eviction (goatbuilder extract --mode).
        cmds, flags = WITH_IMPORT
        flags = dict(flags, extract=["--site <SITE>", "--signer <HANDLE>", "--key <PATH>", "--at-site"])
        p, rec = self.run_plan(stand_in(self.d, cmds, flags))
        r = self.results(rec)
        self.assertEqual((r["site-extract"], r["hub-extract"]), ("blocked", "blocked"))
        self.assertEqual(rec["mode"], "hygiene")

    def test_a_goatbuilder_that_cannot_be_read_blocks_every_goatbuilder_step(self):
        p, rec = self.run_plan(str(self.d / "no-such-goatbuilder"))
        self.assertEqual(p.returncode, 0)
        self.assertFalse(rec["goatbuilder"]["read"])
        r = self.results(rec)
        for step in ("site-extract", "hub-extract", "hold", "burn-down", "join", "comb", "agree"):
            self.assertEqual(r[step], "blocked", step)
        self.assertIn("could not read", p.stderr)

    def test_the_record_names_the_goatnet_and_the_approvers_but_never_their_keys(self):
        p, rec = self.run_plan(stand_in(self.d, *WITH_IMPORT))
        self.assertEqual((rec["goatnet"], rec["hub"], rec["site"]), ("zagros", "zagros", "beta"))
        self.assertEqual(rec["approvers"], ["alice", "bob"])
        self.assertNotIn("nonexistent", json.dumps(rec))

    def test_an_unusable_drill_file_exits_2_and_writes_no_record(self):
        cases = {
            "hub is the site": DRILL.replace("site: {site: beta, node: beta}", "site: {site: zagros, node: zagros}"),
            "one approver": DRILL.split("  - {handle: bob")[0],
            "same approver twice": DRILL.replace("handle: bob", "handle: alice"),
            "approver without key": DRILL.replace(", key: /nonexistent/b.pub", ""),
            "bad node": DRILL.replace("node: beta", "node: Beta-1"),
            "no goatnet": DRILL.replace("goatnet: zagros\n", ""),
            "no mode": DRILL.replace("mode: hygiene\n", ""),
            "bad mode": DRILL.replace("mode: hygiene", "mode: rebuild"),
        }
        for why, text in cases.items():
            f = self.d / "bad.yaml"
            f.write_text(text)
            p, rec = self.run_plan(stand_in(self.d, *WITH_IMPORT), drill=f)
            self.assertEqual(p.returncode, 2, why)
            self.assertIsNone(rec, why)
            self.assertIn("not usable", p.stderr, why)


class DesignNamesIt(unittest.TestCase):
    def test_the_design_names_the_plan_and_its_test(self):
        text = DESIGN.read_text()
        self.assertIn("ops/e2e/phoenix-drill.py plan", text)
        self.assertIn("tests/test_phoenix_drill.py", text)


if __name__ == "__main__":
    unittest.main()
