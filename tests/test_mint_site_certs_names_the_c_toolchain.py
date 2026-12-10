#!/usr/bin/env python3
"""GB-551 names what the enrollment tools' build lacks.

cert-sign and ca-init link piv-go, which is cgo: building them needs a C
compiler and, on Linux, pkg-config and the PC/SC headers (libpcsclite-dev), as
well as go. On a host with go and no C compiler, go turns cgo off, the build
failed, and GB-551 said the build "needs go 1.26.11 or newer". The function is
run here as the script defines it, with only stub tools on PATH.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/scripts/mint-site-certs.sh"
BASH = shutil.which("bash")


def function_text():
    text = SCRIPT.read_text()
    m = re.search(r"^build_enrollment_tool\(\) \{\n.*?^\}\n", text, re.S | re.M)
    assert m, "build_enrollment_tool is not in mint-site-certs.sh"
    return m.group(0)


def stub(path, body):
    path.write_text("#!" + BASH + "\n" + body)
    path.chmod(0o755)


class NamesTheCToolchain(unittest.TestCase):
    def run_build(self, system="Linux", cc=True, pkg_config=True, pcsclite=True):
        d = Path(tempfile.mkdtemp())
        repo, bindir = d / "repo", d / "bin"
        (repo / "ops/enrollment/cmd/cert-sign").mkdir(parents=True)
        (repo / "ops/enrollment/go.mod").write_text("module x\n\ngo 1.26.11\n")
        bindir.mkdir()
        for tool in ("sed", "head", "cat"):
            os.symlink(shutil.which(tool), bindir / tool)
        stub(bindir / "uname", f"echo {system}\n")
        stub(bindir / "go", 'case "$1" in\n'
                            '  env) echo gcc ;;\n'
                            '  version) echo go version go1.26.11 linux/amd64 ;;\n'
                            '  build) echo built > "$3"; echo BUILT >&2 ;;\n'
                            'esac\n')
        if cc:
            stub(bindir / "gcc", "exit 0\n")
        if pkg_config:
            stub(bindir / "pkg-config", f"exit {0 if pcsclite else 1}\n")
        harness = (f'die() {{ echo "mint-site-certs: $*" >&2; exit 1; }}\nREPO_ROOT={repo}\n'
                   + function_text() + "build_enrollment_tool cert-sign\n")
        env = {"PATH": str(bindir), "HOME": str(d)}
        return subprocess.run([BASH, "-c", harness], capture_output=True, text=True, env=env)

    def test_no_c_compiler_and_no_pkg_config_are_named_not_go(self):
        r = self.run_build(cc=False, pkg_config=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("GB-551 cert-sign", r.stderr)
        self.assertIn("lacks: a C compiler (gcc), pkg-config.", r.stderr)
        self.assertIn("sudo apt install -y build-essential pkg-config libpcsclite-dev", r.stderr)
        self.assertNotIn("needs go", r.stderr)
        self.assertNotIn("BUILT", r.stderr, "nothing is built")

    def test_missing_pcsc_headers_are_named(self):
        r = self.run_build(pcsclite=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("lacks: the PC/SC headers (libpcsclite-dev).", r.stderr)

    def test_macos_needs_no_pcsc_headers(self):
        r = self.run_build(system="Darwin", pkg_config=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("BUILT", r.stderr)

    def test_everything_present_builds(self):
        r = self.run_build()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.endswith("/ops/enrollment/bin/cert-sign"), r.stdout)


if __name__ == "__main__":
    unittest.main()
