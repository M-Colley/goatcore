"""Tests for ops/scripts/goatnet-lock.py (the goatnet mutation lock).

Each test builds a bare "origin" repository and one or more clones of it, as
two operators' checkouts of the same overlay would be, so the lock's
compare-and-swap is exercised through real git pushes.
"""
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import textwrap
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("goatnet_lock", HERE / "goatnet-lock.py")
gl = importlib.util.module_from_spec(spec)
sys.modules["goatnet_lock"] = gl
spec.loader.exec_module(gl)

GOATBUILDER_YAML = textwrap.dedent("""\
    schema: 1
    environments:
      - name: alpha_net
        converger: push-ansible
        groups: [alpha_hosts, alpha_b_hosts]
      - name: beta_net
        converger: push-ansible
        groups: [beta_hosts]
    """)

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_NOSYSTEM": "1", "HOME": tempfile.gettempdir(),
}


def git(cwd, *args):
    env = dict(os.environ, **GIT_ENV)
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


class Overlay:
    """A bare origin and N checkouts of it, each with ops/goatbuilder/goatbuilder.yaml."""

    def __init__(self, n=2):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.origin = root / "origin.git"
        git(root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        seed = root / "seed"
        git(root, "init", "-q", "-b", "main", str(seed))
        (seed / "ops/goatbuilder").mkdir(parents=True)
        (seed / "ops/goatbuilder/goatbuilder.yaml").write_text(GOATBUILDER_YAML)
        git(seed, "add", "-A")
        git(seed, "commit", "-q", "-m", "seed")
        git(seed, "remote", "add", "origin", str(self.origin))
        git(seed, "push", "-q", "origin", "main")
        self.clones = []
        for i in range(n):
            c = root / f"clone{i}"
            git(root, "clone", "-q", str(self.origin), str(c))
            self.clones.append(c)

    def close(self):
        self.tmp.cleanup()


def store(clone):
    return gl.Store.open(Path(clone), env=dict(GIT_ENV))


def who(holder, session=""):
    return gl.Holder(holder, session)


class LockTest(unittest.TestCase):
    def setUp(self):
        self.o = Overlay()
        self.a, self.b = self.o.clones
        self.addCleanup(self.o.close)
        gl.bus_post = lambda *_a, **_k: None  # best effort; never reached in tests

    def test_take_then_status_shows_the_holder(self):
        r = gl.take(store(self.a), "alpha_net", who("ann", "s1"), "rebuild core-a", timedelta(hours=2))
        self.assertEqual(r.code, 0, r.text)
        rec = store(self.b).read("alpha_net")
        self.assertEqual(rec["holder"], "ann")
        self.assertEqual(rec["session"], "s1")
        self.assertEqual(rec["purpose"], "rebuild core-a")

    def test_a_second_holder_is_refused_while_held(self):
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=2))
        r = gl.take(store(self.b), "alpha_net", who("bob", "s2"), "p2", timedelta(hours=1))
        self.assertEqual(r.code, gl.HELD)
        self.assertIn("GB-510", r.text)
        self.assertIn("ann", r.text)

    def test_check_passes_for_the_holder_and_refuses_others(self):
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=2))
        self.assertEqual(gl.check(store(self.b), "alpha_net", who("ann", "s1")).code, 0)
        self.assertEqual(gl.check(store(self.b), "alpha_net", who("bob", "s2")).code, gl.HELD)

    def test_a_free_goatnet_passes_and_other_goatnets_are_independent(self):
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=2))
        self.assertEqual(gl.check(store(self.b), "beta_net", who("bob")).code, 0)
        self.assertEqual(gl.take(store(self.b), "beta_net", who("bob"), "p", timedelta(hours=1)).code, 0)

    def test_release_frees_it_and_only_the_holder_may_release(self):
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=2))
        self.assertEqual(gl.release(store(self.b), "alpha_net", who("bob", "s2")).code, gl.HELD)
        self.assertEqual(gl.release(store(self.a), "alpha_net", who("ann", "s1")).code, 0)
        self.assertIsNone(store(self.b).read("alpha_net"))
        self.assertEqual(gl.check(store(self.b), "alpha_net", who("bob", "s2")).code, 0)

    def test_an_expired_lock_does_not_hold(self):
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=2))
        later = datetime.now(timezone.utc) + timedelta(hours=3)
        self.assertEqual(gl.check(store(self.b), "alpha_net", who("bob"), now=later).code, 0)
        r = gl.take(store(self.b), "alpha_net", who("bob"), "p2", timedelta(hours=1), now=later)
        self.assertEqual(r.code, 0, r.text)
        self.assertEqual(store(self.a).read("alpha_net")["holder"], "bob")

    def test_break_needs_a_reason_and_is_recorded(self):
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=2))
        with self.assertRaises(ValueError):
            gl.force_break(store(self.b), "alpha_net", who("bob"), "  ")
        r = gl.force_break(store(self.b), "alpha_net", who("bob"), "ann's laptop died mid-run")
        self.assertEqual(r.code, 0, r.text)
        self.assertIsNone(store(self.a).read("alpha_net"))
        log = store(self.a).history()
        self.assertIn("ann's laptop died mid-run", log)
        self.assertIn("bob", log)

    def test_a_race_has_exactly_one_winner(self):
        # Both read the free state, then both try to write: the second push is
        # not a fast-forward and is refused, so the loser re-reads and sees the winner.
        sa, sb = store(self.a), store(self.b)
        base_a, base_b = sa.fetch(), sb.fetch()
        self.assertEqual(base_a, base_b)
        ok_a = sa.write("alpha_net", gl.record(who("ann", "s1"), "p", timedelta(hours=1)), base_a, "take")
        ok_b = sb.write("alpha_net", gl.record(who("bob", "s2"), "p", timedelta(hours=1)), base_b, "take")
        self.assertTrue(ok_a)
        self.assertFalse(ok_b)
        r = gl.take(sb, "alpha_net", who("bob", "s2"), "p", timedelta(hours=1))
        self.assertEqual(r.code, gl.HELD)
        self.assertEqual(store(self.b).read("alpha_net")["holder"], "ann")

    def test_an_unreadable_store_fails_closed(self):
        git(self.b, "remote", "set-url", "origin", str(Path(self.o.tmp.name) / "no-such-origin.git"))
        r = gl.check(store(self.b), "alpha_net", who("bob"))
        self.assertEqual(r.code, gl.UNREADABLE)
        self.assertIn("GB-517", r.text)
        self.assertEqual(gl.take(store(self.b), "alpha_net", who("bob"), "p", timedelta(hours=1)).code, gl.UNREADABLE)

    def test_a_corrupt_record_fails_closed(self):
        s = store(self.a)
        base = s.fetch()
        s.write_raw("alpha_net", "{not json", base, "corrupt")
        self.assertEqual(gl.check(store(self.b), "alpha_net", who("bob")).code, gl.UNREADABLE)

    def test_groups_map_to_their_goatnet(self):
        envs = gl.environments(Path(self.a))
        self.assertEqual(gl.envs_for_groups(envs, {"alpha_b_hosts", "unrelated"}), {"alpha_net"})
        self.assertEqual(gl.envs_for_groups(envs, {"beta_hosts"}), {"beta_net"})
        self.assertEqual(gl.envs_for_groups(envs, {"nothing_hosts"}), set())

    def test_an_unknown_goatnet_is_refused_on_take(self):
        r = gl.take(store(self.a), "no_such_net", who("ann"), "p", timedelta(hours=1))
        self.assertEqual(r.code, gl.USAGE)

    def test_play_check_reads_inventory_only_when_a_foreign_lock_exists(self):
        calls = []

        def fake_inventory(_args):
            calls.append(1)
            return {"alpha_hosts"}

        self.assertEqual(gl.check_play(store(self.b), who("bob"), ["-i", "x", "p.yml"], inventory=fake_inventory).code, 0)
        self.assertEqual(calls, [], "no lock held: the inventory is not read")
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=1))
        self.assertEqual(gl.check_play(store(self.b), who("bob"), ["-i", "x", "p.yml"], inventory=fake_inventory).code, gl.HELD)
        self.assertEqual(gl.check_play(store(self.b), who("ann", "s1"), ["-i", "x", "p.yml"], inventory=fake_inventory).code, 0)

    def test_play_check_passes_a_play_on_other_goatnets(self):
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=1))
        r = gl.check_play(store(self.b), who("bob"), ["-i", "x", "p.yml"], inventory=lambda _a: {"beta_hosts"})
        self.assertEqual(r.code, 0, r.text)

    def test_play_check_fails_closed_when_the_inventory_cannot_be_read(self):
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=1))

        def broken(_a):
            raise RuntimeError("ansible-inventory exited 1")

        self.assertEqual(gl.check_play(store(self.b), who("bob"), ["p.yml"], inventory=broken).code, gl.UNREADABLE)

    def test_a_hyphenated_goatnet_key_resolves_to_its_environment(self):
        self.assertEqual(gl.resolve_env(Path(self.a), "alpha-net"), "alpha_net")
        self.assertEqual(gl.resolve_env(Path(self.a), "alpha_net"), "alpha_net")
        self.assertEqual(gl.resolve_env(Path(self.a), "zeta-net"), "zeta-net")

    def test_a_tree_with_no_environments_never_blocks_a_play(self):
        with tempfile.TemporaryDirectory() as t:
            # No goatbuilder.yaml, no git: nothing to lock, and nothing is read.
            r = gl.check_play(gl.Store(Path(t)), who("bob"), ["p.yml"], inventory=lambda _a: {"alpha_hosts"}, tree=Path(t))
            self.assertEqual(r.code, 0, r.text)

    def test_an_offline_run_does_not_read_the_lock_and_says_so(self):
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=1))
        git(self.b, "remote", "set-url", "origin", str(Path(self.o.tmp.name) / "no-such-origin.git"))
        os.environ["GOAT_DEPLOY_OFFLINE"] = "1"
        try:
            r = gl.check(store(self.b), "alpha_net", who("bob"))
            self.assertEqual(r.code, 0, r.text)
            self.assertIn("NOT checked", r.text)
            r = gl.check_play(store(self.b), who("bob"), ["p.yml"], inventory=lambda _a: {"alpha_hosts"})
            self.assertEqual(r.code, 0, r.text)
            self.assertIn("NOT checked", r.text)
            # Taking a lock still needs the origin.
            self.assertEqual(gl.take(store(self.b), "beta_net", who("bob"), "p", timedelta(hours=1)).code, gl.UNREADABLE)
        finally:
            del os.environ["GOAT_DEPLOY_OFFLINE"]

    def test_a_goatlite_tree_passes_the_checks_without_a_git_origin(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "goatlite.yaml").write_text("name: pasture\n")
            for verb in (["check", "pasture"], ["check-groups", "pasture_hosts"], ["check-play", "--", "p.yml"]):
                self.assertEqual(gl.main(["--repo", d, *verb]), gl.OK, verb)

    # -- review 2073: B1, S1, S2, S4, S5, S7 and the unknown-environment NIT

    def assembled(self, overlay_line):
        t = Path(self.o.tmp.name) / f"assembled-{len(list(Path(self.o.tmp.name).glob('assembled-*')))}"
        (t / "ops/goatbuilder").mkdir(parents=True)
        (t / "ops/goatbuilder/goatbuilder.yaml").write_text(GOATBUILDER_YAML)
        (t / ".goat-assembled").write_text(f"goatcore_ref=abc\n{overlay_line}\n")
        return t

    def test_b1_an_assembled_tree_whose_overlay_is_missing_is_refused_not_free(self):
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=1))
        not_git = Path(self.o.tmp.name) / "plain-dir"
        not_git.mkdir()
        for line in (f"overlay_path={Path(self.o.tmp.name) / 'gone'}", f"overlay_path={not_git}", "no_overlay_here=1"):
            t = self.assembled(line)
            with self.assertRaises(gl.NotTheOverlay):
                gl.Store.open(t)
            self.assertEqual(gl.main(["--repo", str(t), "--holder", "bob", "check", "alpha_net"]), gl.UNREADABLE, line)
            self.assertEqual(gl.main(["--repo", str(t), "--holder", "bob", "check-play", "--", "p.yml"]), gl.UNREADABLE, line)
        # And an assembled tree whose overlay is there reads the overlay's lock.
        t = self.assembled(f"overlay_path={self.b}")
        self.assertEqual(gl.main(["--repo", str(t), "--holder", "bob", "check", "alpha_net"]), gl.HELD)

    def test_b1_an_origin_that_is_push_disabled_is_refused_even_offline(self):
        git(self.b, "remote", "set-url", "--push", "origin", "no-push://goatcore")
        r = gl.check(store(self.b), "alpha_net", who("bob"))
        self.assertEqual(r.code, gl.UNREADABLE, r.text)
        self.assertIn("no-push://", r.text)
        os.environ["GOAT_DEPLOY_OFFLINE"] = "1"
        try:
            self.assertEqual(gl.check(store(self.b), "alpha_net", who("bob")).code, gl.UNREADABLE)
            self.assertEqual(gl.check_play(store(self.b), who("bob"), ["p.yml"], inventory=lambda _a: {"alpha_hosts"}).code, gl.UNREADABLE)
        finally:
            del os.environ["GOAT_DEPLOY_OFFLINE"]

    def test_s1_two_trees_of_one_person_are_two_sessions(self):
        os.environ.pop("GOAT_LOCK_SESSION", None)
        sa, sb = gl.default_session(self.a), gl.default_session(self.b)
        self.assertNotEqual(sa, sb)
        self.assertTrue(sa.endswith(str(Path(self.a).resolve())))
        gl.take(store(self.a), "alpha_net", who("ann", sa), "p", timedelta(hours=1))
        self.assertEqual(gl.check(store(self.b), "alpha_net", who("ann", sb)).code, gl.HELD)
        self.assertEqual(gl.check(store(self.a), "alpha_net", who("ann", sa)).code, gl.OK)

    def test_s1_the_holder_is_the_overlay_checkouts_git_identity(self):
        git(self.b, "config", "user.email", "bob@overlay.invalid")
        os.environ.pop("GOAT_LOCK_HOLDER", None)
        self.assertEqual(gl.default_holder(Path(self.b)), "bob@overlay.invalid")

    def test_s2_concurrent_checks_in_worktrees_sharing_refs_all_read_the_lock(self):
        import threading
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=1))
        trees = [self.b]
        for i in range(3):
            w = Path(self.o.tmp.name) / f"wt{i}"
            git(self.b, "worktree", "add", "-q", "--detach", str(w))
            trees.append(w)
        codes = []

        def one(t):
            codes.append(gl.check(store(t), "alpha_net", who("bob")).code)

        threads = [threading.Thread(target=one, args=(t,)) for t in trees * 3]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(codes, [gl.HELD] * len(threads))
        self.assertEqual(git(self.b, "for-each-ref", gl.TMP_REFS).strip(), "", "no fetch ref is left behind")

    def test_s2_a_busy_fetch_lock_is_refused_even_offline_never_passed(self):
        import fcntl
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=1))
        common = Path(self.b) / git(self.b, "rev-parse", "--git-common-dir").strip()
        saved = gl.OFFLINE_TIMEOUT
        os.environ["GOAT_DEPLOY_OFFLINE"] = "1"
        gl.OFFLINE_TIMEOUT = 0.3
        try:
            with open(common / gl.FETCH_LOCK, "a") as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                r = gl.check(store(self.b), "alpha_net", who("bob"))
                self.assertEqual(r.code, gl.UNREADABLE, r.text)
                self.assertIn(gl.FETCH_LOCK, r.text)
                self.assertEqual(gl.check_play(store(self.b), who("bob"), ["p.yml"], inventory=lambda _a: {"alpha_hosts"}).code,
                                 gl.UNREADABLE)
            self.assertEqual(gl.check(store(self.b), "alpha_net", who("bob")).code, gl.HELD)
        finally:
            gl.OFFLINE_TIMEOUT = saved
            del os.environ["GOAT_DEPLOY_OFFLINE"]

    def put_raw(self, env_name, body):
        st = store(self.a)
        self.assertTrue(st.write_raw(env_name, body, st.fetch(), f"test {env_name}"))

    def test_s4_a_corrupt_record_can_be_broken(self):
        self.put_raw("alpha_net", "{not json")
        self.assertEqual(gl.check(store(self.b), "alpha_net", who("bob")).code, gl.UNREADABLE)
        r = gl.force_break(store(self.b), "alpha_net", who("bob"), "corrupt record")
        self.assertEqual(r.code, gl.OK, r.text)
        self.assertEqual(gl.check(store(self.b), "alpha_net", who("bob")).code, gl.OK)
        self.assertIn("{not json", store(self.b).history())

    def test_s4_an_unreadable_record_holds_its_own_goatnet_only(self):
        rec = gl.record(who("ann", "s1"), "p", timedelta(hours=1))
        rec["expires_at"] = "not-a-time"
        self.put_raw("beta_net", json.dumps(rec))
        self.assertEqual(gl.check(store(self.b), "beta_net", who("bob")).code, gl.UNREADABLE)
        alpha = gl.check_play(store(self.b), who("bob"), ["p.yml"], inventory=lambda _a: {"alpha_hosts"})
        self.assertEqual(alpha.code, gl.OK, alpha.text)
        beta = gl.check_play(store(self.b), who("bob"), ["p.yml"], inventory=lambda _a: {"beta_hosts"})
        self.assertEqual(beta.code, gl.UNREADABLE, beta.text)
        self.assertIn("beta_net", beta.text)

    def test_s5_an_offline_run_that_reaches_the_origin_honours_a_held_lock(self):
        gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=1))
        os.environ["GOAT_DEPLOY_OFFLINE"] = "1"
        try:
            self.assertEqual(gl.check(store(self.b), "alpha_net", who("bob")).code, gl.HELD)
            self.assertEqual(gl.check_play(store(self.b), who("bob"), ["p.yml"], inventory=lambda _a: {"alpha_hosts"}).code, gl.HELD)
            self.assertEqual(gl.check(store(self.b), "beta_net", who("bob")).code, gl.OK)
        finally:
            del os.environ["GOAT_DEPLOY_OFFLINE"]

    def test_s7_a_host_without_variables_and_a_parent_group_are_found(self):
        inv = {
            "_meta": {"hostvars": {"h-with-vars": {"x": 1}}},
            "all": {"children": ["ungrouped", "alpha_parent"]},
            "alpha_parent": {"children": ["alpha_hosts"]},
            "alpha_hosts": {"hosts": ["h-no-vars"]},
            "beta_hosts": {"hosts": ["h-with-vars"]},
            "empty_hosts": {"hosts": []},
            "ungrouped": {},
        }
        got = gl.groups_of_inventory(inv)
        self.assertIn("alpha_hosts", got, "a host with no variables still counts")
        self.assertIn("alpha_parent", got)
        self.assertIn("beta_hosts", got)
        self.assertIn("all", got)
        self.assertNotIn("empty_hosts", got)

    def test_nit_check_refuses_an_environment_that_does_not_exist(self):
        r = gl.check(store(self.b), "no_such_net", who("bob"))
        self.assertEqual(r.code, gl.USAGE, r.text)

    # -- review 2073: N1 and N2

    def test_n1_a_tree_that_declares_no_environment_refuses_every_write(self):
        (Path(self.b) / "ops/goatbuilder/goatbuilder.yaml").write_text("schema: 1\n")
        for verb in (["take", "zagros_prod", "--purpose", "p", "--for", "1h"], ["release", "zagros_prod"], ["break", "zagros_prod", "--reason", "r"]):
            self.assertEqual(gl.main(["--repo", str(self.b), "--holder", "bob", *verb]), gl.USAGE, verb)
        self.assertEqual(git(self.o.origin, "for-each-ref", gl.REF).strip(), "", "nothing was pushed")

    def test_n1_a_public_repository_origin_refuses_every_write(self):
        for url in ("https://github.com/USAREUR-AF/goatcore.git", "git@github.com:USAREUR-AF/goatcore.git"):
            git(self.b, "remote", "set-url", "origin", url)
            for verb in (["take", "alpha_net", "--purpose", "p", "--for", "1h"], ["release", "alpha_net"], ["break", "alpha_net", "--reason", "r"]):
                self.assertEqual(gl.main(["--repo", str(self.b), "--holder", "bob", *verb]), gl.USAGE, (url, verb))

    def test_n1_an_assembled_tree_whose_overlay_is_found_may_write(self):
        t = self.assembled(f"overlay_path={self.b}")
        self.assertEqual(gl.main(["--repo", str(t), "--holder", "bob", "take", "alpha_net", "--purpose", "p", "--for", "1h"]), gl.OK)
        self.assertEqual(gl.main(["--repo", str(t), "--holder", "bob", "release", "alpha_net"]), gl.OK)

    def test_n2_the_session_names_the_machine_by_a_stable_hash_never_its_raw_id(self):
        os.environ.pop("GOAT_LOCK_SESSION", None)
        mid = gl.machine_id()
        self.assertRegex(mid, r"^[0-9a-f]{12}$")
        self.assertEqual(mid, gl.machine_id(), "stable")
        s = gl.default_session(Path(self.a))
        self.assertTrue(s.startswith(mid + ":"), s)
        self.assertNotIn(socket.gethostname(), s.split(":", 1)[0])

    def test_n2_a_held_lock_names_the_exact_release_command(self):
        gl.take(store(self.a), "alpha_net", who("ann", "m1:/w/tree a"), "p", timedelta(hours=1))
        r = gl.check(store(self.b), "alpha_net", who("bob"))
        self.assertEqual(r.code, gl.HELD)
        self.assertIn("goatbuilder lock --session 'm1:/w/tree a' release alpha_net", r.text)

    def test_durations_parse(self):
        self.assertEqual(gl.duration("90m"), timedelta(minutes=90))
        self.assertEqual(gl.duration("4h"), timedelta(hours=4))
        self.assertEqual(gl.duration("2d"), timedelta(days=2))
        for bad in ("", "4", "h", "-1h", "8d", "1w"):
            with self.assertRaises(ValueError):
                gl.duration(bad)

    def test_the_bus_failing_does_not_block_a_take(self):
        def boom(*_a, **_k):
            raise OSError("bus down")

        gl.bus_post = boom
        r = gl.take(store(self.a), "alpha_net", who("ann", "s1"), "p", timedelta(hours=1))
        self.assertEqual(r.code, 0, r.text)


class AssembledTreeTest(unittest.TestCase):
    def test_an_assembled_tree_uses_its_overlay_checkout(self):
        o = Overlay(n=1)
        self.addCleanup(o.close)
        with tempfile.TemporaryDirectory() as t:
            tree = Path(t)
            (tree / ".goat-assembled").write_text(f"goatcore_ref=abc\noverlay_path={o.clones[0]}\n")
            self.assertEqual(gl.overlay_repo(tree), o.clones[0])


if __name__ == "__main__":
    unittest.main()
