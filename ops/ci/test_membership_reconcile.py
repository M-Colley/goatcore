#!/usr/bin/env python3
"""Offline tests for check-membership-reconcile.py's declaration reader.

The live half of that check needs mesh credentials and runs on a schedule. This
half needs nothing and runs on every PR, because the part most likely to break is
not the API call — it is the representation of a whole class of change (a
deliberate REMOVAL of a key-granted group). A parser regression would
silently make the check blind to it, and the live job would still print
a confident OK.

  python3 ops/ci/test_membership_reconcile.py
"""

import http.server
import json
import os
import re
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK = os.path.join(HERE, "check-membership-reconcile.py")

failures = []


def check(label, cond, detail=""):
    print(f"  {'ok  ' if cond else 'FAIL'}  {label}{'  — ' + detail if detail and not cond else ''}")
    if not cond:
        failures.append(label)


def read_text(path):
    with open(path) as f:
        return f.read()


def load(path):
    """Import load_deviations from the check without executing its main body."""
    with open(CHECK) as source_file:
        src = source_file.read()
    start = src.index("def load_deviations")
    end = src.index("\npeers = get(")
    ns = {"os": os}
    exec(src[start:end], ns)
    return ns["load_deviations"](path)


print("parser — repeated keys survive")
with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
    f.write(
        "deviations:\n"
        "  - peer: alpha\n"
        "    group: G-ONE\n"
        "    group: G-TWO\n"
        "    absent: A-ONE\n"
        "    absent: A-TWO\n"
        "    decided_by: operator\n"
        "    decided_on: 2026-08-14\n"
        "  - peer: beta\n"
        "    absent: B-ONE\n"
        "    decided_by: operator\n"
        "    decided_on: 2026-08-01\n"
    )
    tmp = f.name

d = load(tmp)
row = d["alpha"][0]
# A real YAML parser collapses duplicate keys to the last one. That would leave
# one group and one absent here, silently discarding half of every declaration.
check("both `group:` values kept", row["groups"] == ["G-ONE", "G-TWO"], repr(row["groups"]))
check("both `absent:` values kept", row["absent"] == ["A-ONE", "A-TWO"], repr(row["absent"]))
check("decided_on captured", row.get("on") == "2026-08-14", repr(row.get("on")))
check("a row may be absent-only", d["beta"][0]["groups"] == [] and d["beta"][0]["absent"] == ["B-ONE"])
os.unlink(tmp)

print("script is syntactically valid and refuses to run unauthenticated")
r = subprocess.run([sys.executable, "-m", "py_compile", CHECK], capture_output=True)
check("py_compile clean", r.returncode == 0, r.stderr.decode()[:200])
env = dict(os.environ)
env.pop("NB_API_URL", None)
env.pop("NB_API_TOKEN", None)
r = subprocess.run([sys.executable, CHECK], capture_output=True, env=env)
check("exits 2 with no credentials", r.returncode == 2, f"exit={r.returncode}")
check("says why", b"NB_API_URL" in r.stderr, r.stderr.decode()[:200])

# An UNREADABLE mesh must exit 2, never 1. 1 means "a declared removal came
# back", and confusing the two turns an outage into a false membership finding —
# and hides a real one behind noise. A traefik serving a self-signed cert is
# the usual cause of an unreadable mesh.
env["NB_API_URL"] = "https://127.0.0.1:1"   # refused, fast, no network needed
env["NB_API_TOKEN"] = "irrelevant"
r = subprocess.run([sys.executable, CHECK], capture_output=True, env=env, timeout=120)
check("unreachable mesh exits 2, not 1", r.returncode == 2, f"exit={r.returncode}")
check("does not claim a clean mesh when it read nothing",
      b"OK: no undeclared additions" not in r.stdout)

