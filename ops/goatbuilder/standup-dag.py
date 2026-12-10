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
                 [--from N] [--to N] [--charset auto|unicode|ascii] [PLAN]
                           print the run's graph from goat-standup.sh's
                           plan text (PLAN, else stdin), the same drawing
                           `goatbuilder standup` prints (draw in
                           crates/goatbuilder/src/standup.rs), byte for byte
"""
import os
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


def phases(path=DAG):
    """Each phase's name in the drawing: the graph file's `phases:` map."""
    doc = yaml.safe_load(Path(path).read_text()) or {}
    return {int(k): str(v) for k, v in (doc.get("phases") or {}).items()}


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
# A port of crates/goatbuilder/src/rungraph.rs and of draw() in
# crates/goatbuilder/src/standup.rs, which are the record: the standup parity
# gate compares the two drawings byte for byte, and
# tests/test_standup_dag_draw.py holds this port to the same golden files as
# the Rust test (crates/goatbuilder/tests/fixtures/run-graph/small-*).

WIDTH = 100
TAGS = ("[internet] ", "[lan] ", "[joiner] ")
UNICODE = dict(node="\u25cf", lane="\u2502", tee="\u251c", across="\u2500", fork_end="\u256e",
               fork_mid="\u252c", join_end="\u256f", join_mid="\u2534", cross="\u253c")
ASCII = dict(node="*", lane="|", tee="|", across="-", fork_end=".", fork_mid=".", join_end="'",
             join_mid="'", cross="+")


def auto_charset(env):
    """--graph-charset auto: ASCII under NO_COLOR, TERM=dumb, or a locale
    (LC_ALL, else LC_CTYPE, else LANG) that does not name UTF-8."""
    if env.get("NO_COLOR") or env.get("TERM") == "dumb":
        return "ascii"
    loc = next((env[k] for k in ("LC_ALL", "LC_CTYPE", "LANG") if env.get(k)), "").lower()
    return "unicode" if ("utf-8" in loc or "utf8" in loc) else "ascii"


def text_for(s, cs):
    if cs != "ascii":
        return s
    for a, b in (("\u2014", "-"), ("\u2013", "-"), ("\u2225", "||"), ("\u2026", "..."), ("\u2192", "->"), ("\u00b7", "-")):
        s = s.replace(a, b)
    return s


def wrap(text, first, rest):
    out, left, room = [], text, first
    while len(left) > room:
        lead = len(left) - len(left.lstrip(" "))
        at = next((i for i in range(min(room, len(left) - 1), lead - 1, -1) if left[i] == " "), None)
        if at is None or at <= lead:
            at = next((i for i in range(room + 1, len(left)) if left[i] == " "), None)
            if at is None:
                break
        out.append(left[:at].rstrip())
        left = left[at:].lstrip()
        room = rest
    out.append(left)
    return out


def hang(text):
    return max(len(text) - len(text.lstrip(" ")), 4) + 2


def short_name(label):
    l = label
    while l.startswith("[") and "] " in l:
        l = l.split("] ", 1)[1]
    cuts = [l.find(p) for p in (" (", "; ", ": ", " \u2014 ", " \u2013 ", " - ")]
    cuts = [c for c in cuts if c > 0]
    return l[: min(cuts)] if cuts else l


def count(k, waves):
    if k == 1:
        return ""
    return f" ({k} steps, {waves} in waves)" if waves > 1 else f" ({k} steps)"


def _open(lanes, leg):
    for j, l in enumerate(lanes):
        if l is None:
            lanes[j] = leg
            return j
    lanes.append(leg)
    return len(lanes) - 1


def _close(lanes, legs):
    for j, l in enumerate(lanes):
        if l in legs:
            lanes[j] = None
    while lanes and lanes[-1] is None:
        lanes.pop()


def render(title, rows, cs):
    """rows: ("node", text) ("head", text) ("note", text) ("fork", leg, text)
    ("join", [legs], text) ("wave", head, [steps]) -- rungraph::Row."""
    g = ASCII if cs == "ascii" else UNICODE
    base = max([len(r[2]) for r in rows if r[0] == "wave"] + [1])
    lanes, most = [], 0
    for r in rows:
        if r[0] == "fork":
            _open(lanes, r[1])
        elif r[0] == "join":
            _close(lanes, r[1])
        most = max(most, len(lanes))
    cols = 2 * (base + most) - 1
    text_col = cols + 2
    lanes = []

    def lane_col(j):
        return 2 * (base + j)

    def pas(spine):
        c = [" "] * cols
        if spine:
            c[0] = g["lane"]
        for j, l in enumerate(lanes):
            if l is not None:
                c[lane_col(j)] = g["lane"]
        return c

    def line(cells, text):
        s = "".join(cells)
        if text:
            s = s.ljust(text_col) + text
        return s.rstrip()

    def lay(t):
        lines = []
        for piece in t.split("\n"):
            h = hang(piece)
            parts = wrap(piece, max(WIDTH - text_col, 20), max(WIDTH - text_col - h, 20))
            lines.append(parts[0])
            lines += [" " * h + p for p in parts[1:]]
        return lines

    out = [text_for(title, cs)]
    for i, r in enumerate(rows):
        last = i + 1 == len(rows)
        kind = r[0]
        if kind == "wave" and len(r[2]) <= 1:
            kind, r = "node", ("node", f"{r[1]} {r[2][0].strip() if r[2] else ''}")
        if kind == "node":
            c = pas(True)
            c[0] = g["node"]
            text, more = r[1], None
        elif kind in ("head", "note"):
            c, text = pas(i > 0), r[1]
        elif kind == "fork":
            c = pas(True)
            at = lane_col(_open(lanes, r[1]))
            c[0] = g["tee"]
            for x in range(1, at):
                c[x] = g["cross"] if c[x] == g["lane"] else g["across"]
            c[at] = g["node"]
            text = r[2]
        elif kind == "join":
            joining = [lane_col(j) for j, l in enumerate(lanes) if l in r[1]]
            c = pas(True)
            if joining:
                end = max(joining)
                c[0] = g["tee"]
                for x in range(1, end):
                    c[x] = g["join_mid"] if x in joining else (g["cross"] if c[x] == g["lane"] else g["across"])
                c[end] = g["join_end"]
            _close(lanes, r[1])
            text = r[2]
        else:
            n = len(r[2])
            end = 2 * (n - 1)
            fork = pas(True)
            fork[0] = g["tee"]
            join = list(fork)
            for x in range(1, end):
                fork[x] = g["fork_mid"] if x % 2 == 0 else g["across"]
                join[x] = g["join_mid"] if x % 2 == 0 else g["across"]
            fork[end], join[end] = g["fork_end"], g["join_end"]
            parts = lay(text_for(r[1], cs))
            out.append(line(fork, parts[0]))
            opened = pas(True)
            for k in range(n):
                opened[2 * k] = g["lane"]
            out += [line(opened, p) for p in parts[1:]]
            for k, step in enumerate(r[2]):
                c = list(opened)
                c[2 * k] = g["node"]
                parts = lay(text_for(step, cs))
                out.append(line(c, parts[0]))
                out += [line(opened, p) for p in parts[1:]]
            out.append(line(join, ""))
            continue
        more = pas(not last) if kind in ("node", "join") else pas(True)
        parts = lay(text_for(text, cs))
        out.append(line(c, parts[0]))
        out += [line(more, p) for p in parts[1:]]
    return out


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
    ("join", name, at). A phase the plan skips (its next line SKIPPED) is not a
    step: it is ("skip", n, label), which the drawing never shows but which ends
    a block of phase-12 steps, as it does in the run (draw's run_order)."""
    lines = text.splitlines()
    items = []
    for i, line in enumerate(lines):
        m = PHASE.match(line)
        if m:
            nxt = next((l for l in lines[i + 1:] if l.strip()), "")
            n = int(m.group(1))
            if nxt.strip().startswith("SKIPPED"):
                items.append(("skip", n, m.group(2)))
            elif frm <= n <= to:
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


