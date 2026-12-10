#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""changed-paths.py: does this change touch a workflow's inputs?

A workflow that must report a result on every pull request and merge group
(docs/design/ci-discipline.md, "One result per workflow family") takes no
top-level `paths` filter. Its `changes` job runs this instead, with the same
globs in the PATHS environment variable, and gates the workflow's jobs on the
`run` output.

  PATHS   one glob per line, GitHub's `paths` syntax: `*` stays within a path
          segment, `**` crosses segments, a leading `!` excludes and the last
          matching pattern wins; text after the glob is a comment
  EVENT   github.event_name
  MERGE_GROUP_BASE   github.event.merge_group.base_sha (merge_group only)

pull_request: the checkout is the test merge commit, whose first parent is the
base, so the change is HEAD^1..HEAD (checkout with fetch-depth: 2).
merge_group: the change is the group's base..HEAD; the base is fetched when it
is not here. Any other event (push, schedule, workflow_dispatch) runs
everything.

Writes `run=true` or `run=false` to $GITHUB_OUTPUT (stdout when unset), and
names each matching file on stderr.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys


def glob_rx(glob: str) -> re.Pattern:
    """GitHub's `paths` glob: `**/` is zero or more directories (`docs/**/*.md`
    matches `docs/README.md`), any other `**` crosses segments, `*` does not."""
    out = ""
    for part in re.split(r"(\*\*/|\*\*|\*)", glob):
        out += ("(?:.*/)?" if part == "**/" else ".*" if part == "**"
                else "[^/]*" if part == "*" else re.escape(part))
    return re.compile(out + "$")


def globs(text: str) -> list[str]:
    return [line.split()[0] for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def matches(changed: list[str], patterns: list[str]) -> list[str]:
    """Files a `paths` list selects. As in GitHub's filter, a pattern that
    starts with `!` excludes, and the last pattern that matches a file wins."""
    rxs = [(not g.startswith("!"), glob_rx(g.lstrip("!"))) for g in patterns]
    def selected(f: str) -> bool:
        keep = False
        for include, r in rxs:
            if r.match(f):
                keep = include
        return keep
    return [f for f in changed if selected(f)]


def changed_files(event: str, merge_group_base: str) -> list[str] | None:
    """The change's files, or None when every job runs."""
    if event == "pull_request":
        base = "HEAD^1"
    elif event == "merge_group":
        if subprocess.run(["git", "cat-file", "-e", f"{merge_group_base}^{{commit}}"], capture_output=True).returncode:
            subprocess.run(["git", "fetch", "-q", "--depth=1", "origin", merge_group_base], check=True)
        base = merge_group_base
    else:
        return None
    # --no-renames: a file moved out of a watched path is listed by its old path too.
    out = subprocess.run(["git", "diff", "--no-renames", "--name-only", base, "HEAD"],
                         capture_output=True, text=True, check=True).stdout
    return out.splitlines()


def main() -> int:
    patterns = globs(os.environ.get("PATHS", ""))
    if not patterns:
        print("changed-paths: PATHS is empty", file=sys.stderr)
        return 2
    event = os.environ.get("EVENT", "")
    files = changed_files(event, os.environ.get("MERGE_GROUP_BASE", ""))
    if files is None:
        print(f"{event}: every job runs", file=sys.stderr)
        run = True
    else:
        hits = matches(files, patterns)
        for f in hits:
            print(f"input changed: {f}", file=sys.stderr)
        if not hits:
            print(f"none of the {len(files)} changed files is an input of this workflow", file=sys.stderr)
        run = bool(hits)
    line = f"run={'true' if run else 'false'}\n"
    dest = os.environ.get("GITHUB_OUTPUT")
    if dest:
        with open(dest, "a", encoding="utf-8") as fh:
            fh.write(line)
    else:
        sys.stdout.write(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
