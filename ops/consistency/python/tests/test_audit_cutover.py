#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
#
# test_audit_cutover.py — the audit-subscriber row says whether its pinned image
# is the metadata-only (V2) writer (resolve.check_cutover; goatbuilder's pins.rs
# check_cutover refuses in the same words). The config preflight compares it with
# the site's audit_subscriber_v2_enabled (GB-612).
#
# Runs under pytest (CI) and as a plain script (exit 0 = all pass).

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..")))

from goat_consistency import SchemaError, resolve  # noqa: E402


def refused(spec):
    try:
        resolve.check_cutover("audit-subscriber", spec)
    except SchemaError as e:
        return str(e)
    return ""


def test_v2_and_none_pass():
    assert refused({"var": "audit_subscriber_image", "cutover": "v2"}) == ""
    assert refused({"var": "audit_subscriber_image", "cutover": "none"}) == ""


def test_other_rows_need_not_declare_it():
    assert refused({"var": "other_image"}) == ""


def test_the_audit_subscriber_row_must_declare_it():
    assert ("component 'audit-subscriber' pins audit_subscriber_image and declares no "
            "`cutover:`; set it to v2 or none") in refused({"var": "audit_subscriber_image"})


def test_other_values_are_refused():
    for bad in ("V2", True, "yes"):
        assert "`cutover:` is v2 or none" in refused({"var": "audit_subscriber_image", "cutover": bad})


def test_a_deviation_may_declare_its_own_or_inherit():
    row = lambda dev: {"var": "audit_subscriber_image", "cutover": "none", "deviations": {"net1": dev}}
    assert refused(row({"value": "x@sha256:2", "reason": "r", "cutover": "v2"})) == ""
    assert refused(row({"value": "x@sha256:1", "reason": "r"})) == ""
    assert "`cutover:` is v2 or none" in refused(row({"value": "x@sha256:2", "reason": "r", "cutover": "on"}))


def test_the_tracked_table_declares_it():
    import yaml
    table = yaml.safe_load(open(os.path.join(HERE, "../../../pins/fleet-pins.yaml")))
    row = next(s for s in table["components"].values() if s.get("var") == "audit_subscriber_image")
    assert row.get("cutover") in ("v2", "none")


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
            except AssertionError as e:
                fails += 1
                print("FAIL", name, e)
    sys.exit(1 if fails else 0)
