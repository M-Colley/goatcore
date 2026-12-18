#!/usr/bin/env python3
"""test_crl_sync.py — files/card-crl-sync.sh builds the CRL file the card door's nginx
loads only when every CA of every enabled profile has a current CRL signed by it, and
the file it builds makes OpenSSL (the library nginx verifies cards with) refuse a
revoked card.

Every key and certificate is made here with the openssl CLI: a root, an issuing CA
under it, and cards. Needs bash, openssl, GNU date; one test needs curl. Standard
library only.
Run: python3 ops/ansible/roles/icam-mtls-proxy/test_crl_sync.py
"""
import functools
import http.server
import pathlib
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

ROLE = pathlib.Path(__file__).resolve().parent
SCRIPT = ROLE / "files/card-crl-sync.sh"

CA_EXT = "basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n"
CA_CNF = """[ca]
default_ca = this
[this]
database = {d}/index.txt
crlnumber = {d}/crlnumber
default_md = sha256
default_crl_days = 7
"""


def ossl(*args, check=True):
    return subprocess.run(["openssl", *map(str, args)], check=check, capture_output=True, text=True)


class TestPki:
    """A throwaway PKI under one directory: CAs, cards, CRLs."""

    def __init__(self, root):
        self.root = pathlib.Path(root)

    def _key_and_csr(self, name, subj):
        d = self.root / name
        d.mkdir(parents=True)
        ossl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
             "-keyout", d / "key.pem", "-out", d / "csr.pem", "-subj", subj)
        return d

    def ca(self, name, subj, issuer=None):
        d = self._key_and_csr(name, subj)
        (d / "ext.cnf").write_text(CA_EXT)
        sign = ["-CA", self.root / issuer / "crt.pem", "-CAkey", self.root / issuer / "key.pem", "-CAcreateserial"] \
            if issuer else ["-signkey", d / "key.pem"]
        ossl("x509", "-req", "-in", d / "csr.pem", "-out", d / "crt.pem", "-days", "30", "-extfile", d / "ext.cnf", *sign)
        (d / "index.txt").write_text("")
        (d / "crlnumber").write_text("1000\n")
        (d / "ca.cnf").write_text(CA_CNF.format(d=d))
        return d

    def card(self, name, ca, cn):
        d = self._key_and_csr(name, f"/CN={cn}")
        ossl("x509", "-req", "-in", d / "csr.pem", "-out", d / "crt.pem", "-days", "30",
             "-CA", self.root / ca / "crt.pem", "-CAkey", self.root / ca / "key.pem", "-CAcreateserial")
        return d / "crt.pem"

    def revoke(self, ca, cert):
        d = self.root / ca
        ossl("ca", "-config", d / "ca.cnf", "-keyfile", d / "key.pem", "-cert", d / "crt.pem", "-revoke", cert)

    def crl(self, ca, out, seconds=None, der=False):
        """The CA's CRL as of now; `seconds` shortens its life (default 7 days)."""
        d = self.root / ca
        life = ["-crlsec", seconds] if seconds else []
        pathlib.Path(out).parent.mkdir(parents=True, exist_ok=True)
        ossl("ca", "-config", d / "ca.cnf", "-keyfile", d / "key.pem", "-cert", d / "crt.pem", "-gencrl", "-out", out, *life)
        if der:
            ossl("crl", "-in", out, "-outform", "DER", "-out", out)
        return pathlib.Path(out)


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        """No access log in the test output."""


def sync(pki_dir, out, *ids):
    return subprocess.run(["bash", str(SCRIPT), "--pki-dir", str(pki_dir), "--out", str(out), *ids],
                          capture_output=True, text=True)


def chain_verdict(bundle, crl_file, card):
    """What nginx's `ssl_crl` asks of OpenSSL: check revocation for the whole chain."""
    r = ossl("verify", "-crl_check_all", "-CAfile", bundle, "-CRLfile", crl_file, card, check=False)
    return r.returncode == 0, r.stdout + r.stderr


