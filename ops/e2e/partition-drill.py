#!/usr/bin/env python3
"""The partition drill, gate row I5 (docs/design/goatbuilder-v1-gate.md), the
design's gate G4 (docs/design/island-mode-multi-writer.md §8).

On a standing two-site goatnet the drill cuts the sites apart, admits a person
and enrols a machine at each side, heals the link, and checks that the sites
agree. It runs only on a goatnet where the write classes its writes use are
open at every site: a person is admitted at a joining site through its id
console and onboard-runner, which a joining site runs only once a class is open
(gate row I3), and a class opens only after it passes gate G3 (gate row I4,
GB-475). The drill file names those classes (write_classes); the drill's own
writes use classes 1, 2 and 4: intake (inventory C1) and the runner's Kratos
identity (K1) are class 4, approve, claim and result (C4, C7, C8) and the
portal's enrolment (P9) class 2, the runner's setup key (N1) class 1.

    partition-drill.py preflight --vars <goatnet group_vars file> --drill FILE --record DIR [--g3 FILE]
    partition-drill.py teardown  --record DIR [--checkout DIR --goatnet NET --email E --out FILE
                                 --kratos-admin URL --kratos-public URL]
    partition-drill.py run       --vars FILE --record DIR [--g3 FILE] --drill FILE [teardown's arguments]

preflight reads the classes the drill file names, the goatnet's
`island_write_classes` and the gate G3 record (default
ops/ansible/files/island-write-class-g3.json), touches no host, and writes
DIR/drill.json: the goatcore commit, each drill step with its result (preflight's
with the classes it required), and the step that stopped the drill. A class the
record passes counts only when the files that decide a partition harness run
are, in the checkout that holds the record, the same as at its measured_at
(ops/ansible/files/island-write-class-g3-unchanged.sh), as the admin surfaces
require. Exit 0 when preflight clears, 3 when a named class is not open, has
not passed G3 or the record does not cover the checkout's files, 2 when
the drill file names no class, one that is not 1 to 5, or omits one of 1, 2 and 4,
or on a usage error.

teardown removes the drill's synthetic platform administrator and its secrets
file (ops/e2e/vm/seed-platform-admin.py remove --out FILE) and records the
result as the last step of DIR/drill.json; it exits non-zero when the removal
fails. It runs whether or not the drill got past preflight. The six seed
arguments (--checkout to --kratos-public) go together: a run on a goatnet the
VM harness did not build has no synthetic administrator (seed-platform-admin.py
runs on no other goatnet, and the drill's steps never use it), so it gives none
of them, and teardown records "not needed" and exits 0. Some but not all of them
is a usage error, before any host is touched.

run is the drill whole: preflight, then the steps it allows, with teardown in a
finally, so the administrator is removed however the drill ends. It exits with
preflight's code (0 or 3), 1 when a drill step or teardown fails, 2 when the
drill file is not usable (its classes read by preflight, the rest only after
preflight clears, before any host is touched).

The drill file (--drill, YAML) names the goatnet's two sites and how to reach them:

    write_classes: [1, 2, 4]           # the classes preflight requires open and passed G3
    goatnet: zagros                    # the goatnet; each admission's env is its site's name
    probe_container: postgres-a        # optional: probe also from this container's network
                                       # namespace, the path replication takes
    manifest: person.json              # an onboarding manifest the console lints; the drill
                                       # sets identity.handle and identity.email in it
    custodian: <handle>                # holds a machine grant at every site
    node_class: SENSOR-FEED
    autonomy: manual
    probe_port: 5432                   # a port each site serves the other on (Spock)
    timeout_s: 600                     # per wait: a runner's mint, the agreement after heal
    ssh: [ssh, -o, BatchMode=yes]      # prefix of the command that runs on a site's host
    ssh_timeout_s: 120                 # optional: one command on a host, then it has failed
    sites:                             # exactly two: the steps' a and b, in order
      - name: zagros
        host: ubuntu@10.88.0.2         # the site's core node, reached from the drill's machine
                                       # not through the other site; its user may sudo iptables
        addresses: [10.88.0.2]         # every address the other site reaches it on: single
                                       # hosts, none of them the drill machine's own
        console: https://...           # the site's id console (machine API)
        console_token_file: PATH       # a bearer token for it, 0600, never printed
        portal: https://...            # the site's portal
        portal_token_file: PATH

The steps after preflight:
  cut       from each host a TCP connect to each of the other site's addresses on
            probe_port must succeed; then on each site's host, iptables DROP rules (comment goat-partition-drill) for
            every address of the other site, both directions; then from each host a
            TCP connect to each of the other site's addresses on probe_port must fail.
  admit-a/b at that site's console: intake of a person (handle drill-<run>-<a|b>,
            <handle>@example.org), sponsor-approve (the vouch), approve, then wait until the proposal reads onboarded
            (the site's onboard-runner minted the person); the other site must not have it.
  enrol-a/b at that site's portal: enrol machine drill-<run>-<a|b> for the custodian;
            the other site must not have its slot.
  heal      remove exactly the rules the cut added; within timeout_s each host reaches
            each of the other site's addresses again (the mesh tunnel takes some seconds).
  agree     within timeout_s, every site reads both people onboarded and both machines.
The probe that judges the cut and the heal prints its own verdict on the host
(REACHED or BLOCKED); an ssh that loses the host (exit 255), a timed-out command
or no verdict line is a failure, never a cut that holds.

A step that fails stops the drill; once any cut rule went in, heal runs whatever
happens, then teardown. The record holds ids and results, never a token, key or
bundle credential. Each run leaves its two people (onboarded) and two machines on
the goatnet; the record names them under left_on_goatnet."""
import argparse
import ipaddress
import json
import re
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
G3_RECORD = ROOT / "ops/ansible/files/island-write-class-g3.json"
# Whether a checkout's deciding files are those the record was measured at.
G3_UNCHANGED = ROOT / "ops/ansible/files/island-write-class-g3-unchanged.sh"
EVERY_CLASS = ["1", "2", "3", "4", "5"]
# The classes the drill's own writes use (C1 and K1 class 4; C4, C7, C8 and P9 class 2;
# N1 class 1). A drill file that names fewer would cut two sites apart, then fail at admit.
DRILL_WRITE_CLASSES = ["1", "2", "4"]
STEPS = ["preflight", "cut", "admit-a", "admit-b", "enrol-a", "enrol-b", "heal", "agree", "teardown"]
SEED_TOOL = ROOT / "ops/e2e/vm/seed-platform-admin.py"
TAG = "goat-partition-drill"
SITE_FIELDS = ("name", "host", "addresses", "console", "console_token_file", "portal", "portal_token_file")
DRILL_FIELDS = ("goatnet", "manifest", "custodian", "node_class", "autonomy", "probe_port", "timeout_s", "ssh", "sites")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class DrillFileError(Exception):
    pass


