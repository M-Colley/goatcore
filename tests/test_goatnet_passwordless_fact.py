#!/usr/bin/env python3
"""goatnet.toml always carries ory_kratos_passwordless.

`goat context refresh` replaces a key but never removes one. If roles/goat-get
left the key out when a goatnet's group_vars stop setting it, a context that
once read "true" would keep it, and `goat admin onboard` would accept a passkey
without a password on a goatnet that no longer gives that person a first
sign-in. The unset case must render "false".

Run: python3 tests/test_goatnet_passwordless_fact.py
"""

from pathlib import Path
import unittest

import yaml
from jinja2 import Environment, StrictUndefined

ROLE = Path(__file__).resolve().parents[1] / "ops/ansible/roles/goat-get"


def to_bool(v):
    # The `bool` filter as Ansible applies it to a group_var.
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("yes", "on", "1", "true", "y", "t")


def env():
    e = Environment(undefined=StrictUndefined, keep_trailing_newline=True)
    e.filters["bool"] = to_bool
    return e


def fact(**group_vars):
    expr = yaml.safe_load((ROLE / "defaults/main.yml").read_text())["goat_get_goatnet_facts"][
        "ory_kratos_passwordless"
    ]
    return env().from_string(expr).render(**group_vars)


def goatnet_toml(value):
    tmpl = env().from_string((ROLE / "templates/goatnet.toml.j2").read_text())
    return tmpl.render(goat_get_goatnet_facts={"goatnet": "zagros", "ory_kratos_passwordless": value})


class PasswordlessFact(unittest.TestCase):
    def test_the_fact_follows_the_group_var(self):
        self.assertEqual(fact(ory_kratos_passwordless=True), "true")
        self.assertEqual(fact(ory_kratos_passwordless="true"), "true")
        self.assertEqual(fact(ory_kratos_passwordless=False), "false")

    def test_an_unset_group_var_renders_false_and_the_key_is_written(self):
        # The goatnet set true, then removed the variable: the next refresh must
        # read false, so the key has to be in the file.
        before = goatnet_toml(fact(ory_kratos_passwordless=True))
        after = goatnet_toml(fact())
        self.assertIn('ory_kratos_passwordless = "true"', before)
        self.assertIn('ory_kratos_passwordless = "false"', after)


if __name__ == "__main__":
    unittest.main()
