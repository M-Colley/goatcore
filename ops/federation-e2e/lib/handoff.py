#!/usr/bin/env python3
"""The two-driver hand-off object (docs/design/federation-two-drivers.md, "The hand-off object").

    handoff.py next REPORT           the stop's hand-off from a goatbuilder -o json report:
                                     prints {"run_on", "phase", "command", "commit", "carry",
                                     "result", "import", "then"} or {"run_on": null} when there is
                                     none; an edge hand-off names the checkout's commit and its
                                     command carries --expect-commit <commit>
    handoff.py wayback REPORT        the edge run's way-back object: prints {"result_path",
                                     "result_sha256", "confirm_code", "import", "then"}; refuses a
                                     confirm code that is not the first 32 hex digits of the
                                     result's sha256 in groups of four
    handoff.py fill ARGV_JSON --result PATH [--code CODE]
                                     the argv with the whole-element tokens {result} and {code}
                                     replaced; refuses a token inside an element
    handoff.py text-holds TEXT ARGV_JSON
                                     the person's text holds the argv, quoted for a POSIX shell
    handoff.py stop-text REPORT      the report's own "handoff" row names each argv of its hand-off
                                     object (command, import, then), each as a whole line, quoted
                                     as goatbuilder quotes it
    handoff.py journal STATUS --edge N,N,...
                                     `federate status -o json` of one peering: every phase 1 to 14
                                     passed at its latest line, and each phase N has an imported
                                     edge result with its sha256 that the file still holds
    handoff.py run-line ARGV_JSON    a goatbuilder argv from a hand-off object as one line for the
                                     shell, with the operator's --yes after goatbuilder (run with
                                     no terminal, a mutation refuses without it: GB-008)
    handoff.py at14 STATUS           the same status shows the peering at phase 14 with its
                                     evidence: phase 14 passed, no hand-off waiting, and an
                                     acceptance that passed with nothing failed, blocked or
                                     skipped, on the agreement in the working folder
    handoff.py stopped STATUS N      the same status shows the peering stopped for a person at
                                     phase N (5: the packages exchanged by hand; 10: review and
                                     admission): phase N stopped, every phase before it passed
                                     (an earlier by-hand stop may read 'stopped'), and no
                                     hand-off waiting

The confirm code is read from the edge run's own report and nothing else: never from the
result file, the controller, or anything carried with the file.
"""
import json
import re
import shlex
import sys

TOKENS = ("{result}", "{code}")
# The phases that stop for a person and hand nothing off: 5 (the packages exchanged by hand)
# and 10 (review and admission).
BY_HAND = (5, 10)


def die(msg):
    print(f"handoff.py: {msg}", file=sys.stderr)
    sys.exit(2)


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as e:
        die(f"{path}: not a JSON report ({e})")


def find_handoff(doc):
    """The `handoff` member, at the report's top level or under `report`."""
    if isinstance(doc, dict):
        if isinstance(doc.get("handoff"), dict):
            return doc["handoff"]
        for v in doc.values():
            h = find_handoff(v) if isinstance(v, (dict, list)) else None
            if h:
                return h
    if isinstance(doc, list):
        for v in doc:
            h = find_handoff(v)
            if h:
                return h
    return None


def argv(v, what, allow_null=False):
    if v is None and allow_null:
        return None
    if not isinstance(v, list) or not v or not all(isinstance(x, str) for x in v):
        die(f"{what} is not an argv (a non-empty list of strings): {v!r}")
    return v


def code_of(sha256):
    # goatbuilder writes sha256:<hex>, as in its journal and carry entries; bare hex is read too.
    h = sha256.lower().removeprefix("sha256:")
    if not re.fullmatch(r"[0-9a-f]{64}", h):
        die(f"result_sha256 is not a sha256: {sha256!r}")
    d = h[:32]
    return " ".join(d[i:i + 4] for i in range(0, 32, 4))


def norm_code(c):
    return re.sub(r"[^0-9a-f]", "", c.lower())


