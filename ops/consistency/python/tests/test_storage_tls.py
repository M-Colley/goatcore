#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
#
# test_storage_tls.py — the portal row says whether its pinned image reads audit
# storage over verified HTTPS only (resolve.check_storage_tls; goatbuilder's
# pins.rs check_storage_tls refuses in the same words). Issue #1555.
#
# Runs under pytest (CI) and as a plain script (exit 0 = all pass).

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..")))

from goat_consistency import SchemaError, resolve  # noqa: E402


def refused(spec):
    try:
        resolve.check_storage_tls("portal", spec)
    except SchemaError as e:
        return str(e)
    return ""


def test_required_and_none_pass():
    assert refused({"var": "portal_image", "storage_tls": "required"}) == ""
    assert refused({"var": "portal_image", "storage_tls": "none"}) == ""


def test_other_rows_need_not_declare_it():
    assert refused({"var": "other_image"}) == ""


def test_the_portal_row_must_declare_it():
    assert ("component 'portal' pins portal_image and declares no `storage_tls:`; set it to "
            "required or none") in refused({"var": "portal_image"})


def test_any_other_value_is_refused():
    for bad in ("yes", True, ""):
        assert "component 'portal': `storage_tls:` is required or none" in refused(
            {"var": "portal_image", "storage_tls": bad}), bad


def _row(dev):
    return {"var": "portal_image", "storage_tls": "none", "deviations": {"net1": dev}}


def test_a_value_deviation_may_declare_its_own_or_inherit():
    assert refused(_row({"value": "x@sha256:1", "reason": "r", "storage_tls": "required"})) == ""
    assert refused(_row({"absent": True, "reason": "r"})) == ""
    assert refused(_row({"value": "x@sha256:1", "reason": "r"})) == ""
    assert "`storage_tls:` is required or none" in refused(
        _row({"value": "x@sha256:1", "reason": "r", "storage_tls": "on"}))


def test_the_fleet_table_declares_it():
    import yaml
    path = os.path.normpath(os.path.join(HERE, "..", "..", "..", "pins", "fleet-pins.yaml"))
    with open(path, encoding="utf-8") as fh:
        table = yaml.safe_load(fh)
    rows = [s for s in table["components"].values() if (s or {}).get("var") == "portal_image"]
    assert len(rows) == 1
    assert rows[0].get("storage_tls") in ("required", "none")


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
            except AssertionError as e:
                failed += 1
                print("FAIL", name, e)
    sys.exit(1 if failed else 0)
