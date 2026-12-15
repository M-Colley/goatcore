#!/usr/bin/env python3
"""mint-site-certs.sh --mint-ca-if-missing works with a classic and a post-quantum age key.

age-keygen 1.4.0 makes a post-quantum identity by default (AGE-SECRET-KEY-PQ-1...,
recipient age1pq1...). The script passes its recipient to ca-init, then cert-sign
decrypts the CA key with the identity to sign each leaf. Both run here, built from
ops/enrollment, with age-keygen built from the filippo.io/age that module pins
(which makes a post-quantum key with -pq).
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
ENROLL = ROOT / "ops/enrollment"
GO_ENV = {}
if shutil.which("go"):
    _vals = subprocess.run(["go", "env", "GOPATH", "GOMODCACHE", "GOCACHE"], capture_output=True, text=True,
                           check=True).stdout.splitlines()
    GO_ENV = dict(zip(("GOPATH", "GOMODCACHE", "GOCACHE"), _vals))


def build_tools(dest, env):
    """Build ca-init and cert-sign into dest (mint-site-certs.sh takes them from PATH).
    None when both build; otherwise why not. Both import piv-go, which compiles only
    with cgo and the PC/SC headers (libpcsclite-dev); CI's python-tests-shards job installs them."""
    for tool in ("ca-init", "cert-sign"):
        p = subprocess.run(["env", "GOFIPS140=v1.0.0-c2097c7c", "go", "build", "-o", os.path.join(dest, tool),
                            f"./cmd/{tool}"], cwd=ENROLL,
                           capture_output=True, text=True, env=env)
        if p.returncode:
            return (f"{tool} does not build here (it needs cgo and libpcsclite-dev for piv-go): "
                    + " ".join(p.stderr.strip().splitlines()[-2:]))
    return None


@unittest.skipUnless(shutil.which("go"), "needs go")
class ToolBuild(unittest.TestCase):
    def test_a_tool_that_cannot_build_is_named_with_its_cause(self):
        # Without cgo, piv-go (ca-init's smart-card path) does not compile: the reason
        # names the tool and the package the build needs.
        with tempfile.TemporaryDirectory() as d:
            why = build_tools(d, dict(os.environ, CGO_ENABLED="0", **GO_ENV))
        self.assertIsNotNone(why)
        self.assertIn("ca-init", why)
        self.assertIn("libpcsclite-dev", why)


@unittest.skipUnless(shutil.which("go") and shutil.which("yq"), "needs go and yq")
class MintCAWithEitherKey(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bins = tempfile.TemporaryDirectory()
        # A tool that does not build fails every test here, naming why: never a skip,
        # because this is the only place the post-quantum path through the script runs.
        cls.why = build_tools(cls.bins.name, dict(os.environ, **GO_ENV))
        if cls.why:
            return
        subprocess.run(["go", "build", "-o", os.path.join(cls.bins.name, "age-keygen"),
                        "filippo.io/age/cmd/age-keygen"], cwd=ENROLL, check=True)

    @classmethod
    def tearDownClass(cls):
        cls.bins.cleanup()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ca_id = f"dev-pqtest-{uuid.uuid4().hex[:8]}"

    def tearDown(self):
        for f in (ENROLL / "public-keys").glob(f"*{self.ca_id}*"):
            f.unlink()
        shutil.rmtree(self.tmp)

    def mint(self, pq):
        t = self.tmp
        identity = t / "keys.txt"
        # A post-quantum identity is what age-keygen 1.4.0 makes by default, so the
        # script makes it (--mint-ca-if-missing); a classic one is made here first.
        if not pq:
            subprocess.run([os.path.join(self.bins.name, "age-keygen"), "-pq=false", "-o", str(identity)],
                           check=True, capture_output=True)
        manifest = t / "zagros-certs.yaml"
        manifest.write_text(
            "site_id: zagros\n"
            f"ca:\n  root_cert: {t}/root-cert.pem\n  root_key: {t}/ca.key.age\n"
            f"  age_identity: {identity}\n  ca_id: {self.ca_id}\n"
            f"out_dir: {t}/leaves\n"
            "leaves:\n  - name: router\n    cn: goat-zenoh-router\n    eku: serverAuth,clientAuth\n"
            "    sans: [goat-zenoh-router, 127.0.0.1]\n")
        # HOME is the scratch dir (the age identity's ~ lives there); Go keeps the
        # checkout's module and build caches, which a fresh HOME would empty.
        env = dict(os.environ, HOME=str(t), PATH=self.bins.name + os.pathsep + os.environ["PATH"], **GO_ENV)
        return subprocess.run([str(ROOT / "ops/scripts/mint-site-certs.sh"), "zagros", "--manifest", str(manifest),
                               "--only", "router", "--mint-ca-if-missing"],
                              capture_output=True, text=True, env=env, timeout=600), identity

    def check(self, pq):
        if self.why:
            self.fail(self.why)
        p, identity = self.mint(pq)
        self.assertEqual(p.returncode, 0, p.stdout[-1500:] + p.stderr[-1500:])
        self.assertTrue((self.tmp / "root-cert.pem").is_file())
        self.assertTrue((self.tmp / "leaves/router-cert.pem").is_file(), p.stdout[-800:])
        kind = "AGE-SECRET-KEY-PQ-1" if pq else "AGE-SECRET-KEY-1"
        self.assertTrue(any(l.startswith(kind) for l in identity.read_text().splitlines()))

    def test_a_classic_key(self):
        self.check(pq=False)

    def test_a_post_quantum_key(self):
        self.check(pq=True)


if __name__ == "__main__":
    unittest.main()
