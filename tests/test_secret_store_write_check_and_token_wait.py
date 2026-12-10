"""A stand-up checks that the secret store takes a write before phase 1, and the
token step waits for a store that stopped answering instead of minting a token
it must delete again (GB-453).

The write check leaves the store as it found it: a 1Password store gets one
scratch item, deleted again, and never a touch on a real item; a values file is
only tested for write access."""
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import tempfile
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


posture = load("posture", "ops/secrets/posture.py")
mint = load("netbird_service_identities", "ops/scripts/netbird-service-identities.py")


def env(**extra):
    base = {"PATH": os.environ.get("PATH", ""), "GOAT_SECRET_STORE": "1password", "OP_ACCOUNT": "example.1password.com"}
    base.update(extra)
    return unittest.mock.patch.dict(os.environ, base, clear=True)


class FakeVault:
    """A 1Password vault as `op item create/delete` sees it."""

    def __init__(self, items=None, create="ok", delete="ok"):
        self.items = dict(items or {})
        self.create, self.delete = create, delete
        self.calls = []

    def run(self, cmd, **kw):
        self.calls.append(cmd)
        assert kw.get("stdin") == subprocess.DEVNULL and kw.get("timeout", 0) > 0, kw
        verb = cmd[cmd.index("item") + 1]
        if verb == "create":
            if self.create == "timeout":
                raise subprocess.TimeoutExpired(cmd, kw["timeout"])
            if self.create == "refused":
                return subprocess.CompletedProcess(cmd, 1, "", "no permission")
            title = cmd[cmd.index("--title") + 1]
            self.items["id-" + title] = title
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"id": "id-" + title, "title": title}), "")
        if verb == "delete":
            if self.delete == "refused":
                return subprocess.CompletedProcess(cmd, 1, "", "no permission")
            self.items.pop(cmd[cmd.index("delete") + 1], None)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        raise AssertionError(f"unexpected op call {cmd}")


REAL = {"id-real": "netbird-zagros-infra"}