def draw(items, steps, site, parallel, view, names=None, cs="unicode"):
    dag = wave_steps(steps)
    alone = [(s["label"], s["serial"]) for s in steps if s.get("serial")]
    names = names or {}

    def lookup(label):
        l = untagged3(label)
        return next((d for d in dag if l.startswith(d["label"])), None)

    def waved(n, label):
        return parallel and n == 12 and lookup(label) is not None

    # The order a max-speed run executes (standup.rs run_order): it queues
    # phase 12's wave steps and runs the queue when the next event is not a
    # phase-12 step; a serial step runs where it stands, before the queue.
    if parallel:
        ordered, queued = [], []
        for it in items:
            if it[0] == "step" and it[1] == 12:
                (queued if waved(12, it[2]) else ordered).append(it)
            else:
                ordered.extend(queued)
                queued.clear()
                ordered.append(it)
        items = ordered + queued
    items = [it for it in items if it[0] != "skip"]

    def head(n, first):
        labels = [b for kind, a, b in items if kind == "step" and a == n]
        w = sum(1 for l in labels if waved(n, l)) if parallel else 0
        return f"{n:>2}  {names.get(n) or short_name(first)}{count(len(labels), w)}"

    def leg(rows, name, label):
        text = f"    {name}: {short_name(label) if view == 'main' else label}"
        rows.append(("fork", name, text) if parallel else ("node", text))

    def join(rows, name, at):
        if not parallel:
            return
        if rows and rows[-1][0] == "join" and rows[-1][2].endswith(f" before {at}"):
            legs = rows[-1][1] + [name]
            rows[-1] = ("join", legs, f"    {', '.join(legs)} join before {at}")
            return
        rows.append(("join", [name], f"    {name} joins before {at}"))

    mode = "max-speed" if parallel else "sequential"
    rows, last = [], None
    if view == "main":
        for kind, a, b in items:
            if kind == "step":
                if last != a:
                    last = a
                    rows.append(("node", head(a, b)))
            elif kind == "leg":
                leg(rows, a, b)
            else:
                join(rows, a, b)
    else:
        segment = []

        def flush():
            if not segment:
                return
            q = [(lookup(l)["id"], lookup(l).get("needs") or []) for l in segment]
            w = waves(q)
            top = max(w)
            for wave in range(1, top + 1):
                ids = [i for (i, _), x in zip(q, w) if x == wave]
                rows.append(("wave", f"    wave {wave} of {top}:", [f"      {i}" for i in ids]))
            segment.clear()

        for kind, a, b in items:
            if kind == "step" and last != a:
                flush()
                last = a
                rows.append(("head", head(a, b)))
            if kind == "step" and waved(a, b):
                segment.append(b)
            elif kind == "step":
                flush()
                rows.append(("node", f"    {b}"))
                l = untagged3(b)
                why = next((y for x, y in alone if l.startswith(x)), None)
                if why is not None:
                    rows.append(("note", f"      alone: {why}"))
            elif kind == "leg":
                flush()
                leg(rows, a, b)
            else:
                flush()
                join(rows, a, b)
        flush()
    return render(f"graph: standup {site}, mode {mode}, {'main stages' if view == 'main' else 'detailed'}", rows, cs)


