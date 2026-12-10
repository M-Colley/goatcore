#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-skills-current.py: the goat and goatbuilder skills match the binaries' command trees.

The command references are generated from each binary's live command tree and are already held
byte-identical to it by the crates' own tests:

  goat         docs/goat-cli-book/src/reference.md          (`goat docs --markdown`)
  goatbuilder  docs/reference/goatbuilder/command-reference.md  (`goatbuilder docs --markdown`)

and every error code has a generated page under docs/reference/errors/ (check-error-catalog.py).
The skills under .claude/skills/ are the hand-written method on top. This gate holds each
SKILL.md to its reference:

  * the SKILL.md names the path of its generated reference, so an agent can open it
  * every top-level command of the binary is named in the SKILL.md (`goat <cmd>`): a new
    command does not merge until the skill says when to reach for it
  * every command the SKILL.md cites, in a code span or a code block, exists, and every
    long flag it gives that command exists on that command or is global. A command whose
    one argument is `<ARGS>` hands its words to a script (`goatbuilder lock`, `secrets`),
    so the words after it are not checked
  * every error code the SKILL.md cites (GB-NNN, E_*, X-<TOOL>-NNN) has its page in
    docs/reference/errors/

Exit 0 ok; 1 with every defect printed; 2 when an input cannot be read.

usage: check-skills-current.py [--repo DIR] [--self-test]
"""
from __future__ import annotations

import argparse
import os
import re
import sys

# (skill directory under .claude/skills, binary name, generated reference)
SKILLS = [
    ("goat-cli", "goat", "docs/goat-cli-book/src/reference.md"),
    ("goatbuilder", "goatbuilder", "docs/reference/goatbuilder/command-reference.md"),
]
ERROR_PAGES = "docs/reference/errors"

HEADING = re.compile(r"^## `([^`]+)`\s*$")
FLAG_ROW = re.compile(r"^\| `([^`]+)`")
CODE = re.compile(r"\b(GB-\d{3}|E_[A-Z][A-Z0-9_]+|X-[A-Z]+-\d{3})\b")
WORD = re.compile(r"^[a-z][a-z0-9-]*$")
STOP = {"|", "||", "&&", ";", "#", ">", ">>", "2>", "2>&1", "<", "\\"}
ALWAYS = {"--help", "--version"}


class Node:
    def __init__(self) -> None:
        self.children: dict[str, Node] = {}
        self.flags: dict[str, bool] = {}  # long flag -> takes a value
        self.has_args = False
        self.passthrough = False  # `<ARGS>`: the words go to a script, unseen by clap


def parse_reference(text: str, binary: str) -> Node:
    """The command tree as the generated reference lays it out: one `## `path`` per command."""
    root = Node()
    node = None
    table = None
    for line in text.splitlines():
        m = HEADING.match(line)
        if m:
            words = m.group(1).split()
            if not words or words[0] != binary:
                node = None
                continue
            node = root
            for w in words[1:]:
                node = node.children.setdefault(w, Node())
            table = None
            continue
        if node is None:
            continue
        if line.startswith("**Arguments**"):
            table = "args"
        elif line.startswith("**Options**"):
            table = "opts"
        elif line.startswith("**"):
            table = None
        m = FLAG_ROW.match(line)
        if m and table == "args":
            node.has_args = True
            if m.group(1) == "<ARGS>":
                node.passthrough = True
        elif m and table == "opts":
            spec = m.group(1)
            takes = "<" in spec
            for part in spec.split(","):
                name = part.strip().split(" ")[0]
                if name.startswith("--"):
                    node.flags[name] = takes
    return root


def code_spans(text: str) -> list[str]:
    """Every inline code span and every line of a fenced code block."""
    spans = []
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            spans.append(line)
        else:
            spans.extend(re.findall(r"`([^`]+)`", line))
    return spans


def check_mention(tokens: list[str], root: Node, binary: str) -> list[str]:
    """One `binary …` invocation: its command path and its long flags."""
    shown = f"`{binary} {' '.join(tokens)}`"
    i = 0
    # Global flags before the command (`goat --context x status`).
    while i < len(tokens) and tokens[i].startswith("--"):
        flag = tokens[i].split("=", 1)[0]
        if flag not in root.flags and flag not in ALWAYS:
            return [f"{shown}: {flag} is not a global flag of {binary}"]
        i += 2 if root.flags.get(flag) and "=" not in tokens[i] else 1
    if i >= len(tokens) or not WORD.match(tokens[i]):
        return []  # a placeholder (`goat <command>`) or the bare binary
    node = root.children.get(tokens[i])
    if node is None:
        return [f"{shown}: {binary} has no command `{tokens[i]}`"]
    path = [tokens[i]]
    i += 1
    flags = dict(root.flags)
    flags.update(node.flags)
    problems = []
    while i < len(tokens):
        tok = tokens[i]
        if tok in STOP or tok.startswith("#") or node.passthrough:
            break
        if tok.startswith("--"):
            flag = tok.split("=", 1)[0]
            if flag not in flags and flag not in ALWAYS:
                problems.append(f"{shown}: `{binary} {' '.join(path)}` has no flag {flag}")
        elif WORD.match(tok) and tok in node.children and not path_has_flag(tokens, i):
            node = node.children[tok]
            path.append(tok)
            flags.update(node.flags)
        elif WORD.match(tok) and node.children and not node.has_args and not path_has_flag(tokens, i):
            problems.append(f"{shown}: `{binary} {' '.join(path)}` has no subcommand `{tok}`")
            break
        i += 1
    return problems


def path_has_flag(tokens: list[str], i: int) -> bool:
    """A word right after a flag is that flag's value, not a subcommand."""
    return i > 0 and tokens[i - 1].startswith("--") and "=" not in tokens[i - 1]


