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



def test_a_tagged_scalar_reads_as_ansible_reads_it():
    # ansible-core 2.20.11 reads a tagged scalar as a plain one, whatever its quoting.
    with tempfile.TemporaryDirectory() as d:
        write(d, "tags.yml", "n: !unsafe 5\nempty: !unsafe\nquoted: !unsafe '5'\n"
                             "flag: !unsafe \"true\"\noct: !unsafe 012\ntext: !unsafe 'text'\n")
        scope = resolve.scope_vars(d)
        assert scope["n"][0] == 5 and scope["empty"][0] is None
        assert scope["quoted"][0] == 5 and scope["flag"][0] is True
        assert scope["oct"][0] == 10 and scope["text"][0] == "text"


def test_a_vaulted_value_resolves_as_unreadable_and_its_text_never_travels():
    r = resolve.render_value("$ANSIBLE_VAULT;1.1;AES256\n61626364\n", "group_vars/m/x.yml")
    assert (r.state, r.key, r.detail) == ("unreadable", None, "vault-encrypted")
    assert "ANSIBLE_VAULT" not in r.display


def test_a_list_or_mapping_holding_a_vaulted_or_templated_value_is_unreadable():
    vault = "$ANSIBLE_VAULT;1.1;AES256\n61626364\n"
    for value, detail in (
            (["plain", vault], "vault-encrypted"),
            ({"k": {"inner": vault}}, "vault-encrypted"),
            ({"k": ["{{ x }}"]}, "templated"),
            ({"{{ x }}": "v"}, "templated"),
            (["{{ x }}", {"k": vault}], "vault-encrypted"),
            ({"k": [resolve.Vaulted()]}, "vault-encrypted"),
            (["{% if x %}a{% endif %}"], "templated"),
            ({"k": {"n": "{# note #}"}}, "templated")):
        r = resolve.render_value(value, "group_vars/m/x.yml")
        assert (r.state, r.key, r.detail) == ("unreadable", None, detail), value
        assert "ANSIBLE_VAULT" not in r.display and "{{" not in r.display
    assert resolve.render_value(["a", {"k": 1}], "s").state == "resolved"


def test_a_collection_that_holds_itself_is_read_once():
    loop = []
    loop.append(loop)
    assert resolve.unreadable_detail(loop) is None
    loop.append("{{ x }}")
    assert resolve.unreadable_detail({"k": loop}) == "templated"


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
