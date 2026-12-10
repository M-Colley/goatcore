"""The evidence bundle and the verdict rule of a federation acceptance run."""
import base64
import importlib.util
import io
import json
import os
from pathlib import Path
import contextlib
import tempfile
import unittest
import unittest.mock

_spec = importlib.util.spec_from_file_location("acceptance_evidence", Path(__file__).with_name("acceptance_evidence.py"))
ev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ev)

T = "2026-11-09T00:00:00Z"


def check(name, verdict, reason="why", required=True, direction="inbound"):
    return ev.make_check(name, direction, verdict, reason, T, ended=T, required=required)


class Verdict(unittest.TestCase):
    def test_all_required_pass_is_pass(self):
        self.assertEqual(ev.overall([check("a", "PASS"), check("b", "PASS")])[:2], ("PASS", 0))

    def test_any_fail_is_fail_even_beside_blocked(self):
        v = ev.overall([check("a", "PASS"), check("b", "BLOCKED"), check("c", "FAIL")])
        self.assertEqual(v[:2], ("FAIL", 1))
        self.assertIn("c", v[2])

    def test_a_failed_optional_check_still_fails(self):
        self.assertEqual(ev.overall([check("a", "PASS"), check("b", "FAIL", required=False)])[:2], ("FAIL", 1))

    def test_blocked_or_skipped_required_check_is_incomplete(self):
        for v in ("BLOCKED", "SKIP"):
            with self.subTest(v=v):
                verdict = ev.overall([check("a", "PASS"), check("b", v)])
                self.assertEqual(verdict[:2], ("INCOMPLETE", 3))
                self.assertIn("b", verdict[2])

    def test_optional_skip_does_not_block(self):
        self.assertEqual(ev.overall([check("a", "PASS"), check("b", "SKIP", required=False)])[:2], ("PASS", 0))

    def test_nothing_required_proves_nothing(self):
        self.assertEqual(ev.overall([])[:2], ("INCOMPLETE", 3))
        self.assertEqual(ev.overall([check("a", "NOT APPLICABLE", required=False)])[:2], ("INCOMPLETE", 3))

    def test_not_applicable_beside_passes_is_pass(self):
        self.assertEqual(ev.overall([check("a", "PASS"), check("b", "NOT APPLICABLE", required=False)])[:2], ("PASS", 0))


class Pending(unittest.TestCase):
    """PENDING: a required check whose evidence a later run decides. It is never a pass."""

    def test_pending_beside_passes_is_incomplete_never_pass(self):
        verdict = ev.overall([check("a", "PASS"), check("b", "PENDING", reason="pending: edge-trace")])
        self.assertEqual(verdict[:2], ("INCOMPLETE", 3))
        self.assertIn("pending", verdict[2])
        self.assertIn("b", verdict[2])

    def test_a_fail_beside_pending_is_fail(self):
        self.assertEqual(ev.overall([check("a", "FAIL"), check("b", "PENDING")])[:2], ("FAIL", 1))

    def test_the_why_names_pending_and_unrun_checks_apart(self):
        why = ev.overall([check("a", "PASS"), check("b", "PENDING"), check("c", "BLOCKED")])[2]
        self.assertIn("1 required check(s) did not run: c", why)
        self.assertIn("1 check(s) pending a later run: b", why)

    def test_pending_is_required_and_needs_a_reason(self):
        with self.assertRaises(ev.Malformed):
            check("a", "PENDING", required=False)
        with self.assertRaises(ev.Malformed):
            check("a", "PENDING", reason=" ")

    def test_pending_is_counted_and_shown(self):
        b = {"counts": ev.counts([check("a", "PASS"), check("b", "PENDING")]), "run": {"us": "xaa"},
             "verdict": "INCOMPLETE"}
        self.assertEqual((b["counts"]["PENDING"], b["counts"]["PASS"]), (1, 1))
        text = ev.console(b)
        self.assertIn("acceptance-counts: pass=1 fail=0 skip=0 as=xaa blocked=0 not_applicable=0 pending=1", text)
        self.assertIn("1 PENDING", text)


