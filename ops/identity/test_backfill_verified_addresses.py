"""The planner behind backfill-verified-addresses.py: who gets marked, who is left alone."""

import contextlib
import copy
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from urllib.parse import unquote
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location(
    "backfill_verified_addresses", os.path.join(HERE, "backfill-verified-addresses.py")
)
backfill = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = backfill
SPEC.loader.exec_module(backfill)


def identity(email, verified=False, credentials=(), addresses=None):
    return {
        "id": f"id-{email}",
        "traits": {"email": email},
        "credentials": list(credentials),
        "verifiable_addresses": (
            addresses
            if addresses is not None
            else [{"value": email, "via": "email", "verified": verified}]
        ),
    }


def admin_supplied(rows):
    """A provenance record for each row: an admin supplied the address it holds."""
    return {
        row["id"]: {"source": backfill.ADMIN, "email": row["traits"]["email"].lower()}
        for row in rows
    }


def plan(rows, **kwargs):
    return backfill.plan(rows, provenance=admin_supplied(rows), **kwargs)


def audit_event(row, via=None, email_verified=None, result="ok", action="create_identity"):
    after = {"email": row["traits"]["email"], "groups": []}
    if via is not None:
        after["via"] = via
    if email_verified is not None:
        after["email_verified"] = email_verified
    return json.dumps({
        "ts": "2026-01-01T00:00:00Z", "action": action, "result": result,
        "target": {"identity_id": row["id"], "email": row["traits"]["email"]}, "after": after,
    })


class PlanTest(unittest.TestCase):
    def test_a_redeemed_unverified_identity_is_marked(self):
        actions, skipped = plan([identity("a@x.test", credentials=("password",))])
        self.assertEqual([a["email"] for a in actions], ["a@x.test"])
        self.assertEqual(actions[0]["index"], 0)
        self.assertEqual(skipped, [])

    def test_a_webauthn_only_identity_counts_as_redeemed(self):
        actions, _ = plan([identity("a@x.test", credentials=("webauthn",))])
        self.assertEqual(len(actions), 1)

    def test_an_already_verified_identity_is_left_alone(self):
        actions, skipped = plan([identity("a@x.test", verified=True, credentials=("password",))])
        self.assertEqual(actions, [])
        self.assertIn("already verified", skipped[0]["why"])

    def test_an_unredeemed_identity_is_skipped_unless_all(self):
        rows = [identity("a@x.test")]
        actions, skipped = plan(rows)
        self.assertEqual(actions, [])
        self.assertIn("not redeemed", skipped[0]["why"])
        actions, skipped = plan(rows, mark_all=True)
        self.assertEqual(len(actions), 1)

    def test_only_limits_the_run_to_one_email_case_insensitively(self):
        rows = [identity("a@x.test", credentials=("password",)), identity("b@x.test", credentials=("password",))]
        actions, skipped = plan(rows, only="A@X.TEST")
        self.assertEqual([a["email"] for a in actions], ["a@x.test"])
        self.assertEqual(skipped, [])

    def test_skip_rules_out_a_redeemed_identity_by_address(self):
        rows = [
            identity("Invited@x.test", credentials=("password",)),
            identity("b@x.test", credentials=("password",)),
        ]
        actions, skipped = plan(rows, skip=["invited@X.TEST"])
        self.assertEqual([a["email"] for a in actions], ["b@x.test"])
        self.assertEqual([s["email"] for s in skipped], ["invited@x.test"])
        self.assertIn("--skip", skipped[0]["why"])

    def test_skip_does_not_widen_the_default_selection(self):
        rows = [identity("a@x.test"), identity("b@x.test", credentials=("password",))]
        actions, skipped = plan(rows, skip=["a@x.test"])
        self.assertEqual([a["email"] for a in actions], ["b@x.test"])
        self.assertEqual(len(skipped), 1)

    def test_an_identity_without_an_email_address_is_skipped(self):
        actions, skipped = plan([identity("a@x.test", credentials=("password",), addresses=[])])
        self.assertEqual(actions, [])
        self.assertIn("no email verifiable address", skipped[0]["why"])

    def test_the_email_address_is_picked_among_several(self):
        addresses = [
            {"value": "other@x.test", "via": "email", "verified": True},
            {"value": "a@x.test", "via": "email", "verified": False},
        ]
        actions, _ = plan([identity("a@x.test", credentials=("password",), addresses=addresses)])
        self.assertEqual(actions[0]["index"], 1)


