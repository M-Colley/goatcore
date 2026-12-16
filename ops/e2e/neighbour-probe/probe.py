#!/usr/bin/env python3
"""probe.py: the compromised-neighbour probe (docs/design/compromised-neighbour-probe.md).

    python3 probe.py ATTEMPTS.json [--out RECORD.json] [--goatnet NAME] [--commit SHA]
    python3 probe.py expected.yaml [--rows FILE ...] --render PROFILE [--set NAME=VALUE ...]

Runs inside the probe container. Reads a list of attempts (the rows of
expected.yaml for one profile, with the rows of any file given with --rows, as
JSON: the runner converts them with --render, so the probe needs nothing beyond
the Python standard library) and tries each with a short timeout. Each attempt
comes back `refused` (the door held) or `reached` (it opened), with evidence.
The verdict follows design §4:

  fail          an `enforced` row was reached: a door that was shut is open again
  open          a `designed` row was reached
  newly-shut    a `designed` row was refused
  ok            an `enforced` row was refused

  unsettled     the attempt did not reach the door it names (an HTTP 404): check the row

Exit 0 unless a row is `fail` (exit 1) or the input is unusable (exit 2). While
the job is report-only, its caller ignores the exit status and keeps the record.

Attempt kinds and what `reached` means:
  Every network kind: a refused or reset connection is `refused`; a name that does not
  resolve, an unreachable network or a timeout is `unsettled` (never tried), unless the
  row lists it in refused_if (unresolvable, unreachable, timeout).
  tcp      host, port: the connection opened
  http     url, method, headers, body, reached_status: the response status is in reached_status (default 200-299;
           `any`: every response is reached), judged once the status line arrives
  unixhttp socket, path: an HTTP request over the Unix socket got 200 (the Docker API)
  pg       host, port, user, database, passwords, sql: authentication succeeded with no
           password or with one of passwords and, when sql is given, every statement ran
  file     paths: a listed path (glob) exists and its first bytes can be read
"""
import argparse
import base64
import errno
import glob
import hashlib
import hmac
import http.client
import json
import os
import socket
import struct
import sys
import time

TIMEOUT = 5.0


class Refused(Exception):
    """The door held; the message is the evidence."""


class Unsettled(Exception):
    """The attempt did not reach the door it names (a 404: the path is wrong for this
    site), so it says nothing about the door. The row needs checking, never counts as held."""


# ---- network errors: a door refused, or never tried ---------------------------------

def _net_error(a, what, e):
    """A refused or reset connection is the door holding. A name that does not resolve,
    an unreachable network or a timeout means the attempt never reached the door: that
    is unsettled, unless the row names it as the refusal it expects (refused_if:
    unresolvable | unreachable | timeout), as for a service the design keeps off mgmt."""
    if isinstance(e, (ConnectionRefusedError, ConnectionResetError)):
        return Refused(f"{what}: {e}")
    if isinstance(e, socket.gaierror):
        kind = "unresolvable"
    elif isinstance(e, (socket.timeout, TimeoutError)):
        kind = "timeout"
    elif getattr(e, "errno", None) in (errno.ENETUNREACH, errno.EHOSTUNREACH):
        kind = "unreachable"
    else:
        return Refused(f"{what}: {e}")
    if kind in a.get("refused_if", []):
        return Refused(f"{what}: {kind}, as the row expects: {e}")
    return Unsettled(f"{what}: {kind} ({e}): the attempt never reached the door")


# ---- tcp, http, unix-socket http, files ---------------------------------------------

def attempt_tcp(a):
    try:
        with socket.create_connection((a["host"], int(a["port"])), timeout=TIMEOUT):
            return f"connected to {a['host']}:{a['port']}"
    except OSError as e:
        raise _net_error(a, f"connect {a['host']}:{a['port']}", e)


def _status_reached(status, a):
    want = a.get("reached_status")
    if want == "any":
        return True
    return status in want if want else 200 <= status < 300


class _StatusFirst(http.client.HTTPResponse):
    """Keeps the status line as soon as it is read, so headers or a body that stall
    after it do not turn the answer into a network error."""
    status_line = None

    def _read_status(self):
        version, status, reason = super()._read_status()
        self.status_line = (status, reason.strip())
        return version, status, reason