def load_drill(path):
    """The drill file, checked whole before any host is touched; tokens read, never printed."""
    try:
        doc = yaml.safe_load(Path(path).read_text()) or {}
    except (OSError, yaml.YAMLError) as e:
        raise DrillFileError(f"{path}: {e}")
    missing = [k for k in DRILL_FIELDS if doc.get(k) in (None, "", [])]
    sites = doc.get("sites") or []
    if not missing and len(sites) != 2:
        missing.append("sites (exactly two)")
    for i, site in enumerate(sites):
        missing += [f"sites[{i}].{k}" for k in SITE_FIELDS if not (site or {}).get(k)]
    if missing:
        raise DrillFileError(f"{path} lacks {', '.join(missing)}")
    bad = []
    port = doc["probe_port"]
    if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
        bad.append(f"probe_port {port!r} is not a port number")
    for k in ("timeout_s", "ssh_timeout_s"):
        v = doc.setdefault(k, 120)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0:
            bad.append(f"{k} {v!r} is not a number of seconds")
    if not isinstance(doc["ssh"], list) or not all(isinstance(w, str) for w in doc["ssh"]):
        bad.append("ssh must be a list of words")
    own = own_addresses()
    for i, site in enumerate(sites):
        if not re.fullmatch(r"[^@\s]+@[^@\s]+", str(site["host"])):
            bad.append(f"sites[{i}].host {site['host']!r} must be user@host")
        if not isinstance(site["addresses"], list):
            bad.append(f"sites[{i}].addresses must be a list")
            continue
        for addr in site["addresses"]:
            try:
                ip = ipaddress.ip_address(str(addr))
            except ValueError:
                bad.append(f"sites[{i}].addresses: {addr!r} is not one host address (no names, no networks)")
                continue
            if ip.is_loopback or ip.is_unspecified or str(ip) in own:
                bad.append(f"sites[{i}].addresses: {addr} is the drill machine's own; the cut would cut the drill off")
    if bad:
        raise DrillFileError(f"{path}: " + "; ".join(bad))
    try:
        doc["person"] = json.loads(Path(doc["manifest"]).read_text())
        for site in sites:
            site["tokens"] = {k: Path(site[k + "_token_file"]).read_text().strip() for k in ("console", "portal")}
    except (OSError, ValueError) as e:
        raise DrillFileError(f"{path}: {e}")
    return doc