def api_identity(name, credentials):
    row = identity(name + "@example.invalid")
    row["credentials"] = credentials
    return row


def credential(kind, config, identifiers=("candidate@example.invalid",)):
    return {kind: {"type": kind, "identifiers": list(identifiers), "config": config}}


class CredentialProjectionTest(unittest.TestCase):
    def test_list_and_plan_require_an_enrolled_first_factor(self):
        cases = [
            ("missing", None, []),
            ("type-list", ["password", "webauthn"], []),
            ("placeholder", credential("webauthn", {"user_handle": "fixture"}), []),
            ("empty-keys", credential("webauthn", {"credentials": []}), []),
            ("second-factor", credential("webauthn", {"credentials": [{"is_passwordless": False}]}), []),
            ("missing-key-mode", credential("webauthn", {"credentials": [{"id": "fixture"}]}), []),
            ("key-without-identifier", credential("webauthn", {"credentials": [{"is_passwordless": True}]}, ()), []),
            ("empty-password", credential("password", {"hashed_password": ""}), []),
            ("password-without-identifier", credential("password", {"hashed_password": "private-hash"}, ()), []),
            ("migration-hook-only", credential("password", {"use_password_migration_hook": True}), []),
            ("password", credential("password", {"hashed_password": "private-hash"}), ["password"]),
            ("passwordless-key", credential("webauthn", {"credentials": [{"id": "private-key-id", "is_passwordless": True}]}), ["webauthn"]),
            ("malformed-config", credential("password", "private-config"), []),
        ]
        for name, credentials, want in cases:
            with self.subTest(name=name):
                row = api_identity(name, credentials)
                with patch.object(backfill, "_req", return_value=([copy.deepcopy(row)], {})):
                    reduced = backfill.list_identities("https://fixture.invalid")
                self.assertEqual(reduced[0]["credentials"], want)
                actions, _ = plan(reduced)
                self.assertEqual(bool(actions), bool(want))
                self.assertNotIn("private-", json.dumps(reduced))
                self.assertNotIn("private-", json.dumps(actions))

    def test_pagination_reduces_every_page_without_mutating_other_fields(self):
        rows = [
            api_identity("first", credential("webauthn", {"user_handle": "fixture"})),
            api_identity("second", credential("password", {"hashed_password": "private-hash"})),
        ]
        rows[1]["metadata_public"] = {"groups": ["OBSERVERS"]}
        with patch.object(backfill, "PAGE_SIZE", 1), patch.object(backfill, "_req", side_effect=[
            ([copy.deepcopy(rows[0])], {"Link": '</admin/identities?page_token=next>; rel="next"'}),
            ([copy.deepcopy(rows[1])], {}),
        ]) as request:
            reduced = backfill.list_identities("https://fixture.invalid")
        self.assertEqual(request.call_count, 2)
        self.assertEqual(reduced[1]["metadata_public"], rows[1]["metadata_public"])
        self.assertEqual(reduced[0]["credentials"], [])
        self.assertEqual(reduced[1]["credentials"], ["password"])
        self.assertIn("include_credential=password", request.call_args_list[0].args[1])
        self.assertIn("include_credential=webauthn", request.call_args_list[0].args[1])


