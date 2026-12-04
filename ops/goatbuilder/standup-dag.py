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
  standup-dag.py --draw --site SITE --mode sequential|max-speed --graph main|detailed
                 [--from N] [--to N] [PLAN]
                           print the run's graph as plain ASCII from goat-standup.sh's
                           plan text (PLAN, else stdin), the same drawing
                           `goatbuilder standup` prints (draw in
                           crates/goatbuilder/src/standup.rs), byte for byte
"""
import re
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


# ---------------------------------------------------------------- the drawing
# A port of draw() in crates/goatbuilder/src/standup.rs, which is the record:
# the standup parity gate compares the two drawings byte for byte.

GRAPH_WIDTH = 62
TAGS = ("[internet] ", "[lan] ", "[joiner] ")


def graph_label(label, width):
    l = label.replace("—", "-").replace("–", "-").replace("∥", "||")
    return l if len(l) <= width else l[: max(width - 3, 0)] + "..."


def graph_wrap(first, rest_indent, parts, sep):
    lines, cur = [], first
    for i, p in enumerate(parts):
        piece = p if i == 0 else sep + p
        if len(cur) + len(piece) > GRAPH_WIDTH and i > 0:
            lines.append(cur.rstrip())
            cur = " " * rest_indent + sep.strip() + " " + p
        else:
            cur += piece
    lines.append(cur)
    return lines


def untagged3(label):
    for tag in TAGS:
        if label.startswith(tag):
            label = label[len(tag):]
    return label


def waves(q):
    w = [1] * len(q)
    while True:
        changed = False
        for i, (_, needs) in enumerate(q):
            for need in needs:
                for j, (jid, _) in enumerate(q):
                    if jid == need and w[i] <= w[j]:
                        w[i] = w[j] + 1
                        changed = True
        if not changed:
            return w


PHASE = re.compile(r"^=== Phase (\d+) \[[^\]]+\] (.*) ===$")
LEG_STARTS = (
    (re.compile(r'^=== Observability leg "([^"]+)" \[A ∥\] (.*) ===$'), lambda m: ("obs-" + m.group(1), m.group(2))),
    (re.compile(r"^=== Image pull \[A ∥\] (.*) ===$"), lambda m: ("pull", m.group(1))),
    (re.compile(r"^=== Relay renewal proof \[A ∥\] (.*) ===$"), lambda m: ("renewal", m.group(1))),
)
LEG_JOINS = (
    (re.compile(r'^=== join observability leg "([^"]+)" before phase (\d+) ==='), lambda m: ("obs-" + m.group(1), int(m.group(2)))),
    (re.compile(r"^=== join the image pull before phase (\d+) ==="), lambda m: ("pull", int(m.group(1)))),
    (re.compile(r"^=== join the relay renewal proof before phase (\d+) ==="), lambda m: ("renewal", int(m.group(1)))),
)


def plan_items(text, frm, to):
    """The plan's steps in order, as ("step", n, label), ("leg", name, label) and
    ("join", name, at). A phase the plan skips (its next line SKIPPED) is not a step."""
    lines = text.splitlines()
    items = []
    for i, line in enumerate(lines):
        m = PHASE.match(line)
        if m:
            nxt = next((l for l in lines[i + 1:] if l.strip()), "")
            n = int(m.group(1))
            if not nxt.strip().startswith("SKIPPED") and frm <= n <= to:
                items.append(("step", n, m.group(2)))
            continue
        for rx, f in LEG_STARTS:
            m = rx.match(line)
            if m:
                items.append(("leg",) + f(m))
        for rx, f in LEG_JOINS:
            m = rx.match(line)
            if m:
                items.append(("join",) + f(m))
    return items


def draw(items, steps, site, parallel, view):
    dag = wave_steps(steps)
    alone = [(s["label"], s["serial"]) for s in steps if s.get("serial")]

    def lookup(label):
        l = untagged3(label)
        return next((d for d in dag if l.startswith(d["label"])), None)

    def join_of(name):
        return next((at for kind, n, at in items if kind == "join" and n == name), None)

    mode = "max-speed" if parallel else "sequential"
    out = [f"graph: standup {site}, mode {mode}, {'main stages' if view == 'main' else 'detailed'}"]
    if view == "main" and not parallel:
        parts = []
        for kind, a, _ in items:
            if kind == "step" and (not parts or parts[-1] != str(a)):
                parts.append(str(a))
            elif kind == "leg":
                parts.append(a)
        out += graph_wrap(" ", 1, parts, " > ")
    elif view == "main":
        phases, after, joins = [], {}, {}
        for kind, a, b in items:
            if kind == "step":
                if phases and phases[-1][0] == a:
                    phases[-1][1].append(b)
                else:
                    phases.append((a, [b]))
            elif kind == "leg":
                at = phases[-1][0] if phases else 0
                j = join_of(a)
                join = f" (joins before {j})" if j is not None else ""
                head = f"     || {a}: "
                room = GRAPH_WIDTH - len(head) - len(join)
                after.setdefault(at, []).append(f"{head}{graph_label(b, room)}{join}")
            else:
                joins.setdefault(b, []).append(a)
        for n, labels in phases:
            w = sum(1 for l in labels if lookup(l)) if n == 12 else 0
            k = len(labels)
            count = "" if k == 1 else (f" ({k} steps, {w} in waves)" if w > 1 else f" ({k} steps)")
            join = f"  <- {', '.join(joins[n])}" if n in joins else ""
            head = f" {n:>2}  "
            room = GRAPH_WIDTH - len(head) - len(count) - len(join)
            name = labels[0]
            while name.startswith("[") and "] " in name:
                name = name.split("] ", 1)[1]
            out.append(f"{head}{graph_label(name, room)}{count}{join}")
            out += after.pop(n, [])
    else:
        segment = []

        def flush():
            if not segment:
                return
            q = [(lookup(l)["id"], lookup(l).get("needs") or []) for l in segment]
            w = waves(q)
            for wave in range(1, max(w) + 1):
                ids = [i for (i, _), x in zip(q, w) if x == wave]
                out.extend(graph_wrap(f" 12  wave {wave}: ", 12, ids, " | "))
            segment.clear()

        for kind, a, b in items:
            if kind == "step" and parallel and a == 12 and lookup(b):
                segment.append(b)
            elif kind == "step":
                flush()
                head = f" {a:>2}  "
                out.append(f"{head}{graph_label(b, GRAPH_WIDTH - len(head))}")
                l = untagged3(b)
                why = next((y for x, y in alone if l.startswith(x)), None)
                if why is not None:
                    out.append(f"      alone: {graph_label(why, GRAPH_WIDTH - 13)}")
            elif kind == "leg":
                flush()
                if parallel:
                    j = join_of(a)
                    head, join = f"     || {a}: ", (f" (joins before {j})" if j is not None else "")
                else:
                    head, join = f"     {a}: ", ""
                room = GRAPH_WIDTH - len(head) - len(join)
                out.append(f"{head}{graph_label(b, room)}{join}")
            elif parallel:
                flush()
                out.append(f"     <- {a} joins")
        flush()
    return out


def draw_main(argv):
    opts = {"--site": None, "--mode": None, "--graph": None, "--from": "1", "--to": "14"}
    rest, i = [], 0
    while i < len(argv):
        if argv[i] in opts and i + 1 < len(argv):
            opts[argv[i]] = argv[i + 1]
            i += 2
        else:
            rest.append(argv[i])
            i += 1
    if not opts["--site"] or opts["--mode"] not in ("sequential", "max-speed") or opts["--graph"] not in ("main", "detailed"):
        print("standup-dag: --draw needs --site SITE, --mode sequential|max-speed and --graph main|detailed", file=sys.stderr)
        return 2
    text = Path(rest[0]).read_text() if rest else sys.stdin.read()
    items = plan_items(text, int(opts["--from"]), int(opts["--to"]))
    for line in draw(items, load(), opts["--site"], opts["--mode"] == "max-speed", opts["--graph"]):
        print(line)
    return 0


def main(argv):
    if "--draw" in argv:
        return draw_main([a for a in argv if a != "--draw"])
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
