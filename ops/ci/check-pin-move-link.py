#!/usr/bin/env python3
"""Advisory: a pull request that builds a security-property fix names its pin-move pull request.

A pull request is a security-property fix when its title's scope is `sec` or
`security` (`fix(sec): ...`, `fix(sec-tls): ...`), or its title or body names
ADR 1302 or ADR 1305. These are the patterns ops/ci/check-built-vs-pinned.py
(the built-but-not-pinned issue) reads from commits on main, so the two agree
on what a security-marked change is.

It builds an image when it changes a pinned component's image workflow, or a
path in that workflow's `on.push.paths` filter: the components of
ops/pins/fleet-pins.yaml, read through ops/release/graduate.py's
image_workflow(), the reader the release tools use.

Such a pull request carries one line in its body:

    Pin move: #<n>

or `Pin move: https://github.com/<owner>/<repo>/pull/<n>`, naming the pull
request that changes ops/pins/fleet-pins.yaml to the build. A pull request
that changes fleet-pins.yaml itself is the pin move and needs no line.

Advisory: a missing line is a warning (an annotation and the job summary).
The exit code is 0 whatever the result; 2 only when an input cannot be read.
docs/design/ci-discipline.md, "A security fix names its pin move".
"""
from __future__ import annotations

import argparse
import os
import pathlib
import re
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
PINS_FILE = "ops/pins/fleet-pins.yaml"

# Same patterns as ops/ci/check-built-vs-pinned.py (tests/test_pin_move_link.py
# compares them when that file is present).
SECURITY_SUBJECT = re.compile(r"^[a-z]+\((sec|security)(-[a-z0-9-]+)?\)!?:")
SECURITY_ADR = re.compile(r"\bADR[ -]?(1302|1305)\b|\b(1302|1305)-[a-z0-9-]+\.md\b")
PIN_MOVE = re.compile(
    r"^[ \t>*-]*pin move:[ \t]*(?:#(\d+)|https://github\.com/[\w.-]+/[\w.-]+/pull/(\d+))\b",
    re.IGNORECASE | re.MULTILINE)


def security_marked(title: str, body: str) -> str | None:
    """Why the pull request is a security-property fix, or None."""
    if SECURITY_SUBJECT.match(title.strip()):
        return "title scope sec/security"
    m = SECURITY_ADR.search(title + "\n" + body)
    if m:
        return f"names ADR {m.group(1) or m.group(2)}"
    return None


def glob_re(pattern: str) -> re.Pattern:
    """A GitHub `paths:` pattern as a regex: `**` crosses directories, `*` and
    `?` do not."""
    out, i = [], 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    return re.compile("".join(out) + r"\Z")


def built_components(changed: list[str], repo: pathlib.Path) -> tuple[dict[str, str], list[str]]:
    """({component: the changed path that builds it}, [components whose filter
    could not be read and that count only by their workflow file])."""
    sys.path.insert(0, str(REPO / "ops/release"))
    import graduate  # noqa: E402  the release tools' reader of fleet-pins.yaml

    graduate.REPO = repo  # the tree whose pins and workflows are read
    pins = graduate.load_yaml(repo / PINS_FILE) or {}
    built: dict[str, str] = {}
    unread: list[str] = []
    for name, comp in sorted((pins.get("components") or {}).items()):
        wf = graduate.image_workflow(comp or {})
        rel = wf["workflow"]
        if rel is None or not (repo / rel).is_file():
            continue  # no image, or built in another repository
        if rel in changed:
            built[name] = rel
            continue
        if wf["paths"] is None:
            unread.append(name)
            continue
        pats = [glob_re(p) for p in wf["paths"]]
        hit = next((f for f in changed if any(p.match(f) for p in pats)), None)
        if hit:
            built[name] = hit
    return built, unread


def evaluate(title: str, body: str, changed: list[str], repo: pathlib.Path) -> dict:
    res = {"result": "quiet", "why": "", "security": None, "built": {}, "link": None, "unread": []}
    res["security"] = security_marked(title, body)
    if res["security"] is None:
        res["why"] = "not a security-property fix (no sec/security scope, no ADR 1302/1305)"
        return res
    if PINS_FILE in changed:
        res["why"] = f"this pull request changes {PINS_FILE}: it is the pin move"
        return res
    res["built"], res["unread"] = built_components(changed, repo)
    if not res["built"]:
        res["why"] = "a security-property fix that builds no pinned image"
        return res
    m = PIN_MOVE.search(body)
    if m:
        res["link"] = int(m.group(1) or m.group(2))
        res["why"] = f"names its pin move, #{res['link']}"
        return res
    res["result"] = "warning"
    res["why"] = ("a security-property fix that builds a pinned image and names no pin move: "
                  "add a line 'Pin move: #<n>' naming the pull request that moves "
                  f"{PINS_FILE} to the new build")
    return res


def summary(res: dict) -> str:
    lines = ["### Pin move link (advisory)", "", f"**{res['result']}**: {res['why']}", ""]
    if res["security"]:
        lines.append(f"Security-property fix: {res['security']}.")
    if res["built"]:
        lines += ["", "| Pinned component | Built because this pull request changes |", "|---|---|"]
        lines += [f"| {c} | `{p}` |" for c, p in sorted(res["built"].items())]
    if res["unread"]:
        lines += ["", "Image workflows whose `on.push.paths` filter this check cannot read "
                  "(counted only when the workflow file itself changes): " + ", ".join(res["unread"]) + "."]
    return "\n".join(lines) + "\n"


def changed_from_git(base: str, head: str, repo: pathlib.Path) -> list[str]:
    out = subprocess.run(["git", "-C", str(repo), "diff", "--name-only", "--no-renames", f"{base}...{head}"],
                         capture_output=True, text=True)
    if out.returncode != 0:
        raise OSError(out.stderr.strip() or "git diff failed")
    return [l for l in out.stdout.splitlines() if l]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--title", help="the pull request title (default: $PR_TITLE)")
    ap.add_argument("--body-file", help="file holding the pull request body (default: $PR_BODY)")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--changed-file", help="file listing the changed paths, one per line")
    src.add_argument("--range", nargs=2, metavar=("BASE", "HEAD"), help="read the changed paths from git")
    ap.add_argument("--repo", default=str(REPO), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    repo = pathlib.Path(a.repo)
    try:
        title = a.title if a.title is not None else os.environ.get("PR_TITLE", "")
        body = pathlib.Path(a.body_file).read_text() if a.body_file else os.environ.get("PR_BODY", "")
        if a.changed_file:
            changed = [l.strip() for l in pathlib.Path(a.changed_file).read_text().splitlines() if l.strip()]
        else:
            changed = changed_from_git(a.range[0], a.range[1], repo)
        res = evaluate(title, body or "", changed, repo)
    except (OSError, ValueError) as e:
        print(f"check-pin-move-link: cannot read an input: {e}", file=sys.stderr)
        return 2
    text = summary(res)
    print(text)
    if res["result"] == "warning":
        print(f"::warning title=Pin move link::{res['why']}")
    step = os.environ.get("GITHUB_STEP_SUMMARY")
    if step:
        with open(step, "a") as f:
            f.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
