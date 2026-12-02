#!/usr/bin/env python3
"""Check the phase catalog (ops/phases/catalog.yaml), and that the documents'
phase tables are the ones rendered from it.

  * every entry has a verb, a phase, and the fields `explain` answers from
    (what, why, changes, verify, runs, by_hand, read), each non-empty;
  * no verb has a phase twice, and every `read` path exists;
  * no line of the catalog is longer than 120 characters. A long value is a
    YAML folded scalar (`key: >-`) with a line per sentence or list item, so
    two changes to one long value touch different lines instead of rewriting
    the same one; `--write` wraps a long line so, and checks the wrapped
    catalog parses to the same values;
  * each generated table in a document, between
        <!-- BEGIN generated: phase-catalog <verb> <table> -->
        <!-- END generated: phase-catalog <verb> <table> -->
    equals what this script renders from the catalog.

usage: check-phase-catalog.py [--repo DIR] [--write | --self-test]

--write rewrites every generated table from the catalog, and wraps the
catalog's long lines. The catalog is the one place the text is edited; a
table edited by hand fails this check.
--self-test proves the check refuses a hand-edited table, a missing field and
a missing `read` path on a copy, then runs the check on the repository.
"""
import argparse
import os
import re
import sys

import yaml

CATALOG = "ops/phases/catalog.yaml"
SCHEMA = "goat-phases/v1"
REQUIRED = ("what", "why", "changes", "verify", "runs", "by_hand", "read")

# The documents carrying generated tables. A table is named by its marker.
DOCUMENTS = (
    "docs/operations/sovereign-federation-runbook.md",
    "docs/operations/goatnet-standup.md",
    "docs/reference/goatbuilder/10-sites.md",
)

BEGIN = re.compile(r"^<!-- BEGIN generated: phase-catalog (\S+) (\S+) -->$")
END = "<!-- END generated: phase-catalog {verb} {table} -->"


def cell(text):
    """One table cell: a single line, with any pipe escaped."""
    return " ".join(str(text).split()).replace("|", "\\|")


# A line of the catalog longer than this is wrapped (see wrap_catalog).
MAX_LINE = 120
# A long value breaks after a sentence or a list item: punctuation, then a space.
BREAK = re.compile(r"(?<=[.;:,]) (?=\S)")
FIELD = re.compile(r"^(  )([a-z_]+): (.+)$")


def long_lines(text):
    """(line number, length) of every line longer than MAX_LINE."""
    return [(n, len(l)) for n, l in enumerate(text.split("\n"), 1) if len(l) > MAX_LINE]


def fold(key, value, indent="  "):
    """`key: >-` and the value's lines: a line per sentence or list item, and
    any piece still too long broken at a single space. A folded scalar joins
    its lines with one space, so the value parses back unchanged."""
    width = MAX_LINE - len(indent) - 2
    out = [f"{indent}{key}: >-"]
    for piece in BREAK.split(value):
        line = ""
        for word in piece.split(" "):
            if line and len(line) + 1 + len(word) > width:
                out.append(f"{indent}  {line}")
                line = word
            else:
                line = f"{line} {word}" if line else word
        out.append(f"{indent}  {line}")
    return out


def wrap_catalog(text):
    """The catalog with every long one-line field folded. A value that cannot
    fold without changing (leading, trailing or doubled spaces, a tab, a line
    break) is left as it is, and the length check names it."""
    out = []
    for line in text.split("\n"):
        m = FIELD.match(line)
        if len(line) > MAX_LINE and m:
            value = yaml.safe_load(f"{m.group(2)}: {m.group(3)}")[m.group(2)]
            if isinstance(value, str) and value == value.strip() and "  " not in value and not re.search(r"[\t\n]", value):
                out.extend(fold(m.group(2), value, m.group(1)))
                continue
        out.append(line)
    new = "\n".join(out)
    if yaml.safe_load(new) != yaml.safe_load(text):
        raise ValueError("wrapping changed a parsed value; nothing written")
    return new


def kind_cell(kind):
    # A stop for a person is in bold, as the runbook has always shown it.
    return f"**{kind}**" if kind == "CONFIRM" else kind


def order(e):
    """Numbered phases in order, then the named steps in the catalog's order."""
    return (0, e["phase"]) if isinstance(e["phase"], int) else (1, 0)


def rows(entries, verb, stage=None):
    out = [e for e in entries if e["verb"] == verb and (stage is None or e.get("stage") == stage)]
    return sorted(out, key=order)