class Records(unittest.TestCase):
    def test_a_required_check_cannot_be_not_applicable(self):
        with self.assertRaises(ev.Malformed):
            check("a", "NOT APPLICABLE")

    def test_anything_but_pass_needs_a_reason(self):
        for v in ("FAIL", "BLOCKED", "SKIP"):
            with self.subTest(v=v), self.assertRaises(ev.Malformed):
                check("a", v, reason=" ")
        self.assertEqual(check("a", "PASS", reason="")["verdict"], "PASS")

    def test_unknown_words_are_refused(self):
        with self.assertRaises(ev.Malformed):
            check("a", "pass")
        with self.assertRaises(ev.Malformed):
            check("a", "PASS", direction="sideways")
        with self.assertRaises(ev.Malformed):
            check("a b", "PASS")

    def test_observations_round_trip_through_the_shell_encoding(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "obs")
            with open(p, "w") as f:
                for k, v in (("trace", "line one\nline two"), ("received", "")):
                    f.write("%s\t%s\n" % (k, base64.b64encode(v.encode()).decode()))
            self.assertEqual(ev.read_obs(p), {"trace": "line one\nline two", "received": ""})


class RestValue(unittest.TestCase):
    """A surface that cannot be read must never look like a key that is absent."""

    def test_a_row_is_decoded(self):
        self.assertEqual(ev.rest_value('[{"key":"k","value":"aGVsbG8=","encoding":"zenoh/bytes"}]\n200'), b"hello")
        self.assertEqual(ev.rest_value('[{"key":"k","value":"in-acc-1","encoding":"text/plain"}]\n200'), b"in-acc-1")
        self.assertEqual(ev.rest_value('[{"key":"k","value":{"a":1},"encoding":"application/json"}]\n200'), b'{"a":1}')
        # Spacing is the server's business; the old grep missed `"value": "..."`.
        self.assertEqual(ev.rest_value('[{"key": "k", "value": "aGVsbG8=", "encoding": "zenoh/bytes"}]\n200'), b"hello")

    def test_no_row_is_empty_and_readable(self):
        self.assertEqual(ev.rest_value("[]\n200"), b"")

    def test_unreadable_answers_raise(self):
        for text in ("\n000", "\n500", "<html>proxy error</html>\n200", '{"error":"x"}\n200', "[1]\n200", ""):
            with self.subTest(text=text), self.assertRaises(ev.Unreadable):
                ev.rest_value(text)


ZID = "2b764bf382b5ca380b0cc1ba6fda9a4d"
ROUTER = [{"key": "@/%s/router" % ZID, "value": {"zid": ZID}, "encoding": "application/json"}]


def sub(expr, clients, routers=(ZID,), peers=()):
    return {"key": "@/%s/router/subscriber/%s" % (ZID, expr),
            "value": {"clients": list(clients), "peers": list(peers), "routers": list(routers)},
            "encoding": "application/json", "timestamp": None}


