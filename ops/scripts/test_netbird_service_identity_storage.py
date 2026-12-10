"""Credential transport regressions; all commands and tokens are synthetic."""
import importlib.util
import json
import os
import pathlib
import stat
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

            class PostureError(Exception):
                pass

            # As ops/secrets/posture.py: a name that holds a value is kept.
            @staticmethod
            def set_values(vals, _repo):
                done = {k: ("kept" if stored.get(k) else "written") for k in vals}
                stored.update({k: v for k, v in vals.items() if done[k] == "written"})
                return done

            @staticmethod
            def values(_repo):
                return dict(stored)

            # The store answers: the token step's wait (GB-453) has its own tests.
            @staticmethod
            def answers(_repo):
                return True, "the secret store answered a read"

            @staticmethod
            def unset_values(names, _repo):
                return {n: ("removed" if stored.pop(n, None) is not None else "absent") for n in names}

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


    def test_a_dead_value_in_a_real_value_store_is_replaced_not_kept(self):
        rc, out, text = self.mint_real_store("ZAGROS_PORTAL_NB_TOKEN=old-value\nOTHER=kept\n")
        self.assertEqual(rc, 0, out)
        self.assertEqual(identities.posture().parse_dotenv(text), {"OTHER": "kept", "ZAGROS_PORTAL_NB_TOKEN": "new-value"})

    def test_a_live_value_in_the_store_other_than_the_one_tested_is_not_replaced(self):
        # The shell's copy is dead; the store's own copy authenticates.
        rc, out, text = self.mint_real_store("ZAGROS_PORTAL_NB_TOKEN=store-live\n")
        self.assertEqual(rc, 1, out)
        self.assertEqual(text, "ZAGROS_PORTAL_NB_TOKEN=store-live\n")
        self.assertIn("other than the one tested", out)
        self.assertEqual(self.minted, [], "nothing minted")

    def mint_real_store(self, store_text):
        # posture.set_values keeps a name that already holds a value; the
        # stand-in above overwrites, so this runs the mint against the real
        # posture module and an env-file store holding the dead token.
        import contextlib
        import io
        import os
        import sys as _sys
        import tempfile as _tf
        real = identities.posture()
        d = _tf.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d)
        f = pathlib.Path(d) / "s.env"
        f.write_text(store_text)
        users = {"svc-zagros-boot": {"id": "u0"}, "svc-zagros-portal": {"id": "u1"}}
        self.minted = minted = []

        class NB:
            def __init__(self, *a, **k):
                pass

            def call(self, method, path, body=None, token=None):
                if path == "/api/groups":
                    return (200 if token in ("boot-value", "new-value", "store-live") else 404), []
                if method == "POST" and path.endswith("/tokens"):
                    minted.append(path)
                    return 200, {"plain_token": "new-value", "id": "t-new"}
                return 404, None

            def users(self):
                return dict(users)

            def tokens(self, user_id):
                return []

        registry = {"identities": {
            "boot": {"bootstrap": True, "token_env": "{SITE}_NB_API_TOKEN", "service_user": "svc-{goatnet}-boot", "required_when": "always"},
            "portal": {"token_env": "{SITE}_PORTAL_NB_TOKEN", "service_user": "svc-{goatnet}-portal", "required_when": "always", "token_name": "portal"}}}
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOAT_SECRET")}
        env.update(GOAT_SECRET_STORE="env-file", GOAT_SECRET_ENV_FILE=str(f))
        out = io.StringIO()
        with patch.dict(os.environ, env, clear=True), \
                patch.object(identities, "load_registry", return_value=registry), \
                patch.object(identities, "load_group", return_value={"site_id": "zagros", "public_mgmt_fqdn": "netbird.zagros.example.org"}), \
                patch.object(identities, "primary_checkout", return_value=pathlib.Path(d)), \
                patch.object(identities, "envrc_values", return_value={"ZAGROS_NB_API_TOKEN": "boot-value", "ZAGROS_PORTAL_NB_TOKEN": "old-value"}), \
                patch.object(identities, "NetBird", NB), \
                patch.object(identities, "verify_owner", side_effect=lambda nb, tok, user, us, **k: (tok in ("boot-value", "new-value"), "stand-in")), \
                patch.object(_sys, "argv", ["netbird-service-identities.py", "zagros", "--mint"]), contextlib.redirect_stdout(out):
            self.assertEqual(real.store(str(identities.REPO)), "env-file")
            rc = identities.main()
        return rc, out.getvalue(), f.read_text()


