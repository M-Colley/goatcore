#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""phone-node-h8.py: keep the record of gate row H8, a phone node's seven days.

docs/design/goatbuilder-hardware-measurement.md, "The seven days (H8)", "How
long a phone may be off" and "What to keep (H8)" say what is run and kept.
Each subcommand runs one of those steps from the operator's computer and adds
one JSON line to <record>/h8.jsonl; what a step read is kept beside it, under
<record>/<step>-<UTC time>/. The record names sites and hosts, so <record> is
in the operator's private record, never in a repository.

  day      once a day: the integrity checks in the VM over the mesh
           (ops/scripts/phone-node-integrity.sh), the node's rows in
           `goatbuilder status`, and each site's slot readings
  slots    the slot readings alone (the second reading of the day)
  reboot   once in the week, started as the phone reboots: waits for the node
           to answer on the mesh, then for its status rows to converge, and
           records the three times and the phone's slots (the ones read
           inactive while the node is away)
  summary  the days, the reboot, each site's WAL rate and live cap, the
           phone's off-time budget, and whether H8 is met as written

Exit 0 when the step passes, 1 when it ran and did not pass, 2 on a usage or
record error.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

INTEGRITY = Path(__file__).resolve().parent / "phone-node-integrity.sh"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
PSQL = ["psql", "-h", "127.0.0.1", "-p", "5432", "-U", "postgres", "-d", "postgres", "-AtX", "-F", "\t"]
# The two readings of "How long a phone may be off", one row each.
SLOT_SQL = (
    "SELECT 'now', to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"+00:00\"'), pg_current_wal_lsn(), current_setting('max_slot_wal_keep_size'); "
    "SELECT 'slot', slot_name, active, wal_status, coalesce(safe_wal_size::text, ''), "
    "pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn) FROM pg_replication_slots ORDER BY slot_name;"
)
DAYS = 7
UNITS = {"B": 1, "kB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}


class RecordError(Exception):
    pass


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def stamp(t: dt.datetime) -> str:
    return t.strftime("%Y%m%dT%H%M%SZ")


def run(cmd: list[str], stdin: bytes | None = None, timeout: int = 900) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, input=stdin, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout} s"
    except FileNotFoundError:
        return 127, f"{cmd[0]}: not found on this computer"
    return p.returncode, (p.stdout + p.stderr).decode(errors="replace")


def lsn(text: str) -> int:
    hi, lo = text.split("/")
    return (int(hi, 16) << 32) | int(lo, 16)


def size_bytes(setting: str) -> int | None:
    """The live slot cap as Postgres shows the setting (a number and a unit) in bytes; None for -1, no cap."""
    if setting.strip() == "-1":
        return None
    m = re.fullmatch(r"(\d+)\s*(B|kB|MB|GB|TB)?", setting.strip())
    if not m:
        raise RecordError(f"max_slot_wal_keep_size reads {setting!r}")
    return int(m.group(1)) * UNITS[m.group(2) or "MB"]


def parse_slots(out: str) -> dict:
    reading: dict = {"slots": []}
    for line in out.splitlines():
        f = line.split("\t")
        if f[0] == "now" and len(f) == 4:
            reading.update(time=f[1], lsn=f[2], cap=f[3])
        elif f[0] == "slot" and len(f) == 6:
            reading["slots"].append({
                "slot": f[1], "active": f[2] == "t", "wal_status": f[3],
                "safe_wal_size": int(f[4]) if f[4] else None, "retained": int(float(f[5])) if f[5] else None,
            })
    if "lsn" not in reading:
        raise RecordError("the slot query printed no WAL position")
    return reading


