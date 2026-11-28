"""A stand-up resumed past phase 12 runs no step that hands later steps the
service tokens earlier phases minted, and the acceptance reads them. Both
drivers load them once before any step (`--emit-env --require-all`), and stop
there, naming what is missing (GB-394), when the store does not hold one."""
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def tree():
    d = pathlib.Path(tempfile.mkdtemp())
    for sub in ("ops/scripts", "ops/netbird", "ops/secrets"):
        shutil.copytree(ROOT / sub, d / sub)
    gv = d / "ops/ansible/group_vars/demo_hosts"
    gv.mkdir(parents=True)
    (gv / "vars.yml").write_text("public_mgmt_fqdn: netbird.demo.example\nsite_id: demo\n")
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    return d


def emit(d, extra_env=None, *flags):
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(d), "GOAT_SECRET_STORE": "env-file"}
    env.update(extra_env or {})
    return subprocess.run([sys.executable, str(d / "ops/scripts/netbird-service-identities.py"), "demo", "--group", "demo_hosts",
                           "--emit-env", *flags], capture_output=True, env=env)


class Tool(unittest.TestCase):
    def test_a_required_token_held_nowhere_is_refused_by_name(self):
        r = emit(tree(), None, "--require-all")
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"GB-394", r.stderr)
        self.assertIn(b"DEMO_NB_API_TOKEN", r.stderr)
        self.assertEqual(r.stdout, b"", "a refusal hands the driver nothing")

    def test_a_complete_answer_ends_with_the_marker(self):
        r = emit(tree(), {"DEMO_NB_API_TOKEN": "held-by-the-run"}, "--require-all")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.endswith(b"GOAT_EMIT_COMPLETE=1\0"))
        self.assertNotIn(b"held-by-the-run", r.stdout, "a value the run already holds is not written again")

    def test_without_the_flag_nothing_changes(self):
        r = emit(tree())
        self.assertEqual((r.returncode, r.stdout), (0, b""))


class Drivers(unittest.TestCase):
    def test_the_binary_loads_them_before_the_first_step_of_a_resume_past_12(self):
        rs = (ROOT / "crates/goatbuilder/src/standup.rs").read_text()
        self.assertIn("--emit-env --require-all", rs)
        load = rs.index("o.from > 12 && o.to >= 13")
        self.assertLess(load, rs.index("'run: for ev in &events {"), "before any step runs")
        self.assertIn('k != "GOAT_EMIT_COMPLETE"', rs)

    def test_the_script_does_the_same_and_keeps_values_on_the_pipe(self):
        sh = (ROOT / "ops/scripts/goat-standup.sh").read_text()
        fn = sh[sh.index("carry_minted_tokens() {"):]
        fn = fn[:fn.index("\n}\n")]
        self.assertIn('if [ "$FROM" -gt 12 ]; then', fn)
        self.assertIn("--emit-env --require-all", fn)
        self.assertIn('[ "$complete" = 1 ] || exit 1', fn)
        self.assertNotIn("mktemp", fn, "token values never touch a file")


if __name__ == "__main__":
    unittest.main()