def own_addresses():
    """The drill machine's own addresses, as its resolver names them."""
    try:
        return {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None)}
    except OSError:
        return set()


def call(method, url, token, body=None):
    """(HTTP status, parsed body or text); status 0 when the site could not be reached."""
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json",
                                          "Accept": "application/json"})
    try:
        with OPENER.open(req, timeout=30) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except (urllib.error.URLError, OSError) as e:
        return 0, str(getattr(e, "reason", e))
    try:
        return status, json.loads(raw or b"null")
    except ValueError:
        return status, raw.decode("utf-8", "replace")[:200]


def refusal(what, status, doc):
    err = doc.get("error") if isinstance(doc, dict) else None
    detail = json.dumps(err) if err else str(doc)[:200]
    return f"{what}: HTTP {status}: {detail}"


def on_host(drill, host, cmd):
    """(exit code, stdout, why); exit None when the command timed out."""
    t = drill["ssh_timeout_s"]
    try:
        p = subprocess.run(list(drill["ssh"]) + [host, cmd], capture_output=True, text=True, timeout=t)
    except subprocess.TimeoutExpired:
        return None, "", f"{host}: timed out after {t} s"
    why = f"{host}: ssh exit 255, the host was lost" if p.returncode == 255 else f"{host}: exit {p.returncode}"
    return p.returncode, p.stdout, why


def rules(peer):
    # INPUT and OUTPUT cut the host's own traffic; FORWARD cuts its containers', which
    # Docker routes and never passes either (Spock replication runs between the
    # postgres containers).
    return [f"{chain} {flag} {addr} -m comment --comment {TAG} -j DROP"
            for addr in peer["addresses"]
            for chain, flag in (("INPUT", "-s"), ("OUTPUT", "-d"), ("FORWARD", "-s"), ("FORWARD", "-d"))]


def verdicts(drill, site, peer):
    """{address: REACHED | BLOCKED | why there is no verdict} for each of the other site's
    addresses, from this site's host on probe_port. The verdict is the probe's own line."""
    port, out = drill["probe_port"], {}
    # With probe_container set, the probe runs again in that container's network
    # namespace, the path its traffic takes; an address is REACHED if either reaches it.
    c = drill.get("probe_container")
    for a in peer["addresses"]:
        probe = f"timeout 3 bash -c '</dev/tcp/{a}/{port}'"
        cmd = f"{probe} && echo REACHED || echo BLOCKED"
        if c:
            ns = f"sudo nsenter -t $(sudo docker inspect -f '{{{{.State.Pid}}}}' {c}) -n {probe}"
            cmd = f"({probe} || {ns}) && echo REACHED || echo BLOCKED"
        rc, stdout, why = on_host(drill, site["host"], cmd)
        last = (stdout.strip().splitlines() or [""])[-1]
        out[a] = last if rc == 0 and last in ("REACHED", "BLOCKED") else f"no verdict ({why})"
    return out


def judge(drill, sites, want):
    """Each host's verdict on each of the other site's addresses that is not `want`."""
    return [f"{site['host']} -> {a}:{drill['probe_port']}: {v}"
            for site, peer in ((sites[0], sites[1]), (sites[1], sites[0]))
            for a, v in verdicts(drill, site, peer).items() if v != want]