def draw_main(argv):
    opts = {"--site": None, "--mode": None, "--graph": None, "--from": "1", "--to": "14", "--charset": "auto"}
    rest, i = [], 0
    while i < len(argv):
        if argv[i] in opts and i + 1 < len(argv):
            opts[argv[i]] = argv[i + 1]
            i += 2
        else:
            rest.append(argv[i])
            i += 1
    if not opts["--site"] or opts["--mode"] not in ("sequential", "max-speed") or opts["--graph"] not in ("main", "detailed") or opts["--charset"] not in ("auto", "unicode", "ascii"):
        print("standup-dag: --draw needs --site SITE, --mode sequential|max-speed and --graph main|detailed (and --charset auto|unicode|ascii)", file=sys.stderr)
        return 2
    cs = auto_charset(os.environ) if opts["--charset"] == "auto" else opts["--charset"]
    text = Path(rest[0]).read_text() if rest else sys.stdin.read()
    items = plan_items(text, int(opts["--from"]), int(opts["--to"]))
    out = "\n".join(draw(items, load(), opts["--site"], opts["--mode"] == "max-speed", opts["--graph"], phases(), cs)) + "\n"
    sys.stdout.buffer.write(out.encode("utf-8"))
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
        for k, v in ((yaml.safe_load(Path(path).read_text()) or {}).get("phases") or {}).items():
            if not isinstance(k, int) or not 0 <= k <= 15 or not str(v or "").strip():
                errs.append(f"phases: {k!r} must be a phase number with a name")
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
