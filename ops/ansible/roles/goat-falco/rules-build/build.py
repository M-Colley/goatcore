#!/usr/bin/env python3
"""Convert the vendored upstream rules into Falco rule templates, as source
material for goat's rule pack. No host loads these outputs: the role loads
goat's pack only (templates/goat-rules.yaml.j2).

  python3 build.py           write the outputs
  python3 build.py --check   exit 1 if an output differs from what the sources give

Inputs (this directory and the role's files/; sources.yaml pins each one):
  ../files/upstream/falco_rules.yaml   Falco's own rules, verbatim (Apache-2.0)
  sigma/<category>/*.yml               SigmaHQ Linux rules, verbatim (DRL 1.1)

Outputs (Jinja templates that take the role's goat_falco_output_fields):
  out/goat-upstream-overlay.yaml.j2   tags every upstream rule goat +
      detect-only and appends goat-edr's output fields to its output
  out/goat-sigma-rules.yaml.j2        the Sigma rules that map to Falco
  sigma/unmapped.yaml                          every Sigma rule that does not, and why

A Sigma rule maps when its log source is one Falco sees as a system call
(process_creation, file_event, network_connection on Linux), every field it
names has a Falco field below, and it uses only the modifiers and condition
forms below. Sigma matches text without regard to case, so every text
comparison is Falco's iglob. Each Sigma rule keeps its author, id and source
link in its description and its author in every alert it writes (DRL 1.1).
"""
import argparse
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROLE = HERE.parent
UPSTREAM = ROLE / "files/upstream/falco_rules.yaml"
SIGMA = HERE / "sigma"
OVERLAY = HERE / "out/goat-upstream-overlay.yaml.j2"
SIGMA_OUT = HERE / "out/goat-sigma-rules.yaml.j2"
UNMAPPED = SIGMA / "unmapped.yaml"
SIGMA_REPO = "https://github.com/SigmaHQ/sigma/blob/{commit}/rules/linux/{path}"
DRL = "https://github.com/SigmaHQ/Detection-Rule-License"

# The system-call events each mapped Sigma category is about.
CATEGORIES = {
    "process_creation": "sigma_spawned_process",
    "file_event": "sigma_file_created",
    "network_connection": "sigma_inet_connection",
}
MACROS = [
    ("sigma_spawned_process", "evt.type in (execve, execveat) and evt.dir=< and evt.arg.res=0"),
    ("sigma_file_created",
     "((evt.type in (open, openat, openat2) and evt.is_open_create=true) or evt.type=creat)"
     " and evt.dir=< and fd.typechar=f"),
    ("sigma_inet_connection",
     "evt.type in (connect, accept, accept4) and evt.dir=< and fd.l4proto in (tcp, udp)"),
]
# Sigma field -> (Falco field, kind). kind: text (iglob), number, ip, initiated.
# A text field may name two Falco fields; a value then matches either.
FIELDS = {
    "process_creation": {
        "Image": ("proc.exepath", "text"),
        "CommandLine": ("proc.exeline", "text"),
        "ParentImage": ("proc.pexepath", "text"),
        # Sigma's ParentCommandLine starts with the parent's argv[0]. Falco's
        # proc.pcmdline starts with the parent's name (no path, at most 15
        # characters) and proc.pexe holds its argv[0], so a value matches
        # either: "/bin/java" finds a Java parent through proc.pexe, a
        # script's path finds its interpreter through proc.pcmdline. A single
        # value that spans argv[0]'s path and the arguments matches neither.
        "ParentCommandLine": (("proc.pcmdline", "proc.pexe"), "text"),
        "User": ("user.name", "text"),
        "CurrentDirectory": ("proc.cwd", "text"),
        "ProcessId": ("proc.pid", "number"),
        "ParentProcessId": ("proc.ppid", "number"),
    },
    "file_event": {
        "TargetFilename": ("fd.name", "text"),
        "Image": ("proc.exepath", "text"),
        "User": ("user.name", "text"),
    },
    "network_connection": {
        "Image": ("proc.exepath", "text"),
        "User": ("user.name", "text"),
        # Server and client, not remote and local: Falco calls an end remote
        # when its address is on none of the interfaces Falco sees, so a
        # Falco in its own network namespace swaps them. Sigma's destination
        # is the server either way (the target of a connect, the local end
        # of an accept), its source the client.
        "DestinationIp": ("fd.sip", "ip"),
        "DestinationPort": ("fd.sport", "number"),
        "SourceIp": ("fd.cip", "ip"),
        "SourcePort": ("fd.cport", "number"),
        "Initiated": (None, "initiated"),
    },
}
LEVELS = {"informational": "INFORMATIONAL", "low": "NOTICE", "medium": "WARNING",
          "high": "ERROR", "critical": "CRITICAL"}