def run_rows(entries, verb):
    """The numbered phases, then the named steps that run beside them. A join
    is where the run waits for a step, not a step of its own: it has no row."""
    return [e for e in rows(entries, verb) if not str(e["phase"]).startswith("join-")]


# Each table: its header, and how one entry becomes one row.
TABLES = {
    "plan": (
        "| # | Kind | Phase | Worked when |\n|---|---|---|---|",
        lambda es, v: [
            f"| {e['phase']} | {kind_cell(e['kind'])} | {cell(e['title'])} | {cell(e['verify'])} |"
            for e in rows(es, v, "plan")
        ],
    ),
    "deploy": (
        "| # | Phase | What `deploy` does | Worked when |\n|---|---|---|---|",
        lambda es, v: [
            f"| {e['phase']} | {cell(e['title'])} | {cell(e['what'])} | {cell(e['verify'])} |"
            for e in rows(es, v, "deploy")
        ],
    ),
    # A verb's whole run: each numbered phase, then each step that runs beside them.
    "run": (
        "| # | Kind | Phase | What it does | Worked when |\n|---|---|---|---|---|",
        lambda es, v: [
            f"| {e['phase']} | {kind_cell(e['kind'])} | {cell(e['title'])} | {cell(e['what'])} | {cell(e['verify'])} |"
            for e in run_rows(es, v)
        ],
    ),
    # One line a phase, for a chapter that lists a verb's phases.
    "summary": (
        "| Phase | Kind | What it does |\n|---|---|---|",
        lambda es, v: [
            f"| {e['phase']} | {kind_cell(e['kind'])} | {cell(e['title'])} |"
            for e in run_rows(es, v)
        ],
    ),
    "failures": (
        "| Phase | It failed because | What to do |\n|---|---|---|",
        lambda es, v: [
            f"| {e['phase']} | {cell(e['failed_because'])} | {cell(e['then'])} |"
            for e in rows(es, v)
        ],
    ),
}


def render(entries, verb, table):
    """The lines between the markers: the table, with a blank line on each side
    so that Markdown never reads a marker as part of the table."""
    header, body = TABLES[table]
    return "\n".join(["", header, *body(entries, verb), ""])


def load(repo, write=False):
    path = os.path.join(repo, CATALOG)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if write:
        new = wrap_catalog(text)
        if new != text:
            with open(path, "w", encoding="utf-8") as f:
                f.write(new)
            print(f"check-phase-catalog: wrapped the long lines of {CATALOG}")
            text = new
    doc = yaml.safe_load(text)
    problems = [f"{CATALOG}:{n}: the line is {k} characters, over {MAX_LINE}; run python3 ops/ci/check-phase-catalog.py --write"
                for n, k in long_lines(text)]
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return [], [f"{CATALOG}: schema is not {SCHEMA}"]
    entries = doc.get("phases") or []
    seen = set()
    for i, e in enumerate(entries):
        where = f"{CATALOG}: entry {i + 1}"
        if not isinstance(e, dict) or not e.get("verb") or e.get("phase") in (None, ""):
            problems.append(f"{where}: needs a verb and a phase")
            continue
        key = (e["verb"], str(e["phase"]))
        where = f"{CATALOG}: {e['verb']} phase {e['phase']}"
        if key in seen:
            problems.append(f"{where}: appears twice")
        seen.add(key)
        for f in REQUIRED:
            if not str(e.get(f) or "").strip():
                problems.append(f"{where}: no `{f}`")
        read = str(e.get("read") or "").split("#")[0].strip()
        if read and not os.path.exists(os.path.join(repo, read)):
            problems.append(f"{where}: its `read` {read} does not exist")
    return entries, problems


def tables_in(text):
    """Every generated table: (verb, table, start line, end line), 0-based, markers included."""
    lines = text.split("\n")
    found = []
    i = 0
    while i < len(lines):
        m = BEGIN.match(lines[i])
        if m:
            verb, table = m.group(1), m.group(2)
            end = END.format(verb=verb, table=table)
            j = next((k for k in range(i + 1, len(lines)) if lines[k] == end), None)
            if j is None:
                raise ValueError(f"no `{end}` after line {i + 1}")
            found.append((verb, table, i, j))
            i = j
        i += 1
    return found


