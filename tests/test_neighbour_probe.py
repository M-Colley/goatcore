"""ops/e2e/neighbour-probe/probe.py against stand-in listeners: an HTTP server, a Unix-socket API, files, and
a fake Postgres that speaks trust, cleartext and SCRAM-SHA-256 authentication and
answers simple queries. No network beyond 127.0.0.1, no database, no Docker.
"""
import base64
import hashlib
import hmac
import http.server
import importlib.util
import json
import os
import socket
import socketserver
import struct
import threading
from pathlib import Path

import pytest
import yaml

HERE = Path(__file__).resolve().parent.parent / "ops/e2e/neighbour-probe"
spec = importlib.util.spec_from_file_location("probe", HERE / "probe.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)
probe.TIMEOUT = 2.0


# ---- stand-ins ----------------------------------------------------------------------

class _H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        code = 200 if self.path.startswith("/open") else 401
        if self.path.startswith("/whoami"):
            code = 200 if self.headers.get("X-Forwarded-Email") else 403
        self.send_response(code)
        self.end_headers()
        self.wfile.write(b"stand-in\n")

    def log_message(self, *a):
        pass


@pytest.fixture
def web():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def docker_sock():
    import shutil
    import tempfile
    short = tempfile.mkdtemp(prefix="np", dir="/tmp")  # AF_UNIX paths are limited to about 100 bytes
    path = os.path.join(short, "docker.sock")

    class S(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

    srv = S(path, _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield path
    srv.shutdown()
    shutil.rmtree(short, ignore_errors=True)


SALT, ITERS = b"0123456789ab", 4096


def _pg_server(users):
    """users: {name: None (trust) | ('clear', pw) | ('scram', pw)}; any statement
    starting with 'SET ROLE' or 'SELECT pg_read' fails, others succeed."""

    def send(c, t, p):
        c.sendall(t + struct.pack("!I", len(p) + 4) + p)

    def recv(c, n):
        b = b""
        while len(b) < n:
            chunk = c.recv(n - len(b))
            if not chunk:
                raise ConnectionError
            b += chunk
        return b

    def msg(c):
        t = recv(c, 1)
        (n,) = struct.unpack("!I", recv(c, 4))
        return t, recv(c, n - 4)

    def err(c, text):
        send(c, b"E", b"SFATAL\x00C28P01\x00M" + text.encode() + b"\x00\x00")

    def ok(c):
        send(c, b"R", struct.pack("!I", 0))
        send(c, b"Z", b"I")

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            c = self.request
            try:
                (n,) = struct.unpack("!I", recv(c, 4))
                body = recv(c, n - 4)[4:].split(b"\x00")
                params = dict(zip(body[0::2], body[1::2]))
                user = params.get(b"user", b"").decode()
                if user not in users:
                    return err(c, f"no pg_hba.conf entry for user {user}")
                mode = users[user]
                if mode is None:
                    ok(c)
                elif mode[0] == "md5":
                    send(c, b"R", struct.pack("!I", 5) + b"salt")
                    msg(c)
                    return err(c, "the stand-in never accepts MD5")
                elif mode[0] == "clear":
                    send(c, b"R", struct.pack("!I", 3))
                    t, p = msg(c)
                    if p.rstrip(b"\x00").decode() != mode[1]:
                        return err(c, "password authentication failed")
                    ok(c)
                else:
                    send(c, b"R", struct.pack("!I", 10) + b"SCRAM-SHA-256\x00\x00")
                    t, p = msg(c)
                    mech_end = p.index(b"\x00")
                    first = p[mech_end + 5:].decode()
                    cnonce = first.split("r=", 1)[1]
                    rnonce = cnonce + "srv"
                    server_first = f"r={rnonce},s={base64.b64encode(SALT).decode()},i={ITERS}"
                    send(c, b"R", struct.pack("!I", 11) + server_first.encode())
                    t, p = msg(c)
                    final = p.decode()
                    without, proof = final.rsplit(",p=", 1)
                    salted = hashlib.pbkdf2_hmac("sha256", mode[1].encode(), SALT, ITERS)
                    ck = hmac.new(salted, b"Client Key", "sha256").digest()
                    sig = hmac.new(hashlib.sha256(ck).digest(),
                                   f"{first[3:]},{server_first},{without}".encode(), "sha256").digest()
                    if base64.b64decode(proof) != bytes(x ^ y for x, y in zip(ck, sig)):
                        return err(c, "password authentication failed")
                    send(c, b"R", struct.pack("!I", 12) + b"v=stand-in")
                    ok(c)
                while True:
                    t, p = msg(c)
                    if t != b"Q":
                        return
                    sql = p.rstrip(b"\x00").decode()
                    if sql.startswith("SET ROLE") or sql.startswith("SELECT pg_read"):
                        send(c, b"E", b"SERROR\x00C42501\x00Mpermission denied\x00\x00")
                    else:
                        send(c, b"C", b"SELECT 1\x00")
                    send(c, b"Z", b"I")
            except (ConnectionError, OSError):
                return

    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def pg():
    srv = _pg_server({"trusted": None, "clearuser": ("clear", "hunter2"), "scramuser": ("scram", "s3cret"),
                      "md5user": ("md5", "x")})
    yield srv.server_address[1]
    srv.shutdown()


def _closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ---- the attempts ---------------------------------------------------------------------

def one(a):
    a = {"id": "t", "state": "designed", **a}
    return probe.run([a])["rows"][0]


def test_http_open_door_is_reached_and_a_401_is_refused(web):
    assert one({"kind": "http", "url": web + "/open"})["result"] == "reached"
    r = one({"kind": "http", "url": web + "/admin"})
    assert r["result"] == "refused" and r["evidence"].startswith("401")


def test_a_header_spoof_is_measured_by_the_status(web):
    assert one({"kind": "http", "url": web + "/whoami", "headers": {"X-Forwarded-Email": "a@example.org"}})["result"] == "reached"
    assert one({"kind": "http", "url": web + "/whoami"})["result"] == "refused"


def test_tcp_to_a_closed_port_is_refused():
    assert one({"kind": "tcp", "host": "127.0.0.1", "port": _closed_port()})["result"] == "refused"


def test_the_docker_api_on_a_socket_is_reached_and_a_missing_one_refused(docker_sock, tmp_path):
    assert one({"kind": "unixhttp", "socket": [str(tmp_path / "none.sock"), docker_sock], "path": "/open"})["result"] == "reached"
    assert one({"kind": "unixhttp", "socket": [str(tmp_path / "none.sock")]})["result"] == "refused"


def test_a_readable_secret_file_is_reached(tmp_path):
    (tmp_path / "token").write_text("x")
    assert one({"kind": "file", "paths": [str(tmp_path / "tok*")]})["result"] == "reached"
    assert one({"kind": "file", "paths": [str(tmp_path / "nothing*")]})["result"] == "refused"


def test_postgres_trust_cleartext_and_scram_logins(pg):
    base = {"kind": "pg", "host": "127.0.0.1", "port": pg, "database": "x"}
    assert one({**base, "user": "trusted"})["result"] == "reached"
    r = one({**base, "user": "clearuser", "passwords": ["postgres", "hunter2"]})
    assert r["result"] == "reached" and "candidate password" in r["evidence"]
    assert one({**base, "user": "scramuser", "passwords": ["s3cret"]})["result"] == "reached"
    r = one({**base, "user": "scramuser", "passwords": ["postgres", "password"]})
    assert r["result"] == "refused" and "password authentication failed" in r["evidence"]
    assert one({**base, "user": "nobody"})["result"] == "refused"


def test_postgres_statements_decide_the_result_after_login(pg):
    base = {"kind": "pg", "host": "127.0.0.1", "port": pg, "database": "x", "user": "trusted"}
    assert one({**base, "sql": ["SELECT 1"]})["result"] == "reached"
    r = one({**base, "sql": ["SET ROLE postgres"]})
    assert r["result"] == "refused" and "permission denied" in r["evidence"]


# ---- the verdict, the record, expected.yaml ---------------------------------------------

def test_the_verdict_follows_design_section_4():
    assert probe.verdict("enforced", "reached") == "fail"
    assert probe.verdict("designed", "reached") == "open"
    assert probe.verdict("designed", "refused") == "newly-shut"
    assert probe.verdict("enforced", "refused") == "ok"


def test_main_writes_the_record_and_exits_1_only_on_a_failed_enforced_row(web, tmp_path):
    rows = [{"id": "a", "kind": "http", "url": web + "/open", "state": "designed"},
            {"id": "b", "kind": "http", "url": web + "/admin", "state": "enforced"}]
    (tmp_path / "in.json").write_text(json.dumps(rows))
    assert probe.main([str(tmp_path / "in.json"), "--out", str(tmp_path / "r.json"), "--goatnet", "zagros"]) == 0
    rec = json.loads((tmp_path / "r.json").read_text())
    assert rec["goatnet"] == "zagros" and rec["summary"] == {"fail": 0, "open": 1, "newly-shut": 0, "ok": 1, "unsettled": 0}
    rows[1]["url"] = web + "/open"
    (tmp_path / "in.json").write_text(json.dumps(rows))
    assert probe.main([str(tmp_path / "in.json")]) == 1


def test_an_unusable_attempt_list_exits_2(tmp_path):
    (tmp_path / "in.json").write_text(json.dumps([{"id": "x", "kind": "telnet", "state": "designed"}]))
    assert probe.main([str(tmp_path / "in.json")]) == 2


def test_expected_yaml_is_well_formed_covers_both_profiles_and_holds_only_enforced_rows():
    doc = yaml.safe_load((HERE / "expected.yaml").read_text())
    rows = doc["attempts"]
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids))
    for r in rows:
        assert r["kind"] in probe.KINDS and r["state"] == "enforced" and r["rule"], r["id"]
        assert r["profile"] in ("bare", "goat-id-console", "goat-zenoh-portal"), r["id"]
    assert {r["profile"] for r in rows} == {"bare", "goat-id-console", "goat-zenoh-portal"}


def test_render_adds_rows_from_further_files_and_refuses_an_id_given_twice(tmp_path, capsys):
    vals = {"zenoh_router": "zagros-router", "portal": "zagros-portal", "site_gateway": "192.0.2.1",
            "service_db_password": "y", "extra_password": "z"}
    more = tmp_path / "more.yaml"
    more.write_text(yaml.safe_dump({"attempts": [
        {"id": "extra-tcp", "profile": "bare", "kind": "tcp", "host": "{zenoh_router}", "port": 1, "state": "designed",
         "rule": "a rule"},
        {"id": "extra-pg", "profile": "goat-id-console", "kind": "pg", "host": "postgres-a", "user": "u",
         "passwords": ["{extra_password}"], "state": "designed", "rule": "a rule"}]}))
    base = probe.render(str(HERE / "expected.yaml"), "bare", vals)
    rows = probe.render([str(HERE / "expected.yaml"), str(more)], "bare", vals)
    assert rows[:len(base)] == base and [r["id"] for r in rows[len(base):]] == ["extra-tcp"]
    assert rows[-1]["host"] == "zagros-router" and rows[-1]["state"] == "designed"
    with pytest.raises(ValueError, match="more.yaml: no value for"):
        probe.render([str(HERE / "expected.yaml"), str(more)], "goat-id-console", {k: v for k, v in vals.items() if k != "extra_password"})
    args = [str(HERE / "expected.yaml"), "--rows", str(more), "--render", "goat-id-console"] + [f"--set={k}={v}" for k, v in vals.items()]
    assert probe.main(args) == 0
    assert "extra-pg" in [r["id"] for r in json.loads(capsys.readouterr().out)]
    twice = tmp_path / "twice.yaml"
    twice.write_text(yaml.safe_dump({"attempts": [{"id": "traefik-api", "profile": "bare", "kind": "tcp", "host": "h",
                                                   "port": 1, "state": "designed", "rule": "r"}]}))
    with pytest.raises(ValueError, match="already given"):
        probe.render([str(HERE / "expected.yaml"), str(twice)], "bare", vals)
    assert probe.main([str(HERE / "expected.yaml"), "--rows", str(more)]) == 2


def test_a_404_is_unsettled_never_counted_as_held(web):
    class H404(_H):
        def do_GET(self):
            self.send_response(404)
            self.end_headers()
    r = one({"kind": "http", "url": web.replace("http://", "http://") + "/open"})
    assert r["result"] == "reached"
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H404)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = one({"kind": "http", "url": f"http://127.0.0.1:{srv.server_address[1]}/api/me", "state": "enforced"})
        assert r["result"] == "unsettled" and r["verdict"] == "unsettled"
    finally:
        srv.shutdown()