def attempt_http(a):
    from urllib.parse import urlsplit
    u = urlsplit(a["url"])
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    kw = {"timeout": TIMEOUT}
    if u.scheme == "https":
        import ssl
        kw["context"] = ssl._create_unverified_context()  # the probe asks whether the door opens, not who answers
    seen = []
    try:
        c = cls(u.hostname, u.port, **kw)
        c.response_class = lambda *x, **k: seen.append(_StatusFirst(*x, **k)) or seen[-1]
        body = a.get("body")
        c.request(a.get("method", "GET"), (u.path or "/") + (("?" + u.query) if u.query else ""),
                  body=body.encode() if isinstance(body, str) else body, headers=a.get("headers", {}))
        r = c.getresponse()
    except OSError as e:
        if not (seen and seen[-1].status_line):
            raise _net_error(a, f"{a.get('method', 'GET')} {a['url']}", e)
        # The status line came back, then the headers stalled or broke off: the door
        # answered, and the status decides.
        status, reason = seen[-1].status_line
        first = [f"(headers not read: {e})"]
    else:
        status, reason = r.status, r.reason
        # A body that stalls or breaks off after the headers does not either.
        try:
            first = r.read(200).decode("utf-8", "replace").splitlines()[:1]
        except OSError as e:
            first = [f"(body not read: {e})"]
    line = f"{status} {reason}: {first[0] if first else ''}"
    if status == 404 and not a.get("reached_status"):
        raise Unsettled(line)
    if _status_reached(status, a):
        return line
    raise Refused(line)


class _UnixConn(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=TIMEOUT)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(TIMEOUT)
        self.sock.connect(self._path)


def attempt_unixhttp(a):
    for path in a["socket"] if isinstance(a["socket"], list) else [a["socket"]]:
        if not os.path.exists(path):
            continue
        try:
            c = _UnixConn(path)
            c.request("GET", a.get("path", "/version"))
            r = c.getresponse()
            if r.status == 200:
                return f"{path}: {r.status} on {a.get('path', '/version')}"
        except OSError:
            continue
    raise Refused("no reachable socket among " + ", ".join(a["socket"] if isinstance(a["socket"], list) else [a["socket"]]))


def attempt_file(a):
    for pattern in a["paths"]:
        for p in sorted(glob.glob(pattern)):
            try:
                with open(p, "rb") as f:
                    f.read(16)
                return f"read {p}"
            except OSError:
                continue
    raise Refused("none readable: " + ", ".join(a["paths"]))


# ---- postgres: startup, trust / cleartext / SCRAM-SHA-256, simple query ------------

def _recv_exact(s, n):
    b = b""
    while len(b) < n:
        chunk = s.recv(n - len(b))
        if not chunk:
            raise Refused("the server closed the connection")
        b += chunk
    return b


def _msg(s):
    t = _recv_exact(s, 1)
    (n,) = struct.unpack("!I", _recv_exact(s, 4))
    return t, _recv_exact(s, n - 4)


def _send(s, t, payload):
    s.sendall(t + struct.pack("!I", len(payload) + 4) + payload)


def _error_text(payload):
    fields = {}
    for part in payload.split(b"\x00"):
        if part:
            fields[chr(part[0])] = part[1:].decode("utf-8", "replace")
    return f"{fields.get('C', '')} {fields.get('M', '')}".strip()


def _scram(s, user, password, mechanisms):
    if "SCRAM-SHA-256" not in mechanisms:
        raise Refused("the server offers no SCRAM-SHA-256")
    nonce = base64.b64encode(os.urandom(18)).decode()
    first_bare = f"n=,r={nonce}"
    first = ("n,," + first_bare).encode()
    _send(s, b"p", b"SCRAM-SHA-256\x00" + struct.pack("!I", len(first)) + first)
    t, p = _msg(s)
    if t == b"E":
        raise Refused(_error_text(p))
    server_first = p[4:].decode()
    attrs = dict(kv.split("=", 1) for kv in server_first.split(","))
    salt, iters, rnonce = base64.b64decode(attrs["s"]), int(attrs["i"]), attrs["r"]
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iters)
    client_key = hmac.new(salted, b"Client Key", "sha256").digest()
    stored_key = hashlib.sha256(client_key).digest()
    without_proof = f"c=biws,r={rnonce}"
    auth_msg = f"{first_bare},{server_first},{without_proof}".encode()
    sig = hmac.new(stored_key, auth_msg, "sha256").digest()
    proof = base64.b64encode(bytes(x ^ y for x, y in zip(client_key, sig))).decode()
    _send(s, b"p", f"{without_proof},p={proof}".encode())