def check_skill(skill_text: str, ref_text: str, binary: str, ref_path: str,
                error_codes: set[str]) -> list[str]:
    root = parse_reference(ref_text, binary)
    problems = []
    if not root.children:
        return [f"{ref_path}: no `{binary} <command>` headings; is it the generated reference?"]
    if ref_path not in skill_text:
        problems.append(f"does not name its generated reference {ref_path}")
    spans = code_spans(skill_text)
    invocation = re.compile(rf"(?:^|[\s(]){re.escape(binary)}((?:[ \t]+\S+)+)")
    named = set()
    for span in spans:
        for m in invocation.finditer(span):
            tokens = m.group(1).split()
            for t in tokens:
                if WORD.match(t):
                    named.add(t)
                    break
            problems.extend(check_mention(tokens, root, binary))
    for cmd in sorted(root.children):
        if cmd not in named:
            problems.append(f"never names `{binary} {cmd}`: say when to reach for it")
    for code in sorted(set(CODE.findall(skill_text))):
        if code not in error_codes:
            problems.append(f"cites {code}, which has no page in {ERROR_PAGES}/")
    return sorted(set(problems))


def main(repo: str) -> int:
    try:
        codes = {f[:-3] for f in os.listdir(os.path.join(repo, ERROR_PAGES)) if f.endswith(".md")}
    except OSError as e:
        print(f"check-skills-current: cannot read {ERROR_PAGES}: {e}", file=sys.stderr)
        return 2
    failed = 0
    for skill, binary, ref in SKILLS:
        skill_path = os.path.join(".claude/skills", skill, "SKILL.md")
        try:
            with open(os.path.join(repo, skill_path), encoding="utf-8") as f:
                skill_text = f.read()
            with open(os.path.join(repo, ref), encoding="utf-8") as f:
                ref_text = f.read()
        except OSError as e:
            print(f"check-skills-current: cannot read: {e}", file=sys.stderr)
            return 2
        problems = check_skill(skill_text, ref_text, binary, ref, codes)
        for p in problems:
            print(f"{skill_path}: {p}")
        failed += len(problems)
    if failed:
        print(f"check-skills-current: {failed} problem(s). The command trees are in the generated "
              "references; update the SKILL.md to match them.")
        return 1
    print(f"check-skills-current: ok ({len(SKILLS)} skills)")
    return 0


REF = """# tool — command reference

## `tool`

**Options**

| Flag | Description | Default |
|---|---|---|
| `--context <CONTEXT>` | which |  |
| `--verbose, -v` | more |  |

## `tool run`

**Arguments**

| Argument | Description |
|---|---|
| `<ENV>` | the env |

**Options**

| Flag | Description | Default |
|---|---|---|
| `--dry-run` | print |  |

## `tool lock`

**Arguments**

| Argument | Description |
|---|---|
| `<ARGS>` | passed to a script |

## `tool admin`

## `tool admin invite`

**Options**

| Flag | Description | Default |
|---|---|---|
| `--email <EMAIL>` | who |  |
"""


def self_test() -> int:
    codes = {"GB-001", "E_NOT_ADMIN"}
    good = ("Reference: docs/ref.md\n`tool run zagros --dry-run`, `tool --context z run x`,\n"
            "```\ntool admin invite --email a@example.org   # stage 1\n```\n"
            "`tool <command> --help`; `tool-x` is not the binary. GB-001 E_NOT_ADMIN\n"
            "`tool lock take z --for 4h`\n")
    cases = [
        ("current skill", good, []),
        ("missing reference path", good.replace("docs/ref.md", "elsewhere"), ["generated reference"]),
        ("command not named", good.replace("`tool run zagros --dry-run`, ", "").replace(
            "`tool --context z run x`", ""), ["never names `tool run`"]),
        ("removed command", good + "`tool frobnicate`\n", ["has no command `frobnicate`"]),
        ("removed flag", good + "`tool run x --fast`\n", ["has no flag --fast"]),
        ("unknown subcommand", good + "`tool admin revoke`\n", ["has no subcommand `revoke`"]),
        ("bad global flag", good + "`tool --ctx z run`\n", ["not a global flag"]),
        ("unknown code", good + "GB-999\n", ["GB-999"]),
    ]
    bad = 0
    for name, skill, expect in cases:
        problems = check_skill(skill, REF, "tool", "docs/ref.md", codes)
        if not expect and problems:
            print(f"self-test: {name}: expected none, got {problems}")
            bad += 1
        for e in expect:
            if not any(e in p for p in problems):
                print(f"self-test: {name}: expected a problem naming {e!r}, got {problems}")
                bad += 1
    if bad:
        return 1
    print(f"check-skills-current: self-test ok ({len(cases)} cases)")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--repo", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    sys.exit(self_test() if a.self_test else main(a.repo))