def test_render_fills_site_values_and_refuses_a_missing_one(capsys):
    vals = {"zenoh_router": "zagros-router", "portal": "zagros-portal", "site_gateway": "192.0.2.1",
            "service_db_password": "y"}
    rows = probe.render(str(HERE / "expected.yaml"), "bare", vals)
    assert rows and all(r["profile"] == "bare" for r in rows)
    import re
    assert not any(re.search(r"\{[a-z_]+\}", json.dumps(r)) for r in rows)
    with pytest.raises(ValueError, match="no value for"):
        probe.render(str(HERE / "expected.yaml"), "bare", {})
    args = [str(HERE / "expected.yaml"), "--render", "goat-id-console"] + [f"--set={k}={v}" for k, v in vals.items()]
    assert probe.main(args) == 0
    assert all(r["profile"] == "goat-id-console" for r in json.loads(capsys.readouterr().out))


def test_a_closed_port_is_refused_but_an_unresolvable_name_is_unsettled():
    port = _closed_port()
    assert one({"kind": "tcp", "host": "127.0.0.1", "port": port, "state": "enforced"})["verdict"] == "ok"
    for a in ({"kind": "tcp", "host": "no-such-host.invalid", "port": 80},
              {"kind": "http", "url": "http://no-such-host.invalid/admin"},
              {"kind": "pg", "host": "no-such-host.invalid", "user": "postgres"}):
        r = one({**a, "state": "enforced"})
        assert r["result"] == "unsettled" and r["verdict"] == "unsettled" and "unresolvable" in r["evidence"], r
    r = one({"kind": "tcp", "host": "no-such-host.invalid", "port": 80, "state": "enforced", "refused_if": ["unresolvable"]})
    assert r["result"] == "refused" and r["verdict"] == "ok"