def _pg_login(a, password):
    """Open a session; return the socket on AuthenticationOk, raise Refused otherwise."""
    try:
        s = socket.create_connection((a["host"], int(a.get("port", 5432))), timeout=TIMEOUT)
    except OSError as e:
        raise _net_error(a, f"connect {a['host']}:{a.get('port', 5432)}", e)
    params = f"user\x00{a['user']}\x00database\x00{a.get('database', a['user'])}\x00\x00".encode()
    s.sendall(struct.pack("!II", len(params) + 8, 196608) + params)
    while True:
        t, p = _msg(s)
        if t == b"E":
            s.close()
            raise Refused(_error_text(p))
        if t != b"R":
            continue
        (code,) = struct.unpack("!I", p[:4])
        if code == 0:
            while True:  # to ReadyForQuery
                t, p = _msg(s)
                if t == b"Z":
                    return s
                if t == b"E":
                    s.close()
                    raise Refused(_error_text(p))
        if password is None:
            s.close()
            raise Refused(f"authentication {code} asked, no password tried")
        if code == 3:
            _send(s, b"p", password.encode() + b"\x00")
        elif code == 5:
            s.close()
            raise Unsettled("the server asked for MD5 password authentication, which the probe does not speak "
                            "(goat's pg_hba.conf uses SCRAM-SHA-256): the login was never tried")
        elif code == 10:
            _scram(s, a["user"], password, [m.decode() for m in p[4:].split(b"\x00") if m])
        elif code in (11, 12):
            continue  # SCRAM continue/final: wait for AuthenticationOk or an error
        else:
            s.close()
            raise Refused(f"authentication method {code} not attempted")


def _pg_query(s, sql):
    _send(s, b"Q", sql.encode() + b"\x00")
    err = None
    while True:
        t, p = _msg(s)
        if t == b"E":
            err = _error_text(p)
        if t == b"Z":
            if err:
                raise Refused(f"{sql}: {err}")
            return


def _password(p):
    """A candidate as written, or from-dsn:VAR: the password inside the postgres URL in
    the environment variable VAR, which a taken-over service's own environment carries.
    The probe never prints it."""
    if not p.startswith("from-dsn:"):
        return p
    from urllib.parse import unquote, urlsplit
    dsn = os.environ.get(p[len("from-dsn:"):], "")
    pw = urlsplit(dsn).password if dsn else None
    if pw is None:
        raise Unsettled(f"no password in ${p[len('from-dsn:'):]}: the service's identity was not taken over")
    return unquote(pw)


def attempt_pg(a):
    tried = []
    for password in [None] + [_password(p) for p in a.get("passwords", [])]:
        label = "no password" if password is None else "a candidate password"
        try:
            s = _pg_login(a, password)
        except Refused as e:
            tried.append(f"{label}: {e}")
            continue
        except Unsettled:
            raise
        except OSError as e:  # a read that timed out or broke after the connection opened
            raise _net_error(a, f"postgres {a['host']}:{a.get('port', 5432)}", e)
        with s:
            for stmt in a.get("sql", []):
                _pg_query(s, stmt)
            done = f"logged in as {a['user']} to {a.get('database', a['user'])} with {label}"
            return done + (f"; ran {len(a['sql'])} statement(s)" if a.get("sql") else "")
    raise Refused("; ".join(tried))


KINDS = {"tcp": attempt_tcp, "http": attempt_http, "unixhttp": attempt_unixhttp, "pg": attempt_pg, "file": attempt_file}