class PersistenceScope(unittest.TestCase):
    """Rows in the shape zenoh 1.9's admin space answers `@/*/router/subscriber/<key>`."""
    KEY = "from/xab/all/acceptance/acc-1/persist"

    def test_the_store_alone_is_ready(self):
        outcome, _, d = ev.persistence_scope(self.KEY, ROUTER, [sub("from/xab/**", [ZID])])
        self.assertEqual(outcome, "ready")
        self.assertEqual(d["store_subscriptions"], ["from/xab/**"])

    def test_another_session_on_the_key_is_diagnostic(self):
        other = "1375ec569946d705c1114088d163b367"
        outcome, reason, d = ev.persistence_scope(self.KEY, ROUTER, [sub("from/xab/**", [ZID]),
                                                                    sub("from/xab/all/**", [other])])
        self.assertEqual(outcome, "diagnostic")
        self.assertIn(other, reason)
        outcome, _, _ = ev.persistence_scope(self.KEY, ROUTER, [sub("from/xab/**", [ZID]), sub("from/**", [], peers=[other])])
        self.assertEqual(outcome, "diagnostic")

    def test_a_subscriber_that_does_not_match_the_key_is_ignored(self):
        rows = [sub("from/xab/**", [ZID]), sub("from/xab/**/fedcheck/*", ["1375ec569946d705c1114088d163b367"])]
        self.assertEqual(ev.persistence_scope(self.KEY, ROUTER, rows)[0], "ready")

    def test_no_store_and_a_closed_admin_space_are_told_apart(self):
        self.assertEqual(ev.persistence_scope(self.KEY, ROUTER, [])[0], "no-storage")
        self.assertEqual(ev.persistence_scope(self.KEY, ROUTER, [sub("from/xab/other/**", [ZID])])[0], "no-storage")
        self.assertEqual(ev.persistence_scope(self.KEY, [], [])[0], "closed")

    def test_a_remote_router_is_recorded_not_counted(self):
        rows = [sub("from/xab/**", [ZID], routers=(ZID, "e" * 32))]
        outcome, _, d = ev.persistence_scope(self.KEY, ROUTER, rows)
        self.assertEqual(outcome, "ready")
        self.assertEqual(d["remote_routers"], [{"expr": "from/xab/**", "router": "e" * 32}])

    def test_key_matching(self):
        for expr, key, want in (("from/xab/**", "from/xab", True), ("from/xab/**", "from/xab/a/b", True),
                                ("from/*/all/**", "from/xab/all/x", True), ("from/xab/*", "from/xab/a/b", False),
                                ("from/xa*/**", "from/xab/q", True), ("from/xac/**", "from/xab/q", False)):
            with self.subTest(expr=expr, key=key):
                self.assertEqual(ev.key_matches(expr, key), want)


class PersistenceInputs(unittest.TestCase):
    def run_scope(self, router, subscribers):
        with tempfile.TemporaryDirectory() as d:
            paths = [os.path.join(d, name) for name in ("router", "subscribers")]
            for path, text in zip(paths, (router, subscribers)):
                if text is not None:
                    with open(path, "w") as f:
                        f.write(text)
            opened = []

            def tracked_open(*args, **kwargs):
                f = open(*args, **kwargs)
                opened.append(f)
                return f

            out = io.StringIO()
            try:
                with unittest.mock.patch.object(ev, "open", tracked_open, create=True), contextlib.redirect_stdout(out):
                    rc = ev.main(["persistence-scope", "--key", PersistenceScope.KEY,
                                  "--router", paths[0], "--subscribers", paths[1]])
                for f in opened:
                    self.assertTrue(f.closed, "persistence-scope left an input file open")
                return rc, json.loads(out.getvalue())
            finally:
                for f in opened:
                    f.close()

    def test_cli_closes_inputs_and_preserves_scope_outcomes(self):
        store = sub("from/xab/**", [ZID])
        diagnostic = sub("from/xab/all/**", ["e" * 32])
        for router, subscribers, outcome, rc in (
                (ROUTER, [store], "ready", 0),
                (ROUTER, [], "no-storage", 1),
                ([], [], "closed", 4),
                (ROUTER, [store, diagnostic], "diagnostic", 5)):
            with self.subTest(outcome=outcome):
                actual_rc, result = self.run_scope(json.dumps(router) + "\n200", json.dumps(subscribers) + "\n200")
                self.assertEqual((actual_rc, result["outcome"]), (rc, outcome))

    def test_cli_closes_inputs_when_either_cannot_be_read_or_parsed(self):
        valid = json.dumps(ROUTER) + "\n200"
        for bad in (None, "\n500", "not JSON\n200"):
            for router, subscribers in ((bad, valid), (valid, bad)):
                with self.subTest(router=router, subscribers=subscribers):
                    rc, result = self.run_scope(router, subscribers)
                    self.assertEqual((rc, result["outcome"]), (4, "unreadable"))
                    self.assertIn("the receiving core's admin space", result["reason"])


