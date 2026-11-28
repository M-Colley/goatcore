"""Credential transport regressions; all commands and tokens are synthetic."""
import importlib.util
import json
import pathlib
import subprocess
import unittest
from unittest.mock import patch

path = pathlib.Path(__file__).with_name("netbird-service-identities.py")
spec = importlib.util.spec_from_file_location("service_identities", path)
identities = importlib.util.module_from_spec(spec)
spec.loader.exec_module(identities)


class StorageTests(unittest.TestCase):
    def test_create_and_edit_send_document_only_on_stdin(self):
        token = "synthetic-sensitive-value"
        registry = {"onepassword": {"account": "fixture", "vault": "test"}}
        identity = {"onepassword": {"item": "sample", "field": "service-token"}}
        for exists in (False, True):
            with self.subTest(exists=exists):
                calls = []

                def run(argv, **kwargs):
                    calls.append((argv, kwargs))
                    if len(calls) == 1:
                        document = {"id": "fixture-id", "fields": []}
                        return subprocess.CompletedProcess(argv, 0 if exists else 1, json.dumps(document), "")
                    self.assertNotIn(token, " ".join(argv))
                    self.assertFalse(any("--template" in arg for arg in argv))
                    if "delete" in argv:   # an item that refused the edit is archived before it is made again
                        self.assertIn("--archive", argv)
                        return subprocess.CompletedProcess(argv, 1, "", "rejected")
                    self.assertEqual(json.loads(kwargs["input"])["fields"][-1]["value"], token)
                    if not exists:
                        self.assertEqual(argv[-1], "-")
                    return subprocess.CompletedProcess(argv, 1, "", "rejected " + token)

                with patch.object(identities.subprocess, "run", side_effect=run):
                    ok, status = identities.store_in_1password(registry, identity, "sample", token)
                self.assertFalse(ok)
                self.assertNotIn(token, status)
                self.assertIn("op exited 1", status)
                self.assertEqual(len(calls), 3 if exists else 2)


