#!/usr/bin/env python3
"""After a sever: list what the severed site committed since a stated time (ADR 1205 D11).

Run at the hub's side, right after the hub's `sever_site` directive: Postgres
keeps a commit's origin only while it keeps that commit's timestamp, so the
list is taken at the sever, not weeks later. It runs ops/ansible/sever-list.yml
on the hub's primary Postgres, which reads every Spock database with
ops/postgres/sever-list/sever-list.sql in a read-only session, and writes one
record: every row, in every replicated table, whose current version the
severed site's node committed since --since, by the commit's replication
origin. Nothing is revoked: the hub's admin revokes each row through the
ADR 1193 ledger or a directive.

Only rows that still exist are listed: a delete, or a version later
overwritten, shows only in spock.exception_log and the drift watch. A table's
rows whose commit origin cannot be read any more are counted, never dropped.
A database that was not read whole fails the run: a failed read is never
taken for an empty list.

Usage (from ops/ansible):
  python3 ../scripts/sever-list.py --hub-group <hub site group> --node <severed site's Spock node> \\
      --since 2026-12-08T10:00:00+00:00 --out <record.json> \\
      --play "<ansible-preflight prefix> <inventories>"
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shlex
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

NODE_RE = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass
class DbList:
    read: bool = False
    rows: list[dict] = field(default_factory=list)
    unknown: dict[str, int] = field(default_factory=dict)
    nonode: bool = False
    tables: int = 0
    error: str = ""


def parse_since(text: str) -> dt.datetime:
    """An ISO 8601 time with its offset; a time without one is refused (it would be read in the server's zone)."""
    try:
        t = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"--since {text!r} is not an ISO 8601 time, e.g. 2026-12-08T10:00:00+00:00")
    if t.tzinfo is None:
        raise ValueError(f"--since {text!r} has no offset; give one, e.g. 2026-12-08T10:00:00+00:00")
    return t


def parse_db(db: str, rc: int, stdout: str, stderr: str) -> DbList:
    """One database's output of sever-list.sql: its tab-separated lines, `done` last."""
    out = DbList()
    malformed = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        f = line.split("\t")
        kind = f[0]
        if kind == "row" and len(f) == 5:
            try:
                key = json.loads(f[3])
            except ValueError:
                key = f[3]
            out.rows.append({"table": f[2], "key": key, "committed_at": f[4]})
        elif kind == "unknown" and len(f) == 4 and f[3].isdigit():
            out.unknown[f[2]] = int(f[3])
        elif kind == "nonode" and len(f) == 3:
            out.nonode = True
        elif kind == "done" and len(f) == 3 and f[2].isdigit():
            out.read, out.tables = True, int(f[2])
        else:
            malformed.append(line)
    if rc != 0 or not out.read:
        out.read = False
        tail = " / ".join(l.strip() for l in stderr.splitlines() if l.strip())[-300:]
        out.error = tail or (f"psql exited {rc}" if rc != 0 else "the read stopped before its last line")
    elif malformed:
        # A line not understood may be a row: the list would be short, so the database counts as not read.
        out.read = False
        out.error = f"{len(malformed)} line(s) not understood, the first: {malformed[0][:200]!r}"
    return out


def evaluate(facts: dict) -> tuple[str | None, dict[str, DbList], str | None]:
    """(the hub host read, each database's list, a problem that stops the run)."""
    hosts = {h: v for h, v in facts.items() if isinstance(v, dict)}
    if len(hosts) != 1:
        return None, {}, f"the hub group gave {len(hosts)} primary hosts ({', '.join(sorted(hosts)) or 'none'}); the list is read on exactly one"
    host, v = next(iter(hosts.items()))
    if v.get("unreachable"):
        return host, {}, f"{host} did not answer: {v.get('msg', '')}".strip()
    dbs = {db: parse_db(db, int(d.get("rc", -1)), d.get("stdout", ""), d.get("stderr", "")) for db, d in v.get("databases", {}).items()}
    if not dbs:
        return host, {}, f"{host} read no database"
    return host, dbs, None


def record(node: str, since: dt.datetime, host: str | None, dbs: dict[str, DbList], now: dt.datetime) -> dict:
    return {
        "taken_at": now.isoformat(),
        "node": node,
        "since": since.isoformat(),
        "hub_host": host,
        "databases": {db: {"read": d.read, "error": d.error, "severed_node_here": not d.nonode, "tables_read": d.tables,
                           "rows": d.rows, "origin_unknown": d.unknown} for db, d in sorted(dbs.items())},
    }


