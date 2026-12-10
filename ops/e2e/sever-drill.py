#!/usr/bin/env python3
"""The sever drill, its sever half (ADR 1205 D4 and D12; the gate doc's fast-follow
row "The sever-and-restore drill", docs/design/goatbuilder-v1-gate.md).

On a two-site goatnet on lab VMs, the hub severs the other site, and the drill
checks that the site's writes stop reaching the hub and that the hub's sever list
(ADR 1205 D11) names what the site committed before the sever. The rejoin half
(rebuild the site, re-seed it from the hub, the hub's restore_site) is designed,
not built.

    sever-drill.py preflight --drill FILE --record DIR
    sever-drill.py run       --drill FILE --record DIR [--sever-list-tool PATH]

preflight checks the drill file and reads each site; it writes only DIR/drill.json.
run is preflight, then the steps it allows, in order; the first step that fails
stops the drill. Exit 0 when every step passed, 1 when a step failed, 2 when the
drill file is not usable or on a usage error, 3 when preflight finds the goatnet
not ready for the drill (nothing written to it).

The drill file (--drill, YAML):

    ssh: [ssh, -o, BatchMode=yes]   # prefix of the command that runs on a site's host
    ssh_timeout_s: 120              # optional: one command on a host, then it has failed
    timeout_s: 300                  # per wait: a marker's arrival, the hub's applier
    hold_s: 60                      # how long the after-sever marker must stay away
    hub:  {host: ubuntu@10.88.0.2, node: alpha, container: postgres-a}
    site: {host: ubuntu@10.88.0.3, node: beta,  container: postgres-a}
    sever_list:                     # how ops/scripts/sever-list.py reaches the hub
      hub_group: alpha_hosts
      play: "<ansible-preflight prefix> <inventories>"

host is the site's core node, reached from the drill's machine; its user may sudo
docker. node is the site's Spock node name in netbird, the one database that holds
goat_hub_directives; container is its Postgres container.

The steps:
  preflight     the drill file whole; on each host, the container's Spock node in netbird
                is the one the file names; at the hub, every subscription from the
                site's node is enabled and replicating (a site already severed, or one
                whose writes do not reach the hub, would pass the drill for nothing).
  write-before  at the site, marker 1 (below); its time is the sever list's --since.
                Within timeout_s it is at the hub.
  sever         at the hub, a sever_site directive for the site's node (actor
                sever-drill). Recorded: its id and the hub's time.
  severed       within timeout_s the hub's applier records the directive applied, and
                every hub subscription from the site's node is disabled.
  write-after   at the site, marker 2.
  not-arrived   marker 2 is not at the hub for hold_s seconds.
  sever-list    ops/scripts/sever-list.py at the hub with --since marker 1's time:
                every database read; it names marker 1 and not marker 2.

A marker is one row in goat_hub_directives: a restore_site whose subject is the
site's own node and whose body names the drill run. The ledger is in the netbird_mgmt
repset, so a row the site writes reaches every site it still replicates to. The
applier wherever it lands records it refused_origin (committed by the site, not the
hub), which the hub-directives alert metric counts; a restore_site naming the site
itself changes nothing even where its origin passed. The record names both markers
so a reader of that metric can tell them. No DDL, nothing else written.

After the drill the site stays severed: the record says so under left_on_goatnet.
It returns only by rebuild, re-seed from the hub and the hub's restore_site
(ADR 1205 D4). An ssh that loses the host (exit 255), a timed-out command or an
answer that does not parse is a failure, never a result."""
import argparse
import json
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SEVER_LIST = ROOT / "ops/scripts/sever-list.py"
STEPS = ["preflight", "write-before", "sever", "severed", "write-after", "not-arrived", "sever-list"]
ACTOR = "sever-drill"
NODE_RE = re.compile(r"[a-z][a-z0-9_]*")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
DB = "netbird"
# The row's time as ISO 8601 in UTC with its offset, which every Python's fromisoformat reads.
ISO_AT = "to_char(at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class DrillFileError(Exception):
    pass


