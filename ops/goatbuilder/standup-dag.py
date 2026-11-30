#!/usr/bin/env python3
"""standup-dag.py — ops/goatbuilder/standup-dag.yaml for the scripts avenue.

  standup-dag.py --shell   print bash 3.2 array assignments goat-standup.sh evals,
                           for phase 12's wave steps (phase 12, no leg, not serial):
                           DAG_N, DAG_LABEL[i], DAG_ID[i], DAG_NEEDS[i] (space-separated)
  standup-dag.py --check [FILE]
                           validate the graph (FILE, else the repository's): unique ids, needs name known ids, no
                           cycle, every node a phase (1 to 14) and a why, a leg's join
                           after its phase, a serial pin with its reason, writes tokens
                           of the declared kinds, and phase 12's wave steps needing
                           only phase 12's wave steps
"""
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("standup-dag: needs PyYAML (pip3 install pyyaml)")

DAG = Path(__file__).resolve().parent / "standup-dag.yaml"


LEGS = {"pull", "obs-host", "obs-stack", "relay"}
WRITES = ("apt:", "compose:", "db:", "netbird:", "file:")


def load(path=DAG):
    doc = yaml.safe_load(Path(path).read_text()) or {}
    return doc.get("steps") or []


def verb_of(path):
    """The verb a graph file is for: standup (the default) or join-node."""
    return (yaml.safe_load(Path(path).read_text()) or {}).get("verb", "standup")


def wave_steps(steps):
    """Phase 12's steps that run in waves: not a leg, not pinned serial."""
    return [s for s in steps if s.get("phase") == 12 and not s.get("leg") and not s.get("serial")]


def check(steps, waves=True):
    ids = [s["id"] for s in steps]
    errs = []
    if len(ids) != len(set(ids)):
        errs.append("duplicate step ids")
    known = set(ids)
    for s in steps:
        for n in s.get("needs") or []:
            if n not in known:
                errs.append(f"{s['id']} needs unknown step {n}")
        if not s.get("why"):
            errs.append(f"{s['id']} has no why: every edge cites the dependency it encodes")
        ph = s.get("phase")
        if not isinstance(ph, int) or not 1 <= ph <= 15:
            errs.append(f"{s['id']} has no phase from 1 to 15 (standup has 14, join-node 15)")
        leg = s.get("leg")
        if leg is not None:
            if leg not in LEGS:
                errs.append(f"{s['id']} names leg {leg!r}, not one of {sorted(LEGS)}")
            j = s.get("joins_before")
            if not isinstance(j, int) or not isinstance(ph, int) or j <= ph:
                errs.append(f"{s['id']} is a leg with no joins_before after its phase")
        if "serial" in s and not str(s.get("serial") or "").strip():
            errs.append(f"{s['id']} is pinned serial with no reason")
        for w in s.get("writes") or []:
            if not str(w).startswith(WRITES) or str(w).endswith(":"):
                errs.append(f"{s['id']} writes {w!r}, not a token of the kinds {', '.join(WRITES)}")
    wave = {s["id"] for s in wave_steps(steps)} if waves else set()
    for s in (wave_steps(steps) if waves else []):
        for n in s.get("needs") or []:
            if n in known and n not in wave:
                errs.append(f"{s['id']} is a phase-12 wave step and needs {n}, which is not one")
    # cycle check by repeated removal of steps whose needs are all removed
    left = {s["id"]: set(s.get("needs") or []) for s in steps}
    while left:
        ready = [k for k, v in left.items() if not (v & set(left))]
        if not ready:
            errs.append(f"cycle among: {', '.join(sorted(left))}")
            break
        for k in ready:
            del left[k]
    return errs


def q(s):
    return "'" + str(s).replace("'", "'\\''") + "'"


def main(argv):
    if "--check" in argv:
        rest = argv[argv.index("--check") + 1:]
        path = rest[0] if rest else DAG
        steps = load(path)
        errs = check(steps, waves=verb_of(path) == "standup")
        for e in errs:
            print(f"standup-dag: {e}", file=sys.stderr)
        print(f"standup-dag: {'ok' if not errs else 'FAIL'} ({len(steps)} steps)")
        return 1 if errs else 0
    if "--shell" in argv:
        steps = wave_steps(load())
        print(f"DAG_N={len(steps)}")
        for i, s in enumerate(steps):
            print(f"DAG_LABEL[{i}]={q(s['label'])}; DAG_ID[{i}]={q(s['id'])}; DAG_NEEDS[{i}]={q(' '.join(s.get('needs') or []))}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