TEXT_MODIFIERS = {"contains", "startswith", "endswith"}
JINJA = re.compile(r"\{[{%#]|[}%#]\}")


class Unmapped(Exception):
    """The rule does not map; the message says why."""


def quote(s):
    return '"' + s.replace('"', '\\"') + '"'


def glob_of(value, modifier):
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise Unmapped(f"value {value!r} is not text")
    v = str(value)
    if "\\" in v:
        raise Unmapped(f"value {v!r} holds a backslash, which Sigma and Falco's glob escape differently")
    v = v.replace("[", "[[]")
    if modifier == "contains":
        v = f"*{v}*"
    elif modifier == "startswith":
        v = f"{v}*"
    elif modifier == "endswith":
        v = f"*{v}"
    return v


def item_condition(category, key, values):
    """One detection item (field with modifiers, one value or a list) as Falco."""
    name, *mods = key.split("|")
    if name not in FIELDS[category]:
        raise Unmapped(f"field {name} has no Falco field for {category}")
    falco, kind = FIELDS[category][name]
    match_all = "all" in mods
    mods = [m for m in mods if m != "all"]
    if not isinstance(values, list):
        values = [values]
    if not values:
        raise Unmapped(f"{key} has no values")
    if any(v is None for v in values):
        raise Unmapped(f"{key} matches an empty value")
    if mods == ["exists"]:
        first = falco[0] if isinstance(falco, tuple) else falco
        return f"{first} exists" if values[0] is True else f"not {first} exists"
    parts = []
    if kind == "text":
        if len(mods) > 1 or (mods and mods[0] not in TEXT_MODIFIERS):
            raise Unmapped(f"modifier {'|'.join(mods)} on {name}")
        fields = falco if isinstance(falco, tuple) else (falco,)
        for v in values:
            g = quote(glob_of(v, mods[0] if mods else None))
            either = [f"{f} iglob {g}" for f in fields]
            parts.append(either[0] if len(either) == 1 else "(" + " or ".join(either) + ")")
    elif kind == "number":
        if mods:
            raise Unmapped(f"modifier {'|'.join(mods)} on {name}")
        for v in values:
            if not str(v).isdigit():
                raise Unmapped(f"{name} value {v!r} is not a number")
        if not match_all and len(values) > 1:
            return f"{falco} in ({', '.join(str(v) for v in values)})"
        parts = [f"{falco}={v}" for v in values]
    elif kind == "ip":
        if mods == ["cidr"]:
            net = falco.replace("ip", "net")
            parts = [f"{net}={v}" for v in values]
        elif not mods:
            parts = [f"{falco}={v}" for v in values]
        else:
            raise Unmapped(f"modifier {'|'.join(mods)} on {name}")
    elif kind == "initiated":
        if mods or len(values) != 1 or str(values[0]).lower() not in ("true", "false"):
            raise Unmapped(f"Initiated {values!r}")
        return "evt.type=connect" if str(values[0]).lower() == "true" else "evt.type in (accept, accept4)"
    if len(parts) == 1:
        return parts[0]
    return "(" + (" and " if match_all else " or ").join(parts) + ")"


def selection_condition(category, sel):
    if isinstance(sel, dict):
        if not sel:
            raise Unmapped("an empty selection")
        parts = [item_condition(category, k, v) for k, v in sel.items()]
        return parts[0] if len(parts) == 1 else "(" + " and ".join(parts) + ")"
    if isinstance(sel, list) and sel and all(isinstance(m, dict) for m in sel):
        parts = [selection_condition(category, m) for m in sel]
        return parts[0] if len(parts) == 1 else "(" + " or ".join(parts) + ")"
    raise Unmapped("a keyword selection (free text, no field)")


