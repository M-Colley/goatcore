#!/usr/bin/env python3
"""The ingest's front-door listener: mutual TLS 1.3 for the site Traefik only.

Runs relay-metrics-ingest.py as its own process (the OpenSSL config it reads
through OPENSSL_CONF applies only at process start) with certificates made by
the openssl CLI: a trust bundle, the ingest's SVID, Traefik's SVID, and the
certificates it must refuse.

SecP256r1MLKEM768 in the OpenSSL config needs OpenSSL 3.5 (the ingest image has
it). Under an older OpenSSL the tests run the same config with Groups =
P-256:P-384 and skip the hybrid-group checks."""
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "relay-metrics-ingest.py"
SHIPPED_CNF = HERE / "relay-metrics-ingest-openssl.cnf"
HYBRID_GROUPS = "Groups = SecP256r1MLKEM768:P-256:P-384"


def cli_openssl_at_least(major, minor):
    out = subprocess.run(["openssl", "version"], capture_output=True, text=True).stdout.split()
    m = re.match(r"(\d+)\.(\d+)", out[1]) if len(out) > 1 and out[0] == "OpenSSL" else None
    return bool(m) and (int(m.group(1)), int(m.group(2))) >= (major, minor)


# The server's groups need it in Python's OpenSSL; the hybrid check also in the CLI.
HYBRID = ssl.OPENSSL_VERSION_INFO >= (3, 5)
HYBRID_CLI = HYBRID and cli_openssl_at_least(3, 5)
TD = "spiffe://site.example.test"
TRAEFIK = f"{TD}/traefik"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Certs:
    def __init__(self, root):
        self.root = root

    def ca(self, name):
        key, pem = self.root / f"{name}.key", self.root / f"{name}.pem"
        self._run("req", "-x509", "-keyout", key, "-out", pem, "-subj", f"/CN={name}",
                  "-addext", "basicConstraints=critical,CA:true",
                  "-addext", "keyUsage=critical,keyCertSign")
        return pem, key

    def leaf(self, name, ca, uris, dns=None):
        key, pem = self.root / f"{name}.key", self.root / f"{name}.pem"
        san = ",".join([f"URI:{u}" for u in uris] + ([f"DNS:{dns}"] if dns else []))
        self._run("req", "-x509", "-keyout", key, "-out", pem, "-subj", f"/CN={name}",
                  "-CA", ca[0], "-CAkey", ca[1], "-addext", f"subjectAltName={san}",
                  "-addext", "basicConstraints=critical,CA:false",
                  "-addext", "extendedKeyUsage=serverAuth,clientAuth")
        return pem, key

    @staticmethod
    def _run(*args):
        subprocess.run(["openssl", *args[:1], "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                        "-nodes", "-days", "1", *map(str, args[1:])],
                       check=True, capture_output=True)


class FrontdoorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.cnf = SHIPPED_CNF
        if not HYBRID:
            text = SHIPPED_CNF.read_text()
            assert HYBRID_GROUPS in text
            cls.cnf = root / "openssl-p256.cnf"
            cls.cnf.write_text(text.replace(HYBRID_GROUPS, "Groups = P-256:P-384"))
        certs = Certs(root)
        cls.ca = certs.ca("bundle")
        cls.other_ca = certs.ca("other")
        cls.server = certs.leaf("server", cls.ca, [f"{TD}/relay-metrics-ingest"], "relay-metrics-ingest")
        cls.server2 = certs.leaf("server2", cls.ca, [f"{TD}/relay-metrics-ingest"], "relay-metrics-ingest")
        cls.traefik = certs.leaf("traefik", cls.ca, [TRAEFIK])
        cls.wrong_id = certs.leaf("wrong", cls.ca, [f"{TD}/oauth2-proxy-ext-x"])
        cls.two_ids = certs.leaf("two", cls.ca, [TRAEFIK, f"{TD}/other"])
        cls.foreign = certs.leaf("foreign", cls.other_ca, [TRAEFIK])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.svid = self.dir / "svid"
        self.svid.mkdir()
        self.install(self.server)
        (self.svid / "bundle.pem").write_bytes(self.ca[0].read_bytes())

    def install(self, leaf):
        for src, name in ((leaf[0], "svid.pem"), (leaf[1], "svid-key.pem")):
            tmp = self.svid / f".{name}"
            tmp.write_bytes(src.read_bytes())
            os.replace(tmp, self.svid / name)

    def start(self, wait_tls=True, **extra):
        self.tls_port, self.plain_port = free_port(), free_port()
        env = {"PATH": os.environ.get("PATH", ""), "OPENSSL_CONF": str(self.cnf),
               "RELAY_METRICS_BEARER_TOKEN": "synthetic-local-fixture-token",
               "RELAY_METRICS_ALLOWED_NAMES": "relay-a",
               "RELAY_METRICS_INGEST_DIR": str(self.dir / "ingest"),
               "RELAY_METRICS_LISTEN_PORT": str(self.plain_port),
               "RELAY_METRICS_FRONTDOOR_TLS_ADDR": f"127.0.0.1:{self.tls_port}",
               "RELAY_METRICS_FRONTDOOR_TLS_CERT": str(self.svid / "svid.pem"),
               "RELAY_METRICS_FRONTDOOR_TLS_KEY": str(self.svid / "svid-key.pem"),
               "RELAY_METRICS_FRONTDOOR_TLS_BUNDLE": str(self.svid / "bundle.pem"),
               "RELAY_METRICS_FRONTDOOR_TLS_ALLOWED_CLIENT_IDS": TRAEFIK,
               "RELAY_METRICS_FRONTDOOR_TLS_FILE_WAIT_S": "2"}
        env.update(extra)
        self.proc = subprocess.Popen([sys.executable, str(SCRIPT)], env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.stop)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and self.proc.poll() is None:
            try:
                socket.create_connection(("127.0.0.1", self.plain_port), timeout=0.2).close()
                if wait_tls:
                    socket.create_connection(("127.0.0.1", self.tls_port), timeout=0.2).close()
                return
            except OSError:
                time.sleep(0.05)
        self.fail(f"ingest did not start: exit {self.proc.poll()}\n{self.stop()}")

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
        try:
            _, err = self.proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            _, err = self.proc.communicate()
        self.proc.stderr.close()
        return err

    def client(self, leaf=None, ca=None):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.load_verify_locations(cafile=str((ca or self.ca)[0]))
        if leaf:
            ctx.load_cert_chain(str(leaf[0]), str(leaf[1]))
        return ctx

    def get(self, ctx):
        """HTTP status of GET /healthz over TLS, or None when the ingest refuses."""
        try:
            with socket.create_connection(("127.0.0.1", self.tls_port), timeout=3) as raw:
                with ctx.wrap_socket(raw, server_hostname="relay-metrics-ingest") as conn:
                    self.session = (conn.version(), conn.cipher()[0], conn.getpeercert(binary_form=True))
                    conn.sendall(b"GET /healthz HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
                    head = conn.recv(64)
        except (ssl.SSLError, OSError):
            return None
        return int(head.split()[1]) if head.startswith(b"HTTP/1.1 ") else None

    def s_client(self, *args):
        """openssl s_client's exit code and output, with Traefik's SVID."""
        r = subprocess.run(["openssl", "s_client", "-connect", f"127.0.0.1:{self.tls_port}",
                            "-cert", str(self.traefik[0]), "-key", str(self.traefik[1]),
                            "-CAfile", str(self.ca[0]), *args],
                           input="", capture_output=True, text=True, timeout=10,
                           env={**os.environ, "OPENSSL_CONF": "/dev/null"})
        self.s_client_out = r.stdout + r.stderr
        return r.returncode

    def test_traefik_svid_admitted_tls13_aes_gcm(self):
        self.start()
        self.assertEqual(self.get(self.client(self.traefik)), 200)
        version, cipher, _ = self.session
        self.assertEqual(version, "TLSv1.3")
        self.assertIn(cipher, {"TLS_AES_256_GCM_SHA384", "TLS_AES_128_GCM_SHA256"})

    def plain_status(self):
        with socket.create_connection(("127.0.0.1", self.plain_port), timeout=3) as s:
            s.sendall(b"GET /healthz HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            return s.recv(64)

    def test_plain_listener_kept(self):
        self.start()
        self.assertTrue(self.plain_status().startswith(b"HTTP/1.1 200"))

    def test_plain_listener_serves_while_svid_awaited(self):
        (self.svid / "svid.pem").unlink()
        self.start(wait_tls=False, RELAY_METRICS_FRONTDOOR_TLS_FILE_WAIT_S="30")
        self.assertTrue(self.plain_status().startswith(b"HTTP/1.1 200"))
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", self.tls_port), timeout=0.5).close()
        self.install(self.server)
        deadline = time.monotonic() + 10
        while self.get(self.client(self.traefik)) != 200:
            self.assertIsNone(self.proc.poll(), "ingest exited while the SVID was awaited")
            self.assertLess(time.monotonic(), deadline, "front door did not start once the SVID was written")
            time.sleep(0.2)

    def test_refusals(self):
        self.start()
        cases = {"no client certificate": self.client(),
                 "other SPIFFE ID": self.client(self.wrong_id),
                 "two URI SANs": self.client(self.two_ids),
                 "certificate from another CA": self.client(self.foreign)}
        for name, ctx in cases.items():
            with self.subTest(name):
                self.assertIsNone(self.get(ctx))
        self.assertEqual(self.get(self.client(self.traefik)), 200)

    def test_handshake_parameters_refused(self):
        self.start()
        self.assertEqual(self.s_client("-tls1_3", "-groups", "P-256"), 0)
        cases = {"TLS 1.2": ("-tls1_2",),
                 "ChaCha20-Poly1305": ("-tls1_3", "-ciphersuites", "TLS_CHACHA20_POLY1305_SHA256"),
                 "X25519 only": ("-tls1_3", "-groups", "X25519")}
        for name, args in cases.items():
            with self.subTest(name):
                self.assertNotEqual(self.s_client(*args), 0)

    @unittest.skipUnless(HYBRID_CLI, "OpenSSL below 3.5 has no SecP256r1MLKEM768")
    def test_hybrid_groups(self):
        self.start()
        self.assertEqual(self.s_client("-tls1_3", "-groups", "SecP256r1MLKEM768"), 0)
        self.assertRegex(self.s_client_out, r"Negotiated TLS1\.3 group: SecP256r1MLKEM768")
        # Go's default order: X25519MLKEM768 first, then a HelloRetryRequest.
        self.assertEqual(self.s_client("-tls1_3", "-groups", "X25519MLKEM768:SecP256r1MLKEM768:P-256"), 0)
        self.assertRegex(self.s_client_out, r"Negotiated TLS1\.3 group: SecP256r1MLKEM768")
        self.assertNotEqual(self.s_client("-tls1_3", "-groups", "X25519MLKEM768"), 0)

    def test_svid_rotation_served_without_restart(self):
        self.start()
        self.assertEqual(self.get(self.client(self.traefik)), 200)
        before = self.session[2]
        time.sleep(0.01)  # a distinct mtime on coarse-clock filesystems
        self.install(self.server2)
        self.assertEqual(self.get(self.client(self.traefik)), 200)
        self.assertNotEqual(self.session[2], before)

    def assert_refuses_to_start(self, **env):
        self.tls_port, self.plain_port = free_port(), free_port()
        base = {"PATH": os.environ.get("PATH", ""), "OPENSSL_CONF": str(self.cnf),
                "RELAY_METRICS_BEARER_TOKEN": "synthetic-local-fixture-token",
                "RELAY_METRICS_ALLOWED_NAMES": "relay-a",
                "RELAY_METRICS_INGEST_DIR": str(self.dir / "ingest"),
                "RELAY_METRICS_LISTEN_PORT": str(self.plain_port),
                "RELAY_METRICS_FRONTDOOR_TLS_ADDR": f"127.0.0.1:{self.tls_port}",
                "RELAY_METRICS_FRONTDOOR_TLS_CERT": str(self.svid / "svid.pem"),
                "RELAY_METRICS_FRONTDOOR_TLS_KEY": str(self.svid / "svid-key.pem"),
                "RELAY_METRICS_FRONTDOOR_TLS_BUNDLE": str(self.svid / "bundle.pem"),
                "RELAY_METRICS_FRONTDOOR_TLS_ALLOWED_CLIENT_IDS": TRAEFIK,
                "RELAY_METRICS_FRONTDOOR_TLS_FILE_WAIT_S": "1"}
        r = subprocess.run([sys.executable, str(SCRIPT)], env={**base, **env},
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("refusing to start the front door", r.stderr)
        return r.stderr

    def test_refuses_to_start_when_chacha_allowed(self):
        self.assertIn("beyond AES-GCM", self.assert_refuses_to_start(OPENSSL_CONF="/dev/null"))

    def test_refuses_to_start_on_bad_config(self):
        cases = {"no allowed IDs": {"RELAY_METRICS_FRONTDOOR_TLS_ALLOWED_CLIENT_IDS": ""},
                 "ID not spiffe://": {"RELAY_METRICS_FRONTDOOR_TLS_ALLOWED_CLIENT_IDS": "traefik"},
                 "address without port": {"RELAY_METRICS_FRONTDOOR_TLS_ADDR": "8443x"},
                 "SVID never written": {"RELAY_METRICS_FRONTDOOR_TLS_CERT": str(self.dir / "absent.pem")}}
        for name, env in cases.items():
            with self.subTest(name):
                self.assert_refuses_to_start(**env)


if __name__ == "__main__":
    unittest.main()