def cmd_next(path):
    h = find_handoff(load(path))
    if not h:
        print(json.dumps({"run_on": None}))
        return
    run_on = h.get("run_on")
    if run_on not in ("edge", "controller"):
        die(f"run_on is {run_on!r}, not edge or controller")
    out = {"run_on": run_on, "phase": h.get("phase"),
           "command": argv(h.get("command"), "command", allow_null=True), "commit": h.get("commit"),
           "carry": h.get("carry") or [], "result": h.get("result"),
           "import": argv(h.get("import"), "import"), "then": argv(h.get("then"), "then")}
    for c in out["carry"]:
        if not (isinstance(c, dict) and isinstance(c.get("file"), str) and c.get("in") in ("checkout", "work")
                and re.fullmatch(r"[0-9a-f]{64}", str(c.get("sha256", "")))):
            die(f"a carry entry is not {{file, in: checkout|work, sha256}}: {c!r}")
    if run_on == "edge" and out["command"] is not None:
        # The edge runs against the controller's checkout at one commit, and refuses another.
        if not isinstance(out["commit"], str) or not out["commit"]:
            die("an edge hand-off names no commit for the checkout it runs against")
        cmd = out["command"]
        if not any(cmd[i] == "--expect-commit" and cmd[i + 1] == out["commit"] for i in range(len(cmd) - 1)):
            die(f"the edge command does not carry --expect-commit {out['commit']}")
    print(json.dumps(out))


def cmd_wayback(path):
    h = find_handoff(load(path))
    if not h:
        die(f"{path}: no hand-off object (the edge run printed no way back)")
    if h.get("run_on") != "controller":
        die(f"the way-back object's run_on is {h.get('run_on')!r}, not controller")
    if h.get("command") is not None:
        die("the way-back object names a command to run on the edge; it must be null")
    sha, code, rp = h.get("result_sha256"), h.get("confirm_code"), h.get("result_path")
    if not isinstance(rp, str) or not rp:
        die("the way-back object names no result_path")
    if not isinstance(code, str) or norm_code(code) != norm_code(code_of(str(sha))):
        die(f"confirm_code {code!r} is not the first 32 hex digits of result_sha256 {sha!r}")
    print(json.dumps({"result_path": rp, "result_sha256": sha.lower().removeprefix("sha256:"), "confirm_code": code,
                      "import": argv(h.get("import"), "import"), "then": argv(h.get("then"), "then")}))


def cmd_fill(a, result, code):
    a = argv(json.loads(a), "argv")
    out = []
    for x in a:
        for t in TOKENS:
            if t in x and x != t:
                die(f"the token {t} is inside the element {x!r}; tokens stand for whole elements")
        if x == "{result}":
            x = result
        elif x == "{code}":
            if code is None:
                die("the argv needs {code} and none was given")
            x = code
        out.append(x)
    print(json.dumps(out))


def cmd_text_holds(text_path, a):
    a = argv(json.loads(a), "argv")
    with open(text_path, encoding="utf-8", errors="replace") as fh:
        text = re.sub(r"\x1b\[[0-9;]*m", "", fh.read())
    line = shlex.join(a)
    if line not in text:
        die(f"the person's text does not hold the command: {line}")
    print(line)


SAFE = re.compile(r"[A-Za-z0-9\-_./=:@%+,]+")


def shell_line(a):
    """An argv as one line for a POSIX shell, as goatbuilder writes it (handoff::shell_line):
    a word of only safe characters as it is, any other in single quotes."""
    return " ".join(x if x and SAFE.fullmatch(x) else "'" + x.replace("'", "'\\''") + "'" for x in a)


def cmd_stop_text(path):
    doc = load(path)
    h = find_handoff(doc)
    if not h:
        die(f"{path}: no hand-off object")
    rows = [c.get("detail") or "" for c in (doc.get("checks") or []) if isinstance(c, dict) and c.get("name") == "handoff"]
    if not rows:
        die(f"{path}: no handoff row: the person reads no text for this stop")
    have = {l.strip() for t in rows for l in t.splitlines()}
    named = []
    for member in ("command", "import", "then"):
        a = argv(h.get(member), member, allow_null=True)
        if a is None:
            continue
        line = shell_line(a)
        if line not in have:
            die(f"{member}: the stop's text has no line `{line}`")
        named.append(member)
    print("the stop's text names " + ", ".join(named))


def one_peering(path):
    d = load(path)
    ps = d.get("peerings") if isinstance(d, dict) else None
    if not isinstance(ps, list) or len(ps) != 1 or not isinstance(ps[0], dict):
        die(f"{path}: not the status of exactly one peering")
    return ps[0]


def latest(p):
    last = {}
    for x in p.get("phases") or []:
        if isinstance(x, dict) and isinstance(x.get("phase"), int):
            last[x["phase"]] = x
    return last