def step_cut(drill, sites):
    # A link that is down before the cut would pass for a cut that holds, and leave the
    # heal waiting on something the drill never broke.
    off = judge(drill, sites, "REACHED")
    if off:
        return {"result": "failed", "why": "the sites do not reach each other before the cut: " + "; ".join(off)}
    for site, peer in ((sites[0], sites[1]), (sites[1], sites[0])):
        rc, _, why = on_host(drill, site["host"], "; ".join("sudo iptables -I " + r for r in rules(peer)))
        if rc != 0:
            return {"result": "failed", "why": f"the DROP rules for {peer['name']} did not go in ({why})"}
    off = judge(drill, sites, "BLOCKED")
    return {"result": "failed", "why": "the cut does not hold: " + "; ".join(off)} if off else {"result": "ok"}


def step_heal(drill, sites):
    bad = []
    for site, peer in ((sites[0], sites[1]), (sites[1], sites[0])):
        # A rule the cut never put in makes its -D fail; what counts is that none is left.
        cmd = "; ".join("sudo iptables -D " + r for r in rules(peer)) + f"; ! sudo iptables -S | grep -q {TAG}"
        rc, _, why = on_host(drill, site["host"], cmd)
        if rc != 0:
            bad.append(f"the drill's rules for {peer['name']} may still be in place ({why})")
    if bad:
        return {"result": "failed", "why": "; ".join(bad)}
    # The mesh tunnel rides the addresses the cut dropped, so it comes back some seconds
    # after the rules go: wait for it as for any other step.
    ok, off = wait(drill["timeout_s"], lambda: (lambda o: (not o, o))(judge(drill, sites, "REACHED")))
    return {"result": "ok"} if ok else {"result": "failed", "why": f"after {drill['timeout_s']} s: " + "; ".join(off)}


def wait(timeout_s, probe):
    """probe() -> (done, value); polls once a second until done or timeout_s."""
    end = time.monotonic() + timeout_s
    while True:
        done, value = probe()
        if done or time.monotonic() >= end:
            return done, value
        time.sleep(1)


def step_admit(drill, site, peer, run, side):
    handle = f"drill-{run}-{side}"
    person = json.loads(json.dumps(drill["person"]))
    person.setdefault("identity", {}).update({"handle": handle, "email": handle + "@example.org"})
    tok, base = site["tokens"]["console"], site["console"].rstrip("/")
    # The env is the admitting site's: each site's onboard runner claims only its own
    # (--only-env={{ site_id }}), and under the cut no other runner can reach it.
    st, doc = call("POST", base + "/api/onboard/intake", tok, {"manifest": person, "env": site["name"]})
    if st != 201 or not isinstance(doc, dict) or not doc.get("id"):
        return {"result": "failed", "why": refusal(f"{site['name']} intake", st, doc)}
    pid = doc["id"]
    # Intake leaves the proposal at the sponsor gate (proposed); the console approves only a
    # proposal a sponsor has vouched for (sponsor_approved), whoever asks, an operator too.
    st, doc = call("POST", f"{base}/api/onboard/proposals/{pid}/sponsor-approve", tok, {"note": "partition drill"})
    if st != 200:
        return {"result": "failed", "proposal": pid, "handle": handle,
                "why": refusal(f"{site['name']} sponsor-approve", st, doc)}
    st, doc = call("POST", f"{base}/api/onboard/proposals/{pid}/approve", tok, {"note": "partition drill"})
    if st != 200:
        return {"result": "failed", "proposal": pid, "handle": handle, "why": refusal(f"{site['name']} approve", st, doc)}

    def onboarded():
        st, doc = call("GET", f"{base}/api/onboard/proposals/{pid}", tok)
        status = doc.get("status") if isinstance(doc, dict) else None
        return status in ("onboarded", "failed"), status or f"HTTP {st}"
    _, status = wait(drill["timeout_s"], onboarded)
    if status != "onboarded":
        return {"result": "failed", "proposal": pid, "handle": handle,
                "why": f"{site['name']}: proposal {pid} is {status} after {drill['timeout_s']} s, not onboarded"}
    st, _ = call("GET", f"{peer['console'].rstrip('/')}/api/onboard/proposals/{pid}", peer["tokens"]["console"])
    if st != 404:
        return {"result": "failed", "proposal": pid, "handle": handle,
                "why": f"{peer['name']} answers {st} for {pid} while cut off from {site['name']}: the cut does not hold"}
    return {"result": "ok", "proposal": pid, "handle": handle, "absent_at": peer["name"]}


