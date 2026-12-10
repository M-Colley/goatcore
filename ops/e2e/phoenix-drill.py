#!/usr/bin/env python3
"""The phoenix drill's plan (docs/design/phoenix-drill.md; ADR 1237 D7, ADR 1319).

The drill severs a joiner site of a two-site goatnet, extracts it at the hub,
burns it down, joins it again, combs its extract with `goatbuilder import`,
restores it and checks that the sites agree. This tool is its first part: it
reads the drill file and the goatbuilder it would run, and writes the drill's
record with each of the design's twelve steps marked runnable or blocked, and
what blocks it. It touches no host and runs no step: the record is a report.

    phoenix-drill.py plan --drill FILE --record DIR [--goatbuilder PATH]

Exit 0 when the record is written (whether or not every step is runnable), 2
when the drill file is not usable or on a usage error. DIR/phoenix-drill.json
holds the goatcore commit, the goatbuilder that was read, and the steps.

The drill file (--drill, YAML):

    goatnet: zagros                   # the environment goatbuilder is run for
    mode: hygiene                     # the rebuild's kind, ADR 1319: hygiene or eviction
                                      # (goatbuilder extract --mode)
    hub:  {site: zagros, node: zagros}  # the hub: its site id and Spock node name
    site: {site: beta, node: beta}      # the joiner the drill severs and rebuilds
    approvers:                        # exactly two, on goatnet_rebuild_approvers:
      - {handle: alice, key: PATH}    #   A signs the extract (step 5), and its
      - {handle: bob, key: PATH}      #   approval of P2 must be refused (step 9);
                                      #   B's is accepted. key: the FIDO2 SSH key
                                      #   `goatbuilder extract --key` takes (not read)

A step is runnable when every piece it needs is present: a goatbuilder
subcommand, or one of its flags, read from `goatbuilder <command> --help`; or a
file in this tree. The pieces are named in STEPS below, with the design's wording
for what the step does."""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
NODE_RE = re.compile(r"[a-z][a-z0-9_]*")
SITE_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
HANDLE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]*")

# What each step of docs/design/phoenix-drill.md §3 needs. A need is
# ("command", name) for a goatbuilder subcommand, ("flag", name, flag) for one of
# its flags, or ("file", path) for a file in this tree.
STEPS = [
    ("preflight", "the goatnet is two sites, the hub is named, two approvers, the stores replicate",
     [("file", "ops/e2e/sever-drill.py")]),
    ("plant", "P1 to P4, P6 and M1 made at the site, each read at the hub",
     [("file", "ops/e2e/partition-drill.py")]),
    ("sever", "a sever_site directive for the site, applied at the hub",
     [("file", "ops/e2e/sever-drill.py"), ("file", "ops/postgres/spock/hub-authority/netbird.sql")]),
    ("site-extract", "P5 made after the sever; the site's own extract taken (--at-site)",
     [("command", "extract"), ("flag", "extract", "--mode"), ("flag", "extract", "--at-site")]),
    ("hub-extract", "goatbuilder extract at the hub, signed by approver A",
     [("command", "extract"), ("flag", "extract", "--mode"), ("flag", "extract", "--signer")]),
    ("hold", "goatbuilder import --hold; P6 offboarded at the hub during the hold",
     [("command", "import"), ("flag", "import", "--hold")]),
    ("burn-down", "teardown refuses; the site's VMs and disks are deleted",
     [("command", "teardown"), ("file", "ops/e2e/vm/founder.sh")]),
    ("join", "fresh VMs, goatbuilder join-node for the site",
     [("command", "join-node")]),
    ("comb", "goatbuilder import with the extract and the site's own as evidence; A's approval refused, B's accepted",
     [("command", "import"), ("flag", "import", "--extract"), ("flag", "import", "--evidence")]),
    ("restore", "a restore_site directive for the site, applied at both sites",
     [("file", "ops/postgres/spock/hub-authority/netbird.sql")]),
    ("agree", "both sites read the planted elements as designed; the validation record verifies",
     [("command", "import")]),
    ("teardown", "the drill's own approver keys and synthetic administrator removed",
     [("file", "ops/e2e/vm/seed-platform-admin.py")]),
]


class DrillFileError(Exception):
    pass