def self_test(repo):
    """Each refusal on a temporary copy of the catalog and the documents."""
    import shutil
    import subprocess
    import tempfile

    def copy(tmp):
        for rel in (CATALOG, *DOCUMENTS):
            os.makedirs(os.path.join(tmp, os.path.dirname(rel)), exist_ok=True)
            shutil.copy(os.path.join(repo, rel), os.path.join(tmp, rel))
        with open(os.path.join(repo, CATALOG)) as f:
            entries = yaml.safe_load(f)["phases"]
        for e in entries:
            rel = str(e.get("read") or "").split("#")[0]
            if rel and not os.path.exists(os.path.join(tmp, rel)):
                os.makedirs(os.path.join(tmp, os.path.dirname(rel)), exist_ok=True)
                shutil.copy(os.path.join(repo, rel), os.path.join(tmp, rel))

    def run(tmp):
        return subprocess.run([sys.executable, os.path.abspath(__file__), "--repo", tmp],
                              capture_output=True, text=True)

    def edit(tmp, rel, old, new):
        path = os.path.join(tmp, rel)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        assert old in text, (rel, old)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace(old, new, 1))

    cases = [
        ("a table edited by hand", DOCUMENTS[0], "| 4 | T | `lint` |", "| 4 | T | `lint`, edited |", "is not the one rendered"),
        ("an entry with no `why`", CATALOG, "  why: ", "  why_not: ", "no `why`"),
        ("a `read` path that does not exist", CATALOG, "read: docs/operations/sovereign-federation-runbook.md", "read: docs/operations/no-such-runbook.md", "does not exist"),
        ("a line over 120 characters", CATALOG, "  why: ", "  why: " + "x" * 121 + " ", "over 120"),
    ]
    # --write folds a long line and every value parses back unchanged.
    long_value = "First sentence, with a list: a, b, c. " + " ".join(["word"] * 60) + "."
    text = f"schema: x\nphases:\n- verb: v\n  what: '{long_value}'\n  id: y\n"
    wrapped = wrap_catalog(text)
    if long_lines(wrapped) or yaml.safe_load(wrapped) != yaml.safe_load(text) or "  what: >-" not in wrapped:
        print("self-test: --write does not fold a long value unchanged", file=sys.stderr)
        failed_fold = 1
    else:
        print("self-test: a long value folds to the same string: ok")
        failed_fold = 0
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        copy(tmp)
        r = run(tmp)
        if r.returncode != 0:
            print(f"self-test: the unedited copy fails: {r.stderr}", file=sys.stderr)
            failed += 1
    for name, rel, old, new, want in cases:
        with tempfile.TemporaryDirectory() as tmp:
            copy(tmp)
            edit(tmp, rel, old, new)
            r = run(tmp)
            ok = r.returncode != 0 and want in r.stderr
            print(f"self-test: {name}: {'refused' if ok else 'NOT REFUSED'}")
            failed += 0 if ok else 1
    return failed + failed_fold


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")))
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test and self_test(a.repo):
        return 1
    entries, problems = load(a.repo, a.write)
    for doc in DOCUMENTS:
        path = os.path.join(a.repo, doc)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        try:
            found = tables_in(text)
        except ValueError as e:
            problems.append(f"{doc}: {e}")
            continue
        if not found:
            problems.append(f"{doc}: has no generated phase table (BEGIN generated: phase-catalog <verb> <table>)")
            continue
        lines = text.split("\n")
        for verb, table, i, j in reversed(found):
            if table not in TABLES:
                problems.append(f"{doc}: line {i + 1}: no table named {table}")
                continue
            want = render(entries, verb, table).split("\n")
            if not rows(entries, verb):
                problems.append(f"{doc}: line {i + 1}: the catalog has no phase of {verb}")
            if lines[i + 1:j] != want:
                if a.write:
                    lines[i + 1:j] = want
                else:
                    problems.append(f"{doc}: the {verb} {table} table (line {i + 1}) is not the one rendered from {CATALOG}; run python3 ops/ci/check-phase-catalog.py --write")
        if a.write:
            new = "\n".join(lines)
            if new != text:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(new)
                print(f"check-phase-catalog: wrote {doc}")
    for p in problems:
        print(p, file=sys.stderr)
    if problems:
        print(f"check-phase-catalog: {len(problems)} problem(s)", file=sys.stderr)
        return 1
    print(f"check-phase-catalog: OK ({len(entries)} phases, generated tables match)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