class ReferencesOnly(unittest.TestCase):
    """Under the 1password posture a minted token is on disk only as a reference
    (ADR 1186); the value goes to 1Password and is read back from there."""

    def test_a_stored_token_the_api_rejects_is_replaced_and_a_live_one_is_not(self):
        spec = {"onepassword": {"vault": "v", "account": "a"}}
        ident = {"onepassword": {"item": "i", "field": "f"}}
        doc = {"id": "x", "fields": [{"label": "f", "value": "old-token"}]}
        for is_dead, want_ok in ((True, True), (False, False)):
            with self.subTest(dead=is_dead):
                sent = []
                def run(argv, **kwargs):
                    if "get" in argv:
                        return subprocess.CompletedProcess(argv, 0, json.dumps(doc), "")
                    sent.append(kwargs.get("input"))
                    return subprocess.CompletedProcess(argv, 0, "", "")
                with patch.object(identities.subprocess, "run", side_effect=run):
                    ok, note = identities.store_in_1password(spec, ident, "zagros", "new-token", dead=lambda t: is_dead)
                self.assertEqual(ok, want_ok, note)
                self.assertEqual(len(sent), 1 if is_dead else 0)
                self.assertNotIn("new-token", note)
                self.assertNotIn("old-token", note)

    def test_the_same_reference_already_declared_is_not_written_twice(self):
        import tempfile
        d = pathlib.Path(tempfile.mkdtemp())
        (d / "36-site.refs").write_text('export T="op://v/i/f"\n')
        identities.append_reference(d / "30-site-services.refs", "T", "op://v/i/f", "k", "u")
        self.assertFalse((d / "30-site-services.refs").exists())
        with self.assertRaises(RuntimeError):
            identities.append_reference(d / "30-site-services.refs", "T", "op://v/other/f", "k", "u")
    def test_a_cli_that_waits_on_its_prompt_is_a_named_refusal_not_a_hang(self):
        spec = {"onepassword": {"vault": "v", "account": "a"}}
        ident = {"onepassword": {"item": "i", "field": "f"}}
        def run(argv, **kwargs):
            self.assertIn("timeout", kwargs)
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        with patch.object(identities.subprocess, "run", side_effect=run):
            ok, note = identities.store_in_1password(spec, ident, "zagros", "token-value")
        self.assertFalse(ok)
        self.assertIn("did not answer", note)
        self.assertIn("approve", note)
        self.assertNotIn("token-value", note)

    def test_emit_env_refuses_a_terminal(self):
        import inspect
        src = inspect.getsource(identities.main)
        self.assertIn('if a.emit_env:', src)
        self.assertIn('sys.stdout.isatty()', src)
        # Only names this shell does not already hold are written.
        self.assertIn('r["env"] not in held', src)

    def test_an_item_that_refuses_the_edit_is_archived_and_made_again(self):
        spec = {"onepassword": {"vault": "v", "account": "a"}}
        ident = {"onepassword": {"item": "i", "field": "f"}}
        doc = {"id": "x", "fields": [{"label": "other", "value": "kept-nowhere"}]}   # the field is empty
        calls = []
        def run(argv, **kwargs):
            verb = argv[argv.index("item") + 1]
            calls.append((verb, "--archive" in argv, kwargs.get("input")))
            if verb == "get":
                return subprocess.CompletedProcess(argv, 0, json.dumps(doc), "")
            if verb == "edit":
                return subprocess.CompletedProcess(argv, 1, "", "refused")
            return subprocess.CompletedProcess(argv, 0, "", "")
        with patch.object(identities.subprocess, "run", side_effect=run):
            ok, note = identities.store_in_1password(spec, ident, "zagros", "new-token")
        self.assertTrue(ok, note)
        self.assertEqual([c[0] for c in calls], ["get", "edit", "delete", "create"])
        self.assertTrue(calls[2][1], "the old item is archived, not destroyed")
        self.assertIn("new-token", calls[3][2])
        self.assertNotIn("new-token", note)
        self.assertIn("archive", note)

    def test_an_item_with_a_live_different_token_is_never_archived(self):
        spec = {"onepassword": {"vault": "v", "account": "a"}}
        ident = {"onepassword": {"item": "i", "field": "f"}}
        doc = {"id": "x", "fields": [{"label": "f", "value": "live-token"}]}
        verbs = []
        def run(argv, **kwargs):
            verbs.append(argv[argv.index("item") + 1])
            return subprocess.CompletedProcess(argv, 0, json.dumps(doc), "")
        with patch.object(identities.subprocess, "run", side_effect=run):
            ok, _ = identities.store_in_1password(spec, ident, "zagros", "new-token", dead=lambda t: False)
        self.assertFalse(ok)
        self.assertEqual(verbs, ["get"])

    def test_only_a_reference_is_ever_written(self):
        import os, stat, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            refs = Path(d) / ".envrc.local.d" / "30-site-services.refs"
            identities.append_reference(refs, "SAMPLE_PORTAL_TOKEN", "op://vault/sample-portal/token", "portal-mint", "svc-portal")
            text = refs.read_text()
            self.assertIn('export SAMPLE_PORTAL_TOKEN="op://vault/sample-portal/token"', text)
            self.assertEqual(stat.S_IMODE(os.stat(refs).st_mode), 0o600)
            with self.assertRaises(RuntimeError):
                identities.append_reference(refs, "SAMPLE_OTHER_TOKEN", "nbp_not_a_reference_0000000000000000", "x", "y")
            self.assertNotIn("nbp_", refs.read_text())
            with self.assertRaises(RuntimeError):
                identities.append_reference(refs, "SAMPLE_PORTAL_TOKEN", "op://vault/other/token", "portal-mint", "svc-portal")

    def test_the_reference_names_the_registry_item(self):
        spec = {"onepassword": {"vault": "vault"}}
        ident = {"onepassword": {"item": "{goatnet}-portal", "field": "token"}}
        self.assertEqual(identities.item_reference(spec, ident, "sample"), "op://vault/sample-portal/token")
        self.assertIsNone(identities.item_reference(spec, {}, "sample"))

    def test_a_reference_is_read_back_from_the_store_not_from_disk(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "30-site-services.refs").write_text('export SAMPLE_PORTAL_TOKEN="op://vault/sample-portal/token"\nexport OTHER=plain\n')
            done = mock.Mock(returncode=0, stdout="resolved-value")
            with mock.patch.object(identities.subprocess, "run", return_value=done) as run:
                got = identities.reference_values(["SAMPLE_PORTAL_TOKEN", "OTHER"], Path(d), "acct")
            self.assertEqual(got, {"SAMPLE_PORTAL_TOKEN": "resolved-value"})
            self.assertEqual(run.call_args[0][0], ["op", "--account", "acct", "read", "--no-newline", "op://vault/sample-portal/token"])

    def test_the_1password_mint_never_takes_the_plaintext_path(self):
        from pathlib import Path
        src = Path(identities.__file__).read_text()
        branch = src[src.index('if store == "1password":\n                    # References only'):src.index("if store in p.VALUE_STORES:")]
        self.assertNotIn("append_export", branch)
        self.assertIn("continue", branch)