class WriteCheck(unittest.TestCase):
    def check(self, vault, **extra):
        with env(**extra):
            return posture.writable(str(ROOT), vault="goat-site-services", run=vault.run)

    def test_a_scratch_item_is_created_and_deleted_and_the_vault_is_as_it_was(self):
        v = FakeVault(REAL)
        ok, text = self.check(v)
        self.assertTrue(ok, text)
        self.assertEqual(v.items, REAL)
        created = v.calls[0]
        self.assertIn("goat-site-services", created)
        title = created[created.index("--title") + 1]
        self.assertRegex(title, r"^goatbuilder-write-check-\d{8}T\d{6}Z-[0-9a-f]{6}$", "the name says what it is and when")
        self.assertTrue(all("id-real" not in c and "netbird-zagros-infra" not in c for c in v.calls), v.calls)

    def test_a_refused_write_fails_and_leaves_the_vault_as_it_was(self):
        v = FakeVault(REAL, create="refused")
        ok, text = self.check(v)
        self.assertFalse(ok)
        self.assertIn("refused a write", text)
        self.assertEqual(v.items, REAL)

    def test_a_store_that_waits_fails_and_leaves_the_vault_as_it_was(self):
        v = FakeVault(REAL, create="timeout")
        ok, text = self.check(v)
        self.assertFalse(ok)
        self.assertIn("did not take a write", text)
        self.assertEqual(v.items, REAL)

    def test_a_scratch_item_that_cannot_be_deleted_is_a_failure_naming_it(self):
        v = FakeVault(REAL, delete="refused")
        ok, text = self.check(v)
        self.assertFalse(ok)
        left = set(v.items) - set(REAL)
        self.assertEqual(len(left), 1, "only the scratch item is left, and nothing real changed")
        self.assertEqual({k: v.items[k] for k in REAL}, REAL)
        self.assertIn(v.items[left.pop()], text, "the message names the item to delete")

    def test_an_opt_out_and_no_declared_vault_are_not_asked(self):
        boom = unittest.mock.Mock(side_effect=AssertionError("the store must not be called"))
        with env(GOAT_STORE_PROBE="0"):
            self.assertEqual(posture.writable(str(ROOT), vault="v", run=boom), (True, "not asked"))
        with env(), tempfile.TemporaryDirectory() as d:
            ok, text = posture.writable(d, run=boom)
        self.assertTrue(ok)
        self.assertIn("not asked", text)

    def test_the_vault_is_the_one_the_service_tokens_go_to(self):
        self.assertEqual(posture.token_vault(str(ROOT)), "goat-site-services")

    def test_a_values_file_is_judged_by_its_directory_and_nothing_is_written(self):
        # The store writes a new file beside the old one and renames it into place,
        # so the file's own mode does not matter and the directory's does.
        with tempfile.TemporaryDirectory() as d:
            sub = pathlib.Path(d) / "store"
            sub.mkdir()
            f = sub / "s.env"
            f.write_text("A=1\n")
            with env(GOAT_SECRET_STORE="env-file", GOAT_SECRET_ENV_FILE=str(f)):
                f.chmod(0o400)
                self.assertTrue(posture.writable(str(ROOT))[0], "a read-only file in a writable directory is replaced")
                posture._write_dotenv(str(f), ["A=2"])
                self.assertEqual(f.read_text(), "A=2\n", "the store's own write agrees")
                f.write_text("A=1\n")
                if os.geteuid() != 0:
                    sub.chmod(0o555)
                    try:
                        ok, text = posture.writable(str(ROOT))
                        self.assertFalse(ok)
                        self.assertIn("is not writable", text)
                        with self.assertRaises(OSError, msg="the store's own write agrees"):
                            posture._write_dotenv(str(f), ["A=3"])
                    finally:
                        sub.chmod(0o755)
            self.assertEqual(f.read_text(), "A=1\n", "the check writes nothing")
            self.assertEqual(sorted(x.name for x in sub.iterdir()), ["s.env"], "and leaves no file behind")

    def test_before_the_values_file_exists_its_nearest_directory_decides(self):
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "not-yet" / "s.env"
            with env(GOAT_SECRET_STORE="env-file", GOAT_SECRET_ENV_FILE=str(f)):
                self.assertTrue(posture.writable(str(ROOT))[0])
            self.assertFalse(f.parent.exists(), "the check creates nothing")

    def _init(self, d, names):
        f = pathlib.Path(d) / "store" / "secrets.env"
        with env(GOAT_SECRET_STORE="env-file", GOAT_SECRET_ENV_FILE=str(f)), \
                unittest.mock.patch.object(posture, "bindings_for", lambda g, r=None: names), \
                unittest.mock.patch.object(posture.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0)):
            return f, posture.init("zagros", str(f), False, d, if_env_file=True)

    def test_an_init_re_run_that_changes_nothing_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            f, rc = self._init(d, {"ZAGROS_PG_PASS"})
            self.assertEqual(rc, 0)
            before = (f.stat().st_ino, f.read_text())
            if os.geteuid() != 0:
                f.parent.chmod(0o555)
            try:
                _, rc = self._init(d, {"ZAGROS_PG_PASS"})
            finally:
                f.parent.chmod(0o755)
            self.assertEqual(rc, 0, "a store that needs no write is not refused by init")
            self.assertEqual((f.stat().st_ino, f.read_text()), before, "the file was not replaced")

    def test_an_init_that_cannot_write_is_gb_453_not_a_traceback(self):
        if os.geteuid() == 0:
            self.skipTest("root writes a read-only directory")
        with tempfile.TemporaryDirectory() as d:
            f, _ = self._init(d, {"ZAGROS_PG_PASS"})
            f.parent.chmod(0o555)
            try:
                with self.assertRaises(posture.PostureError) as e:
                    self._init(d, {"ZAGROS_PG_PASS", "ZAGROS_NEW_PASS"})
            finally:
                f.parent.chmod(0o755)
            self.assertIn("GB-453", str(e.exception))
            self.assertEqual(sorted(x.name for x in f.parent.iterdir()), ["secrets.env"])

    def test_doctor_shows_the_row(self):
        src = (ROOT / "ops/secrets/posture.py").read_text()
        self.assertIn('"secrets:writable"', src)


