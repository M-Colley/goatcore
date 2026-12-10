#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Each ceremony script is shown verbatim in its runbook (ADR 1320).

A ceremony is a script directly under ops/ceremonies/ (*.sh). A runbook shows it
with a marker line followed by a fenced block that holds the whole script:

    <!-- ceremony: ops/ceremonies/<name>.sh -->
    ```bash
    <the script, byte for byte>
    ```

Refused: a ceremony no Markdown file under docs/ shows; a block that differs from
its script (the difference is printed); a marker naming a script that does not
exist; a marker not followed by a fenced block.

Usage:
  python3 ops/ci/check-ceremony-runbooks.py           check, exit 1 on a problem
  python3 ops/ci/check-ceremony-runbooks.py --write   copy each script into its blocks
  --root <dir> runs against another tree (the tests use it).
"""
import argparse
import difflib
import re
import sys
from pathlib import Path

MARKER = re.compile(r"^<!-- ceremony: (\S+) -->\s*$")
FENCE_OPEN = re.compile(r"^```(bash|sh)\s*$")
FENCE_CLOSE = "```"


def ceremonies(root):
    return sorted(p.relative_to(root).as_posix() for p in (root / "ops/ceremonies").glob("*.sh"))


def blocks(text):
    """Yield (script path, first body line index, closing fence index) per marker.

    A marker with no fenced block after it yields the marker's line index and None.
    """
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        m = MARKER.match(lines[i])
        if not m:
            i += 1
            continue
        marker_at = i
        j = i + 1
        if j >= len(lines) or not FENCE_OPEN.match(lines[j]):
            yield m.group(1), marker_at, None
            i = j
            continue
        k = j + 1
        while k < len(lines) and lines[k] != FENCE_CLOSE:
            k += 1
        if k >= len(lines):
            yield m.group(1), marker_at, None
            i = k
            continue
        yield m.group(1), j + 1, k
        i = k + 1


def run(root, write):
    problems = []
    shown = set()
    for md in sorted((root / "docs").rglob("*.md")):
        rel = md.relative_to(root).as_posix()
        text = md.read_text(encoding="utf-8")
        lines = text.split("\n")
        changed = False
        # Walk from the last block back so a --write rewrite keeps earlier indices.
        for script, start, end in reversed(list(blocks(text))):
            if end is None:
                problems.append(f"{rel}:{start + 1}: the ceremony marker for {script} has no fenced bash block after it")
                continue
            path = root / script
            if not path.is_file():
                problems.append(f"{rel}:{start}: the ceremony marker names {script}, which does not exist")
                continue
            shown.add(script)
            want = path.read_text(encoding="utf-8").rstrip("\n").split("\n")
            have = lines[start:end]
            if have == want:
                continue
            if write:
                lines[start:end] = want
                changed = True
                continue
            diff = "\n".join(difflib.unified_diff(want, have, script, f"{rel} (block at line {start})", lineterm=""))
            problems.append(f"{rel}:{start}: the block differs from {script}; run "
                            f"python3 ops/ci/check-ceremony-runbooks.py --write\n{diff}")
        if changed:
            md.write_text("\n".join(lines), encoding="utf-8")
            print(f"rewrote the ceremony blocks in {rel}")
    for script in ceremonies(root):
        if script not in shown:
            problems.append(f"{script}: no runbook under docs/ shows this ceremony; add a "
                            f"'<!-- ceremony: {script} -->' marker and its block")
    return problems


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    ap.add_argument("--write", action="store_true", help="copy each script into its runbook blocks")
    args = ap.parse_args()
    problems = run(args.root, args.write)
    for p in problems:
        print(p, file=sys.stderr)
    if problems:
        return 1
    print(f"ceremony runbooks: {len(ceremonies(args.root))} ceremony script(s), each shown verbatim")
    return 0


if __name__ == "__main__":
    sys.exit(main())