def step_enrol(drill, site, peer, run, side):
    handle = f"drill-{run}-{side}"
    st, doc = call("POST", site["portal"].rstrip("/") + "/api/machines/enroll", site["tokens"]["portal"],
                   {"machine_handle": handle, "node_class": drill["node_class"], "autonomy": drill["autonomy"],
                    "custodian": drill["custodian"]})
    if st != 201 or not isinstance(doc, dict) or not doc.get("slot_id"):
        return {"result": "failed", "why": refusal(f"{site['name']} enrol", st, doc)}
    slot = doc["slot_id"]
    st, _ = call("GET", f"{peer['portal'].rstrip('/')}/api/machines/{slot}", peer["tokens"]["portal"])
    if st != 404:
        return {"result": "failed", "slot": slot,
                "why": f"{peer['name']} answers {st} for {slot} while cut off from {site['name']}: the cut does not hold"}
    return {"result": "ok", "slot": slot, "machine": handle, "absent_at": peer["name"]}


def step_agree(drill, sites, done):
    want = [("proposal", s["proposal"]) for k, s in done.items() if k.startswith("admit-")]
    want += [("machine", s["slot"]) for k, s in done.items() if k.startswith("enrol-")]

    def check():
        missing, seen = [], []
        for site in sites:
            for kind, key in want:
                if kind == "proposal":
                    st, doc = call("GET", f"{site['console'].rstrip('/')}/api/onboard/proposals/{key}",
                                   site["tokens"]["console"])
                    ok = st == 200 and isinstance(doc, dict) and doc.get("status") == "onboarded"
                else:
                    st, _ = call("GET", f"{site['portal'].rstrip('/')}/api/machines/{key}", site["tokens"]["portal"])
                    ok = st == 200
                (seen if ok else missing).append(f"{site['name']}: {kind} {key}" + ("" if ok else f" (HTTP {st})"))
        return not missing, (seen, missing)
    ok, (seen, missing) = wait(drill["timeout_s"], check)
    if not ok:
        return {"result": "failed", "checked": seen,
                "why": f"after {drill['timeout_s']} s the sites do not agree; missing: " + "; ".join(missing)}
    return {"result": "ok", "checked": seen}


def listed_classes(vars_file):
    doc = yaml.safe_load(Path(vars_file).read_text()) or {}
    return sorted({str(c).strip() for c in doc.get("island_write_classes") or []})


def named_classes(drill_file):
    """The write classes the drill file names, as "1".."5"; DrillFileError when it names none
    or one that is not a class."""
    try:
        doc = yaml.safe_load(Path(drill_file).read_text()) or {}
    except (OSError, yaml.YAMLError) as e:
        raise DrillFileError(f"{drill_file}: {e}")
    named = doc.get("write_classes") if isinstance(doc, dict) else None
    if not isinstance(named, list) or not named:
        raise DrillFileError(f"{drill_file} lacks write_classes, the list of write classes the drill's writes use")
    bad = [c for c in named if isinstance(c, bool) or str(c).strip() not in EVERY_CLASS]
    if bad:
        raise DrillFileError(f"{drill_file}: write_classes {', '.join(map(repr, bad))} is not a write class (1 to 5)")
    named = sorted({str(c).strip() for c in named})
    short = [c for c in DRILL_WRITE_CLASSES if c not in named]
    if short:
        raise DrillFileError(f"{drill_file}: write_classes omits class {', '.join(short)}, which the drill's own writes "
                             f"use (it needs at least class {', '.join(DRILL_WRITE_CLASSES)})")
    return named


