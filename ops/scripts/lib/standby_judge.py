#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Judge the hosts of a group that have no ledger row for a component whose state
its primary carries to a streaming standby by physical replication
(fleet-pins `replicated_standby: true`, GB-373).

Such a host counts as converged only when, read live, its postgres-a is in
recovery and streaming from a host of the same group whose own ledger row names
the pinned digest with action=deploy. A promoted standby is not in recovery and
needs a row of its own. goatbuilder judges the same way, in the same words
(crates/goatbuilder/src/standby.rs).

    standby_judge.py --ledger L --group G --digest sha256:... --standbys "h1 h2" \
        --rows <ledger tails file> --probe <probe output file>

Prints one line per standby host: "ok<TAB>host<TAB>words" or "no<TAB>host<TAB>words".
"""
import argparse
import json
import re
import sys

# The live read, run on every host of the group (ansible -m shell, become): its
# replication state as postgres-a reports it, and the host's own addresses.
PROBE = (
    "echo GBSTANDBY $(docker exec postgres-a psql -U postgres -tAc "
    "\"SELECT pg_is_in_recovery()::text || ' ' || coalesce((SELECT status || ' ' || "
    "coalesce(sender_host, '-') FROM pg_stat_wal_receiver LIMIT 1), 'none -')\" "
    "2>/dev/null || echo unread - -) ADDRS $(hostname -I 2>/dev/null)"
)


def host_of(line):
    return line.split()[0] if line.split() else ""


def converged_hosts(rows, digest):
    """Hosts whose newest row deployed the pin: its own `ref` names the digest
    (a `prior_ref` naming it is a move away from it) and action=deploy."""
    out = set()
    for line in rows.splitlines():
        if not line.strip() or digest not in line:
            continue
        try:
            row = json.loads(line[line.index("{"):line.rindex("}") + 1])
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("action") == "deploy" and str(row.get("ref") or "").endswith("@" + digest):
            out.add(host_of(line))
    return out


def probes(text):
    """host -> (state words, sender, addresses), or None where the read failed."""
    out = {}
    for line in text.splitlines():
        host = host_of(line)
        if not host:
            continue
        m = re.search(r"GBSTANDBY (\S+) (\S+) (\S+) ADDRS ?(.*)$", line)
        if not m or "| FAILED" in line or "| UNREACHABLE" in line or m.group(1) == "unread":
            out[host] = None
            continue
        out[host] = (m.group(1), m.group(2), m.group(3), m.group(4).split())
    return out


def judge(ledger, group, digest, standbys, rows, probe_text):
    conv = converged_hosts(rows, digest)
    read = probes(probe_text)
    lines = []
    for h in standbys:
        p = read.get(h)
        if p is None:
            lines.append(("no", h, "NOT converged — no %s ledger row here, and whether postgres-a is a streaming standby could not be read" % ledger))
            continue
        recovery, status, sender, _ = p
        if recovery != "true" or status != "streaming":
            lines.append(("no", h, "NOT converged — no %s ledger row here, and postgres-a is not a streaming standby (read live: %s %s %s)" % (ledger, recovery, status, sender)))
            continue
        primary = next(iter(sorted(o for o, q in read.items() if o != h and q is not None and sender in q[3])), None)
        if primary is None:
            lines.append(("no", h, "NOT converged — no %s ledger row here; postgres-a streams from %s, which is no host of %s" % (ledger, sender, group)))
        elif primary not in conv:
            lines.append(("no", h, "NOT converged — no %s ledger row here; postgres-a streams from %s (%s), which is not converged on %s" % (ledger, primary, sender, digest)))
        else:
            lines.append(("ok", h, "converged through its primary %s — no %s ledger row here; postgres-a is a streaming standby of %s (read live)" % (primary, ledger, sender)))
    return lines


def main(argv):
    a = argparse.ArgumentParser()
    a.add_argument("--print-probe", action="store_true")
    a.add_argument("--ledger")
    a.add_argument("--group")
    a.add_argument("--digest")
    a.add_argument("--standbys", default="")
    a.add_argument("--rows")
    a.add_argument("--probe")
    args = a.parse_args(argv)
    if args.print_probe:
        print(PROBE)
        return 0
    with open(args.rows, encoding="utf-8") as f:
        rows = f.read()
    with open(args.probe, encoding="utf-8") as f:
        probe_text = f.read()
    for verdict, host, words in judge(args.ledger, args.group, args.digest, args.standbys.split(), rows, probe_text):
        print("%s\t%s\t%s" % (verdict, host, words))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
