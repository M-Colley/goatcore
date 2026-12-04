"""crutch-crl-refresh installs only a current CRL from the CA that issues client certs.

The script (ops/ansible/roles/goat-public-mtls-crutch/templates/crutch-crl-refresh.sh.j2)
is rendered with the role's defaults, its data root moved into a temporary
directory laid out as the role lays out a host: the staged CA certificates and
the CRL file the Traefik container mounts, all under <data root>/traefik/. The
endpoint is a local file. Each case writes a CRL to the endpoint and runs the
script.

Installed (exit 0), as the one verified CRL and nothing else:
  - a current CRL from the intermediate (the issuer of client certificates),
    with a CRL number above the installed one;
  - the same CRL again (nothing changes);
  - where the role places no intermediate, a current CRL from the root.
Refused (exit 1), the installed CRL kept:
  - a CRL from the root where the role places an intermediate, or from another key;
  - an expired CRL, one dated in the future, one with no CRL number, one with
    a CRL number below the installed one (0x0A after 0x0B), and a different CRL
    with the same number;
  - a response whose first CRL is forged, whatever follows it;
  - a CRL from the root where the intermediate file also holds the root;
  - an endpoint that cannot be read.
A CRL number one byte longer is above (0x100 after 0xFF), and an installed CRL
from the issuer with no CRL number is below any number.
No temporary file is left in the directory after any run.

Run: python3 -m pytest tests/test_crutch_crl_refresh.py
"""
import datetime
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import jinja2
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/goat-public-mtls-crutch"
NOW = datetime.datetime.now(datetime.timezone.utc)
DAY = datetime.timedelta(days=1)


def name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def ca(cn, issuer_cn=None, issuer_key=None):
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (x509.CertificateBuilder()
            .subject_name(name(cn)).issuer_name(name(issuer_cn or cn))
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(NOW - DAY).not_valid_after(NOW + 30 * DAY)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
            .sign(issuer_key or key, hashes.SHA256()))
    return key, cert


def crl(cn, key, number=2, last=None, next_=DAY, revoked=()):
    b = (x509.CertificateRevocationListBuilder().issuer_name(name(cn))
         .last_update(NOW + last if last is not None else NOW - datetime.timedelta(minutes=1)))
    if next_ is not None:
        b = b.next_update(NOW + next_)
    if number is not None:
        b = b.add_extension(x509.CRLNumber(number), critical=False)
    for serial in revoked:
        b = b.add_revoked_certificate(x509.RevokedCertificateBuilder()
                                      .serial_number(serial).revocation_date(NOW - DAY).build())
    return b.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)


def pem(cert):
    return cert.public_bytes(serialization.Encoding.PEM)


INT = "zagros offline intermediate"
ROOT_CN = "zagros offline root"