class Bundle(unittest.TestCase):
    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = ev.main(list(argv))
        return rc, out.getvalue()

    def test_record_then_finalize_writes_the_bundle(self):
        with tempfile.TemporaryDirectory() as d:
            ag = os.path.join(d, "agreement.json")
            with open(ag, "w") as f:
                json.dump({"spec": "federation-agreement/v1", "expires": "2026-12-01"}, f)
            checks = os.path.join(d, "checks.jsonl")
            self.assertEqual(self.run_cli("record", checks, "--name", "delivery/inbound/release/all", "--direction",
                                          "inbound", "--tier", "positive", "--verdict", "PASS", "--started", T)[0], 0)
            self.assertEqual(self.run_cli("record", checks, "--name", "spire", "--direction", "local", "--verdict",
                                          "SKIP", "--reason", "not configured", "--started", T)[0], 0)
            out = os.path.join(d, "evidence", "acceptance")
            rc, text = self.run_cli("finalize", checks, "--out", out, "--agreement", ag, "--us", "xaa", "--them", "xab",
                                    "--run-id", "acc-1", "--started", T, "--inputs", "theirs_rest=1", "spire=0")
            self.assertEqual(rc, 3)
            self.assertIn("acceptance-counts: pass=1 fail=0 skip=1 as=xaa blocked=0 not_applicable=0", text)
            self.assertIn("ACCEPTANCE FAILED", text)
            b = json.loads(Path(os.path.join(out, "result.json")).read_text())
            self.assertEqual(b["schema"], "goat-federation-acceptance/v1")
            self.assertEqual((b["verdict"], b["exit"]), ("INCOMPLETE", 3))
            self.assertEqual(b["inputs"], {"theirs_rest": True, "spire": False})
            self.assertTrue(b["agreement"]["sha256"].startswith("sha256:"))
            self.assertEqual([c["name"] for c in b["checks"]], ["delivery/inbound/release/all", "spire"])
            for c in b["checks"]:
                for field in ("name", "direction", "verdict", "reason", "started_at", "ended_at", "observations", "required"):
                    self.assertIn(field, c)
            self.assertTrue(os.path.exists(os.path.join(out, "history", "acc-1.json")))
            self.assertIn("| SKIP | local | `spire` |", Path(os.path.join(out, "summary.md")).read_text())

    def test_a_malformed_record_is_refused_and_not_written(self):
        with tempfile.TemporaryDirectory() as d:
            checks = os.path.join(d, "checks.jsonl")
            rc, _ = self.run_cli("record", checks, "--name", "a", "--direction", "inbound", "--verdict", "FAIL",
                                 "--started", T)
            self.assertEqual(rc, 2)
            self.assertFalse(os.path.exists(checks) and Path(checks).read_text().strip())

    def test_missing_or_invalid_agreement_metadata_keeps_the_check_verdict(self):
        with tempfile.TemporaryDirectory() as d:
            agreement = os.path.join(d, "agreement.json")
            for text in (None, "not JSON", "{}"):
                if text is not None:
                    with open(agreement, "w") as f:
                        f.write(text)
                for verdict, expected in (("PASS", ("PASS", 0)), ("FAIL", ("FAIL", 1)),
                                          ("BLOCKED", ("INCOMPLETE", 3))):
                    with self.subTest(agreement=text, verdict=verdict):
                        checks = [check("delivery", verdict)]
                        b = ev.bundle(checks, agreement, "xaa", "xab", "acc-1", T, {}, ended=T)
                        self.assertEqual((b["verdict"], b["exit"]), expected)
                        self.assertEqual(b["checks"], checks)
                        self.assertIsNone(b["agreement"]["spec"])
                        self.assertIsNone(b["agreement"]["expires"])
                        digest = ev.sha256_file(agreement) if text is not None else None
                        self.assertEqual(b["agreement"]["sha256"], digest)

    def test_an_unwritable_bundle_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            blocker = os.path.join(d, "file")
            open(blocker, "w").close()
            rc, _ = self.run_cli("finalize", os.path.join(d, "none.jsonl"), "--out", os.path.join(blocker, "x"),
                                 "--agreement", blocker, "--us", "xaa", "--them", "xab", "--run-id", "r", "--started", T)
            self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
