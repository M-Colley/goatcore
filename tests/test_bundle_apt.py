#!/usr/bin/env python3
"""The site bundle's package mirror installs with no network (docs/design/site-bundle.md
section 4, build order step 2).

ops/scripts/bundle-apt.sh runs in the container ops/goatbuilder/bundle-ubuntu.yaml
pins for 24.04, as `goatbuilder bundle --ubuntu 24.04` runs it, and mirrors a small
package set from Ubuntu's archive. A second container of the same image, with no
network and the mirror as its only package source, then installs the set: apt checks
the archive's signature on the copied InRelease and each file's digest, as it does
against the internet. A package the archive does not carry is listed, not fetched.

With OUT/apt-sources.tsv (ops/scripts/bundle-packages.py --sources, as goatbuilder writes
it: name, uri, suite, components, key URL, key sha256), each other apt
source a role installs from is mirrored too, under apt/sources/<name>/ as that source
published it, with its signing key, checked against the sha256 the role pins, at
apt/sources/<name>/key; a key with other bytes stops the build.

It needs docker and the archive, so it runs where GOAT_BUNDLE_APT_TEST=1 is set (the
site-bundle-apt workflow), and is skipped elsewhere."""
import hashlib
import json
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
# The host's apt asks for what Ubuntu's server image (and the goatlite image) asks for:
# Packages, Translation-en (no docker-no-languages, which only Ubuntu's container
# image ships), each suite's cnf/Commands-<arch> (command-not-found) and dep11
# Components (appstream).
CNF = """Acquire::IndexTargets {
    deb::DEP-11  {
        MetaKey "$(COMPONENT)/dep11/Components-$(NATIVE_ARCHITECTURE).yml";
        ShortDescription "Components-$(NATIVE_ARCHITECTURE)";
        Description "$(RELEASE)/$(COMPONENT) $(NATIVE_ARCHITECTURE) Components";
        KeepCompressed "true";
        KeepCompressedAs "gz";
    };
};
Acquire::IndexTargets {
    deb::CNF  {
        MetaKey "$(COMPONENT)/cnf/Commands-$(NATIVE_ARCHITECTURE)";
        ShortDescription "Commands-$(NATIVE_ARCHITECTURE)";
        Description "$(RELEASE)/$(COMPONENT) $(NATIVE_ARCHITECTURE) c-n-f Metadata";
    };
};
"""
INSTALL = """set -e
cp /out/50command-not-found /etc/apt/apt.conf.d/
rm -f /etc/apt/apt.conf.d/docker-no-languages
rm -f /etc/apt/sources.list.d/ubuntu.sources /etc/apt/sources.list /etc/apt/apt.conf.d/docker-gzip-indexes
for s in noble noble-updates noble-security; do
    echo "deb file:/out/apt $s main restricted universe multiverse"
done > /etc/apt/sources.list.d/bundle.list
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends chrony jq cron
jq --version
"""


DOCKER_INSTALL = """set -e
cp /out/50command-not-found /etc/apt/apt.conf.d/
rm -f /etc/apt/apt.conf.d/docker-no-languages
rm -f /etc/apt/sources.list.d/ubuntu.sources /etc/apt/sources.list /etc/apt/apt.conf.d/docker-gzip-indexes
for s in noble noble-updates noble-security; do
    echo "deb file:/out/apt $s main restricted universe multiverse"
done > /etc/apt/sources.list.d/bundle.list
echo "deb [signed-by=$(ls /out/apt/sources/docker/key.*)] file:/out/apt/sources/docker noble stable" > /etc/apt/sources.list.d/docker.list
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends docker-ce-cli
docker --version
"""


def docker_source():
    v = Path(tempfile.mkdtemp()) / "site.yml"
    v.write_text("site_id: zagros\n")
    r = subprocess.run(["python3", str(ROOT / "ops/scripts/bundle-packages.py"), "--vars", str(v), "--sources"], capture_output=True, text=True, check=True)
    return [s for s in json.loads(r.stdout) if s["name"] == "docker"]