def preflight(vars_file, g3_file, named):
    """The reason the drill cannot run on this goatnet with the named classes, or None."""
    listed = listed_classes(vars_file)
    missing = [c for c in named if c not in listed]
    if missing:
        return (f"island_write_classes ({vars_file}) does not open class {', '.join(missing)}, which the drill file "
                "names: the drill admits a person and enrols a machine at each site while cut off, so it runs only "
                "once the classes those writes use are open at every site (docs/design/island-mode-multi-writer.md §9.2)")
    try:
        record = json.loads(Path(g3_file).read_text())
    except FileNotFoundError:
        return f"GB-475: there is no gate G3 record at {g3_file}, so no class can be shown to have passed"
    held = [c for c in named if (record.get("passed") or {}).get(c) is not True]
    if held:
        return (f"GB-475: gate G3 has not passed for class {', class '.join(held)} ({g3_file}), so the admin surfaces "
                "refuse to run with it open; `python3 ops/ci/island-g3-record.py --explain` lists what holds each back")
    cover = g3_unchanged(g3_file, record.get("measured_at"))
    if cover != "unchanged":
        return (f"GB-475: the gate G3 record {g3_file} does not cover the files of its checkout ({cover}), so the "
                f"admin surfaces refuse to run with class {', class '.join(named)} open")
    return None


def g3_unchanged(g3_file, measured_at):
    """'unchanged' when the files that decide a partition harness run are, in
    the checkout holding `g3_file`, the same as at `measured_at`; else
    'refused: <why>'."""
    m = "" if measured_at is None else str(measured_at)
    try:
        p = subprocess.run(["bash", str(G3_UNCHANGED), str(Path(g3_file).resolve().parent), m],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"refused: {G3_UNCHANGED.name} could not run: {e}"
    answer = p.stdout.strip()
    if p.returncode != 0 or not answer:
        return f"refused: {G3_UNCHANGED.name} could not run: {p.stderr.strip() or f'exit {p.returncode}'}"
    return answer


SEED_ARGS = ("checkout", "goatnet", "email", "out", "kratos_admin", "kratos_public")


def seeded(a):
    """True when the run names a synthetic administrator to remove, False when it names
    none; SystemExit(2) when it names only some of the six seed arguments."""
    given = [k for k in SEED_ARGS if getattr(a, k) is not None]
    if given and len(given) < len(SEED_ARGS):
        missing = ", ".join("--" + k.replace("_", "-") for k in SEED_ARGS if getattr(a, k) is None)
        print(f"partition-drill: the seed arguments go together; missing {missing}", file=sys.stderr)
        raise SystemExit(2)
    return bool(given)


def teardown(a):
    if not seeded(a):
        return record_teardown(a, "not needed", 0)
    args = ["remove", "--checkout", a.checkout, "--goatnet", a.goatnet, "--email", a.email, "--out", a.out,
            "--kratos-admin", a.kratos_admin, "--kratos-public", a.kratos_public]
    rc = subprocess.run([sys.executable, a.seed_tool, *args]).returncode
    return record_teardown(a, "ok" if rc == 0 else "failed", rc)


def record_teardown(a, result, rc):
    path = Path(a.record) / "drill.json"
    rec = json.loads(path.read_text()) if path.is_file() else {"goatcore": None, "stopped_at": None, "steps": []}
    rec["steps"] = [s for s in rec["steps"] if s["step"] != "teardown"]
    rec["steps"].append({"step": "teardown", "result": result})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec, indent=2) + "\n")
    if result == "not needed":
        print("partition-drill: teardown: no synthetic administrator was named, nothing to remove", file=sys.stderr)
        return 0
    if rc != 0:
        print(f"partition-drill: teardown failed: seed-platform-admin.py remove exited {rc}; "
              f"the administrator {a.email} or {a.out} may remain", file=sys.stderr)
        return 1
    print(f"partition-drill: teardown ok: {a.email} and {a.out} removed", file=sys.stderr)
    return 0


def record(a, rec):
    (Path(a.record) / "drill.json").write_text(json.dumps(rec, indent=2) + "\n")


