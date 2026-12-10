# SPDX-License-Identifier: Apache-2.0
"""The monitor over TLS (--tls-credentials) and its health check, bn_monitor_check.py.

TLS 1.3 only, a client certificate from the CA required. --require-fips refuses to start when the
OpenSSL in the process has no FIPS provider with fips=yes as the default property; the positive
FIPS case is ops/simple-bn/fips-probe/probe.sh, which needs the provider installed.
"""
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SBN = os.path.dirname(HERE)
sys.path.insert(0, SBN)
import bn_monitor  # noqa: E402


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _openssl(*args, cwd):
    subprocess.run(["openssl", *args], cwd=cwd, check=True, capture_output=True,
                   env={k: v for k, v in os.environ.items() if k != "OPENSSL_CONF"})


@unittest.skipUnless(shutil.which("openssl"), "needs the openssl command to make test certificates")
class MonitorTls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.cred = os.path.join(cls.dir, "cred")
        os.mkdir(cls.cred)
        d = cls.dir
        ec = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes"]
        _openssl("req", "-x509", *ec, "-days", "1", "-subj", "/CN=test-ca", "-keyout", "ca.key",
                 "-out", os.path.join(cls.cred, "monitor-ca.crt"), cwd=d)
        _openssl("req", *ec, "-subj", "/CN=monitor", "-keyout", os.path.join(cls.cred, "monitor.key"), "-out", "m.csr", cwd=d)
        with open(os.path.join(d, "m.ext"), "w") as f:
            f.write("subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth\n")
        _openssl("x509", "-req", "-in", "m.csr", "-CA", os.path.join(cls.cred, "monitor-ca.crt"), "-CAkey", "ca.key",
                 "-CAcreateserial", "-days", "1", "-extfile", "m.ext", "-out", os.path.join(cls.cred, "monitor.crt"), cwd=d)
        _openssl("req", *ec, "-subj", "/CN=checker", "-keyout", "client.key", "-out", "c.csr", cwd=d)
        with open(os.path.join(d, "c.ext"), "w") as f:
            f.write("extendedKeyUsage=clientAuth\n")
        _openssl("x509", "-req", "-in", "c.csr", "-CA", os.path.join(cls.cred, "monitor-ca.crt"), "-CAkey", "ca.key",
                 "-CAcreateserial", "-days", "1", "-extfile", "c.ext", "-out", "client.crt", cwd=d)
        cls.status = os.path.join(d, "status")
        os.mkdir(cls.status)
        cls.port = _free_port()
        env = dict(os.environ, CREDENTIALS_DIRECTORY=cls.cred)
        cls.proc = subprocess.Popen([sys.executable, os.path.join(SBN, "bn_monitor.py"), "--bind", "127.0.0.1",
                                     "--port", str(cls.port), "--status-dir", cls.status, "--tls-credentials"], env=env)
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", cls.port), timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def check(self, *extra):
        return subprocess.run([sys.executable, os.path.join(SBN, "bn_monitor_check.py"), "127.0.0.1", str(self.port),
                               os.path.join(self.cred, "monitor-ca.crt"), *extra], capture_output=True, text=True)

    def test_check_with_client_certificate_gets_ok(self):
        r = self.check(os.path.join(self.dir, "client.crt"), os.path.join(self.dir, "client.key"))
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok"), r.stderr)

    def test_check_without_client_certificate_is_refused(self):
        r = self.check()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok: refused without a client certificate"), r.stderr)

    def test_tls12_refused(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        with socket.create_connection(("127.0.0.1", self.port), timeout=3) as raw:
            with self.assertRaises(ssl.SSLError):
                ctx.wrap_socket(raw)

    def test_check_fails_against_plain_http(self):
        port = _free_port()
        p = subprocess.Popen([sys.executable, os.path.join(SBN, "bn_monitor.py"), "--bind", "127.0.0.1",
                              "--port", str(port), "--status-dir", self.status])
        try:
            for _ in range(50):
                try:
                    socket.create_connection(("127.0.0.1", port), timeout=1).close()
                    break
                except OSError:
                    time.sleep(0.1)
            r = subprocess.run([sys.executable, os.path.join(SBN, "bn_monitor_check.py"), "127.0.0.1", str(port),
                                os.path.join(self.cred, "monitor-ca.crt")], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
        finally:
            p.terminate()
            p.wait()


class RequireFips(unittest.TestCase):
    def test_refuses_to_start_without_the_fips_provider(self):
        available, default_fips = bn_monitor.fips_state()
        if available and default_fips:
            self.skipTest("this host's OpenSSL runs on the FIPS provider; fips-probe covers that case")
        r = subprocess.run([sys.executable, os.path.join(SBN, "bn_monitor.py"), "--bind", "127.0.0.1",
                            "--port", str(_free_port()), "--require-fips"], capture_output=True, text=True, timeout=10)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not starting", r.stderr)
        self.assertNotIn(bn_monitor.FIPS_MARKER, r.stderr)

    def test_tls_credentials_need_credentials_directory(self):
        env = {k: v for k, v in os.environ.items() if k != "CREDENTIALS_DIRECTORY"}
        r = subprocess.run([sys.executable, os.path.join(SBN, "bn_monitor.py"), "--bind", "127.0.0.1",
                            "--port", str(_free_port()), "--tls-credentials"], capture_output=True, text=True,
                           timeout=10, env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("CREDENTIALS_DIRECTORY", r.stderr)


if __name__ == "__main__":
    unittest.main()
