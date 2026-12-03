#!/usr/bin/env python3
"""check-go-job-inputs.py: the go job's input list covers what Go code reads.

ci.yml runs its `go` job on a pull request only when the change touches a Go
module or a path in ops/ci/go-job-inputs.txt. A Go test that reads a file
outside its module, through a "../" string or filepath.Join("..", ...), makes
that file an input. If the list missed it, a change to that file would skip the
job that tests it. This guard resolves every such reference and refuses one
that lands outside both the modules and the list.

Usage:
  ops/ci/check-go-job-inputs.py              # verdict, exit 1 on a gap
  ops/ci/check-go-job-inputs.py --self-test
"""
from __future__ import annotations

import os
import posixpath
import re
import subprocess
import sys

LIST = "ops/ci/go-job-inputs.txt"
LITERAL = re.compile(r'"((?:\.\./)+[^"\s]+)"')
JOIN = re.compile(r'filepath\.Join\(([^()]*)\)')
PART = re.compile(r'"([^"]*)"')


def references(path: str, text: str):
    """Yield each repository path a Go file names through a relative reference."""
    base = posixpath.dirname(path)
    for line in text.splitlines():
        if line.lstrip().startswith("//"):
            continue
        for m in LITERAL.finditer(line):
            yield posixpath.normpath(posixpath.join(base, m[1]))
        for m in JOIN.finditer(line):
            parts = PART.findall(m[1])
            # Only a join that starts at the file's directory, wd or "..", and
            # names every component as a literal, resolves to one path.
            if parts and parts[0] == ".." and len(parts) == m[1].count(",") + 1 - ("wd" in m[1].split(",")[0]):
                yield posixpath.normpath(posixpath.join(base, *parts))
            elif parts and m[1].split(",")[0].strip() == "wd" and parts[0] == "..":
                yield posixpath.normpath(posixpath.join(base, *parts))


def covered(p: str, roots: list[str]) -> bool:
    return any(p == r or p.startswith(r + "/") for r in roots)


def gaps(files: dict[str, str], modules: list[str], listed: list[str], exists) -> list[str]:
    out = []
    for path, text in sorted(files.items()):
        for p in references(path, text):
            if p.startswith("..") or not exists(p):
                continue  # outside the repository, or a test string that names no real file
            if not covered(p, modules) and not covered(p, listed):
                out.append(f"{path} reads {p}")
    return out


def self_test() -> int:
    mods = ["ops/a"]
    listed = ["ops/shared"]
    real = {"ops/shared/f.json", "ops/shared/g.yml", "ops/other/f.json", "ops/other/g.yml", "ops/a/inside.json"}
    f = "ops/a/pkg/x_test.go"
    cases = [
        ({f: 'const p = "../../shared/f.json"'}, 0, "a listed path passes"),
        ({f: 'const p = "../../other/f.json"'}, 1, "an unlisted path fails"),
        ({f: 'p := filepath.Join(wd, "..", "..", "other", "g.yml")'}, 1, "a filepath.Join path fails"),
        ({f: 'p := filepath.Join("..", "..", "shared", "g.yml")'}, 0, "a listed filepath.Join path passes"),
        ({f: '// see "../../other/f.json"'}, 0, "a comment is not a read"),
        ({f: 'const p = "../inside.json"'}, 0, "a path inside the module passes"),
        ({f: 'const p = "../../../escape"'}, 0, "a string that names no real file passes"),
    ]
    bad = 0
    for files, want, name in cases:
        got = len(gaps(files, mods, listed, lambda p: p in real))
        ok = (got > 0) == bool(want)
        print(("ok    " if ok else "FAIL  ") + name)
        bad += not ok
    print(f"{len(cases) - bad} passed, {bad} failed")
    return 1 if bad else 0


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    tracked = subprocess.check_output(["git", "ls-files"], text=True).split("\n")
    modules = [f[: -len("/go.mod")] for f in tracked if f.endswith("/go.mod")]
    with open(LIST, encoding="utf-8") as fh:
        listed = [l.strip() for l in fh if l.strip() and not l.startswith("#")]
    files = {}
    for f in tracked:
        if f.endswith(".go"):
            with open(f, encoding="utf-8", errors="replace") as fh:
                files[f] = fh.read()
    found = gaps(files, modules, listed, lambda p: os.path.exists(p))
    if found:
        print(f"REFUSED: Go code reads {len(found)} path(s) outside the modules that {LIST} does not cover:")
        print("\n".join("  " + g for g in found))
        print(f"Add each path, or a directory holding it, to {LIST}.")
        return 1
    print(f"ok: every path Go code reads outside its module is in {LIST} ({len(listed)} entries, {len(modules)} modules)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