def drill_steps(a):
    """The steps after preflight; 0 when every one passed, 1 at the first that failed, 2
    when the drill file is not usable. Heal runs once any cut rule may have gone in."""
    path = Path(a.record) / "drill.json"
    rec = json.loads(path.read_text())
    by = {s["step"]: s for s in rec["steps"]}

    def put(name, out):
        by[name].clear()
        by[name].update({"step": name, **out})
        if out["result"] == "failed" and rec["stopped_at"] is None:
            rec["stopped_at"] = name
        record(a, rec)
        return out["result"] == "ok"

    try:
        drill = load_drill(a.drill)
    except DrillFileError as e:
        rec["stopped_at"] = "drill file"
        record(a, rec)
        print(f"partition-drill: the drill file is not usable: {e}", file=sys.stderr)
        return 2
    sites, run, done = drill["sites"], secrets.token_hex(3), {}
    rec["left_on_goatnet"] = {"people": [], "machines": []}
    try:
        if not put("cut", step_cut(drill, sites)):
            return 1
        for name, fn in (("admit-a", step_admit), ("admit-b", step_admit), ("enrol-a", step_enrol), ("enrol-b", step_enrol)):
            side = name[-1]
            site, peer = (sites[0], sites[1]) if side == "a" else (sites[1], sites[0])
            out = fn(drill, site, peer, run, side)
            if out.get("handle"):
                rec["left_on_goatnet"]["people"].append(out["handle"] + "@example.org")
            if out.get("slot"):
                rec["left_on_goatnet"]["machines"].append(out["slot"])
            if not put(name, out):
                return 1
            done[name] = out
    finally:
        healed = put("heal", step_heal(drill, sites))
    if not healed:
        return 1
    return 0 if put("agree", step_agree(drill, sites, done)) else 1


def run_drill(a):
    seeded(a)
    rc = None
    try:
        rc = preflight_step(a)
        if rc == 0:
            rc = drill_steps(a)
    finally:
        torn = teardown(a)
    if rc:
        print(f"partition-drill: stopped at {json.loads((Path(a.record) / 'drill.json').read_text())['stopped_at']}",
              file=sys.stderr)
    return 1 if torn else rc


def preflight_step(a):
    unusable, named, why = None, [], None
    try:
        named = named_classes(a.drill)
        why = preflight(a.vars, a.g3, named)
    except DrillFileError as e:
        unusable = str(e)
    first = ({"step": "preflight", "result": "not run"} if unusable else
             {"step": "preflight", "result": "ok" if why is None else "stopped", **({"why": why} if why else {}),
              "write_classes": named})
    steps = [first] + [{"step": s, "result": "not run"} for s in STEPS[1:]]
    stopped = "drill file" if unusable else None if why is None else "preflight"
    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    rec = Path(a.record)
    rec.mkdir(parents=True, exist_ok=True)
    (rec / "drill.json").write_text(json.dumps({"goatcore": commit, "stopped_at": stopped, "steps": steps}, indent=2)
                                    + "\n")
    if unusable:
        print(f"partition-drill: the drill file is not usable: {unusable}", file=sys.stderr)
        return 2
    if why:
        print(f"partition-drill: stopped at preflight: {why}", file=sys.stderr)
        return 3
    print(f"partition-drill: preflight ok: class {', '.join(named)}, which the drill file names, is open at every "
          "site and has passed gate G3", file=sys.stderr)
    return 0


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    pf = sub.add_parser("preflight", help="check the goatnet can carry the drill; touches no host")
    pf.add_argument("--vars", required=True, help="the goatnet's group_vars file that declares island_write_classes")
    pf.add_argument("--record", required=True, help="directory for drill.json")
    pf.add_argument("--g3", default=str(G3_RECORD), help="the gate G3 record")
    pf.add_argument("--drill", required=True, help="the drill file; preflight reads only its write_classes")

    def teardown_args(p):
        p.add_argument("--seed-tool", default=str(SEED_TOOL), help="default: ops/e2e/vm/seed-platform-admin.py")
        for flag in ("--checkout", "--goatnet", "--email", "--out", "--kratos-admin", "--kratos-public"):
            p.add_argument(flag, help="a seed argument: give all six or none (no synthetic administrator)")

    td = sub.add_parser("teardown", help="remove the drill's synthetic administrator and its secrets file")
    td.add_argument("--record", required=True, help="directory of drill.json")
    teardown_args(td)
    rn = sub.add_parser("run", help="preflight and the steps it allows, with teardown in a finally")
    rn.add_argument("--vars", required=True, help="the goatnet's group_vars file that declares island_write_classes")
    rn.add_argument("--record", required=True, help="directory for drill.json")
    rn.add_argument("--g3", default=str(G3_RECORD), help="the gate G3 record")
    rn.add_argument("--drill", required=True, help="the drill file: the two sites and how to reach them")
    teardown_args(rn)
    a = ap.parse_args(argv)
    if a.cmd == "teardown":
        return teardown(a)
    if a.cmd == "run":
        return run_drill(a)
    return preflight_step(a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
