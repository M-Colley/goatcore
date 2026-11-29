#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
#
# test_storage_tls_copy.py — a deviation graduate.py tells the operator to write
# copies the row's storage_tls, with a reason that says to check the image label
# (issue #1555). goatbuilder's promote prints the same.
#
# Plain python3 + asserts, the convention of test_readiness.py. Exit codes: 0 all
# pass, 1 one or more failed.

import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RELEASE = os.path.normpath(os.path.join(HERE, ".."))
spec = importlib.util.spec_from_file_location("graduate", os.path.join(RELEASE, "graduate.py"))
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


def test_a_row_with_storage_tls_is_copied():
    tls, copied = g.storage_tls_copy({"var": "portal_image", "storage_tls": "required"})
    assert tls == "        storage_tls: required\n", tls
    assert copied == " — storage_tls copied from the fleet row: check the image label.", copied


def test_a_row_without_it_prints_nothing_extra():
    assert g.storage_tls_copy({"var": "other_image"}) == ("", "")
    assert g.storage_tls_copy(None) == ("", "")


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except AssertionError as e:
                failed += 1
                print("FAIL", name, e)
    sys.exit(1 if failed else 0)