def load_drill(path):
    """The drill file, checked whole before anything else is read."""
    try:
        doc = yaml.safe_load(Path(path).read_text()) or {}
    except (OSError, yaml.YAMLError) as e:
        raise DrillFileError(f"{path}: {e}")
    if not isinstance(doc, dict):
        raise DrillFileError(f"{path} is not a mapping")
    missing = [k for k in ("goatnet", "mode", "hub", "site", "approvers") if doc.get(k) in (None, "", [], {})]
    for side in ("hub", "site"):
        if isinstance(doc.get(side), dict):
            missing += [f"{side}.{k}" for k in ("site", "node") if not doc[side].get(k)]
    if missing:
        raise DrillFileError(f"{path} lacks {', '.join(missing)}")
    bad = []
    if not SITE_RE.fullmatch(str(doc["goatnet"])):
        bad.append(f"goatnet {doc['goatnet']!r} is not a goatnet name")
    if doc["mode"] not in ("hygiene", "eviction"):
        bad.append(f"mode {doc['mode']!r} is not hygiene or eviction (ADR 1319)")
    for side in ("hub", "site"):
        s = doc[side]
        if not isinstance(s, dict):
            bad.append(f"{side} must be a mapping of site and node")
            continue
        if not SITE_RE.fullmatch(str(s["site"])):
            bad.append(f"{side}.site {s['site']!r} is not a site id")
        if not NODE_RE.fullmatch(str(s["node"])):
            bad.append(f"{side}.node {s['node']!r} is not a Spock node name (lower-case letters, digits, _)")
    if not bad and doc["hub"]["node"] == doc["site"]["node"]:
        bad.append(f"hub.node and site.node are both {doc['hub']['node']}: the drill rebuilds a joiner, not the hub")
    ap = doc["approvers"]
    if not isinstance(ap, list) or len(ap) != 2 or not all(isinstance(x, dict) for x in ap):
        bad.append("approvers must be a list of exactly two, A and B, each {handle, key}")
    else:
        for i, x in zip("AB", ap):
            if not HANDLE_RE.fullmatch(str(x.get("handle") or "")):
                bad.append(f"approver {i}'s handle {x.get('handle')!r} is not a handle")
            if not x.get("key"):
                bad.append(f"approver {i} has no key")
        if not bad and ap[0]["handle"] == ap[1]["handle"]:
            bad.append(f"both approvers are {ap[0]['handle']}: step 9 needs an approver other than the extract's signer")
    if bad:
        raise DrillFileError(f"{path}: " + "; ".join(bad))
    return doc


def git_commit():
    return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip() or None


def help_text(goatbuilder, *words):
    """goatbuilder's help for a command, or None when it cannot be read."""
    try:
        p = subprocess.run([goatbuilder, *words, "--help"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout if p.returncode == 0 else None


def commands(top):
    """The subcommand names clap lists under 'Commands:' in goatbuilder --help."""
    names, inside = set(), False
    for line in top.splitlines():
        if line.strip() == "Commands:":
            inside = True
            continue
        if inside:
            if not line.startswith("  "):
                break
            m = re.match(r"\s+([a-z][a-z0-9-]*)\b", line)
            if m:
                names.add(m.group(1))
    return names


def plan(drill, goatbuilder):
    top = help_text(goatbuilder)
    have = commands(top) if top else set()
    helps = {}

    def present(need):
        kind = need[0]
        if kind == "file":
            return (ROOT / need[1]).is_file()
        if kind == "command":
            return need[1] in have
        cmd, flag = need[1], need[2]
        if cmd not in have:
            return False
        if cmd not in helps:
            helps[cmd] = help_text(goatbuilder, cmd) or ""
        # The flag whole: --hold is not --hold-group.
        return re.search(rf"(^|[\s,]){re.escape(flag)}(?=[\s=,]|$)", helps[cmd], re.M) is not None

    def name(need):
        return {"file": lambda: need[1], "command": lambda: f"goatbuilder {need[1]}",
                "flag": lambda: f"goatbuilder {need[1]} {need[2]}"}[need[0]]()

    steps = []
    for step, does, needs in STEPS:
        missing = [name(n) for n in needs if not present(n)]
        steps.append({"step": step, "does": does, "needs": [name(n) for n in needs],
                      "result": "blocked" if missing else "runnable", **({"missing": missing} if missing else {})})
    return {"goatbuilder": {"path": goatbuilder, "read": top is not None, "commands": sorted(have)}, "steps": steps}


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="write the drill's record, each step runnable or blocked; touches no host")
    p.add_argument("--drill", required=True, help="the drill file")
    p.add_argument("--record", required=True, help="directory for phoenix-drill.json")
    p.add_argument("--goatbuilder", default="goatbuilder", help="the goatbuilder the drill would run (default: on PATH)")
    a = ap.parse_args(argv)
    try:
        drill = load_drill(a.drill)
    except DrillFileError as e:
        print(f"phoenix-drill: the drill file is not usable: {e}", file=sys.stderr)
        return 2
    out = plan(drill, a.goatbuilder)
    rec = {"goatcore": git_commit(), "goatnet": drill["goatnet"], "mode": drill["mode"], "hub": drill["hub"]["node"],
           "site": drill["site"]["node"], "approvers": [x["handle"] for x in drill["approvers"]], **out}
    d = Path(a.record)
    d.mkdir(parents=True, exist_ok=True)
    (d / "phoenix-drill.json").write_text(json.dumps(rec, indent=2) + "\n")
    blocked = [s for s in out["steps"] if s["result"] == "blocked"]
    for s in out["steps"]:
        print(f"{s['result']:9} {s['step']:13} {'; '.join(s.get('missing', []))}")
    if not out["goatbuilder"]["read"]:
        print(f"phoenix-drill: could not read {a.goatbuilder} --help; every goatbuilder step is blocked", file=sys.stderr)
    print(f"phoenix-drill: {len(out['steps']) - len(blocked)} of {len(out['steps'])} steps runnable "
          f"(record {d / 'phoenix-drill.json'})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