TOKEN = re.compile(r"\s*(\(|\)|[A-Za-z0-9_*]+)")


def parse_condition(text, names, conds):
    """Sigma's condition grammar (and, or, not, parentheses, 1 of / all of X*,
    them) as Falco; aggregations and near are not mapped."""
    if "|" in text or " near " in text:
        raise Unmapped("an aggregation in the condition")
    toks, pos = [], 0
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            if text[pos:].strip() == "":
                break
            raise Unmapped(f"condition {text!r}")
        toks.append(m.group(1))
        pos = m.end()
    toks.append(None)
    i = 0

    def peek():
        return toks[i]

    def take():
        nonlocal i
        t = toks[i]
        i += 1
        return t

    def group(pattern):
        if pattern == "them":
            sel = [n for n in names if not n.startswith("_")]
        else:
            rx = re.compile("^" + re.escape(pattern).replace(r"\*", ".*") + "$")
            sel = [n for n in names if rx.match(n)]
        if not sel:
            raise Unmapped(f"condition names {pattern}, which no selection matches")
        return sel

    def primary():
        t = take()
        if t == "(":
            e = expr()
            if take() != ")":
                raise Unmapped(f"condition {text!r}")
            return f"({e})"
        if t == "not":
            return f"not {primary()}"
        if t in ("1", "all") and peek() == "of":
            take()
            sel = group(take())
            parts = [conds[n] for n in sel]
            if len(parts) == 1:
                return parts[0]
            return "(" + (" or " if t == "1" else " and ").join(parts) + ")"
        if t in names:
            return conds[t]
        raise Unmapped(f"condition {text!r}")

    def conj():
        e = primary()
        while peek() == "and":
            take()
            e = f"{e} and {primary()}"
        return e

    def expr():
        e = conj()
        while peek() == "or":
            take()
            e = f"({e} or {conj()})"
        return e

    out = expr()
    if peek() is not None:
        raise Unmapped(f"condition {text!r}")
    return out


def convert(rule, category):
    """A Sigma rule as a Falco rule dict, or Unmapped."""
    det = dict(rule["detection"])
    cond = det.pop("condition")
    if isinstance(cond, list):
        if len(cond) != 1:
            raise Unmapped("more than one condition")
        cond = cond[0]
    det.pop("timeframe", None)
    conds = {n: selection_condition(category, s) for n, s in det.items()}
    condition = f"{CATEGORIES[category]} and ({parse_condition(cond, list(det), conds)})"
    if JINJA.search(condition):
        raise Unmapped("a condition value holds template markup")
    return condition


def author_of(rule):
    a = rule.get("author")
    return " ".join(str(a).split()) if a else "unknown"


def text_ok(*strings):
    for s in strings:
        if JINJA.search(s) or "%" in s:
            raise Unmapped("its title or description holds template or output markup")


def build(sources):
    commit = sources["sigma"]["commit"]
    rules, unmapped, names = [], [], set()
    for path in sorted(SIGMA.rglob("*.yml")):
        if path.name == "unmapped.yaml":
            continue
        rel = path.relative_to(SIGMA).as_posix()
        rule = yaml.safe_load(path.read_text())
        category = rule.get("logsource", {}).get("category")
        entry = {"path": rel, "id": rule["id"], "title": rule["title"]}
        try:
            if rule.get("logsource", {}).get("product") != "linux" or category not in CATEGORIES:
                ls = rule.get("logsource", {})
                raise Unmapped(f"log source {ls.get('service') or ls.get('category') or 'builtin'} "
                               "is a log, not a system call Falco sees")
            if rule.get("status") in ("deprecated", "unsupported"):
                raise Unmapped(f"status {rule['status']}")
            condition = convert(rule, category)
            title = " ".join(rule["title"].split())
            desc = " ".join(str(rule.get("description", "")).split())
            author = author_of(rule)
            text_ok(title, desc, author)
            name = f"sigma {title}"
            if name in names:
                name = f"sigma {title} ({rule['id'][:8]})"
            names.add(name)
            url = SIGMA_REPO.format(commit=commit, path=rel)
            rules.append({
                "name": name, "id": rule["id"], "author": author, "condition": condition,
                "desc": f"{desc} Sigma rule {rule['id']} by {author} ({url}), "
                        f"under the Detection Rule License 1.1 ({DRL}).",
                "priority": LEVELS.get(rule.get("level"), "WARNING"),
                "tags": [str(t) for t in rule.get("tags", [])],
                "status": rule.get("status", "experimental"),
            })
        except Unmapped as e:
            entry["reason"] = str(e)
            unmapped.append(entry)
    return rules, unmapped