# THE UNUSED-KEY AXIS. Same reasoning as the `absent:` axis above: the
# failure it covers is an ABSENCE — a key that minted no peer — so there is no
# peer row to notice going missing if this regresses. Two properties are
# load-bearing and both are cheap to hold offline.
print()
print("unused-key axis")

# 1. A bad threshold must degrade, not detonate. This value is rendered from a
#    group_var; a typo must not take the whole audit down with a ValueError before
#    it reads the mesh, or a threshold mistake becomes an outage of the two OTHER
#    axes as well.
env = dict(os.environ)
env.pop("NB_API_URL", None)
env.pop("NB_API_TOKEN", None)
env["MEMBERSHIP_UNUSED_KEY_DAYS"] = "banana"
r = subprocess.run([sys.executable, CHECK], capture_output=True, env=env)
check("a non-numeric threshold does not crash the run", r.returncode == 2,
      f"exit={r.returncode} (2 = the credential gate, i.e. it got that far)")
check("and says it fell back", b"not a whole number of days" in r.stderr,
      r.stderr.decode()[:200])
env["MEMBERSHIP_UNUSED_KEY_DAYS"] = "-1"
r = subprocess.run([sys.executable, CHECK], capture_output=True, env=env)
check("a negative threshold falls back too", b"not a whole number of days" in r.stderr,
      r.stderr.decode()[:200])

# 2. An unused key must never become a strict failure. Exit 1 is reserved for a
#    reverted removal — a regression somebody has to undo. An unanswered
#    invitation is a backlog row that is NORMAL on a goatnet mid-onboarding, and
#    a guard that goes red on the normal state is one people stop reading.
with open(CHECK) as source_file:
    src = source_file.read()
tail = src[src.index("if reverted and (STRICT"):]
check("no strict exit is gated on `unused`", "unused" not in tail,
      "an unanswered invitation must not fail the run; exit 1 means a reverted removal")

# THE CLIENT-MINIMUM AXIS. The minimum is the goatnet's own value; the check
# must count a peer below it, count a peer that reports no usable version as
# below it (the floor play cannot show it carries the minimum either), and
# publish nothing at all when the goatnet declares no minimum.
print()
print("client-minimum axis")


def version_fns():
    """Import the version helpers from the check without running its main body."""
    with open(CHECK) as source_file:
        src = source_file.read()
    ns = {"re": re}
    exec(src[src.index("def parse_client_version"):src.index("\npeers = get(")], ns)
    return ns


fns = version_fns()
below = fns["client_below_min"]
check("an older patch is below", below("0.84.9", "0.85.0"))
check("an older minor is below", below("0.9.99", "0.85.0"))
check("the minimum itself is not below", not below("0.85.0", "0.85.0"))
check("a newer release is not below", not below("0.86.1", "0.85.0"))
check("a newer major is not below", not below("1.0.0", "0.85.0"))
check("no version counts as below", below("", "0.85.0") and below(None, "0.85.0"))
check("`development` counts as below", below("development", "0.85.0"))
check("a hand-built suffix counts as below", below("0.85.0-goat1", "0.85.0"))
check("a leading v is removed, as netbird-pq-mlkem-floor.yml removes it",
      not below("v0.85.0", "0.85.0") and below("v0.84.9", "0.85.0"))
check("a non-ASCII digit makes a version unparsed, not an exception",
      fns["parse_client_version"]("\u00b2.85.0") is None and below("0.8\u00b2.0", "0.85.0"))
check("a Unicode decimal digit is not an ASCII digit",
      fns["parse_client_version"]("\u0660.85.0") is None and below("\u0660.85.0", "0.85.0"))
check("a label value is escaped", fns["prom_label"]('a"b\\c') == 'a\\"b\\\\c')