class VerifyOwner(unittest.TestCase):
    """verify_owner proves a token's owner from NetBird's own last_used stamps,
    each compared with its value before the request, so this machine's clock
    ahead of or behind the control plane's decides nothing (issue #1513)."""

    class Server:
        """A control plane with its own clock: an authenticated request stamps
        the token's last_used with the server's time, never the caller's."""

        def __init__(self, server_now, tokens, owner_of):
            self.now = server_now          # the server's clock, as a datetime
            self.tokens_by_user = tokens   # user id -> [token records]
            self.owner_of = owner_of       # token value -> (user id, token id), or absent
            self.reads = 0

        def tokens(self, user_id):
            self.reads += 1
            return [dict(t) for t in self.tokens_by_user.get(user_id, [])]

        def call(self, method, path, token=None):
            hit = self.owner_of.get(token)
            if hit is None:
                return 401, None
            self.now += identities.dt.timedelta(seconds=1)
            for t in self.tokens_by_user[hit[0]]:
                if t["id"] == hit[1]:
                    t["last_used"] = self.now.isoformat().replace("+00:00", "Z")
            return 200, []

    USERS = {"svc-zagros-portal": {"id": "u-portal"}, "svc-zagros-boot": {"id": "u-boot"}}

    def check(self, skew_s, token, tokens, owner_of):
        dt = identities.dt
        local = dt.datetime.now(dt.timezone.utc)
        server = self.Server(local - dt.timedelta(seconds=skew_s), tokens, owner_of)
        with patch.object(identities.time, "sleep", lambda s: None):
            return identities.verify_owner(server, token, "svc-zagros-portal", self.USERS)

    def stamp(self, minutes_ago, skew_s=0):
        dt = identities.dt
        at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=skew_s) - dt.timedelta(minutes=minutes_ago)
        return at.isoformat().replace("+00:00", "Z")

    def test_the_owners_token_is_proved_with_this_machine_ahead_or_behind(self):
        for skew_s in (-600, -2, 0, 2, 600):  # this machine ahead (+) or behind (-) the control plane
            with self.subTest(skew_s=skew_s):
                tokens = {"u-portal": [{"id": "t1", "last_used": self.stamp(30, skew_s)}]}
                ok, detail = self.check(skew_s, "portal-value", tokens, {"portal-value": ("u-portal", "t1")})
                self.assertTrue(ok, detail)
                self.assertEqual(detail, "belongs to svc-zagros-portal")

    def test_a_token_never_used_before_is_proved_by_its_first_stamp(self):
        tokens = {"u-portal": [{"id": "t1", "last_used": None}]}
        ok, detail = self.check(600, "portal-value", tokens, {"portal-value": ("u-portal", "t1")})
        self.assertTrue(ok, detail)

    def test_another_users_token_is_refused_however_recent_the_owners_last_use(self):
        # The portal user's own token was used seconds before the check (by the server's
        # clock), and this machine is behind: comparing with this machine's time would
        # read that earlier stamp as the check's own and pass the boot token as portal's.
        for skew_s in (-600, -2, 0, 2, 600):
            with self.subTest(skew_s=skew_s):
                tokens = {"u-portal": [{"id": "t1", "last_used": self.stamp(0, skew_s)}],
                          "u-boot": [{"id": "t9", "last_used": None}]}
                ok, detail = self.check(skew_s, "boot-value", tokens, {"boot-value": ("u-boot", "t9")})
                self.assertFalse(ok, detail)
                self.assertIn("not as svc-zagros-portal", detail)

    def test_a_token_that_does_not_authenticate_is_refused(self):
        tokens = {"u-portal": [{"id": "t1", "last_used": None}]}
        ok, detail = self.check(0, "dead-value", tokens, {})
        self.assertEqual((ok, detail), (False, "token does not authenticate (HTTP 401)"))

    def test_tokens_unreadable_before_the_check_prove_nothing(self):
        dt = identities.dt
        server = self.Server(dt.datetime.now(dt.timezone.utc), {"u-portal": []}, {"portal-value": ("u-portal", "t1")})
        server.tokens = lambda user_id: None
        server.call = lambda method, path, token=None: (200, [])
        with patch.object(identities.time, "sleep", lambda s: None):
            ok, detail = identities.verify_owner(server, "portal-value", "svc-zagros-portal", self.USERS)
        self.assertFalse(ok)
        self.assertIn("could not be read before the check", detail)

    def test_a_token_near_expiry_still_fails_its_check(self):
        dt = identities.dt
        soon = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=5)).isoformat().replace("+00:00", "Z")
        tokens = {"u-portal": [{"id": "t1", "last_used": None, "expiration_date": soon}]}
        ok, detail = self.check(0, "portal-value", tokens, {"portal-value": ("u-portal", "t1")})
        self.assertFalse(ok)
        self.assertIn("rotate it", detail)

