#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-no-quoted-chat.py — a document states its requirements in its own voice.

A design, an ADR or a comment says what is required and what was decided, with
the date where the date matters ("Decided 4 Dec 2026: ..."). Words a person
typed into a working session as local context never go into the repository.
Words deliberately meant to be carried forward as a record, a stated
requirement for example, may be quoted, cleaned up (spelling and grammar
corrected, shorthand expanded, filler dropped, meaning kept), in one form: a
Markdown blockquote introduced by a line reading "Stated requirement:", with
no person or date credited:

  Stated requirement:

  > A joining site builds every service it declares, with no step outside the
  > command.

This check refuses the forms that mark an uncleaned quotation or a credited
ruling, where the person is the operator, the owner or the maintainer, inside
a stated requirement too:

  - the person's "words" (possessive), as a heading or a lead-in;
  - the person and a date in one attribution, such as a parenthesis that holds
    the role, a comma and a day;
  - a dated decision, ruling, direction, directive or intent credited to the role;
  - the role, a colon and an opening quotation mark;
  - the word "verbatim" followed by an opening quotation mark.

"Operator" is also a role in goat (an operator-only command, the operator step);
the role alone is not refused, only these forms. The self-test below holds one
example of each refused form and of each permitted use, the stated
requirement among them.

Scans every tracked text file. Exit 0 clean, 1 with each hit named.

Usage:
  ops/ci/check-no-quoted-chat.py              # the tracked tree
  ops/ci/check-no-quoted-chat.py --self-test  # prove each pattern refuses and passes
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

WHO = r"(?:operator|owner|maintainer)"
DATE = r"(?:\d{4}-\d\d-\d\d|\d{1,2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*)"
PATTERNS = [
    re.compile(rf"\b{WHO}'s words\b", re.I),
    re.compile(rf"\b{WHO}[,:;]? {DATE}\b", re.I),
    re.compile(rf"\b{WHO}[- ](?:decision|ruling|direction|directive|intent)\W{{0,3}}{DATE}\b", re.I),
    # Inside an attribution only, after a parenthesis or a comma: `owner: "..."` at the
    # start of a YAML or struct field, a template value, or one word, is data, not prose.
    re.compile(rf"[(,]\s*{WHO}: [\"“](?!\{{\{{)[^\"”\n]*\s"),
    # A colon, then a quotation mark: the word closing a string, or the word and a colon
    # before a code value, is not a quotation of a person.
    re.compile(r"\bverbatim\W{0,3}:\W{0,3}[\"“]\s*\w", re.I),
]

# The check itself describes the forms it refuses.
ALLOWED = {"ops/ci/check-no-quoted-chat.py"}


def hits(text: str) -> list[tuple[int, str]]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if any(p.search(line) for p in PATTERNS):
            out.append((n, line.strip()))
    return out


def tracked(root: str) -> list[str]:
    r = subprocess.run(["git", "-C", root, "ls-files", "-z"], capture_output=True, check=True)
    return [p for p in r.stdout.decode().split("\0") if p and p not in ALLOWED]


def main(root: str) -> int:
    bad = 0
    for path in tracked(root):
        full = os.path.join(root, path)
        if not os.path.isfile(full) or os.path.islink(full):
            continue
        with open(full, "rb") as f:
            data = f.read()
        if b"\0" in data[:8192]:
            continue
        for n, line in hits(data.decode("utf-8", "replace")):
            print(f"{path}:{n}: {line[:160]}")
            bad += 1
    if bad:
        print(
            f"\nrefused: {bad} line(s) quote or credit a person's words. State the requirement or the\n"
            "decision in the document's own voice, with its date where the date matters\n"
            '("Decided 4 Dec 2026: ..."), and leave out who said it. Words meant as a record\n'
            'may be quoted, cleaned up, in a blockquote after a line "Stated requirement:".',
            file=sys.stderr,
        )
        return 1
    print("ok: no quoted session messages or credited rulings")
    return 0


def self_test() -> int:
    # Assembled from parts, so that this file does not itself carry the forms it refuses.
    op, ow, vb = "oper" + "ator", "own" + "er", "verb" + "atim"
    refused = [
        f"The {op}'s words, which this design implements:",
        f"The {ow}'s words (5 Dec 2026):",
        f"The bar is 60 minutes (the {op}, 28 Nov 2026).",
        f"stay supported on their own ({op}, 23 Nov), so a person",
        f"{op.title()} decision, 2026-11-15: a phone stays a full joiner.",
        f"measured at the CI tier ({op} ruling, 4 Dec)",
        f"Accepted-direction (identity-{ow} decision 2026-07-09);",
        f'Accepted (2026-11-28, {op}: "go ahead")',
        f'The hypothesis, {vb}: "most biases"',
        f"> A joining site builds every service it declares (the {op}, 5 Dec 2026).",
    ]
    passed = [
        "Decided 4 Dec 2026: the goals are met.",
        f"this action is {op}-only",
        f"phase 11 (the {op} step) took 30s",
        f"as the peer's expected lifetime ({op} 30d / peer 7d)",
        f"Contract tokens reproduced {vb}: {{ $method }}",
        f"The scheme is ADR 1082's, reused {vb}: <intent.json>.sig is",
        f"| Status | Accepted (2026-11-15, {op}) |",
        f"Disconnecting a peer is an {op} decision.",
        'Owner: "example-org", Repo: "example-repo"',
        f'{op}: "{{{{ lookup(\'env\', \'USER\') }}}}@host"',
        f'"the refusal reason renders {vb}"',
        f'| "{vb.title()}" and "sorted" contradicted |',
        '  owner: "Board owners (example)"',
        '- { path: "/var/lib/x", owner: "{{ the_user }}" }',
        '- { path: "/etc/x", owner: "root", mode: "0755" }',
        f'println!("shown {vb}:");',
        "Stated requirement:",
        "> A joining site builds every service it declares, with no step outside the command.",
    ]
    fails = [s for s in refused if not hits(s)] + [s for s in passed if hits(s)]
    for s in fails:
        print(f"self-test: wrong verdict for {s!r}", file=sys.stderr)
    if fails:
        return 1
    print(f"self-test: {len(refused)} refused, {len(passed)} passed")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    sys.exit(main(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
