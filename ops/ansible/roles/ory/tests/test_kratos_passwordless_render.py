"""ADR 1319 decision 11: ory_kratos_passwordless makes a passkey the first factor.

Renders the role's kratos.yaml.j2 with the role defaults and checks what each
setting of the two variables puts in front of Kratos. The defaults must render
exactly the sign-in every goatnet already runs: WebAuthn as a second factor,
passwords on, recovery as ory_recovery_enabled says.

Run: python3 -m unittest ops/ansible/roles/ory/tests/test_kratos_passwordless_render.py
"""
import json
import pathlib
import unittest

import jinja2
import yaml

ROLE = pathlib.Path(__file__).resolve().parents[1]
TEMPLATE = ROLE / "templates/ory/kratos.yaml.j2"
SCHEMA = ROLE / "templates/ory/identity-schema.json.j2"
DEFAULTS = ROLE / "defaults/main.yml"


def _bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "yes", "on", "1")


def _render_text(template, **overrides):
    ctx = yaml.safe_load(DEFAULTS.read_text()) or {}
    ctx.update(site_id="alpha", site_dns_zone="zagros.example.org")
    ctx.update(overrides)
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.filters["bool"] = _bool
    env.globals["lookup"] = lambda *a, **k: "placeholder"
    return env.from_string(template.read_text()).render(**ctx)


def render(**overrides):
    return yaml.safe_load(_render_text(TEMPLATE, **overrides))


def email_trait(**overrides):
    schema = json.loads(_render_text(SCHEMA, **overrides))
    return schema["properties"]["traits"]["properties"]["email"]["ory.sh/kratos"]


def methods(cfg):
    return cfg["selfservice"]["methods"]


class PasswordlessDefaultChangesNothing(unittest.TestCase):
    def test_password_policy(self):
        for enabled in (True, False):
            cfg = render(ory_kratos_password_enabled=enabled)
            password = methods(cfg)["password"]
            self.assertIs(password["enabled"], enabled)
            self.assertEqual(password["config"]["min_password_length"], 15)
            self.assertIs(password["config"]["haveibeenpwned_enabled"], False)
            self.assertIs(password["config"]["identifier_similarity_check_enabled"], True)
            self.assertIs(cfg["selfservice"]["flows"]["registration"]["enabled"], False)

    def test_defaults_keep_webauthn_a_second_factor(self):
        cfg = render()
        self.assertIs(methods(cfg)["webauthn"]["config"]["passwordless"], False)
        self.assertIs(methods(cfg)["password"]["enabled"], True)

    def test_defaults_leave_recovery_to_ory_recovery_enabled(self):
        off = render()
        self.assertIs(off["selfservice"]["flows"]["recovery"]["enabled"], False)
        self.assertNotIn("code", methods(off))
        on = render(ory_recovery_enabled=True)
        self.assertIs(on["selfservice"]["flows"]["recovery"]["enabled"], True)
        self.assertEqual(on["selfservice"]["flows"]["recovery"]["use"], "code")
        self.assertIs(methods(on)["code"]["enabled"], True)


class PasswordlessOn(unittest.TestCase):
    def test_passkey_is_a_first_factor(self):
        cfg = render(ory_kratos_passwordless=True)
        self.assertIs(methods(cfg)["webauthn"]["enabled"], True)
        self.assertIs(methods(cfg)["webauthn"]["config"]["passwordless"], True)

    def test_turns_on_recovery_by_code_for_enrolment(self):
        cfg = render(ory_kratos_passwordless=True, ory_recovery_enabled=False)
        self.assertIs(cfg["selfservice"]["flows"]["recovery"]["enabled"], True)
        self.assertEqual(cfg["selfservice"]["flows"]["recovery"]["use"], "code")
        self.assertIs(methods(cfg)["code"]["enabled"], True)

    def test_passwords_stay_on_until_turned_off(self):
        self.assertIs(methods(render(ory_kratos_passwordless=True))["password"]["enabled"], True)
        cfg = render(ory_kratos_passwordless=True, ory_kratos_password_enabled=False)
        self.assertIs(methods(cfg)["password"]["enabled"], False)

    def test_string_booleans_from_group_vars(self):
        cfg = render(ory_kratos_passwordless="true", ory_kratos_password_enabled="false")
        self.assertIs(methods(cfg)["webauthn"]["config"]["passwordless"], True)
        self.assertIs(methods(cfg)["password"]["enabled"], False)


class SelfServiceRecovery(unittest.TestCase):
    def test_default_keeps_the_recovery_address(self):
        self.assertEqual(email_trait()["recovery"], {"via": "email"})

    def test_switch_off_drops_the_recovery_address(self):
        trait = email_trait(ory_self_service_recovery=False)
        self.assertNotIn("recovery", trait)
        self.assertEqual(trait["verification"], {"via": "email"})

    def test_passwordless_drops_it_whatever_the_switch(self):
        self.assertNotIn("recovery", email_trait(ory_kratos_passwordless=True, ory_self_service_recovery=True))


if __name__ == "__main__":
    unittest.main()
