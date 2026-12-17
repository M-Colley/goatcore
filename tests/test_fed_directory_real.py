"""The directory step against a real saltlick (ops/federation/standup/directory.py).

saltlick, the peering directory, is released separately from goatcore.
tests/test_fed_directory.py runs the step against a stand-in that copies saltlick's
rules, so a change on either side that the stand-in does not copy goes unseen. This
file runs the same step against the directory itself: saltlick built from source at the
commit ops/release/saltlick.pin names, started on a loopback port with an empty
database, behind a TLS front made here (the step asks https only).

Each test is two parties doing what the runbook has them do: publish, then read what
the other published. What is checked is what both projects document: an entry and a
hosted package, a package per counterparty, a CA certificate, a SPIFFE bundle, and a
name that stays with the first key that claimed it.

Where the saltlick comes from:

    SALTLICK_BIN   a built saltlick binary; nothing is fetched or built
    SALTLICK_SRC   a saltlick checkout to build as it is
    SALTLICK_REF   a commit, tag or branch of SALTLICK_REPO to fetch and build,
                   instead of the pinned commit (the nightly run gives `main`)
    SALTLICK_REPO  default https://github.com/USAREUR-AF/saltlick

The tests run only when asked: GOAT_TEST_SALTLICK=1, or GOAT_TEST_REQUIRE_SALTLICK=1,
which federation-directory-real.yml and saltlick-main-nightly.yml set. The general
Python suite collects this file and skips it, so a saltlick change does not fail a
required check. Without Go, git, openssl or the network the tests SKIP and say which
was missing; with GOAT_TEST_REQUIRE_SALTLICK=1 they fail instead. A command that runs
past SH_TIMEOUT counts as missing, so pytest names it before the job's deadline.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
VEC = REPO / "ops/federation/vectors"
PIN = REPO / "ops/release/saltlick.pin"
spec = importlib.util.spec_from_file_location("fed_directory_real", REPO / "ops/federation/standup/directory.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)

KEY = {s: VEC / f"testkeys/{s}.seed.hex" for s in ("xaa", "xab")}
PUB = {s: (VEC / f"testkeys/{s}.public.b64").read_text().strip() for s in ("xaa", "xab")}
BASE = {s: VEC / f"compose-full/package-{s}.canonical.json" for s in ("xaa", "xab")}
BUNDLE = (b'{"keys":[{"use":"jwt-svid","kty":"OKP","crv":"Ed25519","kid":"k1",'
          b'"x":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"}],"spiffe_sequence":1}\n')
REQUIRED = os.environ.get("GOAT_TEST_REQUIRE_SALTLICK") == "1"
pytestmark = pytest.mark.skipif(
    not (REQUIRED or os.environ.get("GOAT_TEST_SALTLICK") == "1"),
    reason="runs against a real saltlick only with GOAT_TEST_SALTLICK=1 or GOAT_TEST_REQUIRE_SALTLICK=1")
# Under the 15-minute job deadline of the workflows that run this file.
SH_TIMEOUT = 420


def unavailable(why):
    """No saltlick to test against: a failure where CI requires one, else a SKIP."""
    if REQUIRED:
        pytest.fail(f"GOAT_TEST_REQUIRE_SALTLICK=1, but {why}")
    pytest.skip(why)


def pinned(key):
    for line in PIN.read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1]
    raise AssertionError(f"{PIN} has no {key}")


def sh(args, cwd, env=None):
    """The finished command; one that runs past SH_TIMEOUT comes back as exit 124."""
    try:
        return subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=SH_TIMEOUT)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"`{' '.join(args)}` ran past {SH_TIMEOUT} s")


@pytest.fixture(scope="session")
def saltlick(tmp_path_factory):
    """The path of a saltlick binary: given, or built from the source the pin names."""
    given = os.environ.get("SALTLICK_BIN")
    if given:
        if not os.access(given, os.X_OK):
            unavailable(f"SALTLICK_BIN {given} is not an executable file")
        return given
    for tool in ("go", "git"):
        if not shutil.which(tool):
            unavailable(f"{tool} is not on PATH, and saltlick is built from source")
    work = tmp_path_factory.mktemp("saltlick")
    src = os.environ.get("SALTLICK_SRC")
    if not src:
        repo = os.environ.get("SALTLICK_REPO", "https://github.com/USAREUR-AF/saltlick")
        ref = os.environ.get("SALTLICK_REF") or pinned("SALTLICK_COMMIT")
        src = str(work / "src")
        os.makedirs(src)
        for step in (["git", "init", "-q"], ["git", "fetch", "-q", "--depth", "1", repo, ref],
                     ["git", "checkout", "-q", "FETCH_HEAD"]):
            r = sh(step, src)
            if r.returncode != 0:
                unavailable(f"saltlick {ref} could not be fetched from {repo}: {r.stderr.strip()[-300:]}")
        print(f"saltlick source: {repo} at {sh(['git', 'rev-parse', 'HEAD'], src).stdout.strip()} ({ref})")
    binary = str(work / "saltlick")
    # A build never edits go.mod or go.sum, and every module matches the hash go.sum records.
    env = dict(os.environ, GOFLAGS="-mod=readonly", CGO_ENABLED="0")
    for step in (["go", "build", "-o", binary, "./cmd/saltlick"], ["go", "mod", "verify"]):
        r = sh(step, src, env)
        if r.returncode != 0:
            unavailable(f"`{' '.join(step)}` failed in {src}: {(r.stderr or r.stdout).strip()[-600:]}")
    return binary


@pytest.fixture(scope="session")
def tls_cert(tmp_path_factory):
    """A throwaway certificate for 127.0.0.1: the step asks a directory over https only."""
    if not shutil.which("openssl"):
        unavailable("openssl is not on PATH, and the TLS front needs a certificate")
    t = tmp_path_factory.mktemp("tls")
    crt, key = t / "dir.pem", t / "dir.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(key), "-out", str(crt)], check=True, capture_output=True)
    return crt, key


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TlsFront:
    """https on a loopback port in front of saltlick's plain listener, as the proxy in
    front of a deployed directory is. It carries bytes both ways and changes none."""

    def __init__(self, crt, key, upstream_port):
        self.upstream = ("127.0.0.1", upstream_port)
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(str(crt), str(key))
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.open = True
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while self.open:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(conn,), daemon=True).start()

    def serve(self, conn):
        try:
            client = self.ctx.wrap_socket(conn, server_side=True)
            server = socket.create_connection(self.upstream, timeout=10)
        except OSError:
            conn.close()
            return
        back = threading.Thread(target=self.pump, args=(server, client), daemon=True)
        back.start()
        self.pump(client, server)
        back.join(10)
        for s in (client, server):
            with contextlib.suppress(OSError):
                s.close()

    @staticmethod
    def pump(src, dst):
        try:
            while True:
                chunk = src.recv(65536)
                if not chunk:
                    break
                dst.sendall(chunk)
        except OSError:
            # Either end closing mid-copy ends this direction; the other direction
            # and close() tear down the rest.
            pass
        with contextlib.suppress(OSError):
            dst.shutdown(socket.SHUT_WR)

    def close(self):
        self.open = False
        self.listener.close()


@pytest.fixture
def directory(saltlick, tls_cert, tmp_path, monkeypatch):
    """A saltlick with an empty database behind the TLS front; yields its https URL."""
    crt, key = tls_cert
    port = free_port()
    log = open(tmp_path / "saltlick.log", "wb")
    # The per-source rate limits are off: every request here comes from one address.
    proc = subprocess.Popen([saltlick, "serve", "-addr", f"127.0.0.1:{port}", "-db", str(tmp_path / "saltlick.db"),
                             "-read-limit", "0", "-write-limit", "0"], stdout=log, stderr=subprocess.STDOUT)
    front = TlsFront(crt, key, port)
    monkeypatch.setenv("SSL_CERT_FILE", str(crt))
    # urllib keeps one process-wide opener, and with it the trust store it was built
    # with; drop it so the step's requests trust this certificate, and again afterwards.
    urllib.request.install_opener(None)
    url = f"https://127.0.0.1:{front.port}"
    try:
        ends = time.monotonic() + 30
        while True:
            if proc.poll() is not None:
                log.flush()
                pytest.fail(f"saltlick exited {proc.returncode}: {(tmp_path / 'saltlick.log').read_text()[-600:]}")
            try:
                if fetch(url + "/v1/version", crt)[0] == 200:
                    break
            except OSError:
                # Refused or reset until saltlick listens; the loop retries until `ends`.
                pass
            if time.monotonic() > ends:
                pytest.fail("saltlick did not answer /v1/version within 30 s")
            time.sleep(0.1)
        yield url
    finally:
        front.close()
        proc.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(10)
        if proc.poll() is None:
            proc.kill()
        log.close()
        urllib.request.install_opener(None)


def fetch(url, crt=None):
    """(status, body) of a GET, read here and not through the step."""
    ctx = ssl.create_default_context(cafile=str(crt) if crt else os.environ["SSL_CERT_FILE"])
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=10, context=ctx) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def run(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = d.main([str(a) for a in args])
    return rc, out.getvalue()


def package(tmp_path, sid, name=None, seed_file=None, **members):
    """`sid`'s conformance package, issued today for sixty days, with `members` replaced,
    signed under `sid`'s test key (or the key in seed_file)."""
    pkg = {k: v for k, v in json.loads(BASE[sid].read_bytes()).items() if k != "signature"}
    today = datetime.now(timezone.utc).date()
    pkg.update(issued=today.isoformat(), expires=(today + timedelta(days=60)).isoformat())
    for member, change in members.items():
        pkg[member] = dict(pkg[member], **change) if isinstance(pkg.get(member), dict) else change
    seed = d.load_seed(str(seed_file or KEY[sid]))
    raw = d.canonical(dict(pkg, signature=d.b64(d.sign(seed, d.canonical(pkg)))))
    p = tmp_path / (name or f"{sid}.canonical.json")
    p.write_bytes(raw)
    return p


