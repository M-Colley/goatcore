#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
#
# test_urgent_hotfix.py — the urgent form of the security release (ADR 1340
# decision 3): `graduate.py hotfix --urgent-security`.
#
# The record is written outside this checkout, names the second owner who
# approved the build, carries the advisory id as its only reason, and, for a
# component that does not roll back by a pin revert, the restore point its
# owner confirmed today.
#
# Synthetic components only. Plain python3 + asserts, the convention of
# test_readiness.py. Exit codes: 0 all pass, 1 one or more failed.

import argparse
import contextlib
import datetime as dt
import importlib.util
import io
import os
import shutil
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
RELEASE = os.path.normpath(os.path.join(HERE, ".."))
spec = importlib.util.spec_from_file_location("graduate", os.path.join(RELEASE, "graduate.py"))
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)

TODAY = dt.date.today().isoformat()
NAME = "20000101-hotfix-bbbbbbbbbbbb.yaml"
# A made-up id, assembled here so no advisory-shaped token is in the file.
ADVISORY = "GHSA-" + "-".join(["2c4f", "6h8j", "9m3p"])
STATELESS = {"rollback": "pin-revert"}
STATEFUL = {"rollback": "none",
            "restore_from": {"pointer": "nightly dump of the example database", "retention_days": 7}}
NO_POINT = {"rollback": "none"}
IRREVERSIBLE = {"rollback": "pin-revert", "reversible": False,
                "restore_from": {"pointer": "the example archive"}}

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        FAILURES.append(name)
        print("FAIL %s %s" % (name, detail))


def args(into, **kw):
    a = dict(component="example", reason=ADVISORY, ack="First Owner", approved_by="Second Owner",
             into=into, restore_confirmed=None, urgent_security=True)
    a.update(kw)
    return argparse.Namespace(**a)


SAID = []  # what the last write_urgent call printed on stdout


def run(comp, a):
    """(exit code, stderr, record or None) for one write_urgent call."""
    err, said = io.StringIO(), io.StringIO()
    rec = {"component": "example", "class": "hotfix", "reason": a.reason}
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(said):
        try:
            code = g.write_urgent(a, comp, rec, NAME, TODAY)
        except SystemExit as e:
            code = e.code
    SAID[:] = [said.getvalue()]
    path = os.path.join(a.into or "", "example", NAME)
    written = None
    if a.into and os.path.exists(path):
        with open(path) as f:
            written = yaml.safe_load(f)
    return code, err.getvalue(), written


def main():
    out = tempfile.mkdtemp(prefix="urgent-record-")
    try:
        code, _, rec = run(STATELESS, args(out))
        check("writes the record under --into", code == 0 and rec is not None, f"code={code}")
        check("the record is the urgent form", rec and rec.get("form") == "urgent-security")
        check("the record names the second owner", rec and rec.get("approved_by") == "Second Owner")
        check("the record keeps the hotfix class", rec and rec.get("class") == "hotfix")
        check("the reason is the advisory id", rec and rec.get("reason") == ADVISORY)
        check("the output keeps the record in the private overlay", "private overlay repository" in SAID[0], SAID[0])
        check("the output names the commands that close the record",
              "graduate.py abandon" in SAID[0] and "graduate.py hotfix" in SAID[0], SAID[0])
        shutil.rmtree(os.path.join(out, "example"))

        code, err, _ = run(STATELESS, args(out, reason="fix for the login bypass"))
        check("a described reason is refused", code == 1 and "one advisory id" in err, err)
        code, err, _ = run(STATELESS, args(out, approved_by=None))
        check("no second owner is refused", code == 1 and "--approved-by" in err, err)
        code, err, _ = run(STATELESS, args(out, approved_by="first owner"))
        check("the same person twice is refused", code == 1 and "second owner" in err, err)
        code, err, _ = run(STATELESS, args(None))
        check("no --into is refused", code == 1 and "--into" in err, err)
        inside = os.path.join(str(g.REPO), "ops", "release")
        code, err, _ = run(STATELESS, args(inside))
        check("--into inside the checkout is refused", code == 1 and "inside a goatcore checkout" in err, err)
        check("the refusal names the private overlay", "private overlay repository" in err, err)
        check("nothing was written inside the checkout",
              not os.path.exists(os.path.join(inside, "example", NAME)))

        code, err, _ = run(NO_POINT, args(out))
        check("no restore_from on a rollback: none component is refused",
              code == 1 and "declares no restore_from" in err, err)
        code, err, _ = run(STATEFUL, args(out))
        check("an unconfirmed restore point is refused",
              code == 1 and "--restore-confirmed " + TODAY in err, err)
        code, err, _ = run(STATEFUL, args(out, restore_confirmed="2000-01-01"))
        check("a restore point confirmed on another day is refused", code == 1, err)
        code, _, rec = run(STATEFUL, args(out, restore_confirmed=TODAY))
        check("a restore point confirmed today is recorded",
              code == 0 and rec and rec.get("restore_from") ==
              {"pointer": STATEFUL["restore_from"]["pointer"], "confirmed": TODAY}, f"rec={rec}")
        shutil.rmtree(os.path.join(out, "example"))
        code, err, _ = run(IRREVERSIBLE, args(out))
        check("reversible: false needs the restore point too", code == 1 and "--restore-confirmed" in err, err)
        check("a pin-revert component needs no restore point", not g.needs_restore_point(STATELESS))

        # Another clone of goatcore is refused as this one is; a private work tree is not.
        other = os.path.join(out, "another-goatcore-clone")
        os.makedirs(os.path.join(other, ".git"))
        os.makedirs(os.path.join(other, "ops", "release"))
        with open(os.path.join(other, "ops", "release", "graduate.py"), "w"):
            pass
        code, err, _ = run(STATELESS, args(os.path.join(other, "ops", "release", "records")))
        check("--into inside another goatcore clone is refused",
              code == 1 and "inside a goatcore checkout" in err, err)
        private = os.path.join(out, "private-tree")
        os.makedirs(os.path.join(private, ".git"))
        code, _, rec = run(STATELESS, args(os.path.join(private, "train")))
        check("--into inside a work tree that is not goatcore is written", code == 0 and rec is not None)

        # A copy under the overlay's ops/release/records/ grades as any hotfix: every rung on
        # its ref, and the backfill owed until it graduates.
        copied = dict(rec or {}, candidate_ref="ghcr.io/example/app@sha256:" + "b" * 64, state="candidate")
        ref = copied["candidate_ref"]
        check("a copied urgent record shows hotfix-backfill-owed",
              g.grade_pair("example", ref, ref, [copied], False, True) == "hotfix-backfill-owed")
        check("a graduated urgent record no longer does",
              g.grade_pair("example", ref, ref, [dict(copied, state="graduated")], False, True) == "aligned")
    finally:
        shutil.rmtree(out, ignore_errors=True)

    print("\n%s" % ("all passed" if not FAILURES else "%d failed: %s" % (len(FAILURES), ", ".join(FAILURES))))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
