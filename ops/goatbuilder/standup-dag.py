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
                           only phase 12's wave steps, and no two wave steps
                           writing the same thing able to run together
"""
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("standup-dag: needs PyYAML (pip3 install pyyaml)")

DAG = Path(__file__).resolve().parent / "standup-dag.yaml"


LEGS = {"pull", "obs-host", "obs-stack", "relay", "renewal"}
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


def wave_levels(steps):
    """Each wave step's wave: one more than the latest wave step it needs."""
    ws = {s["id"]: [n for n in (s.get("needs") or [])] for s in wave_steps(steps)}
    level = {}

    def w(i, seen=()):
        if i not in level:
            if i in seen:
                return 0
            level[i] = 1 + max((w(n, seen + (i,)) for n in ws[i] if n in ws), default=0)
        return level[i]

    for i in ws:
        w(i)
    return level


def check(steps, waves=True, first=1):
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
        if not isinstance(ph, int) or not first <= ph <= 15:
            errs.append(f"{s['id']} has no phase from {first} to 15 (standup has 1 to 14, join-node 0 to 15)")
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
    # Two wave steps that write the same thing must never run together: one of
    # them needs the other, directly or through other steps.
    if waves:
        ws = wave_steps(steps)
        needs = {s["id"]: set(s.get("needs") or []) for s in ws}

        def reaches(a, b, seen=None):
            seen = seen or set()
            for n in needs.get(a, ()):
                if n == b or (n not in seen and reaches(n, b, seen | {n})):
                    return True
            return False

        for i, a in enumerate(ws):
            for b in ws[i + 1:]:
                shared = set(a.get("writes") or []) & set(b.get("writes") or [])
                if shared and not reaches(a["id"], b["id"]) and not reaches(b["id"], a["id"]):
                    errs.append(f"{a['id']} and {b['id']} both write {', '.join(sorted(shared))} and could run in one wave: one must need the other")
    # A wave step that restarts a service runs alone in its wave: a step beside
    # it would call the service while it restarts.
    if waves:
        level = wave_levels(steps)
        for s in wave_steps(steps):
            if s.get("restarts"):
                beside = sorted(o for o, w in level.items() if w == level[s["id"]] and o != s["id"])
                if beside:
                    errs.append(f"{s['id']} restarts {', '.join(s['restarts'])} and shares wave {level[s['id']]} with {', '.join(beside)}: it must run alone")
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
        verb = verb_of(path)
        errs = check(steps, waves=verb == "standup", first=0 if verb == "join-node" else 1)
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