FAKE = {
    "/api/peers": [
        {"id": "p1", "name": "core-a-zagros", "version": "0.85.0", "connected": True,
         "last_seen": "2026-01-02T00:00:00Z", "groups": []},
        {"id": "p2", "name": "laptop-zagros-1", "version": "0.81.2", "connected": True,
         "last_seen": "2026-01-02T00:00:00Z", "groups": []},
        {"id": "p3", "name": "laptop-zagros-2", "version": "0.67.1", "connected": False,
         "last_seen": "2025-12-01T00:00:00Z", "groups": []},
        {"id": "p4", "name": "phone-zagros", "version": "development", "connected": False,
         "last_seen": "2025-12-01T00:00:00Z", "groups": []},
    ],
    "/api/setup-keys": [], "/api/events": [], "/api/groups": [],
}


class Fake(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(FAKE.get(self.path, [])).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


srv = http.server.HTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
with tempfile.TemporaryDirectory() as d:
    prom = os.path.join(d, "m.prom")
    env = dict(os.environ)
    env.update(NB_API_URL=f"http://127.0.0.1:{srv.server_port}", NB_API_TOKEN="test",
               MEMBERSHIP_DEVIATIONS=os.path.join(d, "none.yaml"),
               MEMBERSHIP_NETBIRD_CLIENT_MIN="0.85.0")
    r = subprocess.run([sys.executable, CHECK, "--metrics", prom], capture_output=True,
                       env=env, timeout=60)
    out = r.stdout.decode()
    m = read_text(prom) if os.path.exists(prom) else ""
    check("a run with a minimum exits 0", r.returncode == 0, f"exit={r.returncode} {r.stderr.decode()[:200]}")
    check("three peers counted below the minimum",
          "mesh_membership_peers_below_client_min{" in m and m.split(
              "mesh_membership_peers_below_client_min{")[1].split("\n")[0].endswith(" 3"), m[-600:])
    check("one of them connected",
          m.split("mesh_membership_peers_below_client_min_connected{")[1].split("\n")[0].endswith(" 1")
          if "mesh_membership_peers_below_client_min_connected{" in m else False)
    check("each peer below is named with its version",
          'peer_id="p2",peer="laptop-zagros-1",version="0.81.2",connected="true"' in m
          and 'peer="phone-zagros",version="development"' in m)
    check("a peer at the minimum is not named", 'peer="core-a-zagros"' not in m)
    check("the declared minimum is published", 'minimum="0.85.0"' in m)
    check("the report lists the peers below", "BELOW CLIENT MINIMUM (3, of which 1 connected)" in out, out[-400:])

    env["MEMBERSHIP_NETBIRD_CLIENT_MIN"] = ""
    r = subprocess.run([sys.executable, CHECK, "--metrics", prom], capture_output=True,
                       env=env, timeout=60)
    m = read_text(prom)
    check("no minimum declared: no client-version series", "client_min" not in m)
    check("and the run says the check was skipped", b"client-version check skipped" in r.stdout)

    env["MEMBERSHIP_NETBIRD_CLIENT_MIN"] = "0.85"
    r = subprocess.run([sys.executable, CHECK, "--metrics", prom], capture_output=True,
                       env=env, timeout=60)
    m = read_text(prom)
    check("a malformed minimum is refused, not guessed",
          b"not MAJOR.MINOR.PATCH" in r.stderr and "client_min" not in m and r.returncode == 0)

    for bad in ("v0.85.0", "\u00b2.85.0", "\u0660.85.0"):
        env["MEMBERSHIP_NETBIRD_CLIENT_MIN"] = bad
        r = subprocess.run([sys.executable, CHECK, "--metrics", prom], capture_output=True,
                           env=env, timeout=60)
        m = read_text(prom)
        check(f"the minimum {bad!r} is refused, not guessed",
              b"not MAJOR.MINOR.PATCH" in r.stderr and "client_min" not in m and r.returncode == 0,
              f"exit={r.returncode} {r.stderr.decode()[-200:]}")
srv.shutdown()

print()
if failures:
    print(f"FAIL: {len(failures)} check(s) failed")
    sys.exit(1)
print("OK: declaration reader behaves")
