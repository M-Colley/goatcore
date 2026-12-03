"""c3-agreement.py, gate row C3's comparison of status, diff and verify.

The success path is also run by the Rust test status_agreement_tests in
crates/goatbuilder/src/inspect.rs. These cases hold the verdicts an operator
reads: agreement, a disagreement, a component verify was never run for, a
verify report that read no machine at all (its transport failed), which is not
a measurement and must not be reported as a verify that was not run, and a
component with no ledger coverage, which has no recorded state to compare, and
a declared gap at a joining site, which status and diff report as GAP and
verify reads as not converged.

Run: python3 -m pytest -q ops/goatbuilder/test_c3_agreement.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "c3-agreement.py")


def rows(*pairs):
    return {"checks": [{"name": n, "detail": d} for n, d in pairs]}


STATUS = rows(
    ("zagros/zagros_hosts/inventory", "2 host(s) must answer"),
    ("zagros/core-a/portal", "converged on portal:v1.3.2@sha256:9f8e00000000 (row deploy 2026-11-01T00:00:00Z)"),
    ("zagros/core-b/portal", "pending: record names portal:v1.3.1@sha256:1d2c00000000, declared portal:v1.3.2"),
)
DIFF = rows(
    ("zagros/transport", "read via direct (mgmt-hosts.ini)"),
    ("zagros/core-a/portal", "same: portal:v1.3.2@sha256:9f8e00000000"),
    ("zagros/core-b/portal", "DRIFT: running portal:v1.3.1@sha256:1d2c00000000, declared portal:v1.3.2"),
)
VERIFY = rows(
    ("zagros/preflight", "prep: stateful"),
    ("zagros/transport", "groups [zagros_hosts] via direct (mgmt-hosts.ini)"),
    ("zagros/core-a", "converged on sha256:9f8e00000000"),
    ("zagros/core-b", "NOT converged — ledger tail: core-b | CHANGED"),
    ("zagros/portal", "portal on zagros: NOT converged everywhere (see above)"),
)
# A verify whose transport failed before any host was read: only its own rows.
VERIFY_READ_NOTHING = rows(
    ("zagros/preflight", "prep: stateful"),
    ("zagros/transport", "groups [zagros_hosts] via direct (mgmt-hosts.ini)"),
    ("zagros/zagros_hosts/inventory", "inventory read FAILED — ansible-inventory exited 1"),
    ("zagros/portal", "portal on zagros: NOT converged everywhere (see above)"),
)


class C3Agreement(unittest.TestCase):
    def run_c3(self, status, diff, verifies):
        with tempfile.TemporaryDirectory() as d:
            def put(name, doc):
                p = os.path.join(d, name)
                with open(p, "w") as fh:
                    json.dump(doc, fh)
                return p

            args = [sys.executable, SCRIPT, "--status", put("status.json", status), "--diff", put("diff.json", diff)]
            for comp, doc in verifies:
                args += ["--verify", f"{comp}={put(f'verify-{comp}.json', doc)}"]
            p = subprocess.run(args, capture_output=True, text=True)
            return p.returncode, p.stdout + p.stderr

    def test_agreement_exits_0_and_counts_machines(self):
        rc, out = self.run_c3(STATUS, DIFF, [("portal", VERIFY)])
        self.assertEqual(rc, 0, out)
        self.assertIn("c3: transport: read via direct (mgmt-hosts.ini)", out)
        self.assertIn("agree on 2 machine(s), 1 component(s): 1 healthy, 1 drifted, 0 unreachable; reached 2 of 2", out)

    def test_a_disagreement_exits_3_and_names_the_machine(self):
        flipped = json.loads(json.dumps(STATUS))
        flipped["checks"][2]["detail"] = "converged on portal:v1.3.2@sha256:9f8e00000000"
        rc, out = self.run_c3(flipped, DIFF, [("portal", VERIFY)])
        self.assertEqual(rc, 3, out)
        self.assertIn("c3: DISAGREE core-b/portal: status healthy, verify drifted, diff drifted", out)

    def test_a_component_verify_was_not_run_for_exits_3(self):
        both = rows(*[(c["name"], c["detail"]) for c in STATUS["checks"]],
                    ("zagros/core-a/herd", "converged on herd:v0.2.1@sha256:4b5a00000000"))
        rc, out = self.run_c3(both, DIFF, [("portal", VERIFY)])
        self.assertEqual(rc, 3, out)
        self.assertIn("verify was not run for: herd", out)

    def test_a_verify_that_read_no_machine_is_not_a_measurement(self):
        rc, out = self.run_c3(STATUS, DIFF, [("portal", VERIFY_READ_NOTHING)])
        self.assertEqual(rc, 2, out)
        self.assertNotIn("was not run", out, "verify was run; it read no machine")
        self.assertIn("verify-portal.json", out)
        self.assertIn("read no machine", out)

    def test_an_uncovered_component_whose_verify_refused_is_named_not_a_refusal(self):
        # c3-measure.sh runs verify for every component status names; for one with
        # ledger_component: null, verify can refuse before reading a machine (GB-005).
        # There is nothing to compare, so that is no reason to call the run no measurement.
        status = rows(*[(c["name"], c["detail"]) for c in STATUS["checks"]],
                      ("zagros/*/signal-server", "no ledger coverage (ledger_component: null); main declares signal-server@sha256:3a2600000000"))
        diff = rows(*[(c["name"], c["detail"]) for c in DIFF["checks"]],
                    ("zagros/*/signal-server", "no ledger coverage (ledger_component: null); main declares signal-server@sha256:3a2600000000"))
        refused = {"schema": "goatbuilder.error/v1", "code": "GB-005",
                   "error": "no deploy playbook for signal-server (looked for signal-server-deploy.yml)"}
        rc, out = self.run_c3(status, diff, [("portal", VERIFY), ("signal-server", refused)])
        self.assertEqual(rc, 0, out)
        self.assertIn("c3: no ledger coverage, not compared: signal-server", out)
        self.assertIn("agree on 2 machine(s), 1 component(s)", out)

    def test_a_covered_component_whose_verify_read_nothing_is_still_no_measurement(self):
        refused = {"schema": "goatbuilder.error/v1", "code": "GB-005", "error": "no deploy playbook for portal"}
        rc, out = self.run_c3(STATUS, DIFF, [("portal", refused)])
        self.assertEqual(rc, 2, out)
        self.assertIn("read no machine for portal", out)

    def test_a_component_with_no_ledger_coverage_is_named_and_not_compared(self):
        # ledger_component: null. status and diff say so in one row; verify reads a
        # ledger that is never written and finds every machine not converged. There
        # is no recorded state to agree about, so it is outside C3, and said to be.
        status = rows(*[(c["name"], c["detail"]) for c in STATUS["checks"]],
                      ("zagros/*/relay", "no ledger coverage (ledger_component: null); main declares relay:v2.0.0"))
        diff = rows(*[(c["name"], c["detail"]) for c in DIFF["checks"]],
                    ("zagros/*/relay", "no ledger coverage (ledger_component: null); main declares relay:v2.0.0"))
        relay = rows(
            ("zagros/transport", "groups [zagros_hosts] via direct (mgmt-hosts.ini)"),
            ("zagros/core-a", "NOT converged — ledger tail: core-a | CHANGED | rc=0 | (stdout) NO_LEDGER"),
            ("zagros/core-b", "NOT converged — ledger tail: core-b | CHANGED | rc=0 | (stdout) NO_LEDGER"),
            ("zagros/relay", "relay on zagros: NOT converged everywhere (see above)"),
        )
        rc, out = self.run_c3(status, diff, [("portal", VERIFY), ("relay", relay)])
        self.assertEqual(rc, 0, out)
        self.assertNotIn("DISAGREE", out)
        self.assertIn("c3: no ledger coverage, not compared: relay", out)
        self.assertIn("agree on 2 machine(s), 1 component(s)", out)


GAP_LINE = ("GAP: declared, not yet built at this site: an admin surface cannot be turned on at a "
            "second site yet (gate row I1, I4); main declares id-console:1.11.2")


class C3DeclaredGap(unittest.TestCase):
    """A joining site declares a service this build does not build there (#1460's GAP row).
    status and diff report it as GAP; nothing was deployed, so verify reads no ledger."""

    run_c3 = C3Agreement.run_c3

    def gap_case(self, diff_detail=GAP_LINE,
                 beta_verify="NOT converged — ledger tail: beta-core-1 | CHANGED | rc=0 | (stdout) NO_LEDGER"):
        status = rows(*[(c["name"], c["detail"]) for c in STATUS["checks"]],
                      ("zagros/core-a/id-console", "converged on id-console:1.11.2@sha256:0ca000000000"),
                      ("zagros/beta-core-1/id-console", GAP_LINE))
        diff = rows(*[(c["name"], c["detail"]) for c in DIFF["checks"]],
                    ("zagros/core-a/id-console", "same: id-console:1.11.2@sha256:0ca000000000"),
                    ("zagros/beta-core-1/id-console", diff_detail))
        console = rows(
            ("zagros/transport", "groups [zagros_hosts beta_hosts] via direct (mgmt-hosts.ini)"),
            ("zagros/core-a", "converged on sha256:0ca000000000"),
            ("zagros/beta-core-1", beta_verify),
            ("zagros/id-console", "id-console on zagros: NOT converged everywhere (see above)"),
        )
        return self.run_c3(status, diff, [("portal", VERIFY), ("id-console", console)])

    def test_a_gap_both_report_is_named_and_not_compared(self):
        rc, out = self.gap_case()
        self.assertEqual(rc, 0, out)
        self.assertNotIn("row with no verdict", out)
        self.assertNotIn("DISAGREE", out)
        self.assertIn("c3: declared gap, not compared: beta-core-1/id-console", out)
        self.assertIn("agree on 2 machine(s), 2 component(s): 2 healthy, 1 drifted", out)

    def test_a_gap_where_verify_read_an_installed_release_is_a_disagreement(self):
        # status and diff say the site does not build it; the machine's ledger says it is there.
        rc, out = self.gap_case(beta_verify="converged on sha256:0ca000000000 — ledger row ts 2026-12-01T00:00:00Z")
        self.assertEqual(rc, 3, out)
        self.assertNotIn("declared gap, not compared", out)
        self.assertIn("c3: DISAGREE beta-core-1/id-console: status gap, verify healthy, diff gap", out)

    def test_a_gap_where_verify_read_a_ledger_behind_is_a_disagreement(self):
        rc, out = self.gap_case(beta_verify="NOT converged — ledger tail: beta-core-1 | ok | id-console:1.11.1")
        self.assertEqual(rc, 3, out)
        self.assertIn("c3: DISAGREE beta-core-1/id-console: status gap, verify drifted, diff gap", out)

    def test_a_gap_only_status_reports_is_a_disagreement(self):
        rc, out = self.gap_case(diff_detail="DRIFT: running nothing, declared id-console:1.11.2")
        self.assertEqual(rc, 3, out)
        self.assertIn("c3: DISAGREE beta-core-1/id-console: status gap, verify drifted, diff drifted", out)


if __name__ == "__main__":
    unittest.main()
