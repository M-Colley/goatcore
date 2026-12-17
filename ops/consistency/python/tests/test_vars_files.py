#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
#
# test_vars_files.py — the render reads a group_vars file as Ansible writes it:
# an inline `!vault` or `!unsafe` value is its text, as goatbuilder's
# pins_table.rs reads a tagged value (resolve.read_yaml).
#
# Runs under pytest (CI) and as a plain script (exit 0 = all pass).

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..")))

from goat_consistency import resolve  # noqa: E402

VAULT = "!vault |\n  $ANSIBLE_VAULT;1.1;AES256\n  61626364\n"


def write(d, name, text):
    path = os.path.join(d, name)
    with open(path, "w") as f:
        f.write(text)
    return path


def test_an_inline_vault_value_is_its_text():
    with tempfile.TemporaryDirectory() as d:
        write(d, "secrets.yml", "secret: " + VAULT + "plain: x\nnote: !unsafe '{{ x }}'\n")
        scope = resolve.scope_vars(d)
        assert scope["secret"][0] == "$ANSIBLE_VAULT;1.1;AES256\n61626364\n"
        assert scope["plain"][0] == "x" and scope["note"][0] == "{{ x }}"


def test_a_whole_file_vault_sets_nothing():
    with tempfile.TemporaryDirectory() as d:
        write(d, "vault.yml", "$ANSIBLE_VAULT;1.1;AES256\n61626364\n")
        assert resolve.scope_vars(d) == {}


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok   " + name)
            except Exception as e:  # noqa: BLE001
                failed += 1
                print("FAIL %s: %s" % (name, e))
    sys.exit(1 if failed else 0)
