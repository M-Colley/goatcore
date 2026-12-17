"""kratos_owner.py: whether this site may make an administrator's credential
change to a Kratos identity (ADR 1205 D6), and operator-onboard.yml's enroll
leg, which mints no recovery code or link (ADR 1319 decision 11).

The owner is the identity's metadata_admin.owner_site; none recorded means the
hub. A goatnet that names no hub is a single site, where every change is made.
Run directly: `python3 tests/ansible_filter_plugins/test_kratos_owner.py`.
"""

import importlib.util
import unittest
from pathlib import Path

import jinja2
import yaml

FILTERS = Path(__file__).resolve().parents[2] / "ops" / "ansible" / "filter_plugins"
SPEC = importlib.util.spec_from_file_location("kratos_owner", FILTERS / "kratos_owner.py")
kratos_owner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(kratos_owner)
refusal = kratos_owner.kratos_owner_refusal


def ident(owner_site=None):
    md = {} if owner_site is None else {"owner_site": owner_site}
    return {"id": "11111111-1111-4111-8111-111111111111", "metadata_admin": md}


class OwnerRefusalTest(unittest.TestCase):
    def test_another_site_owns_it(self):
        reason = refusal(ident("zagros_a"), "zagros_b", "zagros_a")
        self.assertIn("zagros_a owns", reason)

    def test_no_owner_recorded_is_the_hubs(self):
        self.assertIn("zagros_a owns", refusal(ident(), "zagros_b", "zagros_a"))
        self.assertEqual(refusal(ident(), "zagros_a", "zagros_a"), "")

    def test_at_the_owner(self):
        self.assertEqual(refusal(ident("zagros_b"), "zagros_b", "zagros_a"), "")

    def test_metadata_admin_null_or_absent(self):
        for identity in ({"id": "x", "metadata_admin": None}, {"id": "x"}):
            with self.subTest(identity=identity):
                self.assertIn("zagros_a owns", refusal(identity, "zagros_b", "zagros_a"))

    def test_no_hub_named_is_one_site(self):
        self.assertEqual(refusal(ident("zagros_a"), "", ""), "")
        self.assertEqual(refusal(ident("zagros_a"), "zagros_b", ""), "")

    def test_a_new_identity_has_no_check(self):
        # create-then-link: the store stamps the creating site as the owner.
        self.assertEqual(refusal(None, "zagros_b", "zagros_a"), "")
        self.assertEqual(refusal({}, "zagros_b", "zagros_a"), "")

    def test_hub_named_but_this_site_not(self):
        reason = refusal(ident("zagros_b"), "", "zagros_a")
        self.assertIn("site", reason)
        self.assertNotEqual(reason, "")

    def test_names_compare_exactly(self):
        self.assertIn("zagros_B owns", refusal(ident("zagros_B"), "zagros_b", "zagros_a"))


PLAY = FILTERS.parent / "operator-onboard.yml"
REFUSE = "refuse a passkey (E_PASSKEY_NEEDS_PASSWORD)"


def play_tasks():
    plays = yaml.safe_load(PLAY.read_text())
    return [t for play in plays for t in play.get("tasks", [])]


def runs(task, env, vars_):
    """True when every `when` condition of task holds for vars_."""
    return all(bool(env.compile_expression(str(c))(**vars_)) for c in task.get("when", []))


class PlaybookTest(unittest.TestCase):
    """operator-onboard.yml mints no recovery code or link, and refuses a
    passkey before it mints any surface."""

    def setUp(self):
        self.tasks = play_tasks()
        self.names = [t.get("name", "") for t in self.tasks]
        self.env = jinja2.Environment()
        # Ansible's `bool` filter, as the play's conditions use it.
        self.env.filters["bool"] = lambda v: v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on", "y")

    def test_no_task_calls_a_recovery_endpoint(self):
        for t in self.tasks:
            with self.subTest(task=t.get("name")):
                self.assertNotIn("/admin/recovery/", str(t))

    def test_the_refusal_comes_before_every_mint(self):
        at = self.names.index(REFUSE)
        mints = [i for i, t in enumerate(self.tasks)
                 if "ansible.builtin.uri" in t and str(t["ansible.builtin.uri"].get("method", "GET")).upper() != "GET"]
        self.assertTrue(mints, "no minting call found in operator-onboard.yml")
        self.assertLess(at, min(mints))

    def vars_(self, ory_site):
        return {"onboard_action": "enroll", "manifest": {"ory_site": ory_site},
                "ory_site_credentials_default": {"password": True, "passkey": False}}

    def test_a_passkey_is_refused(self):
        refuse = self.tasks[self.names.index(REFUSE)]
        for creds in ({"passkey": True}, {"passkey": True, "password": True},
                      {"passkey": True, "password": False}):
            with self.subTest(creds=creds):
                self.assertTrue(runs(refuse, self.env, self.vars_({"enabled": True, "credentials": creds})))
        for ory_site in ({"enabled": True}, {"enabled": True, "credentials": {"password": True}},
                         {"enabled": False, "credentials": {"passkey": True}}, {}):
            with self.subTest(ory_site=ory_site):
                self.assertFalse(runs(refuse, self.env, self.vars_(ory_site)))


if __name__ == "__main__":
    unittest.main()
