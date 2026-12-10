"""kratos_owner.py: operator-onboard.yml mints an administrator's recovery link
for an identity only at the site that owns it (ADR 1205 D6).

The owner is the identity's metadata_admin.owner_site; none recorded means the
hub. A goatnet that names no hub is a single site, and every mint is made.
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
MINT = "Ory site: mint passkey-enrollment recovery link (when requested)"


def play_tasks():
    plays = yaml.safe_load(PLAY.read_text())
    return [t for play in plays for t in play.get("tasks", [])]


def runs(task, env, vars_):
    """True when every `when` condition of task holds for vars_."""
    return all(bool(env.compile_expression(str(c))(**vars_)) for c in task.get("when", []))


class PlaybookTest(unittest.TestCase):
    """operator-onboard.yml stops before the mint at a site that does not own
    an identity that already exists, and reaches it at the owner."""

    def setUp(self):
        tasks = play_tasks()
        names = [t.get("name", "") for t in tasks]
        self.mint_at = names.index(MINT)
        guards = [i for i, t in enumerate(tasks)
                  if "ansible.builtin.fail" in t and "kratos_owner_refusal" in str(t.get("when", ""))]
        self.assertTrue(guards, "no fail task in operator-onboard.yml checks kratos_owner_refusal")
        self.guard_at = guards[-1]
        self.guard = tasks[self.guard_at]
        self.mint = tasks[self.mint_at]
        self.env = jinja2.Environment()
        self.env.filters["kratos_owner_refusal"] = refusal

    def vars_(self, owner_site, site, hub, existing=True):
        return {
            "item": "site-b",
            "manifest": {"ory_site": {"enabled": True}},
            "onboard_action": "enroll",
            "onboard_hub_site": hub,
            "ory_site_kratos_admin_host_map": {"site-b": {"site": site}},
            "ory_site_decisions": {"site-b": {
                "existing": ident(owner_site) if existing else {},
                "credentials_requested": {"passkey": True},
            }},
        }

    def test_guard_comes_before_the_mint(self):
        self.assertLess(self.guard_at, self.mint_at)
        self.assertEqual(self.guard.get("loop"), self.mint.get("loop"))

    def test_non_owner_stops(self):
        self.assertTrue(runs(self.guard, self.env, self.vars_("zagros_a", "zagros_b", "zagros_a")))
        self.assertTrue(runs(self.guard, self.env, self.vars_(None, "zagros_b", "zagros_a")))

    def test_owner_reaches_the_mint(self):
        for v in (self.vars_("zagros_b", "zagros_b", "zagros_a"),
                  self.vars_(None, "zagros_a", "zagros_a"),
                  self.vars_("zagros_a", "", ""),
                  self.vars_(None, "zagros_b", "zagros_a", existing=False)):
            with self.subTest(v=v["ory_site_decisions"]):
                self.assertFalse(runs(self.guard, self.env, v))
                self.assertTrue(runs(self.mint, self.env, v))


if __name__ == "__main__":
    unittest.main()