class Record:
    def __init__(self, root: Path):
        self.root = root
        self.log = root / "h8.jsonl"

    def entries(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines() if line.strip()]

    def keep(self, step: str, t: dt.datetime) -> Path:
        d = self.root / f"{step}-{stamp(t)}"
        d.mkdir(parents=True, exist_ok=False)
        return d

    def add(self, entry: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with self.log.open("a") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")


def read_sites(sites: list[str], where: Path) -> dict:
    readings = {}
    for host in sites:
        # ssh hands the remote shell one line: quote the query for it.
        code, out = run(SSH + [host, shlex.join(PSQL + ["-c", SLOT_SQL])], timeout=120)
        (where / f"slots-{host}.txt").write_text(out[-65536:])
        if code != 0:
            readings[host] = {"error": out.strip().splitlines()[-1][:300] if out.strip() else f"exit {code}"}
            continue
        try:
            readings[host] = parse_slots(out)
        except RecordError as e:
            readings[host] = {"error": str(e)}
    return readings


def read_status(env: str, node: str, where: Path) -> dict:
    code, out = run(["goatbuilder", "status", "--env", env, "-o", "json"], timeout=300)
    (where / "status.json").write_text(out[-1048576:])
    try:
        doc = json.loads(out)
    except ValueError:
        return {"exit": code, "rows": 0, "converged": 0, "error": "status printed no JSON"}
    mine = [m for m in doc.get("machines") or [] if m.get("host") == node]
    done = [m for m in mine if m.get("state") == "converged"]
    return {
        "exit": code, "rows": len(mine), "converged": len(done),
        "not_converged": sorted(f"{m.get('component')}: {m.get('state')}" for m in mine if m not in done),
    }


def node_ok(status: dict) -> bool:
    return status["rows"] > 0 and status["rows"] == status["converged"]


def cmd_day(a: argparse.Namespace, rec: Record) -> int:
    t = now()
    where = rec.keep("day", t)
    day = 1 + sum(1 for e in rec.entries() if e["kind"] == "day")
    code, out = run(SSH + [a.node_ssh, "bash", "-s"], stdin=Path(a.integrity).read_bytes())
    (where / "integrity.txt").write_text(out[-65536:])
    lines = [l for l in out.splitlines() if l.startswith("integrity: ")]
    integrity = {"exit": code, "line": lines[-1] if lines else (out.strip().splitlines() or [f"exit {code}"])[-1][:300]}
    status = read_status(a.env, a.node, where)
    slots = read_sites(a.site_ssh, where)
    ok = code == 0 and node_ok(status)
    rec.add({"kind": "day", "day": day, "time": t.isoformat(), "integrity": integrity, "status": status,
             "slots": slots, "pass": ok})
    print(f"h8 day {day}: {'PASS' if ok else 'FAIL'}. {integrity['line']}; "
          f"{status['converged']} of {status['rows']} status rows of {a.node} converged; "
          f"slots read on {sum(1 for r in slots.values() if 'lsn' in r)} of {len(slots)} sites. Kept in {where}")
    return 0 if ok else 1


def cmd_slots(a: argparse.Namespace, rec: Record) -> int:
    t = now()
    where = rec.keep("slots", t)
    slots = read_sites(a.site_ssh, where)
    rec.add({"kind": "slots", "time": t.isoformat(), "slots": slots})
    bad = [h for h, r in slots.items() if "error" in r]
    print(f"h8 slots: read on {len(slots) - len(bad)} of {len(slots)} sites" + (f"; not read: {', '.join(bad)}" if bad else "")
          + f". Kept in {where}")
    return 1 if bad else 0


def cmd_reboot(a: argparse.Namespace, rec: Record) -> int:
    t0 = now()
    where = rec.keep("reboot", t0)
    deadline = time.monotonic() + a.timeout
    entry: dict = {"kind": "reboot", "rebooted": t0.isoformat(), "went_away": None, "answered": None,
                   "converged": None, "away": {}}
    if a.adb_reboot:
        code, out = run(["adb", "reboot"], timeout=60)
        if code != 0:
            raise RecordError(f"adb reboot: {out.strip()[-300:]}")
    # Wait for the node to go away, then read the slots while it is away: the
    # ones inactive then are the phone's. Then wait for it on the mesh, then
    # for its status rows.
    while time.monotonic() < deadline:
        if run(SSH + [a.node_ssh, "true"], timeout=30)[0] != 0:
            entry["went_away"] = now().isoformat()
            break
        time.sleep(a.poll)
    if entry["went_away"]:
        entry["away"] = read_sites(a.site_ssh, where)
    while entry["went_away"] and time.monotonic() < deadline:
        if run(SSH + [a.node_ssh, "true"], timeout=30)[0] == 0:
            entry["answered"] = now().isoformat()
            break
        time.sleep(a.poll)
    while entry["answered"] and time.monotonic() < deadline:
        if node_ok(read_status(a.env, a.node, where)):
            entry["converged"] = now().isoformat()
            break
        time.sleep(a.poll)
    rec.add(entry)
    if not entry["converged"]:
        what = ("never stopped answering on the mesh" if not entry["went_away"] else
                "did not answer on the mesh again" if not entry["answered"] else
                "answered, and its status rows did not converge")
        print(f"h8 reboot: FAIL. The node {what} within {a.timeout} s of {t0.isoformat()}. Kept in {where}")
        return 1
    secs = lambda k: int((dt.datetime.fromisoformat(entry[k]) - t0).total_seconds())  # noqa: E731
    print(f"h8 reboot: PASS. The node answered on the mesh {secs('answered')} s after the reboot and its status rows "
          f"converged {secs('converged')} s after it. Kept in {where}")
    return 0


def phone_slots(entries: list[dict]) -> dict[str, set[str]]:
    """Per site, the slots read inactive while the node was away in the reboot."""
    out: dict[str, set[str]] = {}
    for e in entries:
        if e["kind"] != "reboot":
            continue
        for host, r in e.get("away", {}).items():
            out.setdefault(host, set()).update(s["slot"] for s in r.get("slots", []) if not s["active"])
    return out


def cmd_summary(a: argparse.Namespace, rec: Record) -> int:
    entries = rec.entries()
    if not entries:
        raise RecordError(f"{rec.log} holds no step")
    days = [e for e in entries if e["kind"] == "day"]
    reboots = [e for e in entries if e["kind"] == "reboot"]
    print(f"h8 record {rec.log}")
    for d in days:
        s = d["status"]
        print(f"  day {d['day']} {d['time']}: {'pass' if d['pass'] else 'FAIL'}; {d['integrity']['line']}; "
              f"{s['converged']} of {s['rows']} rows converged")
    for r in reboots:
        t0 = dt.datetime.fromisoformat(r["rebooted"])
        part = lambda k: (f"{int((dt.datetime.fromisoformat(r[k]) - t0).total_seconds())} s" if r[k] else "never")  # noqa: E731
        print(f"  reboot {r['rebooted']}: answered {part('answered')}, converged {part('converged')}")

    readings: dict[str, list[dict]] = {}
    for e in entries:
        for host, r in (e.get("slots") or {}).items():
            if "lsn" in r:
                readings.setdefault(host, []).append(r)
    mine = phone_slots(entries)
    budgets = []
    for host in sorted(readings):
        rs = sorted(readings[host], key=lambda r: r["time"])
        first, last = rs[0], rs[-1]
        hours = (dt.datetime.fromisoformat(last["time"]) - dt.datetime.fromisoformat(first["time"])).total_seconds() / 3600
        cap = size_bytes(last["cap"])
        if len(rs) < 2 or hours <= 0:
            print(f"  site {host}: {len(rs)} reading; a rate needs two")
            continue
        rate = (lsn(last["lsn"]) - lsn(first["lsn"])) / hours
        slots = sorted(mine.get(host, ()))
        line = f"  site {host}: WAL {rate / 1024**2:.2f} MiB an hour over {hours:.1f} h; cap {last['cap']}"
        if slots and cap is not None and rate > 0:
            budgets.append((cap / rate, host, last["cap"], rate))
            line += f"; the phone's slots {', '.join(slots)}: off for up to {cap / rate:.1f} h"
        elif slots and cap is None:
            line += f"; the phone's slots {', '.join(slots)}: no cap, never invalidated"
        print(line)
    if budgets:
        h, host, cap, rate = min(budgets)
        print(f"  budget: {h:.1f} h ({h / 24:.1f} days), the cap {cap} over {rate / 1024**2:.2f} MiB an hour on {host}")
    elif not mine:
        print("  budget: not computed; no reboot read the phone's slots")

    why = []
    if len(days) < DAYS:
        why.append(f"{len(days)} of {DAYS} days recorded")
    failed = [str(d["day"]) for d in days if not d["pass"]]
    if failed:
        why.append(f"day {', '.join(failed)} did not pass")
    if not any(r["converged"] for r in reboots):
        why.append("no reboot that the node came back from")
    if a.person_acted != "no":
        why.append("a person acted in the reboot" if a.person_acted == "yes" else "whether a person acted in the reboot is not stated (--person-acted)")
    print("h8: met as written" if not why else f"h8: not met: {'; '.join(why)}")
    return 0 if not why else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="step", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--record", required=True, type=Path, help="the record directory, in the operator's private record")
    node = argparse.ArgumentParser(add_help=False)
    node.add_argument("--env", required=True, help="the environment, as `goatbuilder status --env` reads it")
    node.add_argument("--node", required=True, help="the node's inventory name, the host of its status rows")
    node.add_argument("--node-ssh", required=True, help="<deploy user>@<node mesh address>")
    sites = argparse.ArgumentParser(add_help=False)
    sites.add_argument("--site-ssh", action="append", default=[], help="a replicating site's management host; repeat per site")

    d = sub.add_parser("day", parents=[common, node, sites], help="the daily check")
    d.add_argument("--integrity", default=str(INTEGRITY), help=argparse.SUPPRESS)
    s = sub.add_parser("slots", parents=[common, sites], help="the slot readings alone")
    r = sub.add_parser("reboot", parents=[common, node, sites], help="the reboot's three times")
    r.add_argument("--adb-reboot", action="store_true", help="reboot the phone with `adb reboot` (the phone on the cable)")
    r.add_argument("--timeout", type=int, default=3600, help="seconds to wait in all (default 3600)")
    r.add_argument("--poll", type=float, default=10, help="seconds between tries (default 10)")
    m = sub.add_parser("summary", parents=[common], help="the week and the budget")
    m.add_argument("--person-acted", choices=["no", "yes", "unstated"], default="unstated",
                   help="whether anyone touched the phone in the reboot")
    a = p.parse_args(argv)
    if a.step == "slots" and not a.site_ssh:
        s.error("slots needs at least one --site-ssh")
    rec = Record(a.record)
    try:
        return {"day": cmd_day, "slots": cmd_slots, "reboot": cmd_reboot, "summary": cmd_summary}[a.step](a, rec)
    except (RecordError, FileExistsError) as e:
        print(f"h8: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