def mint_ca(tmp_path, name):
    """A self-signed CA certificate, PEM, and its `sha256:` fingerprint over the DER."""
    key, crt = tmp_path / f"{name}-ca.key", tmp_path / f"{name}-ca.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ed25519", "-nodes", "-subj", f"/CN={name} test CA",
                    "-days", "2", "-keyout", str(key), "-out", str(crt),
                    "-addext", "basicConstraints=critical,CA:TRUE"], check=True, capture_output=True)
    return crt, d.sha256_of(d.pem_certificates(crt.read_bytes())[0])


def keyring(tmp_path, *sids):
    k = tmp_path / "keys.txt"
    k.write_text("".join(f"{s}={PUB[s]}\n" for s in sids))
    return k


def test_the_directory_under_test_answers(directory):
    status, body = fetch(directory + "/v1/version")
    assert status == 200
    assert isinstance(json.loads(body), dict)


def test_a_party_publishes_and_its_counterparty_reads_the_package_and_ca(directory, tmp_path):
    ca, fp = mint_ca(tmp_path, "xab")
    theirs_pkg = package(tmp_path, "xab", identity={"ca_fingerprint": fp})
    theirs_work = tmp_path / "xab-work"
    theirs_work.mkdir()
    rc, out = run("--url", directory, "--ours", theirs_pkg, "--key", KEY["xab"], "--ca", ca, "--work", theirs_work)
    assert rc == 0 and "refused" not in out and "not uploaded" not in out, out
    assert "uploaded `xab`'s package to the directory" in out

    # What the directory now serves, read here and not through the step.
    status, entry = fetch(f"{directory}/v1/parties/xab")
    assert status == 200, entry
    pointer = json.loads(entry)
    assert pointer["package_url"] == f"{directory}/v1/parties/xab/package"
    assert pointer["package_sha256"] == "sha256:" + hashlib.sha256(theirs_pkg.read_bytes()).hexdigest()
    assert (theirs_work / "ours.pointer.json").read_bytes() == entry
    assert fetch(f"{directory}/v1/parties/xab/package") == (200, theirs_pkg.read_bytes())
    status, served_ca = fetch(f"{directory}/v1/parties/xab/ca")
    assert status == 200 and d.pem_certificates(served_ca) == d.pem_certificates(ca.read_bytes())

    work = tmp_path / "xaa-work"
    work.mkdir()
    ours = package(tmp_path, "xaa")
    rc, out = run("--url", directory, "--ours", ours, "--their-id", "xab", "--theirs", work / "theirs.canonical.json",
                  "--keyring", keyring(tmp_path, "xab"), "--work", work)
    assert rc == 0, out
    assert "PASS    package digest" in out and "PASS    package signature" in out, out
    assert "PASS    CA fingerprint" in out, out
    assert (work / "theirs.canonical.json").read_bytes() == theirs_pkg.read_bytes()
    assert d.pem_certificates((work / "theirs-ca.pem").read_bytes()) == d.pem_certificates(ca.read_bytes())
    assert "COMPATIBILITY REPORT" in out


