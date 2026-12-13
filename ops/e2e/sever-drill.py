#!/usr/bin/env python3
"""The sever drill (ADR 1205 D4 and D12; the gate doc's fast-follow row "The
sever-and-restore drill", docs/design/goatbuilder-v1-gate.md).

On a two-site goatnet on lab VMs, the hub severs the other site, and the drill
checks that the site's writes stop reaching the hub and that the hub's sever list
(ADR 1205 D11) names what the site committed before the sever. restore then
issues the hub's restore_site with no rebuild, and checks that the site's writes
reach the hub again and that what it wrote while severed does not. The rejoin
with a rebuild (rebuild the site, re-seed it from the hub, then restore_site) is
designed, not built.

    sever-drill.py preflight --drill FILE --record DIR
    sever-drill.py run       --drill FILE --record DIR [--sever-list-tool PATH]
    sever-drill.py restore   --drill FILE --record DIR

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

After run the site stays severed: the record says so under left_on_goatnet.

restore reads the run's DIR/drill.json (never writes it) and writes DIR/restore.json.
It refuses (exit 2, no host touched) when that record is not readable, did not pass
every step, or names another hub or site than the drill file. Its steps:
  preflight       each container's Spock node is the one the file names; the hub
                  applied the run's sever_site; in each of the hub's Spock databases
                  (netbird, kratos, hydra) every hub subscription from the site's
                  node is disabled; goat_hub_authorized(<site node>) reads
                  false at the hub (exit 3 otherwise, nothing written).
  restore         at the hub, a restore_site directive for the site's node (actor
                  sever-drill). Recorded: its id and the hub's time.
  restored        within timeout_s the hub's applier records it applied, the same
                  subscriptions, in every database, are enabled again and each reads
                  replicating, and
                  goat_hub_authorized reads true. The rejoin rule (the site takes no
                  writes until every re-created subscription reads replicating) is
                  why the site writes nothing before this step passes.
  write-restored  at the site, marker 3.
  arrived         within timeout_s marker 3 is at the hub.
  not-replayed    marker 2, written while severed, is not at the hub. Spock applies
                  a provider's changes in commit order, so with marker 3 applied and
                  marker 2 absent, marker 2 was never sent: restore_site re-creates
                  each subscription from the provider's present position. An ssh that loses the host (exit 255), a timed-out command or an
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
RESTORE_STEPS = ["preflight", "restore", "restored", "write-restored", "arrived", "not-replayed"]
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


def sql(drill, side, text, db=None):
    """(rows, why): rows as lists of fields when psql answered, else None and why not.
    The SQL goes over stdin; every value in it was checked by load_drill or made here.
    db is netbird unless named (the restore reads the hub's other Spock databases)."""
    s, t = drill[side], drill["ssh_timeout_s"]
    # The options every psql as postgres carries (ops/ci/check-postgres-psql-search-path.py); the SQL here
    # names each table by schema.
    cmd = ("sudo docker exec -i -e 'PGOPTIONS=-c search_path=pg_catalog,pg_temp "
           "-c restrict_nonsystem_relation_kind=view,foreign-table -c standard_conforming_strings=on -c role=none' "
           "-u postgres %s psql -U postgres -X -qAt -v ON_ERROR_STOP=1 -d %s" % (s["container"], db or drill["db"]))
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


def subs_from(drill, node, db=None):
    """The hub's subscriptions from node in db (netbird unless named): [(name, enabled, status)], or (None, why).
    The node is <node> in netbird and <node>_<db> in kratos and hydra, as the hub's applier matches it."""
    db = db or drill["db"]
    rows, why = sql(drill, "hub",
                    "SELECT s.sub_name, s.sub_enabled, coalesce((SELECT st.status FROM spock.sub_show_status(s.sub_name) st "
                    "LIMIT 1), '') FROM spock.subscription s JOIN spock.node n ON n.node_id = s.sub_origin "
                    f"WHERE n.node_name IN ({lit(node)}, {lit(node + '_' + db)}) ORDER BY 1;\n", db)
    if rows is None:
        return None, why
    if any(len(r) != 3 for r in rows):
        return None, f"hub: the subscription read does not parse: {rows!r}"
    return [(r[0], r[1] == "t", r[2]) for r in rows], None


def nodes_named(drill):
    """None when each container's Spock node in netbird is the one the drill file names, else the step's result."""
    for side in ("hub", "site"):
        rows, why = sql(drill, side, "SELECT n.node_name FROM spock.local_node l JOIN spock.node n ON n.node_id = l.node_id;\n")
        if rows is None:
            return {"result": "failed", "why": why}
        found = rows[0][0] if len(rows) == 1 and len(rows[0]) == 1 else None
        if found != drill[side]["node"]:
            return {"result": "stopped", "why": f"{side} {drill[side]['host']}: the Spock node in {drill['db']} is "
                                                f"{found or 'none'}, not {drill[side]['node']} as the drill file names"}
    return None


def step_preflight(drill):
    bad = nodes_named(drill)
    if bad:
        return bad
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


def arrives(drill, marker_id):
    """(True, None) when the marker is at the hub within timeout_s, else (False, why the last read gave, if any)."""
    seen = {}

    def arrived():
        here, why = at_hub(drill, marker_id)
        seen["why"] = why
        return here is True, here
    ok, _ = wait(drill["timeout_s"], arrived)
    return ok, seen.get("why")


def step_write_before(drill, run):
    m, why = write_marker(drill, run, "before")
    if m is None:
        return {"result": "failed", "why": why}
    ok, why = arrives(drill, m["id"])
    if not ok:
        return {"result": "failed", "marker": m, "why": f"marker 1 {m['id']} is not at the hub after {drill['timeout_s']} s"
                + (f" ({why})" if why else "") + ": the site's writes do not reach the hub"}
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


def sever_run(record_dir, drill):
    """What the restore needs from the sever run's record (drill.json in the same directory), or raises DrillFileError."""
    path = Path(record_dir) / "drill.json"
    try:
        rec = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise DrillFileError(f"{path}: the sever run's record is not readable ({e}); restore follows a run into the same --record")
    left = rec.get("left_on_goatnet") or {}
    after = (rec.get("markers") or {}).get("after")
    if rec.get("stopped_at") is not None or any(s.get("result") != "ok" for s in rec.get("steps") or [{}]):
        raise DrillFileError(f"{path}: the sever run did not pass every step (stopped at {rec.get('stopped_at')}); "
                             "the restore checks a sever that held")
    if (rec.get("hub"), rec.get("site")) != (drill["hub"]["node"], drill["site"]["node"]) or left.get("severed") != drill["site"]["node"]:
        raise DrillFileError(f"{path}: the sever run severed {left.get('severed')} from {rec.get('hub')}, "
                             f"not {drill['site']['node']} from {drill['hub']['node']} as the drill file names")
    if not (UUID_RE.fullmatch(str(left.get("sever_directive"))) and UUID_RE.fullmatch(str(after)) and rec.get("run")):
        raise DrillFileError(f"{path}: the sever run's record names no sever directive, marker 2 or run")
    return {"run": rec["run"], "sever_directive": left["sever_directive"], "after": after}


DB_RE = re.compile(r"[a-z][a-z0-9_]*")
# The databases the hub's directive applier acts on: spock_hub_directives_dbs at its widest
# (ops/ansible/roles/spock-hub-directives/defaults/main.yml). The restore reads the hub's
# subscriptions from the site in these databases only.
APPLIER_DBS = ("netbird", "kratos", "hydra")


def hub_subs_by_db(drill):
    """{db: [(name, enabled, status)]} for each of the hub's databases with Spock that holds a
    subscription from the site's node, among the applier's databases (APPLIER_DBS), or (None, why)."""
    rows, why = sql(drill, "hub", "SELECT datname FROM pg_catalog.pg_database WHERE datallowconn AND NOT datistemplate ORDER BY 1;\n",
                    "postgres")
    if rows is None:
        return None, why
    out = {}
    for db in [r[0] for r in rows if len(r) == 1 and DB_RE.fullmatch(r[0]) and r[0] in APPLIER_DBS]:
        has, why = sql(drill, "hub", "SELECT count(*) FROM pg_catalog.pg_extension WHERE extname = 'spock';\n", db)
        if has is None:
            return None, why
        if has != [["1"]]:
            continue
        subs, why = subs_from(drill, drill["site"]["node"], db)
        if subs is None:
            return None, why
        if subs:
            out[db] = subs
    return out, None


def authorized(drill):
    """'t' / 'f' as the hub reads goat_hub_authorized(<site node>), or None and why."""
    rows, why = sql(drill, "hub", f"SELECT public.goat_hub_authorized({lit(drill['site']['node'])});\n")
    if rows is None:
        return None, why
    if rows not in ([["t"]], [["f"]]):
        return None, f"hub: goat_hub_authorized answered {rows!r}"
    return rows[0][0], None


def step_restore_preflight(drill, sev):
    bad = nodes_named(drill)
    if bad:
        return bad
    rows, why = sql(drill, "hub", f"SELECT verdict FROM public.goat_hub_directive_applied WHERE id = {lit(sev['sever_directive'])};\n")
    if rows is None:
        return {"result": "failed", "why": why}
    if rows != [["applied"]]:
        return {"result": "stopped", "why": f"the hub has not applied the sever run's sever_site {sev['sever_directive']} "
                                            f"(it reads {rows!r}): this goatnet is not the one the record names"}
    by_db, why = hub_subs_by_db(drill)
    if by_db is None:
        return {"result": "failed", "why": why}
    if not by_db.get(drill["db"]):
        return {"result": "stopped", "why": f"the hub has no subscription from {drill['site']['node']} in {drill['db']}: "
                                            "restore_site re-creates only a disabled subscription, so there is nothing to restore"}
    on = [f"{db}: {n}" for db, subs in by_db.items() for n, e, _ in subs if e]
    if on:
        return {"result": "stopped", "why": f"the hub's subscriptions from the site are not all disabled (not severed, or "
                                            f"restored already): enabled {', '.join(on)}"}
    auth, why = authorized(drill)
    if auth is None:
        return {"result": "failed", "why": why}
    if auth != "f":
        return {"result": "stopped", "why": f"goat_hub_authorized({drill['site']['node']}) is already true at the hub: "
                                            "a restore_site after the sever was applied before this run"}
    return {"result": "ok", "disabled": {db: [n for n, _, _ in subs] for db, subs in by_db.items()}}


def step_restore(drill, run):
    node = drill["site"]["node"]
    rows, why = sql(drill, "hub", "INSERT INTO public.goat_hub_directives (kind, subject, body, actor) VALUES "
                                  f"('restore_site', {lit(node)}, {lit(json.dumps({'sever_drill': run, 'restore': True}))}::jsonb, "
                                  f"{lit(ACTOR)}) RETURNING id, " + ISO_AT + ";\n")
    if rows is None:
        return {"result": "failed", "why": why}
    if len(rows) != 1 or len(rows[0]) != 2 or not UUID_RE.fullmatch(rows[0][0]):
        return {"result": "failed", "why": f"hub: the restore_site insert answered {rows!r}, not one id and time"}
    return {"result": "ok", "directive": rows[0][0], "at": rows[0][1]}


def step_restored(drill, directive, disabled):
    """disabled: {db: [subscription]} the preflight found; each must come back enabled and replicating."""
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
        got = {}
        for db, want in sorted(disabled.items()):
            subs, why = subs_from(drill, drill["site"]["node"], db)
            if subs is None:
                seen["why"] = why
                return False, None
            names = sorted(n for n, _, _ in subs)
            if names != sorted(want):
                seen["why"] = (f"{db}: the hub's subscriptions from the site are {', '.join(names) or 'none'}, "
                               f"not {', '.join(sorted(want))}")
                return False, None
            got[db] = subs
        off = [f"{db}: {n} ({'enabled' if e else 'disabled'}, {st or 'no status'})"
               for db, subs in got.items() for n, e, st in subs if not e or st != "replicating"]
        seen["why"] = "not yet replicating: " + ", ".join(off) if off else ""
        if off:
            return False, None
        auth, why = authorized(drill)
        if auth != "t":
            seen["why"] = why or "goat_hub_authorized reads false at the hub"
            return False, None
        return True, got
    ok, subs = wait(drill["timeout_s"], done)
    if seen.get("verdict") not in (None, "applied"):
        return {"result": "failed", "why": f"the hub's applier recorded {seen['verdict']} for {directive}: {seen['detail']}"}
    if not ok:
        return {"result": "failed", "why": f"after {drill['timeout_s']} s the restore is not in force at the hub: {seen.get('why')}"}
    return {"result": "ok", "applier": seen.get("detail"), "replicating": {db: [n for n, _, _ in s] for db, s in subs.items()}}


def step_arrived(drill, marker_id):
    ok, why = arrives(drill, marker_id)
    if not ok:
        return {"result": "failed", "why": f"marker 3 {marker_id}, written after the restore, is not at the hub after "
                                           f"{drill['timeout_s']} s" + (f" ({why})" if why else "") + ": the restore does not hold"}
    return {"result": "ok"}


def step_not_replayed(drill, marker_id):
    here, why = at_hub(drill, marker_id)
    if here is None:
        return {"result": "failed", "why": why}
    if here:
        return {"result": "failed", "why": f"marker 2 {marker_id}, written while severed, is at the hub after the restore: "
                                           "the site's writes while severed were replayed"}
    return {"result": "ok"}


def git_commit():
    return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip() or None


class Record:
    def __init__(self, record_dir, drill=None, steps=STEPS, name="drill.json"):
        self.dir = Path(record_dir)
        self.name = name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.rec = {"goatcore": git_commit(), "stopped_at": None, "steps": [{"step": s, "result": "not run"} for s in steps]}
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
        (self.dir / self.name).write_text(json.dumps(self.rec, indent=2) + "\n")


def open_record(a, steps=STEPS, name="drill.json"):
    try:
        drill = load_drill(a.drill)
    except DrillFileError as e:
        rec = Record(a.record, steps=steps, name=name)
        rec.rec["stopped_at"] = "drill file"
        rec.write()
        print(f"sever-drill: the drill file is not usable: {e}", file=sys.stderr)
        return None, None
    return drill, Record(a.record, drill, steps=steps, name=name)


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


def restore(a):
    drill, rec = open_record(a, RESTORE_STEPS, "restore.json")
    if drill is None:
        return 2
    try:
        sev = sever_run(a.record, drill)
    except DrillFileError as e:
        rec.rec["stopped_at"] = "sever record"
        rec.write()
        print(f"sever-drill: {e}", file=sys.stderr)
        return 2
    rec.rec.update(run=sev["run"], sever_directive=sev["sever_directive"], markers={"after": sev["after"]})
    out = step_restore_preflight(drill, sev)
    if not rec.put("preflight", out):
        print(f"sever-drill: restore preflight {out['result']}: {out['why']}", file=sys.stderr)
        return 3 if out["result"] == "stopped" else 1
    res = step_restore(drill, sev["run"])
    if not rec.put("restore", res):
        return fail(rec)
    rec.rec["left_on_goatnet"] = {"restore_directive": res["directive"],
                                  "rule": "the site takes no writes until every subscription restore_site re-created reads replicating"}
    if not rec.put("restored", step_restored(drill, res["directive"], out["disabled"])):
        return fail(rec)
    m3, why = write_marker(drill, sev["run"], "restored")
    if m3:
        rec.rec["markers"]["restored"] = m3["id"]
    if not rec.put("write-restored", {"result": "failed", "why": why} if m3 is None else {"result": "ok", "marker": m3}):
        return fail(rec)
    if not rec.put("arrived", step_arrived(drill, m3["id"])):
        return fail(rec)
    if not rec.put("not-replayed", step_not_replayed(drill, sev["after"])):
        return fail(rec)
    rec.rec["left_on_goatnet"]["restored"] = drill["site"]["node"]
    rec.write()
    print(f"sever-drill: every restore step passed; {drill['site']['node']} replicates to the hub again "
          f"(record {rec.dir / rec.name})", file=sys.stderr)
    return 0


def fail(rec):
    step = next(s for s in rec.rec["steps"] if s["step"] == rec.rec["stopped_at"])
    print(f"sever-drill: stopped at {step['step']}: {step.get('why')}", file=sys.stderr)
    return 1


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, help_text in (("preflight", "check the drill file and read each site; writes nothing to the goatnet"),
                            ("run", "preflight, then sever the site and check its writes stop reaching the hub"),
                            ("restore", "after a run into the same --record: restore_site at the hub, with no rebuild, "
                                        "and check the site's writes reach the hub again and its writes while severed do not")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--drill", required=True, help="the drill file")
        p.add_argument("--record", required=True, help="directory for drill.json (restore: holds the run's drill.json, writes restore.json)")
        if name == "run":
            p.add_argument("--sever-list-tool", default=str(SEVER_LIST), help="default: ops/scripts/sever-list.py")
    a = ap.parse_args(argv)
    if a.cmd == "restore":
        return restore(a)
    return run(a) if a.cmd == "run" else preflight(a)[0]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
