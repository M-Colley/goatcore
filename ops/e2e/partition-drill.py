#!/usr/bin/env python3
"""The partition drill, gate row I5 (docs/design/goatbuilder-v1-gate.md), the
design's gate G4 (docs/design/island-mode-multi-writer.md §8).

On a standing two-site goatnet the drill cuts the sites apart, admits a person
and enrols a machine at each side, heals the link, and checks that the sites
agree. It runs only on a goatnet with every write class open at every site
(§9.4): a person is admitted at a joining site through its id console and
onboard-runner, which a joining site runs only once a class is open (gate row
I3), and a class opens only after it passes gate G3 (gate row I4, GB-475).

    partition-drill.py preflight --vars <goatnet group_vars file> --record DIR [--g3 FILE]
    partition-drill.py teardown  --record DIR --checkout DIR --goatnet NET --email E --out FILE
                                 --kratos-admin URL --kratos-public URL
    partition-drill.py run       --vars FILE --record DIR [--g3 FILE] --drill FILE and teardown's arguments

preflight reads the goatnet's `island_write_classes` and the gate G3 record
(default ops/ansible/files/island-write-class-g3.json), touches no host, and
writes DIR/drill.json: the goatcore commit, each drill step with its result,
and the step that stopped the drill. Exit 0 when preflight clears, 3 when it
stops the drill, 2 on a usage error.

teardown removes the drill's synthetic platform administrator and its secrets
file (ops/e2e/vm/seed-platform-admin.py remove --out FILE) and records the
result as the last step of DIR/drill.json; it exits non-zero when the removal
fails. It runs whether or not the drill got past preflight.

run is the drill whole: preflight, then the steps it allows, with teardown in a
finally, so the administrator is removed however the drill ends. It exits with
preflight's code (0 or 3), 1 when a drill step or teardown fails, 2 when the
drill file is not usable (read only after preflight clears, before any host is
touched).

The drill file (--drill, YAML) names the goatnet's two sites and how to reach them:

    goatnet: zagros                    # the console's env for the admission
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
  cut       on each site's host, iptables DROP rules (comment goat-partition-drill) for
            every address of the other site, both directions; then from each host a
            TCP connect to each of the other site's addresses on probe_port must fail.
  admit-a/b at that site's console: intake of a person (handle drill-<run>-<a|b>,
            <handle>@example.org), approve, then wait until the proposal reads onboarded
            (the site's onboard-runner minted the person); the other site must not have it.
  enrol-a/b at that site's portal: enrol machine drill-<run>-<a|b> for the custodian;
            the other site must not have its slot.
  heal      remove exactly the rules the cut added; each host reaches the other again.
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
EVERY_CLASS = ["1", "2", "3", "4", "5"]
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
    return [f"{chain} {flag} {addr} -m comment --comment {TAG} -j DROP"
            for addr in peer["addresses"] for chain, flag in (("INPUT", "-s"), ("OUTPUT", "-d"))]


def verdicts(drill, site, peer):
    """{address: REACHED | BLOCKED | why there is no verdict} for each of the other site's
    addresses, from this site's host on probe_port. The verdict is the probe's own line."""
    port, out = drill["probe_port"], {}
    for a in peer["addresses"]:
        rc, stdout, why = on_host(drill, site["host"],
                                  f"timeout 3 bash -c '</dev/tcp/{a}/{port}' && echo REACHED || echo BLOCKED")
        last = (stdout.strip().splitlines() or [""])[-1]
        out[a] = last if rc == 0 and last in ("REACHED", "BLOCKED") else f"no verdict ({why})"
    return out


def judge(drill, sites, want):
    """Each host's verdict on each of the other site's addresses that is not `want`."""
    return [f"{site['host']} -> {a}:{drill['probe_port']}: {v}"
            for site, peer in ((sites[0], sites[1]), (sites[1], sites[0]))
            for a, v in verdicts(drill, site, peer).items() if v != want]


def step_cut(drill, sites):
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
    bad += judge(drill, sites, "REACHED")
    return {"result": "failed", "why": "; ".join(bad)} if bad else {"result": "ok"}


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
    st, doc = call("POST", base + "/api/onboard/intake", tok, {"manifest": person, "env": drill["goatnet"]})
    if st != 201 or not isinstance(doc, dict) or not doc.get("id"):
        return {"result": "failed", "why": refusal(f"{site['name']} intake", st, doc)}
    pid = doc["id"]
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


def preflight(vars_file, g3_file):
    """The reason the drill cannot run on this goatnet, or None."""
    listed = listed_classes(vars_file)
    missing = [c for c in EVERY_CLASS if c not in listed]
    if missing:
        return (f"island_write_classes ({vars_file}) does not open class {', '.join(missing)}: the drill admits a person "
                "and enrols a machine at each site while cut off, so it runs only once every write class is open at "
                "every site (docs/design/island-mode-multi-writer.md §9.4)")
    try:
        record = json.loads(Path(g3_file).read_text())
    except FileNotFoundError:
        return f"GB-475: there is no gate G3 record at {g3_file}, so no class can be shown to have passed"
    held = [c for c in EVERY_CLASS if (record.get("passed") or {}).get(c) is not True]
    if held:
        return (f"GB-475: gate G3 has not passed for class {', class '.join(held)} ({g3_file}), so the admin surfaces "
                "refuse to run with it open; `python3 ops/ci/island-g3-record.py --explain` lists what holds each back")
    return None


def teardown(a):
    args = ["remove", "--checkout", a.checkout, "--goatnet", a.goatnet, "--email", a.email, "--out", a.out,
            "--kratos-admin", a.kratos_admin, "--kratos-public", a.kratos_public]
    rc = subprocess.run([sys.executable, a.seed_tool, *args]).returncode
    path = Path(a.record) / "drill.json"
    rec = json.loads(path.read_text()) if path.is_file() else {"goatcore": None, "stopped_at": None, "steps": []}
    rec["steps"] = [s for s in rec["steps"] if s["step"] != "teardown"]
    rec["steps"].append({"step": "teardown", "result": "ok" if rc == 0 else "failed"})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec, indent=2) + "\n")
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
    why = preflight(a.vars, a.g3)
    steps = [{"step": "preflight", "result": "ok" if why is None else "stopped", **({"why": why} if why else {})}]
    steps += [{"step": s, "result": "not run"} for s in STEPS[1:]]
    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    rec = Path(a.record)
    rec.mkdir(parents=True, exist_ok=True)
    (rec / "drill.json").write_text(json.dumps({"goatcore": commit, "stopped_at": None if why is None else "preflight",
                                                 "steps": steps}, indent=2) + "\n")
    if why:
        print(f"partition-drill: stopped at preflight: {why}", file=sys.stderr)
        return 3
    print("partition-drill: preflight ok: every write class is open and has passed gate G3", file=sys.stderr)
    return 0


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    pf = sub.add_parser("preflight", help="check the goatnet can carry the drill; touches no host")
    pf.add_argument("--vars", required=True, help="the goatnet's group_vars file that declares island_write_classes")
    pf.add_argument("--record", required=True, help="directory for drill.json")
    pf.add_argument("--g3", default=str(G3_RECORD), help="the gate G3 record")

    def teardown_args(p):
        p.add_argument("--seed-tool", default=str(SEED_TOOL), help="default: ops/e2e/vm/seed-platform-admin.py")
        for flag in ("--checkout", "--goatnet", "--email", "--out", "--kratos-admin", "--kratos-public"):
            p.add_argument(flag, required=True)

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
