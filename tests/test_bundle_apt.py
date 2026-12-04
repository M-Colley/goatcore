#!/usr/bin/env python3
"""The site bundle's package mirror installs with no network (docs/design/site-bundle.md
section 4, build order step 2).

ops/scripts/bundle-apt.sh runs in the container ops/goatbuilder/bundle-ubuntu.yaml
pins for 24.04, as `goatbuilder bundle --ubuntu 24.04` runs it, and mirrors a small
package set from Ubuntu's archive. A second container of the same image, with no
network and the mirror as its only package source, then installs the set: apt checks
the archive's signature on the copied InRelease and each file's digest, as it does
against the internet. A package the archive does not carry is listed, not fetched.

It needs docker and the archive, so it runs where GOAT_BUNDLE_APT_TEST=1 is set (the
site-bundle-apt workflow), and is skipped elsewhere."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/scripts/bundle-apt.sh"
IMAGE = yaml.safe_load((ROOT / "ops/goatbuilder/bundle-ubuntu.yaml").read_text())["releases"]["24.04"]["image"]
INSTALL = """set -e
rm -f /etc/apt/sources.list.d/ubuntu.sources /etc/apt/sources.list /etc/apt/apt.conf.d/docker-gzip-indexes
for s in noble noble-updates noble-security; do
    echo "deb file:/out/apt $s main restricted universe multiverse"
done > /etc/apt/sources.list.d/bundle.list
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends chrony jq cron
jq --version
"""


@unittest.skipUnless(os.environ.get("GOAT_BUNDLE_APT_TEST") == "1", "needs docker and Ubuntu's archive: set GOAT_BUNDLE_APT_TEST=1")
class BundleApt(unittest.TestCase):
    def test_the_mirror_installs_its_packages_with_no_network(self):
        self.assertTrue(shutil.which("docker"), "docker is not on PATH")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            out.chmod(0o755)  # apt reads a file: source as its unprivileged _apt user
            (out / "packages.txt").write_text("chrony\ncron\njq\ngoat-not-a-package\n")
            (out / "install.sh").write_text(INSTALL)
            r = subprocess.run(["docker", "run", "--rm", "-v", f"{out}:/out", "-v", f"{SCRIPT}:/bundle-apt.sh:ro", IMAGE, "bash", "/bundle-apt.sh", "/out"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((out / "apt/not-in-archive.txt").read_text(), "goat-not-a-package\n")
            names = {line.split("\t")[0] for line in (out / "apt/packages.tsv").read_text().splitlines()}
            # The release's base system is in the mirror at the archive's versions: a
            # package whose libraries are newer than the image's needs its Essential
            # packages (util-linux, bsdutils) upgraded to match, and nothing declares them.
            self.assertTrue({"chrony", "cron", "jq", "libc6", "util-linux", "bsdutils"} <= names, names)
            for suite in ("noble", "noble-updates", "noble-security"):
                self.assertTrue((out / f"apt/dists/{suite}/InRelease").is_file(), suite)
                self.assertTrue((out / f"apt/dists/{suite}/main/binary-amd64/Packages.xz").is_file(), suite)
            self.assertEqual((out / "apt").stat().st_uid, out.stat().st_uid, "apt/ is left owned by the owner of OUT")
            r = subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{out}:/out:ro", IMAGE, "bash", "/out/install.sh"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
            self.assertIn("jq-1.7", r.stdout)


if __name__ == "__main__":
    unittest.main()
