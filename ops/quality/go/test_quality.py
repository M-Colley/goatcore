#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for ops/quality/go/quality.py. Run: python3 -m unittest ops/quality/go/test_quality.py"""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("quality", Path(__file__).with_name("quality.py"))
quality = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quality)

GO_SRC = """package p

func Small() int { return 1 }

func Branchy(a, b int) int {
\tif a > b {
\t\treturn a
\t}
\treturn b
}
"""


class CrapValue(unittest.TestCase):
    def test_formula(self):
        self.assertEqual(quality.crap_value(1, 1.0), 1)
        self.assertEqual(quality.crap_value(5, 0.0), 30)
        self.assertAlmostEqual(quality.crap_value(10, 0.5), 100 * 0.125 + 10)


class Tally(unittest.TestCase):
    def test_score_excludes_timeouts_and_unviable(self):
        report = {"files": [{"file_name": "a.go", "mutations": [
            {"type": "CONDITIONALS_NEGATION", "status": "KILLED", "line": 1, "column": 1},
            {"type": "CONDITIONALS_NEGATION", "status": "KILLED", "line": 2, "column": 1},
            {"type": "ARITHMETIC_BASE", "status": "LIVED", "line": 3, "column": 1},
            {"type": "ARITHMETIC_BASE", "status": "NOT COVERED", "line": 4, "column": 1},
            {"type": "ARITHMETIC_BASE", "status": "TIMED OUT", "line": 5, "column": 1},
            {"type": "ARITHMETIC_BASE", "status": "NOT VIABLE", "line": 6, "column": 1},
        ]}]}
        counts, missed = quality.tally(report)
        self.assertEqual(counts["total"], 6)
        self.assertEqual(counts["score"], 0.5)
        self.assertEqual(len(missed), 2)


class Diff(unittest.TestCase):
    def test_parse(self):
        diff = "+++ b/m/p.go\n@@ -3,0 +4,2 @@\n+x\n+y\n@@ -9 +11,0 @@\n-z\n+++ /dev/null\n@@ -1 +0,0 @@\n"
        self.assertEqual(quality.parse_diff(diff), {"m/p.go": {4, 5, 11}})


class Crap(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "m").mkdir()
        (root / "m" / "go.mod").write_text("module example.org/m\n\ngo 1.22\n")
        (root / "m" / "p.go").write_text(GO_SRC)
        self.root = root
        self.cover = "example.org/m/p.go:3:\tSmall\t100.0%\nexample.org/m/p.go:5:\tBranchy\t0.0%\ntotal:\t(statements)\t50.0%\n"
        self.cyclo = "1 p Small ./p.go:3:1\n2 p Branchy ./p.go:5:1\n"

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self):
        return quality.measure_module(self.root, "m", self.cover, self.cyclo)

    def test_join(self):
        rows = {r["key"]: r for r in self.rows()}
        self.assertEqual(rows["m/p.go:Small"]["crap"], 1)
        self.assertEqual(rows["m/p.go:Branchy"]["crap"], 6)
        self.assertEqual((rows["m/p.go:Branchy"]["start"], rows["m/p.go:Branchy"]["end"]), (5, 10))
        self.assertEqual(rows["m/p.go:Small"]["end"], 3)

    def test_changed_function_over_threshold_fails(self):
        problems = quality.judge_crap(self.rows(), {"crap": {"m/p.go:Branchy": 6}}, 5, {"m/p.go": {7}})
        self.assertEqual(len(problems), 1)
        self.assertIn("changed function", problems[0])

    def test_unchanged_listed_function_passes(self):
        self.assertEqual(quality.judge_crap(self.rows(), {"crap": {"m/p.go:Branchy": 6}}, 5, {"m/p.go": {3}}), [])

    def test_unlisted_function_over_threshold_fails(self):
        problems = quality.judge_crap(self.rows(), {"crap": {}}, 5, None)
        self.assertIn("not in the baseline", problems[0])

    def test_crap_rise_fails(self):
        problems = quality.judge_crap(self.rows(), {"crap": {"m/p.go:Branchy": 5.5}}, 5, None)
        self.assertIn("CRAP rose", problems[0])


class Score(unittest.TestCase):
    def test_below_baseline_fails(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "res").mkdir()
            (d / "res" / "s.json").write_text(json.dumps({"files": [{"file_name": "a.go", "mutations": [
                {"type": "X", "status": "KILLED", "line": 1, "column": 1},
                {"type": "X", "status": "LIVED", "line": 2, "column": 1}]}]}))
            b = d / "baseline.json"
            b.write_text(json.dumps({"crap_threshold": 30, "scopes": {"s": {"score": 0.75}}, "crap": {}}))
            self.assertEqual(quality.main(["score", "--results", str(d / "res"), "--baseline", str(b)]), 1)
            b.write_text(json.dumps({"crap_threshold": 30, "scopes": {"s": {"score": 0.5}}, "crap": {}}))
            self.assertEqual(quality.main(["score", "--results", str(d / "res"), "--baseline", str(b)]), 0)


class Ratchet(unittest.TestCase):
    BASE = {"crap_threshold": 30, "scopes": {"s": {"score": 0.8}, "t": {"score": 0.5}},
            "crap": {"m/p.go:Big": 60.0, "n/q.go:Old": 40.0}}
    SCOPES = {"s": ("m", "./p"), "t": ("n", "./q")}

    def judge(self, head=None, scopes=None, touched=frozenset()):
        h = json.loads(json.dumps(self.BASE)) if head is None else head
        return quality.ratchet(self.BASE, h, self.SCOPES, dict(self.SCOPES) if scopes is None else scopes, set(touched))

    def test_the_same_or_better_passes(self):
        self.assertEqual(self.judge(), [])
        better = {"crap_threshold": 25, "scopes": {"s": {"score": 0.9}, "t": {"score": 0.5}, "new": {"score": 0.1}},
                  "crap": {"m/p.go:Big": 50.0}}
        self.assertEqual(self.judge(better, touched={"m"}), [])

    def test_a_lowered_score_or_dropped_scope_is_refused(self):
        h = json.loads(json.dumps(self.BASE))
        h["scopes"]["s"]["score"] = 0.7
        del h["scopes"]["t"]
        out = self.judge(h)
        self.assertTrue(any("score lowered: s" in p for p in out), out)
        self.assertTrue(any("dropped from the baseline: t" in p for p in out), out)

    def test_a_dropped_or_changed_scopes_row_is_refused(self):
        out = self.judge(scopes={"s": ("m", "./other")})
        self.assertTrue(any("changed in scopes.tsv: s" in p for p in out), out)
        self.assertTrue(any("dropped from scopes.tsv: t" in p for p in out), out)

    def test_a_raised_crap_row_or_threshold_is_refused(self):
        h = json.loads(json.dumps(self.BASE))
        h["crap"]["m/p.go:Big"] = 61.0
        h["crap_threshold"] = 40
        out = self.judge(h)
        self.assertTrue(any("CRAP raised: m/p.go:Big" in p for p in out), out)
        self.assertTrue(any("crap_threshold rose" in p for p in out), out)

    def test_a_new_crap_row_is_allowed_only_where_the_change_leaves_the_module_alone(self):
        h = json.loads(json.dumps(self.BASE))
        h["crap"]["m/p.go:New"] = 45.0
        self.assertEqual(self.judge(h, touched={"n"}), [])
        out = self.judge(h, touched={"m"})
        self.assertTrue(any("module this change touches: m/p.go:New" in p for p in out), out)


if __name__ == "__main__":
    unittest.main()