def dq(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def sigma_template(rules, sources):
    s = sources["sigma"]
    out = [
        "# Source material for goat-falco's rule pack; no host loads this file.",
        "# Generated by rules-build/build.py from SigmaHQ's Linux rules",
        f"# ({s['repo']} {s['tag']}, commit {s['commit']}); edit the build, not this file.",
        "# Each rule keeps its Sigma author, id and source in its description and its",
        "# author in every alert, as the Detection Rule License 1.1 asks. Every rule is",
        "# tagged {{ goat_falco_rules_mode }} and names the fields goat-edr's Falco adapter reads.",
        "{% set out = goat_falco_output_fields | map('regex_replace', '^(.*)$', '\\\\1=%\\\\1') | join(' ') %}",
        "",
    ]
    for name, cond in MACROS:
        out += [f"- macro: {name}", f"  condition: {cond}", ""]
    for r in rules:
        tags = ", ".join(["goat", "{{ goat_falco_rules_mode }}", "sigma", f"sigma-{r['status']}"] + r["tags"])
        out += [
            f"- rule: {dq(r['name'])}",
            f"  desc: {dq(r['desc'])}",
            f"  condition: {dq(r['condition'])}",
            f"  output: {dq(r['name'] + ' (sigma ' + r['id'] + ', author: ' + r['author'] + ')')[:-1]} {{{{ out }}}}\"",
            f"  priority: {r['priority']}",
            f"  tags: [{tags}]",
            "",
        ]
    return "\n".join(out)


def overlay_template(sources):
    u = sources["falco_rules"]
    names = [i["rule"] for i in yaml.safe_load(UPSTREAM.read_text()) if isinstance(i, dict) and "rule" in i]
    out = [
        "# Source material for goat-falco's rule pack; no host loads this file.",
        "# Generated by rules-build/build.py from files/upstream/falco_rules.yaml",
        f"# ({u['repo']} {u['tag']}, commit {u['commit']}); edit the build, not this file.",
        "# An overlay on Falco's own rules: it tags each one goat and",
        "# {{ goat_falco_rules_mode }}, and its output also names the fields goat-edr's",
        "# Falco adapter reads.",
        "{% set out = goat_falco_output_fields | map('regex_replace', '^(.*)$', '\\\\1=%\\\\1') | join(' ') %}",
        "",
    ]
    for n in names:
        out += [
            f"- rule: {dq(n)}",
            "  output: \" {{ out }}\"",
            "  tags: [goat, {{ goat_falco_rules_mode }}, falco-upstream]",
            "  override:",
            "    output: append",
            "    tags: append",
            "",
        ]
    return "\n".join(out)


def unmapped_yaml(unmapped, sources):
    head = ("# Generated by build.py: every vendored SigmaHQ Linux rule that does not map to a\n"
            f"# Falco rule, and why ({sources['sigma']['tag']}).\n")
    return head + yaml.safe_dump(unmapped, sort_keys=False, allow_unicode=True, width=200)


def outputs():
    sources = yaml.safe_load((HERE / "sources.yaml").read_text())
    rules, unmapped = build(sources)
    return {
        SIGMA_OUT: sigma_template(rules, sources),
        OVERLAY: overlay_template(sources),
        UNMAPPED: unmapped_yaml(unmapped, sources),
    }, rules, unmapped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    files, rules, unmapped = outputs()
    stale = [p for p, text in files.items() if not p.exists() or p.read_text() != text]
    if args.check:
        for p in stale:
            print(f"{p.relative_to(ROLE)} is not what rules-build/build.py writes; run it", file=sys.stderr)
        return 1 if stale else 0
    for p, text in files.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    print(f"{len(rules)} Sigma rules mapped, {len(unmapped)} listed in sigma/unmapped.yaml")
    return 0


if __name__ == "__main__":
    sys.exit(main())