def cmd_journal(path, edge):
    p = one_peering(path)
    last = latest(p)
    bad = [n for n in range(1, 15) if (last.get(n) or {}).get("outcome") != "passed"]
    if bad:
        die("phases not passed at their latest line: " + ", ".join(f"{n} ({(last.get(n) or {}).get('outcome', 'none')})" for n in bad))
    imp = {}
    for i in p.get("imported") or []:
        if isinstance(i, dict) and isinstance(i.get("phase"), int):
            imp[i["phase"]] = i
    for n in edge:
        i = imp.get(n)
        if not i:
            die(f"phase {n}: no edge result imported")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", str(i.get("sha256", ""))):
            die(f"phase {n}: the import names no sha256: {i.get('sha256')!r}")
        if i.get("file_now") != "as imported":
            die(f"phase {n}: {i.get('file')} is not as imported: {i.get('file_now')!r}")
    print("phases 1 to 14 passed; imported: " + ", ".join(f"{n} {imp[n]['sha256']}" for n in edge))


def cmd_at14(path):
    p = one_peering(path)
    x = latest(p).get(14)
    if not x or x.get("outcome") != "passed":
        die(f"phase 14 is not passed: {x!r}")
    if p.get("handoff"):
        die(f"a hand-off is still waiting: {json.dumps(p['handoff'])[:300]}")
    a = p.get("acceptance")
    if not isinstance(a, dict):
        die("the status shows no acceptance")
    c = a.get("counts") or {}
    if a.get("verdict") != "PASS" or any(c.get(k, 0) for k in ("FAIL", "BLOCKED", "SKIP")) or not c.get("PASS"):
        die(f"the acceptance did not pass whole: verdict {a.get('verdict')!r}, counts {c}")
    if a.get("agreement") != "current":
        die(f"the acceptance is on another agreement: {a.get('agreement')!r}")
    print(f"phase 14 passed at {x.get('at')}; acceptance PASS {c} at {a.get('path')}")


def cmd_stopped(path, n):
    p = one_peering(path)
    last = latest(p)
    x = last.get(n)
    if not x or x.get("outcome") != "stopped":
        die(f"phase {n} is not stopped for a person: {x!r}")
    # An earlier by-hand stop (5 or 10) stays 'stopped' at its latest line once the run carries
    # on past it: goatbuilder records no pass for the operator's step.
    bad = [k for k in range(1, n) if (last.get(k) or {}).get("outcome") != "passed"
           and not (k in BY_HAND and (last.get(k) or {}).get("outcome") == "stopped")]
    if bad:
        die(f"phase {n} stopped, but phases before it did not pass: " + ", ".join(f"{k} ({(last.get(k) or {}).get('outcome', 'none')})" for k in bad))
    if p.get("handoff"):
        die(f"a hand-off is waiting at the phase-{n} stop: {json.dumps(p['handoff'])[:300]}")
    print(f"stopped for a person at phase {n}; phases 1 to {n - 1} passed")


def cmd_run_line(a):
    a = argv(json.loads(a), "argv")
    if a[0] != "goatbuilder":
        die(f"not a goatbuilder argv: {a[0]!r}")
    print(shlex.join([a[0]] + ([] if "--yes" in a[1:] else ["--yes"]) + a[1:]))


def main(av):
    if len(av) >= 2 and av[0] == "next":
        cmd_next(av[1])
        return
    if len(av) >= 2 and av[0] == "wayback":
        cmd_wayback(av[1])
        return
    if len(av) >= 4 and av[0] == "fill" and av[2] == "--result":
        code = av[5] if len(av) >= 6 and av[4] == "--code" else None
        cmd_fill(av[1], av[3], code)
        return
    if len(av) == 3 and av[0] == "text-holds":
        cmd_text_holds(av[1], av[2])
        return
    if len(av) == 2 and av[0] == "stop-text":
        cmd_stop_text(av[1])
        return
    if len(av) == 4 and av[0] == "journal" and av[2] == "--edge":
        try:
            edge = [int(n) for n in av[3].split(",")]
        except ValueError:
            die(f"--edge is not a list of phases: {av[3]!r}")
        cmd_journal(av[1], edge)
        return
    if len(av) == 2 and av[0] == "run-line":
        cmd_run_line(av[1])
        return
    if len(av) == 3 and av[0] == "stopped" and av[2].isdigit():
        cmd_stopped(av[1], int(av[2]))
        return
    if len(av) == 2 and av[0] == "at14":
        cmd_at14(av[1])
        return
    die(__doc__.strip().splitlines()[0] + "; see the module text for the forms")


if __name__ == "__main__":
    main(sys.argv[1:])