class FakePosture:
    def __init__(self, answers):
        self.seq = list(answers)
        self.asked = 0

    def answers(self, repo):
        self.asked += 1
        ok = self.seq.pop(0) if self.seq else self.seq_last
        return (ok, "the secret store answered a read") if ok else (False, "the secret store did not answer a read in 30 s: 1Password (unlock the desktop app)")


class TokenStepWait(unittest.TestCase):
    def test_a_store_that_answers_is_asked_once_and_nothing_waits(self):
        p = FakePosture([True])
        mint.wait_for_store(p, "1password", terminal=lambda: self.fail("no terminal is opened"))
        self.assertEqual(p.asked, 1)

    def test_with_yes_or_no_terminal_it_fails_at_once_naming_the_store(self):
        p = FakePosture([False])
        with self.assertRaises(RuntimeError) as e:
            mint.wait_for_store(p, "1password", terminal=lambda: None)
        self.assertIn("GB-453", str(e.exception))
        self.assertIn("1Password", str(e.exception))
        self.assertIn("Nothing was minted", str(e.exception))
        self.assertEqual(p.asked, 1)

    def test_assume_yes_means_no_terminal(self):
        with unittest.mock.patch.dict(os.environ, {"GOAT_ASSUME_YES": "1"}):
            self.assertIsNone(mint._terminal())

    def test_it_waits_says_why_and_continues_when_the_store_is_restored(self):
        p = FakePosture([False, False, True])
        tty = io.StringIO()
        tty.close = lambda: None
        mint.wait_for_store(p, "1password", terminal=lambda: tty, sleep_until=lambda t, w: None)
        out = tty.getvalue()
        self.assertIn("GB-453", out)
        self.assertIn("unlock the 1Password desktop app", out)
        self.assertNotIn("did not answer a read in 30 s", out, "nothing the store returned is printed")
        self.assertIn("press Enter", out)
        self.assertIn("answers again", out)
        self.assertEqual(p.asked, 3)

    def test_it_gives_up_at_the_limit(self):
        p = FakePosture([False])
        p.seq_last = False
        now = [0.0]
        def sleep(t, w):
            now[0] += w
        tty = io.StringIO()
        tty.close = lambda: None
        with self.assertRaises(RuntimeError) as e:
            mint.wait_for_store(p, "1password", terminal=lambda: tty, sleep_until=sleep, clock=lambda: now[0])
        self.assertIn("Waited", str(e.exception))
        self.assertLessEqual(now[0], mint.STORE_WAIT_SECONDS)

    def test_a_store_without_a_session_is_not_asked(self):
        p = FakePosture([])
        mint.wait_for_store(p, "env-file", terminal=lambda: self.fail("no terminal"))
        self.assertEqual(p.asked, 0)

    def test_the_store_is_asked_before_a_service_user_or_token_is_created(self):
        src = (ROOT / "ops/scripts/netbird-service-identities.py").read_text()
        body = src[src.index("def main"):]
        self.assertLess(body.index("wait_for_store(p, store)"), body.index('nb.call("POST", "/api/users"'))
        self.assertLess(body.index("wait_for_store(p, store)"), body.index('/tokens",'))


class Wiring(unittest.TestCase):
    def test_the_gate_before_phase_1_checks_a_write(self):
        src = (ROOT / "ops/scripts/standup-required-inputs.py").read_text()
        self.assertIn("p.writable(", src)
        self.assertIn("GB-453", src)

    def test_yes_reaches_the_steps(self):
        src = (ROOT / "crates/goatbuilder/src/main.rs").read_text()
        self.assertIn('set_var("GOAT_ASSUME_YES", "1")', src)

    def test_the_code_is_in_the_catalog(self):
        self.assertIn("- code: GB-453", (ROOT / "ops/errors/catalog.yaml").read_text())


if __name__ == "__main__":
    unittest.main()