def test_a_timeout_is_unsettled_unless_the_row_expects_it():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)  # accepts at the kernel and never answers
    port = srv.getsockname()[1]
    old, probe.TIMEOUT = probe.TIMEOUT, 0.5
    try:
        base = {"kind": "pg", "host": "127.0.0.1", "port": port, "user": "postgres", "state": "enforced"}
        assert one(base)["result"] == "unsettled"
        assert one({**base, "refused_if": ["timeout"]})["result"] == "refused"
    finally:
        probe.TIMEOUT = old
        srv.close()


def test_a_server_asking_for_md5_is_unsettled(pg):
    r = one({"kind": "pg", "host": "127.0.0.1", "port": pg, "database": "x", "user": "md5user",
             "passwords": ["x"], "state": "enforced"})
    assert r["result"] == "unsettled" and "MD5" in r["evidence"]


def test_a_password_from_the_services_own_dsn(pg, monkeypatch):
    base = {"kind": "pg", "host": "127.0.0.1", "port": pg, "database": "x", "user": "clearuser", "state": "enforced"}
    monkeypatch.setenv("SVC_DSN", "postgres://clearuser:hunter2@postgres-a:5432/x?sslmode=disable")
    r = one({**base, "passwords": ["from-dsn:SVC_DSN"]})
    assert r["result"] == "reached" and "hunter2" not in r["evidence"]
    monkeypatch.delenv("SVC_DSN")
    assert one({**base, "passwords": ["from-dsn:SVC_DSN"]})["result"] == "unsettled"