class ApplySelectionTest(unittest.TestCase):
    def run_script(self, args, audit=True):
        rows = [
            api_identity("fresh", credential("webauthn", {"user_handle": "fixture"})),
            api_identity("absent", {}),
            api_identity("password", credential("password", {"hashed_password": "private-hash"})),
            api_identity("passkey", credential("webauthn", {"credentials": [{"is_passwordless": True}]})),
        ]
        state = {row["id"]: copy.deepcopy(row) for row in rows}
        writes = []

        def request(method, url, body=None):
            if method == "GET" and "?" in url:
                return copy.deepcopy(list(state.values())), {}
            name = unquote(url.rsplit("/", 1)[-1])
            if method == "PATCH":
                writes.append(name)
                for operation in body:
                    state[name]["verifiable_addresses"][0][operation["path"].rsplit("/", 1)[-1]] = operation["value"]
            return copy.deepcopy(state[name]), {}

        output = io.StringIO()
        with tempfile.TemporaryDirectory() as scratch:
            if audit:
                path = os.path.join(scratch, "audit.jsonl")
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write("".join(audit_event(row) + "\n" for row in rows))
                args = ["--audit", path] + args
            with patch.object(backfill, "_req", side_effect=request), \
                    patch.object(backfill, "refuse_unless_hub", return_value=None), \
                    contextlib.redirect_stdout(output):
                result = backfill.main(["--admin", "https://fixture.invalid"] + args)
        self.assertEqual(result, 0)
        self.assertNotIn("private-hash", output.getvalue())
        return writes, state

    def test_apply_leaves_untouched_identities_unverified(self):
        writes, state = self.run_script(["--apply"])
        self.assertEqual(writes, ["id-password@example.invalid", "id-passkey@example.invalid"])
        for name in ("fresh", "absent"):
            address = state["id-" + name + "@example.invalid"]["verifiable_addresses"][0]
            self.assertFalse(address["verified"])
        for name in ("password", "passkey"):
            address = state["id-" + name + "@example.invalid"]["verifiable_addresses"][0]
            self.assertTrue(address["verified"])
            self.assertEqual(address["status"], "completed")

    def test_dry_run_makes_no_writes(self):
        self.assertEqual(self.run_script([])[0], [])

    def test_skip_excludes_an_enrolled_invite_accept_identity(self):
        writes, _ = self.run_script(["--apply", "--skip", "PASSWORD@example.invalid"])
        self.assertEqual(writes, ["id-passkey@example.invalid"])

    def test_only_does_not_override_the_enrollment_requirement(self):
        self.assertEqual(self.run_script(["--apply", "--only", "fresh@example.invalid"])[0], [])

    def test_all_is_explicit_and_still_honors_skip(self):
        writes, _ = self.run_script(["--apply", "--all", "--skip", "fresh@example.invalid"])
        self.assertEqual(writes, ["id-absent@example.invalid", "id-password@example.invalid", "id-passkey@example.invalid"])