class ClearStale(unittest.TestCase):
    """Teardown's step for the mint (issue #1525, part 2): each stored token is
    live, stale or not verified against the standing control plane, and a
    stale one is cleared only where --mint wrote it."""

    REGISTRY = {"onepassword": {"account": "acct", "vault": "v"}, "identities": {
        "boot": {"bootstrap": True, "token_env": "{SITE}_NB_API_TOKEN", "service_user": "svc-{goatnet}-boot", "required_when": "always"},
        "portal": {"token_env": "{SITE}_PORTAL_NB_TOKEN", "service_user": "svc-{goatnet}-portal", "required_when": "always", "token_name": "portal",
                   "onepassword": {"item": "{goatnet}-portal", "field": "token"}},
        "guard": {"token_env": "{SITE}_GUARD_NB_TOKEN", "service_user": "svc-{goatnet}-guard", "required_when": "always", "token_name": "guard"},
    }}

    def run_clear(self, values, store="env-file", answers=None, user_tokens=(), users_status=200, store_text=None, refs_text=None,
                  envrc_text=None, tokens_fail=False, shell=None):
        import contextlib
        import io
        import os
        import sys as _sys
        import tempfile as _tf
        answers = answers or {}
        d = pathlib.Path(_tf.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, str(d))
        (d / ".envrc.local.d").mkdir()
        f = d / "s.env"
        if store_text is not None:
            f.write_text(store_text)
        refs = d / ".envrc.local.d" / "30-site-services.refs"
        if refs_text is not None:
            refs.write_text(refs_text)
        self.refs = refs
        envrc = d / ".envrc.local.d" / "30-site-services.envrc"
        if envrc_text is not None:
            envrc.write_text(envrc_text)
            os.chmod(envrc, 0o600)
        self.envrc = envrc
        users = {"svc-zagros-boot": {"id": "u0"}, "svc-zagros-portal": {"id": "u1"}, "svc-zagros-guard": {"id": "u2"}}
        calls = []

        class NB:
            def __init__(self, *a, **k):
                pass

            def call(self, method, path, body=None, token=None):
                calls.append((method, path))
                if method != "GET":
                    raise AssertionError(f"teardown changed the account: {method} {path}")
                return answers.get(token, 200), []

            def users(self):
                if users_status != 200:
                    raise RuntimeError(f"listing service users returned HTTP {users_status}")
                return dict(users)

            def tokens(self, user_id):
                if tokens_fail:
                    return None
                return [{"id": "t"}] if user_id in user_tokens else []

        env = {k: v for k, v in os.environ.items() if not k.startswith(("GOAT_SECRET", "ZAGROS_"))}
        env.update(GOAT_SECRET_STORE=store, GOAT_SECRET_ENV_FILE=str(f), **(shell or {}))
        out = io.StringIO()

        def no_op(argv, **kwargs):
            raise AssertionError(f"teardown ran {argv[:3]}")
        with patch.dict(os.environ, env, clear=True), \
                patch.object(identities, "load_registry", return_value=self.REGISTRY), \
                patch.object(identities, "load_group", return_value={"site_id": "zagros", "public_mgmt_fqdn": "netbird.zagros.example.org"}), \
                patch.object(identities, "primary_checkout", return_value=d), \
                patch.object(identities, "envrc_values", return_value=dict(values)), \
                patch.object(identities, "reference_values", side_effect=lambda names, *a, **k: {x: values[x] for x in names if x in values}), \
                patch.object(identities.subprocess, "run", side_effect=no_op), \
                patch.object(identities, "NetBird", NB), \
                patch.object(_sys, "argv", ["netbird-service-identities.py", "zagros", "--clear-stale", "zagros"]), \
                contextlib.redirect_stdout(out):
            rc = identities.main()
        self.out_envrc = envrc.read_text() if envrc.exists() else None
        return rc, out.getvalue(), (f.read_text() if f.exists() else None), (refs.read_text() if refs.exists() else None)

    BOTH = {"ZAGROS_NB_API_TOKEN": "boot", "ZAGROS_PORTAL_NB_TOKEN": "p-old", "ZAGROS_GUARD_NB_TOKEN": "g-live"}

    def test_a_stale_token_is_cleared_from_the_value_store_and_a_live_one_stays(self):
        rc, out, store, _ = self.run_clear(self.BOTH, answers={"p-old": 404},
                                           store_text="ZAGROS_PORTAL_NB_TOKEN=p-old\nZAGROS_GUARD_NB_TOKEN=g-live\nZAGROS_NB_API_TOKEN=boot\n")
        self.assertEqual(rc, 0, out)
        self.assertEqual(store, "ZAGROS_GUARD_NB_TOKEN=g-live\nZAGROS_NB_API_TOKEN=boot\n")
        self.assertIn("portal                 stale (HTTP 404): cleared from the value store", out)
        self.assertIn("guard                  live: this control plane authenticates it; left in place", out)
        self.assertIn("boot                   bootstrap identity: minted by hand, never cleared here", out)
        self.assertNotIn("p-old", out)
        self.assertNotIn("g-live", out)

    def test_every_rejecting_status_is_stale_and_a_server_error_is_not(self):
        for status, gone in ((401, True), (403, True), (404, True), (500, False), (502, False)):
            with self.subTest(status=status):
                rc, out, store, _ = self.run_clear(self.BOTH, answers={"p-old": status}, store_text="ZAGROS_PORTAL_NB_TOKEN=p-old\n")
                self.assertEqual(rc, 0, out)
                self.assertEqual("ZAGROS_PORTAL_NB_TOKEN" not in store, gone, out)

    def test_a_user_that_holds_a_token_keeps_the_stored_value(self):
        rc, out, store, _ = self.run_clear(self.BOTH, answers={"p-old": 404}, user_tokens=("u1",), store_text="ZAGROS_PORTAL_NB_TOKEN=p-old\n")
        self.assertEqual(rc, 0, out)
        self.assertEqual(store, "ZAGROS_PORTAL_NB_TOKEN=p-old\n")
        self.assertIn("holds a token here", out)

    def test_nothing_is_cleared_when_the_control_plane_cannot_be_trusted(self):
        # A control plane that rejects the bootstrap token too may be broken,
        # not rebuilt: a rejected token proves nothing.
        rc, out, store, _ = self.run_clear(self.BOTH, answers={"p-old": 401}, users_status=401, store_text="ZAGROS_PORTAL_NB_TOKEN=p-old\n")
        self.assertEqual(rc, 0, out)
        self.assertEqual(store, "ZAGROS_PORTAL_NB_TOKEN=p-old\n")
        self.assertIn("not verified: the control plane did not answer the bootstrap token", out)
        no_boot = {k: v for k, v in self.BOTH.items() if k != "ZAGROS_NB_API_TOKEN"}
        rc, out, store, _ = self.run_clear(no_boot, answers={"p-old": 401}, store_text="ZAGROS_PORTAL_NB_TOKEN=p-old\n")
        self.assertEqual(rc, 0, out)
        self.assertEqual(store, "ZAGROS_PORTAL_NB_TOKEN=p-old\n")

    def test_a_stale_bootstrap_token_is_never_cleared(self):
        rc, out, store, _ = self.run_clear({"ZAGROS_NB_API_TOKEN": "boot"}, answers={"boot": 401}, store_text="ZAGROS_NB_API_TOKEN=boot\n")
        self.assertEqual(rc, 0, out)
        self.assertEqual(store, "ZAGROS_NB_API_TOKEN=boot\n")
        self.assertIn("never cleared here", out)

    def test_under_1password_only_the_reference_the_mint_wrote_is_removed(self):
        mine = ("\n# NetBird service identity 'portal' (service user svc-zagros-portal), minted 2026-11-01 by "
                "ops/scripts/netbird-service-identities.py; the value is in 1Password\n"
                'export ZAGROS_PORTAL_NB_TOKEN="op://v/zagros-portal/token"\n')
        other = '# put here by hand\nexport ZAGROS_GUARD_NB_TOKEN="op://v/zagros-guard/token"\n'
        values = {"ZAGROS_NB_API_TOKEN": "boot", "ZAGROS_PORTAL_NB_TOKEN": "p-old", "ZAGROS_GUARD_NB_TOKEN": "g-old"}
        rc, out, _, refs = self.run_clear(values, store="1password", answers={"p-old": 404, "g-old": 404}, refs_text=other + mine)
        self.assertEqual(refs, other, "the mint's block is gone; the hand-written line is untouched")
        self.assertIn("portal                 stale (HTTP 404): cleared from", out)
        self.assertIn("guard                  not verified: ", out)
        self.assertIn("declares ZAGROS_GUARD_NB_TOKEN in a line this tool did not write; left untouched", out)
        self.assertIn("the 1Password items are untouched", out)
        self.assertEqual(rc, 0, "a line the mint did not write is not this step's")
        self.assertEqual(stat.S_IMODE(os.stat(self.refs).st_mode), 0o600)

    def test_a_failed_token_listing_is_not_read_as_no_token(self):
        rc, out, store, _ = self.run_clear(self.BOTH, answers={"p-old": 404}, tokens_fail=True, store_text="ZAGROS_PORTAL_NB_TOKEN=p-old\n")
        self.assertEqual(rc, 0, out)
        self.assertEqual(store, "ZAGROS_PORTAL_NB_TOKEN=p-old\n")
        self.assertIn("portal                 not verified (HTTP 404, and the tokens of svc-zagros-portal could not be listed)", out)

    def test_the_value_tested_is_the_copy_in_the_store_not_the_shell(self):
        # The shell still exports an old token the control plane rejects; the
        # store holds the live one. The live one is what is tested, and stays.
        values = dict(self.BOTH, ZAGROS_PORTAL_NB_TOKEN="p-old-shell")
        rc, out, store, _ = self.run_clear(values, answers={"p-old-shell": 404}, store_text="ZAGROS_PORTAL_NB_TOKEN=p-live\n",
                                           shell={"ZAGROS_PORTAL_NB_TOKEN": "p-old-shell"})
        self.assertEqual(rc, 0, out)
        self.assertEqual(store, "ZAGROS_PORTAL_NB_TOKEN=p-live\n")
        self.assertIn("portal                 live:", out)

    def test_under_an_envrc_store_only_the_identitys_own_block_is_removed(self):
        mine = ("\n# NetBird service identity 'portal' (service user svc-zagros-portal), minted 2026-11-01 by "
                "ops/scripts/netbird-service-identities.py\nexport ZAGROS_PORTAL_NB_TOKEN=\"p-old\"\n")
        # A hand-written export placed under another identity's comment is not
        # that identity's block.
        borrowed = ("\n# NetBird service identity 'portal' (service user svc-zagros-portal), minted 2026-11-01 by "
                    "ops/scripts/netbird-service-identities.py\nexport ZAGROS_GUARD_NB_TOKEN=\"g-old\"\n")
        values = {"ZAGROS_NB_API_TOKEN": "boot"}
        for store in ("openbao", "env"):
            with self.subTest(store=store):
                rc, out, _, _ = self.run_clear(values, store=store, answers={"p-old": 401, "g-old": 401}, envrc_text="A=1\n" + mine + borrowed)
                self.assertEqual(rc, 0, out)
                self.assertEqual(self.out_envrc, "A=1\n" + borrowed)
                self.assertEqual(stat.S_IMODE(os.stat(self.envrc).st_mode), 0o600)
                self.assertIn("portal                 stale (HTTP 401): cleared from", out)
                self.assertIn("guard                  not verified: ", out)
                self.assertNotIn("g-old", out)

    def test_the_goatnet_name_must_be_repeated(self):
        import sys as _sys
        with patch.object(_sys, "argv", ["x", "zagros", "--clear-stale", "other"]), \
                patch.object(identities, "load_registry", return_value=self.REGISTRY), \
                patch.object(identities, "secrets_store", return_value="env-file"), \
                patch.object(identities, "load_group", return_value={"site_id": "zagros", "public_mgmt_fqdn": "n.example.org"}), \
                patch.object(identities, "primary_checkout", return_value=pathlib.Path("/nonexistent")), \
                patch.object(identities, "envrc_values", return_value={}), \
                self.assertRaises(SystemExit) as e:
            identities.main()
        self.assertEqual(e.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