@unittest.skipUnless(shutil.which("openssl") and shutil.which("curl"), "openssl and curl are required")
class CrlRefresh(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)
        self.root_key, self.root = ca(ROOT_CN)
        self.int_key, self.intermediate = ca(INT, ROOT_CN, self.root_key)
        self.data = self.d / "data-root"
        self.traefik = self.data / "traefik"
        self.traefik.mkdir(parents=True)
        (self.traefik / "offline-ca-root.pem").write_bytes(pem(self.root))
        (self.traefik / "offline-ca-intermediate.pem").write_bytes(pem(self.intermediate))
        # The role's placeholder, before any CRL was fetched.
        self.installed = self.traefik / "crl.pem"
        self.installed.write_text("-----BEGIN X509 CRL-----\nplaceholder\n-----END X509 CRL-----\n")
        self.served = self.d / "endpoint" / "crl.pem"
        self.served.parent.mkdir()
        self.render()

    def render(self, intermediate=True):
        defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
        defaults.update(crutch_crl_endpoint=f"file://{self.served}", crutch_data_root=str(self.data))
        if not intermediate:
            defaults["crutch_offline_ca_intermediate_path_local"] = ""
        script = jinja2.Template((ROLE / "templates/crutch-crl-refresh.sh.j2").read_text()).render(
            playbook_dir="/nonexistent", **defaults)
        self.script = self.d / "crutch-crl-refresh.sh"
        self.script.write_text(script)

    def run_script(self, served):
        self.served.write_bytes(served)
        r = subprocess.run(["bash", str(self.script)], capture_output=True, text=True, timeout=60)
        self.assertEqual(sorted(p.name for p in self.traefik.iterdir()),
                         ["crl.pem", "offline-ca-intermediate.pem", "offline-ca-root.pem"], r.stderr)
        return r

    def assert_installed(self, body, r):
        self.assertEqual(r.returncode, 0, r.stderr)
        got = self.installed.read_bytes()
        self.assertEqual(got.count(b"-----BEGIN"), 1, got)
        self.assertEqual(x509.load_pem_x509_crl(got), x509.load_pem_x509_crl(body))

    def assert_refused(self, r, before):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.installed.read_bytes(), before)

    def install_first(self, number=5):
        body = crl(INT, self.int_key, number=number, revoked=[2001])
        self.assert_installed(body, self.run_script(body))
        return self.installed.read_bytes()

    def test_a_current_crl_from_the_intermediate_is_installed_in_the_mounted_file(self):
        body = crl(INT, self.int_key, revoked=[2001])
        self.assert_installed(body, self.run_script(body))

    def test_a_higher_crl_number_replaces_the_installed_crl(self):
        self.install_first(5)
        body = crl(INT, self.int_key, number=6, revoked=[2001, 2002])
        self.assert_installed(body, self.run_script(body))

    def test_the_same_crl_again_changes_nothing(self):
        self.install_first(5)
        before = self.installed.read_bytes()
        r = self.run_script(before)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.installed.read_bytes(), before)

    def test_only_the_verified_crl_is_installed(self):
        body = crl(INT, self.int_key)
        extra = crl(INT, ec.generate_private_key(ec.SECP256R1()), number=9) + pem(self.root)
        self.assert_installed(body, self.run_script(b"<html>\n" + body + extra))

    def test_where_no_intermediate_is_placed_a_crl_from_the_root_is_installed(self):
        (self.traefik / "offline-ca-intermediate.pem").unlink()
        self.render(intermediate=False)
        body = crl(ROOT_CN, self.root_key)
        self.served.write_bytes(body)
        r = subprocess.run(["bash", str(self.script)], capture_output=True, text=True, timeout=60)
        self.assert_installed(body, r)

    def test_a_crl_from_the_root_is_refused_where_an_intermediate_is_placed(self):
        before = self.install_first()
        self.assert_refused(self.run_script(crl(ROOT_CN, self.root_key, number=50)), before)

    def test_a_crl_signed_by_another_key_is_refused(self):
        before = self.install_first()
        self.assert_refused(self.run_script(crl(INT, ec.generate_private_key(ec.SECP256R1()), number=50)), before)

    def test_an_expired_crl_is_refused(self):
        before = self.install_first()
        self.assert_refused(self.run_script(crl(INT, self.int_key, number=50, last=-3 * DAY, next_=-DAY)), before)

    def test_a_crl_dated_in_the_future_is_refused(self):
        before = self.install_first()
        self.assert_refused(self.run_script(crl(INT, self.int_key, number=50, last=10 * DAY, next_=11 * DAY)), before)

    def test_a_crl_with_no_crl_number_is_refused(self):
        before = self.install_first()
        self.assert_refused(self.run_script(crl(INT, self.int_key, number=None)), before)

    def test_a_lower_crl_number_is_refused(self):
        before = self.install_first(5)
        self.assert_refused(self.run_script(crl(INT, self.int_key, number=3)), before)

    def test_a_number_one_byte_longer_is_above(self):
        self.install_first(0xFF)
        body = crl(INT, self.int_key, number=0x100)
        self.assert_installed(body, self.run_script(body))

    def test_a_lower_number_of_the_same_width_is_below(self):
        before = self.install_first(0x0B)
        self.assert_refused(self.run_script(crl(INT, self.int_key, number=0x0A)), before)

    def test_an_installed_crl_with_no_number_is_below_any_number(self):
        self.installed.write_bytes(crl(INT, self.int_key, number=None))
        body = crl(INT, self.int_key, number=0x32)
        self.assert_installed(body, self.run_script(body))

    def test_a_response_whose_first_crl_is_forged_is_refused(self):
        before = self.install_first()
        forged = crl(INT, ec.generate_private_key(ec.SECP256R1()), number=50)
        self.assert_refused(self.run_script(forged + crl(INT, self.int_key, number=51)), before)

    def test_a_root_crl_is_refused_where_the_intermediate_file_also_holds_the_root(self):
        (self.traefik / "offline-ca-intermediate.pem").write_bytes(pem(self.intermediate) + pem(self.root))
        before = self.install_first()
        self.assert_refused(self.run_script(crl(ROOT_CN, self.root_key, number=50)), before)

    def test_an_endpoint_that_cannot_be_read_keeps_the_installed_crl(self):
        before = self.install_first()
        self.served.unlink()
        r = subprocess.run(["bash", str(self.script)], capture_output=True, text=True, timeout=60)
        self.assert_refused(r, before)
        self.assertEqual(sorted(p.name for p in self.traefik.iterdir()),
                         ["crl.pem", "offline-ca-intermediate.pem", "offline-ca-root.pem"])

    def test_a_different_crl_with_the_same_number_is_refused(self):
        before = self.install_first(5)
        self.assert_refused(self.run_script(crl(INT, self.int_key, number=5, revoked=[])), before)


if __name__ == "__main__":
    unittest.main()