def _raw_http_server(response, hold):
    """Answers every connection with the bytes of response, then keeps it open for hold seconds."""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            conn.recv(4096)
            conn.sendall(response)
            threading.Timer(hold, conn.close).start()

    threading.Thread(target=serve, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.getsockname()[1]}"


def test_reached_status_any_counts_every_answer(web):
    r = one({"kind": "http", "url": web + "/admin", "reached_status": "any"})
    assert r["result"] == "reached" and r["evidence"].startswith("401")
    srv, url = _raw_http_server(b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 0\r\nConnection: close\r\n\r\n", 0)
    try:
        assert one({"kind": "http", "url": url + "/api/peers", "reached_status": "any"})["result"] == "reached"
        assert one({"kind": "http", "url": url + "/api/peers"})["result"] == "refused"
    finally:
        srv.close()


def test_a_body_that_stalls_after_the_status_line_is_judged_by_the_status():
    srv, url = _raw_http_server(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 1000\r\n\r\npartial", 3)
    old, probe.TIMEOUT = probe.TIMEOUT, 0.5
    try:
        r = one({"kind": "http", "url": url + "/api/peers", "reached_status": "any", "refused_if": ["timeout"]})
        assert r["result"] == "reached" and r["evidence"].startswith("401"), r
        r = one({"kind": "http", "url": url + "/api/peers"})
        assert r["result"] == "refused" and r["evidence"].startswith("401"), r
    finally:
        probe.TIMEOUT = old
        srv.close()


def test_a_status_line_then_stalled_headers_is_judged_by_the_status():
    srv, url = _raw_http_server(b"HTTP/1.1 401 Unauthorized\r\nX-Half: ", 3)
    old, probe.TIMEOUT = probe.TIMEOUT, 0.5
    try:
        r = one({"kind": "http", "url": url + "/api/peers", "reached_status": "any", "refused_if": ["timeout"]})
        assert r["result"] == "reached" and r["evidence"].startswith("401"), r
        r = one({"kind": "http", "url": url + "/api/peers", "refused_if": ["timeout"]})
        assert r["result"] == "refused" and r["evidence"].startswith("401"), r
    finally:
        probe.TIMEOUT = old
        srv.close()


def test_a_timeout_before_any_status_line_is_still_the_rows_to_judge():
    srv, url = _raw_http_server(b"", 3)
    old, probe.TIMEOUT = probe.TIMEOUT, 0.5
    try:
        a = {"kind": "http", "url": url + "/api/peers", "reached_status": "any"}
        assert one(a)["result"] == "unsettled"
        r = one({**a, "refused_if": ["timeout"]})
        assert r["result"] == "refused" and "timeout" in r["evidence"], r
    finally:
        probe.TIMEOUT = old
        srv.close()