def load_drill(path):
    """The drill file, checked whole before any host is touched."""
    try:
        doc = yaml.safe_load(Path(path).read_text()) or {}
    except (OSError, yaml.YAMLError) as e:
        raise DrillFileError(f"{path}: {e}")
    if not isinstance(doc, dict):
        raise DrillFileError(f"{path} is not a mapping")
    missing = [k for k in ("ssh", "timeout_s", "hold_s", "hub", "site", "sever_list") if doc.get(k) in (None, "", [], {})]
    for side in ("hub", "site"):
        missing += [f"{side}.{k}" for k in ("host", "node", "container") if not (doc.get(side) or {}).get(k)]
    missing += [f"sever_list.{k}" for k in ("hub_group", "play") if not (doc.get("sever_list") or {}).get(k)]
    if missing:
        raise DrillFileError(f"{path} lacks {', '.join(missing)}")
    doc.setdefault("ssh_timeout_s", 120)
    bad = []
    for k in ("timeout_s", "hold_s", "ssh_timeout_s"):
        v = doc[k]
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0:
            bad.append(f"{k} {v!r} is not a number of seconds")
    if not isinstance(doc["ssh"], list) or not all(isinstance(w, str) for w in doc["ssh"]):
        bad.append("ssh must be a list of words")
    if "db" in doc:
        bad.append(f"db {doc['db']!r}: the drill reads and writes {DB} only, the one database with goat_hub_directives")
    for side in ("hub", "site"):
        s = doc[side]
        if not re.fullmatch(r"[^@\s]+@[^@\s]+", str(s["host"])):
            bad.append(f"{side}.host {s['host']!r} must be user@host")
        if not NODE_RE.fullmatch(str(s["node"])):
            bad.append(f"{side}.node {s['node']!r} is not a Spock node name (lower-case letters, digits, _)")
        if not NAME_RE.fullmatch(str(s["container"])):
            bad.append(f"{side}.container {s['container']!r} is not a container name")
    if not bad and doc["hub"]["node"] == doc["site"]["node"]:
        bad.append(f"hub.node and site.node are both {doc['hub']['node']}: the hub cannot sever itself")
    if bad:
        raise DrillFileError(f"{path}: " + "; ".join(bad))
    doc["db"] = DB
    return doc


def sql(drill, side, text):
    """(rows, why): rows as lists of fields when psql answered, else None and why not.
    The SQL goes over stdin; every value in it was checked by load_drill or made here."""
    s, t = drill[side], drill["ssh_timeout_s"]
    # The options every psql as postgres carries (ops/ci/check-postgres-psql-search-path.py); the SQL here
    # names each table by schema.
    cmd = ("sudo docker exec -i -e 'PGOPTIONS=-c search_path=pg_catalog,pg_temp "
           "-c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' "
           "-u postgres %s psql -U postgres -X -qAt -v ON_ERROR_STOP=1 -d %s" % (s["container"], drill["db"]))
    try:
        p = subprocess.run(list(drill["ssh"]) + [s["host"], cmd], input=text, capture_output=True, text=True, timeout=t)
    except subprocess.TimeoutExpired:
        return None, f"{side} {s['host']}: timed out after {t} s"
    if p.returncode != 0:
        lost = "ssh exit 255, the host was lost" if p.returncode == 255 else f"exit {p.returncode}"
        tail = " / ".join(l.strip() for l in p.stderr.splitlines() if l.strip())[-300:]
        return None, f"{side} {s['host']}: {lost}" + (f": {tail}" if tail else "")
    return [line.split("|") for line in p.stdout.splitlines() if line.strip()], None


def wait(timeout_s, probe):
    """probe() -> (done, value); polls every two seconds until done or timeout_s."""
    end = time.monotonic() + timeout_s
    while True:
        done, value = probe()
        if done or time.monotonic() >= end:
            return done, value
        time.sleep(2)


def lit(v):
    return "'" + str(v).replace("'", "''") + "'"


