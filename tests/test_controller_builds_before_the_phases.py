"""A stand-up does not compile inside a phase: every binary a play or a local
tool would build on the operator's machine is built by
ops/scripts/controller-builds.sh, which standup phase 1 runs, with one timed
line each."""
import os
import pathlib
import re
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/scripts/controller-builds.sh"


def fake_tree():
    """A tree with the script, the two source directories and stand-in go and make."""
    d = pathlib.Path(tempfile.mkdtemp())
    (d / "ops/scripts").mkdir(parents=True)
    shutil.copy2(SCRIPT, d / "ops/scripts/controller-builds.sh")
    for sub in ("ops/time-hygiene/cmd/ntp-health-agent", "ops/enrollment/cmd/cert-sign"):
        (d / sub).mkdir(parents=True)
        (d / sub / "main.go").write_text("package main\n")
    tools = d / "tools"
    tools.mkdir()
    (tools / "make").write_text('#!/bin/sh\necho make "$@" >> "$CB_LOG"\nfor a in amd64 arm64; do mkdir -p bin/linux-$a; : > bin/linux-$a/ntp-health-agent; done\n')
    (tools / "go").write_text('#!/bin/sh\necho go "$@" >> "$CB_LOG"\n[ "$CB_FAIL" = 1 ] && { echo "boom: does not compile" >&2; exit 1; }\nmkdir -p "$(dirname "$3")"; : > "$3"\n')
    for t in ("make", "go"):
        (tools / t).chmod((tools / t).stat().st_mode | stat.S_IEXEC)
    return d


def run(d, *args, fail=False):
    env = {"PATH": f"{d / 'tools'}:/usr/bin:/bin", "CB_LOG": str(d / "calls.log"), "CB_FAIL": "1" if fail else "0"}
    return subprocess.run(["bash", str(d / "ops/scripts/controller-builds.sh"), *args], capture_output=True, text=True, env=env)


class Script(unittest.TestCase):
    def test_it_builds_what_is_missing_with_a_timed_line_each_then_nothing(self):
        d = fake_tree()
        first = run(d)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertRegex(first.stdout, r"controller build: time-hygiene built in \d+ s")
        self.assertRegex(first.stdout, r"controller build: cert-sign built in \d+ s")
        self.assertRegex(first.stdout, r"controller builds: \d+ s compiling")
        calls = (d / "calls.log").read_text()
        second = run(d)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("controller build: time-hygiene current (0 s)", second.stdout)
        self.assertEqual((d / "calls.log").read_text(), calls, "a current tree compiles nothing")

    def test_a_source_newer_than_its_artifact_is_rebuilt(self):
        d = fake_tree()
        run(d)
        src = d / "ops/enrollment/cmd/cert-sign/main.go"
        later = (d / "ops/enrollment/bin/cert-sign").stat().st_mtime + 5
        os.utime(src, (later, later))
        self.assertRegex(run(d).stdout, r"controller build: cert-sign built in")

    def test_check_builds_nothing_and_names_what_a_phase_would_compile(self):
        d = fake_tree()
        r = run(d, "--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("time-hygiene is missing or older than its source", r.stderr)
        self.assertFalse((d / "calls.log").exists())

    def test_a_failed_build_is_named_with_its_code(self):
        r = run(fake_tree(), fail=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("GB-393: controller build of cert-sign failed", r.stderr)
        self.assertIn("boom: does not compile", r.stderr)


class Coverage(unittest.TestCase):
    def listed(self):
        out = subprocess.run(["bash", str(SCRIPT), "--list"], capture_output=True, text=True, check=True).stdout.split()
        return set(out)

    def test_the_artifact_the_agent_role_copies_is_built(self):
        defaults = (ROOT / "ops/ansible/roles/ntp-health-agent/defaults/main.yml").read_text()
        self.assertIn("ops/time-hygiene/bin/linux-", defaults)
        self.assertIn("ops/time-hygiene/bin/linux-amd64/ntp-health-agent", self.listed())
        self.assertIn("ops/time-hygiene/bin/linux-arm64/ntp-health-agent", self.listed())

    def test_every_tool_the_certificate_mint_would_build_is_built(self):
        mint = (ROOT / "ops/scripts/mint-site-certs.sh").read_text()
        tools = set(re.findall(r"build_tool ([a-z-]+)\)", mint)) | {"cert-sign"}
        for t in tools:
            self.assertIn(f"ops/enrollment/bin/{t}", self.listed(), t)
        # and the mint uses a binary that is already there instead of building again
        self.assertIn('[ -x "$REPO_ROOT/ops/enrollment/bin/cert-sign" ]', mint)
        self.assertIn('[ -x "$REPO_ROOT/ops/enrollment/bin/$name" ]', mint)

    def test_both_drivers_run_it_in_phase_1_before_any_host_changes(self):
        sh = (ROOT / "ops/scripts/goat-standup.sh").read_text()
        rs = (ROOT / "crates/goatbuilder/src/standup.rs").read_text()
        self.assertIn('[ "$LITE" = 1 ] || \\\nstep 1 GATE "controller builds:', sh)
        self.assertRegex(sh, r'step 1 GATE "controller builds:[^\n]*\n\s+"\'\$REPO/ops/scripts/controller-builds\.sh\'"')
        self.assertRegex(rs, r'p\(1, "GATE", "controller builds:[^\n]*controller-builds\.sh')
        self.assertLess(sh.index("controller-builds.sh'\""), sh.index('step 2 A "host baseline'))


if __name__ == "__main__":
    unittest.main()