def test_a_spiffe_bundle_is_uploaded_and_placed_for_the_counterparty(directory, tmp_path):
    ca, fp = mint_ca(tmp_path, "xab")
    theirs_pkg = package(tmp_path, "xab", identity={"ca_fingerprint": fp})
    theirs_work = tmp_path / "xab-work"
    theirs_work.mkdir()
    (theirs_work / "ours.spiffe-bundle").write_bytes(BUNDLE)
    rc, out = run("--url", directory, "--ours", theirs_pkg, "--key", KEY["xab"], "--ca", ca, "--work", theirs_work)
    assert rc == 0 and "uploaded our SPIFFE trust bundle" in out and "refused" not in out, out
    assert fetch(f"{directory}/v1/parties/xab/spiffe-bundle") == (200, BUNDLE)

    work = tmp_path / "xaa-work"
    work.mkdir()
    rc, out = run("--url", directory, "--ours", package(tmp_path, "xaa"), "--their-id", "xab",
                  "--theirs", work / "theirs.canonical.json", "--keyring", keyring(tmp_path, "xab"), "--work", work)
    assert rc == 0, out
    assert "PASS    SPIFFE bundle signature" in out, out
    assert (work / "theirs.spiffe-bundle").read_bytes() == BUNDLE


def test_a_party_with_two_counterparties_serves_each_its_own_package(directory, tmp_path):
    for_xab = package(tmp_path, "xaa", "xaa-for-xab.json",
                      transport_offer={"endpoint": "192.0.2.10:51821", "proposed_link_subnet": "169.254.10.0/31"})
    for_xac = package(tmp_path, "xaa", "xaa-for-xac.json",
                      transport_offer={"endpoint": "192.0.2.10:51822", "proposed_link_subnet": "169.254.10.2/31"})
    for peer, pkg in (("xab", for_xab), ("xac", for_xac)):
        rc, out = run("--url", directory, "--ours", pkg, "--key", KEY["xaa"], "--their-id", peer, "--per-counterparty")
        assert rc == 0 and "refused" not in out, out
    assert fetch(f"{directory}/v1/parties/xaa/packages/xab") == (200, for_xab.read_bytes())
    assert fetch(f"{directory}/v1/parties/xaa/packages/xac") == (200, for_xac.read_bytes())
    # The single slot and the pointer stay with the first peering.
    assert fetch(f"{directory}/v1/parties/xaa/package") == (200, for_xab.read_bytes())

    theirs = tmp_path / "xab-theirs.json"
    ours = package(tmp_path, "xab", transport_offer={"endpoint": "198.51.100.20:51821",
                                                     "proposed_link_subnet": "169.254.20.0/31"})
    rc, out = run("--url", directory, "--ours", ours, "--their-id", "xaa", "--theirs", theirs,
                  "--keyring", keyring(tmp_path, "xaa"), "--per-counterparty")
    assert rc == 0, out
    assert "PASS    slot signature" in out and "PASS    package signature" in out, out
    assert theirs.read_bytes() == for_xab.read_bytes()