def subs_from(drill, node):
    """The hub's subscriptions from node in db: [(name, enabled, status)], or (None, why)."""
    db = drill["db"]
    rows, why = sql(drill, "hub",
                    "SELECT s.sub_name, s.sub_enabled, coalesce((SELECT st.status FROM spock.sub_show_status(s.sub_name) st "
                    "LIMIT 1), '') FROM spock.subscription s JOIN spock.node n ON n.node_id = s.sub_origin "
                    f"WHERE n.node_name IN ({lit(node)}, {lit(node + '_' + db)}) ORDER BY 1;\n")
    if rows is None:
        return None, why
    if any(len(r) != 3 for r in rows):
        return None, f"hub: the subscription read does not parse: {rows!r}"
    return [(r[0], r[1] == "t", r[2]) for r in rows], None


def step_preflight(drill):
    for side in ("hub", "site"):
        rows, why = sql(drill, side, "SELECT n.node_name FROM spock.local_node l JOIN spock.node n ON n.node_id = l.node_id;\n")
        if rows is None:
            return {"result": "failed", "why": why}
        found = rows[0][0] if len(rows) == 1 and len(rows[0]) == 1 else None
        if found != drill[side]["node"]:
            return {"result": "stopped", "why": f"{side} {drill[side]['host']}: the Spock node in {drill['db']} is "
                                                f"{found or 'none'}, not {drill[side]['node']} as the drill file names"}
    subs, why = subs_from(drill, drill["site"]["node"])
    if subs is None:
        return {"result": "failed", "why": why}
    if not subs:
        return {"result": "stopped", "why": f"the hub has no subscription from {drill['site']['node']} in {drill['db']}: "
                                            "the site's writes do not reach the hub, so a sever would prove nothing"}
    off = [f"{n} ({'enabled' if e else 'disabled'}, {st or 'no status'})" for n, e, st in subs if not e or st != "replicating"]
    if off:
        return {"result": "stopped", "why": "the hub's subscriptions from the site are not all enabled and replicating "
                                            "(already severed, or down): " + ", ".join(off)}
    return {"result": "ok", "hub_subscriptions": [n for n, _, _ in subs]}


def write_marker(drill, run, which):
    node = drill["site"]["node"]
    body = json.dumps({"sever_drill": run, "marker": which})
    rows, why = sql(drill, "site", "INSERT INTO public.goat_hub_directives (kind, subject, body, actor) VALUES "
                                   f"('restore_site', {lit(node)}, {lit(body)}::jsonb, {lit(ACTOR)}) RETURNING id, " + ISO_AT + ";\n")
    if rows is None:
        return None, why
    if len(rows) != 1 or len(rows[0]) != 2 or not UUID_RE.fullmatch(rows[0][0]):
        return None, f"site: the marker insert answered {rows!r}, not one id and time"
    return {"id": rows[0][0], "at": rows[0][1]}, None


def at_hub(drill, marker_id):
    """True / False when the hub answered, None and why when it did not."""
    rows, why = sql(drill, "hub", f"SELECT count(*) FROM public.goat_hub_directives WHERE id = {lit(marker_id)};\n")
    if rows is None:
        return None, why
    if rows not in ([["0"]], [["1"]]):
        return None, f"hub: the marker read answered {rows!r}"
    return rows == [["1"]], None


def step_write_before(drill, run):
    m, why = write_marker(drill, run, "before")
    if m is None:
        return {"result": "failed", "why": why}
    seen = {}

    def arrived():
        here, why = at_hub(drill, m["id"])
        seen["why"] = why
        return here is True, here
    ok, _ = wait(drill["timeout_s"], arrived)
    if not ok:
        return {"result": "failed", "marker": m, "why": f"marker 1 {m['id']} is not at the hub after {drill['timeout_s']} s"
                + (f" ({seen['why']})" if seen.get("why") else "") + ": the site's writes do not reach the hub"}
    return {"result": "ok", "marker": m}


def step_sever(drill, run):
    node = drill["site"]["node"]
    rows, why = sql(drill, "hub", "INSERT INTO public.goat_hub_directives (kind, subject, body, actor) VALUES "
                                  f"('sever_site', {lit(node)}, {lit(json.dumps({'sever_drill': run}))}::jsonb, "
                                  f"{lit(ACTOR)}) RETURNING id, " + ISO_AT + ";\n")
    if rows is None:
        return {"result": "failed", "why": why}
    if len(rows) != 1 or len(rows[0]) != 2 or not UUID_RE.fullmatch(rows[0][0]):
        return {"result": "failed", "why": f"hub: the sever_site insert answered {rows!r}, not one id and time"}
    return {"result": "ok", "directive": rows[0][0], "at": rows[0][1]}


