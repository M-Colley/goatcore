#!/usr/bin/env python3
"""The lab's laptop VM gets a browser on Ubuntu 26.04 too.

Playwright 1.60 builds no Chromium for Ubuntu 26.04 ("Playwright does not support
chromium on ubuntu26.04-arm64"), so on 26.04 ops/vm-image/zero-saas/laptop-provision.sh
makes Playwright take its Ubuntu 24.04 build for the laptop's architecture
(PLAYWRIGHT_HOST_PLATFORM_OVERRIDE), for the install and, through /etc/environment,
for every later SSH command on the laptop (the phase 11 stand-in, the page checks).
On 24.04 nothing is set. The block is run here as the script writes it, against a
stand-in os-release and a recording sudo."""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/vm-image/zero-saas/laptop-provision.sh"


def block():
    src = SCRIPT.read_text()
    m = re.search(r"\n(# >>> playwright-platform\n.*?\n# <<< playwright-platform)\n", src, re.S)
    assert m, "laptop-provision.sh holds the playwright-platform block"
    return m.group(1)


def run(version, arch):
    with tempfile.TemporaryDirectory() as d:
        osr = Path(d) / "os-release"
        osr.write_text(f'NAME="Ubuntu"\nVERSION_ID="{version}"\n')
        env_file = Path(d) / "environment"
        body = block().replace("/etc/os-release", str(osr)).replace("/etc/environment", str(env_file))
        script = (f'sudo() {{ "$@"; }}\nARCH={arch}\nset -euo pipefail\n{body}\n'
                  'echo "export=${PLAYWRIGHT_HOST_PLATFORM_OVERRIDE:-}"\n')
        p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
        return p, env_file.read_text() if env_file.exists() else ""


class PlaywrightPlatform(unittest.TestCase):
    def test_2604_takes_the_2404_build_for_its_architecture(self):
        for arch, want in (("arm64", "ubuntu24.04-arm64"), ("amd64", "ubuntu24.04-x64")):
            with self.subTest(arch=arch):
                p, env = run("26.04", arch)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn(f"export={want}", p.stdout)
                self.assertEqual(env, f"PLAYWRIGHT_HOST_PLATFORM_OVERRIDE={want}\n")

    def test_2404_sets_nothing(self):
        p, env = run("24.04", "arm64")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("export=\n", p.stdout)
        self.assertEqual(env, "")

    def test_the_block_comes_before_the_browser_install(self):
        src = SCRIPT.read_text()
        self.assertLess(src.index("# >>> playwright-platform"), src.index("npx playwright install --with-deps chromium"))


if __name__ == "__main__":
    unittest.main()