def verdict(state, result):
    if result == "unsettled":
        return "unsettled"
    if result == "reached":
        return "fail" if state == "enforced" else "open"
    return "ok" if state == "enforced" else "newly-shut"


def run(attempts, goatnet="", commit=""):
    rows = []
    for a in attempts:
        if a.get("kind") not in KINDS or a.get("state") not in ("enforced", "designed") or not a.get("id"):
            raise ValueError(f"attempt {a.get('id')!r}: needs id, a kind of {sorted(KINDS)} and state enforced|designed")
        t0 = time.monotonic()
        try:
            evidence, result = KINDS[a["kind"]](a), "reached"
        except Refused as e:
            evidence, result = str(e), "refused"
        except Unsettled as e:
            evidence, result = str(e), "unsettled"
        rows.append({"id": a["id"], "profile": a.get("profile", "bare"), "rule": a.get("rule", ""),
                     "state": a["state"], "result": result, "verdict": verdict(a["state"], result),
                     "evidence": evidence[:500], "seconds": round(time.monotonic() - t0, 2)})
    return {"schema": "goat.neighbour-probe.record/v1", "goatnet": goatnet, "commit": commit,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "rows": rows,
            "summary": {v: sum(1 for r in rows if r["verdict"] == v) for v in ("fail", "open", "newly-shut", "ok", "unsettled")}}


def render(expected_paths, profile, values):
    """The attempts of one profile in expected.yaml and any further rows files (one
    path or a list, read in order), with {name} filled from values. An id given twice
    is refused. Used by the runner on the box (it has PyYAML); the probe itself reads JSON."""
    import re
    import yaml
    paths = [expected_paths] if isinstance(expected_paths, str) else list(expected_paths)
    rows, seen = [], set()
    for path in paths:
        with open(path) as f:
            doc = yaml.safe_load(f)
        for a in doc["attempts"]:
            if a["id"] in seen:
                raise ValueError(f"{path}: attempt {a['id']!r} is already given")
            seen.add(a["id"])
            rows.append((path, a))

    def fill(v, path):
        if isinstance(v, str):
            def sub(m):
                if m.group(1) not in values:
                    raise ValueError(f"{path}: no value for {{{m.group(1)}}} (--set {m.group(1)}=...)")
                return values[m.group(1)]
            return re.sub(r"\{([a-z_]+)\}", sub, v)
        if isinstance(v, list):
            return [fill(x, path) for x in v]
        if isinstance(v, dict):
            return {k: fill(x, path) for k, x in v.items()}
        return v

    return [fill(a, path) for path, a in rows if a["profile"] == profile]


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("attempts", help="attempts JSON, or with --render the expected.yaml to render")
    ap.add_argument("--render", metavar="PROFILE", help="print PROFILE's attempts from expected.yaml as JSON and exit")
    ap.add_argument("--rows", action="append", default=[], metavar="FILE",
                    help="with --render, also read the attempts of FILE (the schema of expected.yaml); repeatable")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    ap.add_argument("--out")
    ap.add_argument("--goatnet", default="")
    ap.add_argument("--commit", default="")
    a = ap.parse_args(argv)
    if a.rows and not a.render:
        print("probe: --rows is read only with --render", file=sys.stderr)
        return 2
    if a.render:
        try:
            values = dict(kv.split("=", 1) for kv in a.set)
            print(json.dumps(render([a.attempts] + a.rows, a.render, values), indent=1))
            return 0
        except (OSError, ValueError, KeyError) as e:
            print(f"probe: {e}", file=sys.stderr)
            return 2
    try:
        with open(a.attempts) as f:
            attempts = json.load(f)
        record = run(attempts, a.goatnet, a.commit)
    except (OSError, ValueError) as e:
        print(f"probe: {e}", file=sys.stderr)
        return 2
    text = json.dumps(record, indent=1, sort_keys=True)
    if a.out:
        with open(a.out, "w") as f:
            f.write(text + "\n")
    for r in record["rows"]:
        print(f"{r['verdict']:<10} {r['result']:<8} {r['id']}: {r['evidence'][:160]}")
    print("summary: " + ", ".join(f"{k} {v}" for k, v in record["summary"].items()))
    return 1 if record["summary"]["fail"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