@unittest.skipUnless(shutil.which("openssl") and shutil.which("bash"), "needs bash and openssl")
class CrlSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="card-crl-sync-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.pki = TestPki(self.tmp / "ca")
        self.pki.ca("root", "/CN=Test Root CA/O=zagros test")
        self.pki.ca("issuing", "/CN=Test ID CA-1/O=zagros test", issuer="root")
        self.good = self.pki.card("good", "issuing", "GOOD.CARD.1234567890")
        self.revoked = self.pki.card("revoked", "issuing", "REVOKED.CARD.1234567891")
        self.pki.revoke("issuing", self.revoked)
        # The staged layout the role reads: <dir>/<id>/ca-bundle.pem and <dir>/<id>/crl/.
        self.dir = self.tmp / "pki"
        self.alpha = self.dir / "alpha"
        (self.alpha / "crl").mkdir(parents=True)
        self.bundle = self.alpha / "ca-bundle.pem"
        self.bundle.write_text((self.pki.root / "issuing/crt.pem").read_text() + (self.pki.root / "root/crt.pem").read_text())
        self.out = self.tmp / "door/crl/crl.pem"

    def stage_all(self):
        self.pki.crl("root", self.alpha / "crl/root.crl")
        self.pki.crl("issuing", self.alpha / "crl/issuing.crl")

    def assert_refused(self, r, *needles):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        for n in needles:
            self.assertIn(n, r.stderr)

    def test_a_revoked_card_is_refused_and_a_good_card_passes(self):
        self.stage_all()
        r = sync(self.dir, self.out, "alpha")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(self.out.read_text().count("BEGIN X509 CRL"), 2)
        ok, why = chain_verdict(self.bundle, self.out, self.good)
        self.assertTrue(ok, why)
        ok, why = chain_verdict(self.bundle, self.out, self.revoked)
        self.assertFalse(ok)
        self.assertIn("certificate revoked", why)
        again = sync(self.dir, self.out, "alpha")
        self.assertEqual(again.returncode, 0, again.stderr)          # unchanged: no reload owed

    def test_no_crl_at_all_is_refused_and_nothing_is_written(self):
        r = sync(self.dir, self.out, "alpha")
        self.assert_refused(r, "CN=Test ID CA-1", "CN=Test Root CA", "no CRL from it is staged")
        self.assertFalse(self.out.exists())

    def test_a_ca_in_the_bundle_with_no_crl_is_refused(self):
        self.pki.crl("issuing", self.alpha / "crl/issuing.crl")      # the root's CRL is missing
        r = sync(self.dir, self.out, "alpha")
        self.assert_refused(r, "CN=Test Root CA")
        self.assertNotIn("CN=Test ID CA-1'", r.stderr)
        self.assertFalse(self.out.exists())

    def test_a_crl_past_next_update_is_refused_and_the_installed_file_is_kept(self):
        self.stage_all()
        self.assertEqual(sync(self.dir, self.out, "alpha").returncode, 3)
        before = self.out.read_text()
        # Both the staged and the installed CRL of the issuing CA run out.
        self.pki.crl("issuing", self.alpha / "crl/issuing.crl", seconds=1)
        short = self.out.read_text().replace(
            self._block_signed_by("issuing", before), (self.alpha / "crl/issuing.crl").read_text().strip())
        self.out.write_text(short)
        time.sleep(2.1)
        r = sync(self.dir, self.out, "alpha")
        self.assert_refused(r, "CN=Test ID CA-1", "past nextUpdate")
        self.assertEqual(self.out.read_text(), short)
        # What nginx does with the file it still holds: the CA's cards stop verifying.
        ok, why = chain_verdict(self.bundle, self.out, self.good)
        self.assertFalse(ok)
        self.assertIn("CRL has expired", why)

    def _block_signed_by(self, ca, text):
        blocks = ["-----BEGIN X509 CRL-----" + b.split("-----END X509 CRL-----")[0] + "-----END X509 CRL-----"
                  for b in text.split("-----BEGIN X509 CRL-----")[1:]]
        for b in blocks:
            f = self.tmp / "one.crl"
            f.write_text(b + "\n")
            r = ossl("crl", "-in", f, "-CAfile", self.pki.root / ca / "crt.pem", "-noout", check=False)
            if "verify OK" in r.stderr:
                return b
        raise AssertionError(f"no CRL signed by {ca}")

    def test_a_crl_signed_by_another_key_under_the_same_name_is_refused(self):
        self.pki.crl("root", self.alpha / "crl/root.crl")
        forger = TestPki(self.tmp / "forger")
        forger.ca("issuing", "/CN=Test ID CA-1/O=zagros test")       # same name, another key
        forger.crl("issuing", self.alpha / "crl/issuing.crl")
        r = sync(self.dir, self.out, "alpha")
        self.assert_refused(r, "CN=Test ID CA-1", "its key did not sign it")
        self.assertFalse(self.out.exists())

    def test_a_file_that_is_not_a_crl_is_refused(self):
        self.stage_all()
        (self.alpha / "crl/notes.txt").write_text("not a CRL\n")
        r = sync(self.dir, self.out, "alpha")
        self.assert_refused(r, "notes.txt is not a CRL")
        self.assertFalse(self.out.exists())

    def test_der_crls_are_accepted(self):
        self.pki.crl("root", self.alpha / "crl/root.crl", der=True)
        self.pki.crl("issuing", self.alpha / "crl/issuing.crl", der=True)
        self.assertEqual(sync(self.dir, self.out, "alpha").returncode, 3)
        self.assertFalse(chain_verdict(self.bundle, self.out, self.revoked)[0])

    def test_a_refresh_that_revokes_a_card_refuses_it_from_then_on(self):
        self.stage_all()
        self.assertEqual(sync(self.dir, self.out, "alpha").returncode, 3)
        self.assertTrue(chain_verdict(self.bundle, self.out, self.good)[0])
        time.sleep(1.1)                                              # thisUpdate has one-second resolution
        self.pki.revoke("issuing", self.good)
        self.pki.crl("issuing", self.alpha / "crl/issuing.crl")
        self.assertEqual(sync(self.dir, self.out, "alpha").returncode, 3)
        ok, why = chain_verdict(self.bundle, self.out, self.good)
        self.assertFalse(ok)
        self.assertIn("certificate revoked", why)

    def test_an_older_crl_never_displaces_the_newer_one_installed(self):
        old = self.pki.crl("issuing", self.tmp / "old-issuing.crl")  # before the next revocation
        time.sleep(1.1)
        self.pki.revoke("issuing", self.good)
        self.stage_all()
        self.assertEqual(sync(self.dir, self.out, "alpha").returncode, 3)
        shutil.copy(old, self.alpha / "crl/issuing.crl")             # a replayed or stale file
        r = sync(self.dir, self.out, "alpha")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(chain_verdict(self.bundle, self.out, self.good)[0])

    def test_each_profile_needs_its_own_crls(self):
        other = TestPki(self.tmp / "ca2")
        other.ca("solo", "/CN=Other Nation ID CA/O=zagros test")
        beta = self.dir / "beta"
        (beta / "crl").mkdir(parents=True)
        shutil.copy(other.root / "solo/crt.pem", beta / "ca-bundle.pem")
        beta_card = other.card("card", "solo", "BETA.CARD.1")
        other.revoke("solo", beta_card)
        self.stage_all()
        # alpha is complete; beta has nothing, and alpha's CRLs do not stand in for it.
        shutil.copy(self.alpha / "crl/root.crl", beta / "crl/root.crl")
        r = sync(self.dir, self.out, "alpha", "beta")
        self.assert_refused(r, "beta: CA 'O=zagros test,CN=Other Nation ID CA'")
        self.assertFalse(self.out.exists())
        other.crl("solo", beta / "crl/solo.crl")
        r = sync(self.dir, self.out, "alpha", "beta")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(self.out.read_text().count("BEGIN X509 CRL"), 3)
        self.assertFalse(chain_verdict(self.bundle, self.out, self.revoked)[0])
        self.assertFalse(chain_verdict(beta / "ca-bundle.pem", self.out, beta_card)[0])
        self.assertTrue(chain_verdict(self.bundle, self.out, self.good)[0])

    def test_a_missing_bundle_or_a_path_as_profile_id_is_refused(self):
        self.stage_all()
        self.assert_refused(sync(self.dir, self.out, "alpha", "gamma"), "gamma/ca-bundle.pem is missing")
        self.assert_refused(sync(self.dir, self.out, "../alpha"), "is not a directory name")
        self.assertFalse(self.out.exists())

    @unittest.skipUnless(shutil.which("curl"), "needs curl")
    def test_crl_urls_are_fetched_and_a_dead_source_is_reported(self):
        served = self.tmp / "served"
        self.pki.crl("root", served / "root.crl", der=True)
        self.pki.crl("issuing", served / "issuing.crl", der=True)
        handler = functools.partial(QuietHandler, directory=str(served))
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        (self.alpha / "crl-urls").write_text(f"# the profile's CRLs\n{base}/root.crl\n{base}/issuing.crl\n")
        r = sync(self.dir, self.out, "alpha")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertFalse(chain_verdict(self.bundle, self.out, self.revoked)[0])
        self.assertTrue(chain_verdict(self.bundle, self.out, self.good)[0])
        # A source that answers with something else: reported (exit 4), last download kept.
        time.sleep(1.1)                                              # If-Modified-Since has one-second resolution
        (served / "issuing.crl").write_text("<html>moved</html>\n")
        (self.alpha / "crl-urls").write_text(f"{base}/root.crl\n{base}/issuing.crl\n{base}/gone.crl\n")
        r = sync(self.dir, self.out, "alpha")
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("did not return a CRL", r.stderr)
        self.assertIn("could not fetch", r.stderr)
        self.assertFalse(chain_verdict(self.bundle, self.out, self.revoked)[0])


if __name__ == "__main__":
    unittest.main()