@unittest.skipUnless(os.environ.get("GOAT_BUNDLE_APT_TEST") == "1", "needs docker and Ubuntu's archive: set GOAT_BUNDLE_APT_TEST=1")
class BundleApt(unittest.TestCase):
    def test_the_mirror_installs_its_packages_with_no_network(self):
        self.assertTrue(shutil.which("docker"), "docker is not on PATH")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            out.chmod(0o755)  # apt reads a file: source as its unprivileged _apt user
            (out / "packages.txt").write_text("chrony\ncron\njq\ngoat-not-a-package\n")
            (out / "install.sh").write_text(INSTALL)
            (out / "50command-not-found").write_text(CNF)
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
                self.assertEqual(len(sorted((out / f"apt/dists/{suite}/main/i18n").glob("Translation-en*"))), 1, f"{suite}: the mirror holds main's Translation-en")
                cnf = sorted((out / f"apt/dists/{suite}/main/cnf").glob("Commands-amd64*"))
                self.assertEqual(len(cnf), 1, f"{suite}: the mirror holds the cnf/Commands-amd64 index its InRelease names")
                release = (out / f"apt/dists/{suite}/InRelease").read_text().split("SHA256:")[1]
                self.assertIn(hashlib.sha256(cnf[0].read_bytes()).hexdigest() + " ", release, f"{cnf[0].name} has the sha256 InRelease gives it")
            self.assertEqual((out / "apt").stat().st_uid, out.stat().st_uid, "apt/ is left owned by the owner of OUT")
            r = subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{out}:/out:ro", IMAGE, "bash", "/out/install.sh"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
            self.assertIn("jq-1.7", r.stdout)

    def mirror(self, out, sources):
        out.chmod(0o755)
        (out / "packages.txt").write_text("docker-ce-cli\n")
        (out / "apt-sources.tsv").write_text("".join("\t".join([x["name"], x["uri"], x["suite"], " ".join(x["components"]), x["key_url"], x["key_sha256"]]) + "\n" for x in sources))
        return subprocess.run(["docker", "run", "--rm", "-v", f"{out}:/out", "-v", f"{SCRIPT}:/bundle-apt.sh:ro", IMAGE, "bash", "/bundle-apt.sh", "/out"], capture_output=True, text=True)

    def test_another_source_is_mirrored_with_its_pinned_key_and_installs_with_no_network(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            sources = docker_source()
            r = self.mirror(out, sources)
            self.assertEqual(r.returncode, 0, r.stderr[-3000:])
            self.assertEqual((out / "apt/not-in-archive.txt").read_text(), "", "Docker's packages come from Docker's source")
            keys = list((out / "apt/sources/docker").glob("key.*"))
            self.assertEqual(len(keys), 1, keys)
            self.assertEqual(hashlib.sha256(keys[0].read_bytes()).hexdigest(), sources[0]["key_sha256"])
            self.assertTrue((out / "apt/sources/docker/dists/noble/InRelease").is_file())
            rows = {line.split("\t")[0]: line.split("\t")[4] for line in (out / "apt/packages.tsv").read_text().splitlines()}
            self.assertTrue(rows["docker-ce-cli"].startswith("sources/docker/"), rows["docker-ce-cli"])
            self.assertTrue((out / "apt" / rows["docker-ce-cli"]).is_file())
            self.assertFalse((out / "apt/dists/noble/stable").exists(), "Docker's indexes are not mixed into the archive's")
            (out / "install.sh").write_text(DOCKER_INSTALL)
            (out / "50command-not-found").write_text(CNF)
            r = subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{out}:/out:ro", IMAGE, "bash", "/out/install.sh"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
            self.assertIn("Docker version", r.stdout)

    def test_a_source_key_with_other_bytes_stops_the_build(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            sources = [dict(docker_source()[0], key_sha256="0" * 64)]
            r = self.mirror(out, sources)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("docker", r.stderr)
            self.assertFalse((out / "apt/packages.tsv").exists() and (out / "apt/packages.tsv").read_text(), "nothing is mirrored")
            # A build that stops leaves what it wrote owned by the owner of OUT, so the
            # person who ran it can remove it.
            for p in [out / "apt", *(out / "apt").rglob("*")]:
                self.assertEqual(p.stat().st_uid, out.stat().st_uid, p)


if __name__ == "__main__":
    unittest.main()