def step_severed(drill, directive):
    seen = {}

    def done():
        rows, why = sql(drill, "hub", f"SELECT verdict, coalesce(detail, '') FROM public.goat_hub_directive_applied "
                                      f"WHERE id = {lit(directive)};\n")
        if rows is None:
            seen["why"] = why
            return False, None
        if not rows:
            seen["why"] = "the hub's applier has not acted on it"
            return False, None
        verdict, detail = rows[0][0], "|".join(rows[0][1:])
        seen.update(verdict=verdict, detail=detail)
        if verdict != "applied":
            return True, None
        subs, why = subs_from(drill, drill["site"]["node"])
        if subs is None:
            seen["why"] = why
            return False, None
        on = [n for n, e, _ in subs if e]
        seen["why"] = f"still enabled: {', '.join(on)}" if on else ""
        return not on, subs
    ok, subs = wait(drill["timeout_s"], done)
    if seen.get("verdict") not in (None, "applied"):
        return {"result": "failed", "why": f"the hub's applier recorded {seen['verdict']} for {directive}: {seen['detail']}"}
    if not ok:
        return {"result": "failed", "why": f"after {drill['timeout_s']} s the sever is not in force at the hub: {seen.get('why')}"}
    return {"result": "ok", "applier": seen.get("detail"), "disabled": [n for n, _, _ in subs]}


def step_write_after(drill, run):
    m, why = write_marker(drill, run, "after")
    return {"result": "failed", "why": why} if m is None else {"result": "ok", "marker": m}


def step_not_arrived(drill, marker_id):
    end = time.monotonic() + drill["hold_s"]
    reads = 0
    while True:
        here, why = at_hub(drill, marker_id)
        if here is None:
            return {"result": "failed", "why": why}
        reads += 1
        if here:
            return {"result": "failed", "why": f"marker 2 {marker_id}, written after the sever, reached the hub: the sever does not hold"}
        if time.monotonic() >= end:
            return {"result": "ok", "held_s": drill["hold_s"], "reads": reads}
        time.sleep(2)


def listed_ids(rec, db):
    rows = ((rec.get("databases") or {}).get(db) or {}).get("rows") or []
    return {str((r.get("key") or {}).get("id")) for r in rows
            if str(r.get("table", "")).split(".")[-1] == "goat_hub_directives" and isinstance(r.get("key"), dict)}


def step_sever_list(drill, tool, record_dir, since, before_id, after_id):
    out = Path(record_dir) / "sever-list.json"
    sl = drill["sever_list"]
    cmd = [sys.executable, str(tool), "--hub-group", sl["hub_group"], "--node", drill["site"]["node"], "--since", since,
           "--out", str(out), "--play", sl["play"]]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=1200)
    except subprocess.TimeoutExpired:
        return {"result": "failed", "why": "sever-list.py did not finish in 1200 s"}
    if p.returncode != 0:
        tail = " / ".join(l.strip() for l in (p.stdout + p.stderr).splitlines() if l.strip())[-400:]
        return {"result": "failed", "why": f"sever-list.py exited {p.returncode}: {tail}"}
    try:
        rec = json.loads(out.read_text())
    except (OSError, ValueError) as e:
        return {"result": "failed", "why": f"sever-list.py exited 0 but its record is not readable: {e}"}
    ids = listed_ids(rec, drill["db"])
    if before_id not in ids:
        return {"result": "failed", "list": str(out),
                "why": f"the sever list does not name marker 1 {before_id}, which the site committed after --since {since}"}
    if after_id in ids:
        return {"result": "failed", "list": str(out), "why": f"the sever list names marker 2 {after_id}, which never reached the hub"}
    return {"result": "ok", "list": str(out), "rows_listed": sum(len(d.get("rows") or []) for d in rec["databases"].values())}