class ProvenanceTest(unittest.TestCase):
    """An enrolled credential alone marks nothing: the address needs a record
    of who supplied it, keyed by identity id."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.dir = scratch.name
        self.mailed = identity("mailed@x.test", credentials=("password",))
        self.typed = identity("typed@x.test", credentials=("password",))
        self.bound = identity("bound@x.test", credentials=("webauthn",))
        self.unknown = identity("unknown@x.test", credentials=("password",))
        self.rows = [self.mailed, self.typed, self.bound, self.unknown]
        for number, row in enumerate(self.rows):
            row["id"] = f"00000000-0000-4000-8000-00000000000{number}"

    def write(self, name, lines):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("".join(line + "\n" for line in lines))
        return path

    def audit(self, extra=()):
        return self.write("audit.jsonl", [
            audit_event(self.mailed),
            audit_event(self.typed, via="invite", email_verified=False),
            audit_event(self.bound, via="invite", email_verified=True),
            audit_event(self.unknown, result="refused"),
            json.dumps({"action": "accept_invite", "result": "ok", "target": {"invite_token_prefix": "abcdefgh"}}),
            "",
        ] + list(extra))

    def marked(self, provenance, **kwargs):
        actions, skipped = backfill.plan(self.rows, provenance=provenance, **kwargs)
        return [a["email"] for a in actions], {s["email"]: s for s in skipped}

    def run_main(self, args, rows=None):
        rows = self.rows if rows is None else rows
        state = {row["id"]: copy.deepcopy(row) for row in rows}
        writes = []

        def request(method, url, body=None):
            if method == "GET" and "?" in url:
                return copy.deepcopy(list(state.values())), {}
            name = unquote(url.rsplit("/", 1)[-1])
            if method == "PATCH":
                writes.append(name)
                state[name]["verifiable_addresses"][0]["verified"] = True
            return copy.deepcopy(state[name]), {}

        out, err = io.StringIO(), io.StringIO()
        # The rows carry the reduced credential names already; keep them.
        with patch.object(backfill, "_req", side_effect=request) as req, \
                patch.object(backfill, "enrolled_first_factors", side_effect=list), \
                patch.object(backfill, "refuse_unless_hub", return_value=None), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = backfill.main(["--admin", "https://fixture.invalid"] + args)
        return result, writes, out.getvalue(), err.getvalue(), req

    def test_no_provenance_marks_nothing(self):
        for provenance in (None, {}):
            marked, skipped = self.marked(provenance)
            self.assertEqual(marked, [])
            self.assertTrue(all(row["unproven"] for row in skipped.values()))
        marked, _ = self.marked(None, mark_all=True)
        self.assertEqual(marked, [])

    def test_the_audit_trail_tells_an_admin_supplied_address_from_a_typed_one(self):
        records = backfill.read_audit([self.audit()])
        self.assertEqual(
            {key: value["source"] for key, value in records.items()},
            {self.mailed["id"]: backfill.ADMIN, self.typed["id"]: backfill.TYPED, self.bound["id"]: backfill.ADMIN},
        )
        marked, skipped = self.marked(records)
        self.assertEqual(marked, ["mailed@x.test", "bound@x.test"])
        self.assertIn("typed on an invite", skipped["typed@x.test"]["why"])
        self.assertIn("no record", skipped["unknown@x.test"]["why"])

    def test_an_invite_event_that_does_not_say_bound_is_read_as_typed(self):
        for after in ({"via": "invite"}, {"via": "invite", "email_verified": "true"}, {"via": "other"}):
            with self.subTest(after=after):
                line = json.dumps({
                    "action": "create_identity", "result": "ok",
                    "target": {"identity_id": "id-1"}, "after": {"email": "a@x.test", **after},
                })
                self.assertEqual(backfill.read_audit([self.write("a.jsonl", [line])])["id-1"]["source"], backfill.TYPED)

    def test_a_typed_record_is_not_replaced_by_a_later_one(self):
        records = backfill.read_audit([self.audit([audit_event(self.typed)])])
        self.assertEqual(records[self.typed["id"]]["source"], backfill.TYPED)

    def test_a_record_for_another_address_does_not_count(self):
        records = backfill.read_audit([self.audit()])
        self.mailed["traits"]["email"] = "moved@x.test"
        self.mailed["verifiable_addresses"][0]["value"] = "moved@x.test"
        marked, skipped = self.marked(records)
        self.assertEqual(marked, ["bound@x.test"])
        self.assertIn("another address", skipped["moved@x.test"]["why"])

    def test_a_confirmation_marks_a_typed_address_by_identity_id(self):
        confirmed = self.write("confirmed.txt", [
            "# asked in person",
            f"{self.typed['id']} Typed@x.test  # by phone",
            f"{self.unknown['id']} elsewhere@x.test",
        ])
        records = {**backfill.read_audit([self.audit()]), **backfill.read_confirmed([confirmed])}
        marked, skipped = self.marked(records)
        self.assertEqual(marked, ["mailed@x.test", "typed@x.test", "bound@x.test"])
        self.assertIn("another address", skipped["unknown@x.test"]["why"])

    def test_a_malformed_record_refuses(self):
        for name, lines, reader in [
            ("truncated.jsonl", [audit_event(self.mailed), '{"action": "create_identity", "resu'], backfill.read_audit),
            ("list.jsonl", ["[]"], backfill.read_audit),
            ("no-id.jsonl", [json.dumps({"action": "create_identity", "result": "ok", "after": {"email": "a@x.test"}})],
             backfill.read_audit),
            ("no-address.jsonl",
             [json.dumps({"action": "create_identity", "result": "ok", "target": {"identity_id": "id-1"}})],
             backfill.read_audit),
            ("email-only.txt", ["typed@x.test"], backfill.read_confirmed),
            ("swapped.txt", ["typed@x.test id-1"], backfill.read_confirmed),
            ("three.txt", ["id-1 a@x.test extra"], backfill.read_confirmed),
            ("twice.txt", ["id-1 a@x.test", "id-1 b@x.test"], backfill.read_confirmed),
        ]:
            with self.subTest(name=name):
                with self.assertRaises(backfill.ProvenanceError):
                    reader([self.write(name, lines)])

    def test_a_bare_apply_refuses_and_writes_nothing(self):
        for args in (["--apply"], ["--apply", "--all"], ["--apply", "--only", "typed@x.test"]):
            with self.subTest(args=args):
                result, writes, _, err, _ = self.run_main(args)
                self.assertEqual(result, 2)
                self.assertEqual(writes, [])
                self.assertIn("--apply needs --audit or --confirmed", err)
        self.assertIn("4 unverified address(es)", self.run_main(["--apply"])[3])

    def test_apply_with_the_audit_trail_leaves_the_typed_address_unverified(self):
        result, writes, out, _, _ = self.run_main(["--apply", "--audit", self.audit()])
        self.assertEqual(result, 0)
        self.assertEqual(writes, [self.mailed["id"], self.bound["id"]])
        self.assertIn(f"id {self.mailed['id']} address from admin", out)
        self.assertIn("2 marked, 0 failed, 2 skipped (2 with no record", out)
        result, writes, _, _, _ = self.run_main(["--apply", "--all", "--audit", self.audit()])
        self.assertEqual(writes, [self.mailed["id"], self.bound["id"]])

    def test_apply_marks_a_confirmed_typed_address(self):
        confirmed = self.write("confirmed.txt", [f"{self.typed['id']} typed@x.test"])
        result, writes, _, _, _ = self.run_main(["--apply", "--confirmed", confirmed])
        self.assertEqual((result, writes), (0, [self.typed["id"]]))

    def test_an_unreadable_record_refuses_before_kratos_is_called(self):
        broken = self.write("broken.jsonl", ["{"])
        missing = os.path.join(self.dir, "absent.jsonl")
        for args in (["--audit", broken], ["--audit", self.audit(), "--confirmed", missing]):
            with self.subTest(args=args):
                result, writes, _, err, req = self.run_main(["--apply"] + args)
                self.assertEqual((result, writes), (2, []))
                self.assertIn("refused, nothing written", err)
                req.assert_not_called()

    def test_a_confirmed_identity_kratos_does_not_hold_refuses_every_write(self):
        confirmed = self.write("confirmed.txt", [f"{self.typed['id']} typed@x.test", "id-gone a@x.test"])
        result, writes, _, err, _ = self.run_main(["--apply", "--audit", self.audit(), "--confirmed", confirmed])
        self.assertEqual((result, writes), (2, []))
        self.assertIn("id-gone", err)


class HubOnlyTest(unittest.TestCase):
    """--apply asks ory_hub.refuse_unless_hub first; a refusal stops it before
    Kratos is read. The real refusal at a site that is not the hub is measured
    by the partition harness (kratos-c5-tools-off-hub-refused)."""

    def test_a_refusal_stops_apply_before_kratos_is_called(self):
        with patch.object(backfill, "_req") as req, \
                patch.object(backfill, "refuse_unless_hub", return_value=3) as gate:
            self.assertEqual(backfill.main(["--admin", "https://fixture.invalid", "--apply"]), 3)
        gate.assert_called_once_with("backfill-verified-addresses")
        req.assert_not_called()

    def test_a_dry_run_does_not_ask(self):
        with patch.object(backfill, "_req", return_value=([], {})), \
                patch.object(backfill, "refuse_unless_hub") as gate, contextlib.redirect_stdout(io.StringIO()):
            backfill.main(["--admin", "https://fixture.invalid"])
        gate.assert_not_called()


class VerifyTest(unittest.TestCase):
    def test_verify_names_every_unverified_address(self):
        rows = [identity("a@x.test", verified=True), identity("b@x.test"), identity("c@x.test", addresses=[])]
        self.assertEqual(backfill.verify(rows), ["b@x.test", "c@x.test"])


class PatchShapeTest(unittest.TestCase):
    def test_the_patch_targets_the_chosen_address_only(self):
        sent = {}

        def fake_req(method, url, body=None):
            sent.update(method=method, url=url, body=body)
            return {}, {}

        original = backfill._req
        backfill._req = fake_req
        try:
            backfill.patch_verified("http://admin", {"id": "id-1", "index": 2, "email": "a@x.test"})
        finally:
            backfill._req = original
        self.assertEqual(sent["method"], "PATCH")
        self.assertTrue(sent["url"].endswith("/admin/identities/id-1"))
        self.assertEqual(
            sent["body"],
            [
                {"op": "replace", "path": "/verifiable_addresses/2/verified", "value": True},
                {"op": "replace", "path": "/verifiable_addresses/2/status", "value": "completed"},
            ],
        )


if __name__ == "__main__":
    unittest.main()