def test_a_name_stays_with_the_first_key_that_claimed_it(directory, tmp_path):
    first = package(tmp_path, "xaa")
    rc, out = run("--url", directory, "--ours", first, "--key", KEY["xaa"])
    assert rc == 0 and "refused" not in out, out
    status, entry = fetch(f"{directory}/v1/parties/xaa")
    assert status == 200

    # Another key publishes a package of its own under the same name.
    other_seed = tmp_path / "other.seed.hex"
    other_seed.write_text(os.urandom(32).hex() + "\n")
    assert d.b64(d.public_key(d.load_seed(str(other_seed)))) != PUB["xaa"]
    second = package(tmp_path, "xaa", "xaa-second.json", seed_file=other_seed,
                     transport_offer={"endpoint": "203.0.113.9:51821"})
    rc, out = run("--url", directory, "--ours", second, "--key", other_seed)
    # The step reads the key the directory binds the name to, sees it is not ours, and
    # publishes nothing. It is advisory, so it warns and exits 0.
    assert rc == 0, out
    assert "GB-285" in out and "nothing published" in out, out
    assert d.key_groups(PUB["xaa"]) in out, out
    assert fetch(f"{directory}/v1/parties/xaa") == (200, entry)
    assert fetch(f"{directory}/v1/parties/xaa/package") == (200, first.read_bytes())