def git_commit():
    return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip() or None


class Record:
    def __init__(self, record_dir, drill=None):
        self.dir = Path(record_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.rec = {"goatcore": git_commit(), "stopped_at": None, "steps": [{"step": s, "result": "not run"} for s in STEPS]}
        if drill:
            self.rec.update(hub=drill["hub"]["node"], site=drill["site"]["node"], db=drill["db"])
        self.write()

    def put(self, name, out):
        for s in self.rec["steps"]:
            if s["step"] == name:
                s.clear()
                s.update({"step": name, **out})
        if out["result"] != "ok" and self.rec["stopped_at"] is None:
            self.rec["stopped_at"] = name
        self.write()
        return out["result"] == "ok"

    def write(self):
        (self.dir / "drill.json").write_text(json.dumps(self.rec, indent=2) + "\n")


def open_record(a):
    try:
        drill = load_drill(a.drill)
    except DrillFileError as e:
        rec = Record(a.record)
        rec.rec["stopped_at"] = "drill file"
        rec.write()
        print(f"sever-drill: the drill file is not usable: {e}", file=sys.stderr)
        return None, None
    return drill, Record(a.record, drill)


def preflight(a):
    drill, rec = open_record(a)
    if drill is None:
        return 2, None, None
    out = step_preflight(drill)
    rec.put("preflight", out)
    if out["result"] != "ok":
        print(f"sever-drill: preflight {out['result']}: {out['why']}", file=sys.stderr)
        return (3 if out["result"] == "stopped" else 1), drill, rec
    print(f"sever-drill: preflight ok: {drill['hub']['node']} subscribes from {drill['site']['node']} "
          f"({', '.join(out['hub_subscriptions'])}), enabled and replicating", file=sys.stderr)
    return 0, drill, rec


def run(a):
    rc, drill, rec = preflight(a)
    if rc:
        return rc
    run_id = secrets.token_hex(3)
    rec.rec["run"] = run_id
    rec.rec["markers"] = {}
    out = step_write_before(drill, run_id)
    if out.get("marker"):
        rec.rec["markers"]["before"] = out["marker"]["id"]
    if not rec.put("write-before", out):
        return fail(rec)
    sev = step_sever(drill, run_id)
    if sev.get("directive"):
        rec.rec["left_on_goatnet"] = {"severed": drill["site"]["node"], "sever_directive": sev["directive"],
                                      "returns_by": "rebuild, re-seed from the hub, the hub's restore_site (ADR 1205 D4)"}
    if not rec.put("sever", sev):
        return fail(rec)
    if not rec.put("severed", step_severed(drill, sev["directive"])):
        return fail(rec)
    after = step_write_after(drill, run_id)
    if after.get("marker"):
        rec.rec["markers"]["after"] = after["marker"]["id"]
    if not rec.put("write-after", after):
        return fail(rec)
    if not rec.put("not-arrived", step_not_arrived(drill, after["marker"]["id"])):
        return fail(rec)
    if not rec.put("sever-list", step_sever_list(drill, a.sever_list_tool, a.record, out["marker"]["at"],
                                                 out["marker"]["id"], after["marker"]["id"])):
        return fail(rec)
    print(f"sever-drill: every step passed; {drill['site']['node']} stays severed (record {rec.dir / 'drill.json'})",
          file=sys.stderr)
    return 0


def fail(rec):
    step = next(s for s in rec.rec["steps"] if s["step"] == rec.rec["stopped_at"])
    print(f"sever-drill: stopped at {step['step']}: {step.get('why')}", file=sys.stderr)
    return 1


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, help_text in (("preflight", "check the drill file and read each site; writes nothing to the goatnet"),
                            ("run", "preflight, then sever the site and check its writes stop reaching the hub")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--drill", required=True, help="the drill file")
        p.add_argument("--record", required=True, help="directory for drill.json")
        if name == "run":
            p.add_argument("--sever-list-tool", default=str(SEVER_LIST), help="default: ops/scripts/sever-list.py")
    a = ap.parse_args(argv)
    return run(a) if a.cmd == "run" else preflight(a)[0]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