def report(node: str, since: dt.datetime, dbs: dict[str, DbList]) -> list[str]:
    lines = []
    for db, d in sorted(dbs.items()):
        if not d.read:
            lines.append(f"{db}: NOT READ ({d.error})")
            continue
        if d.nonode:
            lines.append(f"{db}: no Spock node of {node} here ({d.tables} tables)")
            continue
        by_table = Counter(r["table"] for r in d.rows)
        lines.append(f"{db}: {len(d.rows)} row(s) committed by {node} since {since.isoformat()} in {d.tables} tables"
                     + (": " + ", ".join(f"{t} {n}" for t, n in sorted(by_table.items())) if by_table else ""))
        for t, n in sorted(d.unknown.items()):
            lines.append(f"{db}: {t}: {n} row(s) whose commit origin can no longer be read (not listed)")
    return lines


def run_play(play: str, group: str, node: str, since: dt.datetime, out: Path, dbs: list[str] | None, cwd: Path) -> dict:
    extra = {"sever_list_group": group, "sever_list_node": node, "sever_list_since": since.isoformat(), "sever_list_out": str(out)}
    if dbs:
        extra["sever_list_dbs"] = dbs
    if out.exists():
        out.unlink()
    p = subprocess.run(["bash", "-c", f"{play} sever-list.yml -e {shlex.quote(json.dumps(extra))}"], cwd=cwd, capture_output=True, text=True, timeout=900)
    if out.is_file():
        return json.loads(out.read_text())
    tail = (p.stdout + p.stderr).strip().splitlines()[-6:]
    return {"_error": " / ".join(tail) or f"exit {p.returncode}"}


def write_private(path: Path, text: str) -> None:
    """Write the record readable by its owner only from the first byte."""
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="After a sever: what the severed site committed since a time (ADR 1205 D11; read-only)")
    ap.add_argument("--hub-group", required=True, help="the hub site's inventory group")
    ap.add_argument("--node", required=True, help="the severed site's Spock node name, as in netbird (kratos and hydra add _<db>)")
    ap.add_argument("--since", required=True, help="ISO 8601 time with its offset")
    ap.add_argument("--out", required=True, help="the record to write (JSON)")
    ap.add_argument("--play", required=True, help="the ansible-preflight prefix and inventories")
    ap.add_argument("--dbs", help="comma-separated Spock databases (default: the hub directives applier's)")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]))
    a = ap.parse_args(argv)
    if not NODE_RE.match(a.node):
        print(f"sever-list: --node {a.node!r} is not a Spock node name (lower-case letters, digits, _)", file=sys.stderr)
        return 2
    try:
        since = parse_since(a.since)
    except ValueError as e:
        print(f"sever-list: {e}", file=sys.stderr)
        return 2
    out = Path(a.out).expanduser().resolve()
    raw = out.with_name(out.name + ".raw.json")
    try:
        return report_run(a, since, out, raw)
    finally:
        raw.unlink(missing_ok=True)


def report_run(a: argparse.Namespace, since: dt.datetime, out: Path, raw: Path) -> int:
    facts = run_play(a.play, a.hub_group, a.node, since, raw, [d for d in (a.dbs or "").split(",") if d] or None, Path(a.repo) / "ops/ansible")
    if "_error" in facts:
        print(f"sever-list: the play wrote nothing: {facts['_error']}", file=sys.stderr)
        return 1
    host, dbs, problem = evaluate(facts)
    if problem:
        print(f"sever-list: {problem}", file=sys.stderr)
        return 1
    if all(d.read and d.nonode for d in dbs.values()):
        print(f"sever-list: no database on {host} has a Spock node named {a.node} ({', '.join(sorted(dbs))}): "
              "check --node against spock.node in netbird", file=sys.stderr)
        return 1
    write_private(out, json.dumps(record(a.node, since, host, dbs, dt.datetime.now(dt.timezone.utc)), indent=2) + "\n")
    for line in report(a.node, since, dbs):
        print(line)
    print(f"sever-list: record {out} (read on {host})")
    return 0 if all(d.read for d in dbs.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