class StaleStoredToken(unittest.TestCase):
    """A rebuilt control plane (issue #1525): a stored token it does not
    authenticate is minted again and stored over the old value when the
    service user holds no token there; when the user holds one, nothing is
    replaced and the run fails."""

    def mint(self, status, user_tokens, user_exists=True, store="env-file"):
        import contextlib
        import io
        import sys as _sys
        registry = {"onepassword": {"account": "acct", "vault": "v"}, "identities": {
            "boot": {"bootstrap": True, "token_env": "{SITE}_NB_API_TOKEN", "service_user": "svc-{goatnet}-boot", "required_when": "always"},
            "portal": {"token_env": "{SITE}_PORTAL_NB_TOKEN", "service_user": "svc-{goatnet}-portal", "required_when": "always", "token_name": "portal",
                       "onepassword": {"item": "{goatnet}-portal", "field": "token"}},
        }}
        stored = {}
        users = {"svc-zagros-boot": {"id": "u0", "name": "svc-zagros-boot"}}
        if user_exists:
            users["svc-zagros-portal"] = {"id": "u1", "name": "svc-zagros-portal"}
        tokens = {"u1": [{"id": "t-live"}] if user_tokens else []}
        test = self

        class NB:
            def __init__(self, *a, **k):
                pass

            def call(self, method, path, body=None, token=None):
                if path == "/api/groups":
                    return (200 if token in ("boot-value", "new-value") else status), []
                if method == "POST" and path == "/api/users":
                    users[body["name"]] = {"id": "u1", "name": body["name"]}
                    return 200, users[body["name"]]
                if method == "POST" and path.endswith("/tokens"):
                    test.assertTrue(path.startswith("/api/users/u1/"), path)
                    tokens.setdefault("u1", []).append({"id": "t-new"})
                    return 200, {"plain_token": "new-value", "id": "t-new"}
                return 404, None

            def users(self):
                return dict(users)

            def tokens(self, user_id):
                return list(tokens.get(user_id, []))

        class Posture:
            VALUE_STORES = ("env-file",)

            @staticmethod
            def set_values(vals, _repo):
                stored.update(vals)

            @staticmethod
            def store_file(_repo):
                return str(identities.REPO / "s.env")

            @staticmethod
            def op_account(_repo):
                return "acct"

        # A stand-in `op`: the item holds the old value in its field, and an
        # edit records the document it was given.
        item = {"id": "item-1", "fields": [{"label": "token", "value": "old-value"}]}
        self.op_edits = []

        def op(argv, **kwargs):
            if argv[:1] != ["op"]:
                raise AssertionError(argv)
            if "get" in argv:
                return subprocess.CompletedProcess(argv, 0, json.dumps(item), "")
            if "edit" in argv:
                self.op_edits.append(json.loads(kwargs["input"]))
                return subprocess.CompletedProcess(argv, 0, "", "")
            raise AssertionError(argv)

        values = {"ZAGROS_NB_API_TOKEN": "boot-value", "ZAGROS_PORTAL_NB_TOKEN": "old-value"}
        argv = ["netbird-service-identities.py", "zagros", "--mint"]
        out = io.StringIO()
        import tempfile as _tf
        checkout = _tf.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, checkout)
        with patch.object(identities, "load_registry", return_value=registry), \
                patch.object(identities, "secrets_store", return_value=store), \
                patch.object(identities, "posture", return_value=Posture), \
                patch.object(identities, "load_group", return_value={"site_id": "zagros", "public_mgmt_fqdn": "netbird.zagros.example.org"}), \
                patch.object(identities, "primary_checkout", return_value=pathlib.Path(checkout)), \
                patch.object(identities.subprocess, "run", side_effect=op), \
                patch.object(identities, "envrc_values", return_value=dict(values)), \
                patch.object(identities, "NetBird", NB), \
                patch.object(identities, "verify_owner", side_effect=lambda nb, tok, user, us, **k: (tok in ("boot-value", "new-value"), "stand-in")), \
                patch.object(_sys, "argv", argv), contextlib.redirect_stdout(out):
            rc = identities.main()
        return rc, out.getvalue(), stored

    def test_a_stored_token_this_control_plane_does_not_authenticate_is_minted_again(self):
        for status in (401, 403, 404):
            with self.subTest(status=status):
                rc, out, stored = self.mint(status, user_tokens=False)
                self.assertEqual(rc, 0, out)
                self.assertEqual(stored, {"ZAGROS_PORTAL_NB_TOKEN": "new-value"}, "stored over the old value")
                self.assertIn("minted portal", out)

    def test_a_user_with_no_account_here_is_made_and_minted(self):
        rc, out, stored = self.mint(404, user_tokens=False, user_exists=False)
        self.assertEqual(rc, 0, out)
        self.assertEqual(stored, {"ZAGROS_PORTAL_NB_TOKEN": "new-value"})

    def test_a_user_that_holds_a_token_keeps_it_and_the_run_fails(self):
        rc, out, stored = self.mint(404, user_tokens=True)
        self.assertEqual(rc, 1, out)
        self.assertEqual(stored, {}, "nothing written")
        self.assertIn("FAILED to mint portal: GB-445: ZAGROS_PORTAL_NB_TOKEN is stored but does not authenticate, and "
                      "service user svc-zagros-portal holds a token on this control plane", out)

    def test_under_1password_a_field_holding_a_dead_token_is_replaced(self):
        # The C1 stop: the item's field holds the old token, this control
        # plane answers 404 for it, and the service user holds no token here.
        rc, out, _ = self.mint(404, user_tokens=False, store="1password")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.op_edits), 1, out)
        field = [f for f in self.op_edits[0]["fields"] if f.get("label") == "token"]
        self.assertEqual(field, [{"label": "token", "type": "CONCEALED", "value": "new-value"}])
        self.assertIn("minted portal", out)
        self.assertNotIn("left untouched", out)

    def test_under_1password_a_user_that_holds_a_token_leaves_the_field_untouched(self):
        rc, out, _ = self.mint(404, user_tokens=True, store="1password")
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.op_edits, [], "the field is not edited")
        self.assertIn("FAILED to mint portal: GB-445:", out)

    def test_a_server_error_is_not_read_as_a_dead_token(self):
        rc, out, stored = self.mint(500, user_tokens=False)
        self.assertEqual(stored, {})
        self.assertNotIn("minted portal", out)


if __name__ == "__main__":
    unittest.main()
