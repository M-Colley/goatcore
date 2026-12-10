#!/usr/bin/env python3
"""ops/rpi-base-image/05-enable-fips.sh: where the OpenSSL FIPS provider is built from.

The provider is built from an upstream OpenSSL release that OpenSSL lists as FIPS
validated, held to the sha256 written in the script, and not from the distribution's
source package: Ubuntu 26.04's openssl source does not build a FIPS module. Here the
script's fetch function runs with curl stubbed on PATH, so nothing is downloaded.
"""
import hashlib
import io
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIPS = ROOT / "ops" / "rpi-base-image" / "05-enable-fips.sh"
BASH = os.environ.get("BASH_UNDER_TEST") or shutil.which("bash")


def script():
    return FIPS.read_text()


def fetch_function():
    src = script()
    start = src.index("fips_provider_source() {")
    return src[start:src.index("\n}\n", start) + 3]


def pinned():
    src = script()
    version = re.search(r'^OSSL_FIPS_VERSION="([0-9.]+)"$', src, re.M).group(1)
    sha = re.search(r'^OSSL_FIPS_SHA256="([0-9a-f]{64})"$', src, re.M).group(1)
    return version, sha


def tarball(version):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = b"#!/usr/bin/env perl\n"
        info = tarfile.TarInfo("openssl-%s/Configure" % version)
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class FetchesTheValidatedRelease(unittest.TestCase):
    def run_fetch(self, served, sha, staged=None):
        version, _ = pinned()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "served").write_bytes(served)
            (d / "beside").mkdir()
            if staged is not None:
                (d / "beside" / ("openssl-%s.tar.gz" % version)).write_bytes(staged)
            stubs = d / "bin"
            stubs.mkdir()
            (stubs / "curl").write_text(
                '#!/bin/sh\nout=""\nwhile [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; --retry) shift 2 ;; -*) shift ;; *) echo "$1" >> "%s/urls"; shift ;; esac; done\ncp "%s/served" "$out"\n' % (d, d))
            (stubs / "curl").chmod(0o755)
            (d / "build").mkdir()
            prog = 'error() { echo "error: $*" >&2; }\ninfo() { :; }\nSCRIPT_DIR="%s"\nOSSL_FIPS_VERSION="%s"\nOSSL_FIPS_SHA256="%s"\n%s\nfips_provider_source "$1"\n' % (d / "beside", version, sha, fetch_function())
            r = subprocess.run([BASH, "-c", prog, "fetch", str(d / "build")], capture_output=True, text=True, timeout=60,
                               env=dict(os.environ, PATH="%s:%s" % (stubs, os.environ["PATH"])))
            urls = (d / "urls").read_text().split() if (d / "urls").exists() else []
            tree = (d / "build" / ("openssl-%s" % version) / "Configure").exists()
            return r, urls, tree

    def test_the_release_tarball_is_downloaded_and_held_to_its_sha256(self):
        version, _ = pinned()
        body = tarball(version)
        r, urls, tree = self.run_fetch(body, hashlib.sha256(body).hexdigest())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(urls, ["https://github.com/openssl/openssl/releases/download/openssl-%s/openssl-%s.tar.gz" % (version, version)])
        self.assertTrue(tree)
        self.assertTrue(r.stdout.strip().endswith("openssl-%s" % version), r.stdout)

    def test_a_tarball_that_does_not_match_is_refused_and_not_unpacked(self):
        version, _ = pinned()
        body = tarball(version)
        r, _, tree = self.run_fetch(body, "0" * 64)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("sha256", r.stderr)
        self.assertFalse(tree)


    def test_a_tarball_beside_the_script_is_used_without_downloading(self):
        version, _ = pinned()
        body = tarball(version)
        r, urls, tree = self.run_fetch(b"not this one", hashlib.sha256(body).hexdigest(), staged=body)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(urls, [])
        self.assertTrue(tree)

    def test_a_tarball_beside_the_script_that_does_not_match_is_refused(self):
        version, _ = pinned()
        body = tarball(version)
        r, urls, tree = self.run_fetch(body, hashlib.sha256(body).hexdigest(), staged=b"tampered")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("sha256", r.stderr)
        self.assertFalse(tree)


class NotTheDistributionSource(unittest.TestCase):
    def test_no_apt_source_and_no_deb_src(self):
        src = script()
        self.assertNotIn("apt-get source", src)
        self.assertNotIn("deb-src", src)

    def test_the_build_installs_the_provider_by_the_release_s_own_target(self):
        src = script()
        self.assertIn("fips_provider_source ", src.replace(fetch_function(), ""))
        self.assertIn("make -j2 install_fips", src)

    def test_the_build_directory_is_made_fresh_and_private(self):
        src = script()
        self.assertIn('BUILD_DIR="$(mktemp -d /var/tmp/openssl-fips-build.XXXXXX)"', src)
        self.assertNotIn('BUILD_DIR="/var/tmp/openssl-fips-build"', src)


if __name__ == "__main__":
    unittest.main()
