#!/usr/bin/env python3
"""check-codeql-database-coverage.py: the CodeQL database holds what the run configured.

codeql.yml analyzes each configured language into one database per language.
The analysis passes on whatever the database holds, so a language whose
extractor read no file, or a Go module whose build failed or was not traced,
passes with nothing analyzed. This check reads the database's source archive
(src.zip, or the src/ directory) after `analyze` and fails the run:

  - when the configured language has no database (DB_LOCATIONS has no entry);
  - when the database's source archive holds no file;
  - for Go, when a tracked module (MODULES, the directories holding a go.mod)
    has no .go file in the archive. A file counts for the deepest module that
    contains it, so a nested module's files do not stand in for its parent;
  - when the archive holds a file of the checkout that is not one of the
    language's inputs (ops/ci/codeql-language-inputs.py). codeql.yml analyzes a
    language only when its inputs change, so a file the extractor reads and the
    list misses would change the language's results without starting its
    analysis. Files outside the checkout (a toolchain's or a dependency's) are
    not inputs of this repository and are not checked.

Environment (set by codeql.yml):
  LANGUAGE      the matrix language
  DB_LOCATIONS  the analyze step's db-locations output, JSON {language: path}
                (a list of paths is accepted too)
  MODULES       space-separated Go module directories (repository-relative)
  GITHUB_WORKSPACE  the checkout root, which prefixes archived source paths

Usage:
  ops/ci/check-codeql-database-coverage.py
  ops/ci/check-codeql-database-coverage.py --self-test
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import importlib.util
import zipfile
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "codeql_language_inputs", Path(__file__).with_name("codeql-language-inputs.py"))
inputs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inputs)


def first_line_in(workspace: str):
    def read(rel: str) -> bytes:
        try:
            with open(Path(workspace) / rel, "rb") as f:
                return f.readline().rstrip(b"\n")
        except OSError:
            return b""
    return read


def archived_paths(db: Path) -> list[str]:
    """Every source path the database archived, without a leading slash."""
    z = db / "src.zip"
    if z.is_file():
        with zipfile.ZipFile(z) as f:
            return [n.lstrip("/") for n in f.namelist() if not n.endswith("/")]
    d = db / "src"
    if d.is_dir():
        return [str(p.relative_to(d)) for p in d.rglob("*") if p.is_file()]
    return []


def owner(rel: str, modules: list[str]) -> str | None:
    """The deepest module directory that contains rel, if any."""
    best = None
    for m in modules:
        if rel.startswith(m + "/") and (best is None or len(m) > len(best)):
            best = m
    return best


# A matrix language names its database by CodeQL's own language: the
# combined names map to the database's (javascript-typescript -> javascript).
ALIASES = {"javascript-typescript": "javascript", "java-kotlin": "java", "c-cpp": "cpp"}


def database_paths(language: str, db_locations: dict) -> list[str]:
    paths = db_locations.get(language) or db_locations.get(ALIASES.get(language, "")) or []
    if not paths and len(db_locations) == 1:
        # One analysis per job: its one database is this language's.
        paths = next(iter(db_locations.values()))
    return [paths] if isinstance(paths, str) else list(paths)


def problems(language: str, db_locations: dict, modules: list[str], workspace: str) -> list[str]:
    paths = database_paths(language, db_locations)
    if not paths:
        return [f"{language}: the analyze step reported no database for this language"]
    archived = []
    for p in paths:
        archived += archived_paths(Path(p))
    if not archived:
        return [f"{language}: the database holds no source file: the extractor read nothing"]
    root = workspace.strip("/") + "/"
    found = []
    if language in inputs.INPUTS:
        read = first_line_in(workspace)
        ours = {a[len(root):] for a in archived if a.startswith(root)}
        stray = sorted(r for r in ours if not inputs.is_input(language, r, read))
        found += [f"{language}: {r} is in the database but is not one of the language's inputs "
                  "(ops/ci/codeql-language-inputs.py)" for r in stray]
    if language != "go":
        return found
    seen = set()
    for a in archived:
        if not a.endswith(".go") or not a.startswith(root):
            continue
        m = owner(a[len(root):], modules)
        if m:
            seen.add(m)
    return found + [f"go: module {m} has no source in the CodeQL database" for m in modules if m not in seen]


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    language = os.environ["LANGUAGE"]
    db_locations = json.loads(os.environ.get("DB_LOCATIONS") or "{}")
    modules = sorted(os.environ.get("MODULES", "").split())
    found = problems(language, db_locations, modules, os.environ.get("GITHUB_WORKSPACE", ""))
    for line in found:
        print(f"::error::{line}")
    if not found:
        n = sum(len(archived_paths(Path(p))) for p in database_paths(language, db_locations))
        extra = f", all {len(modules)} Go modules present" if language == "go" else ""
        print(f"check-codeql-database-coverage: {language}: {n} source files in the database{extra}")
    return 1 if found else 0


def self_test() -> int:
    ws = "/home/runner/work/goatcore/goatcore"
    mods = ["ops/a", "ops/a/sub", "ops/b"]
    with tempfile.TemporaryDirectory() as t:
        def db(name: str, files: list[str]) -> str:
            d = Path(t) / name
            d.mkdir()
            with zipfile.ZipFile(d / "src.zip", "w") as z:
                for f in files:
                    z.writestr(f, "x")
            return str(d)

        full = db("full", [f"{ws[1:]}/ops/a/a.go", f"{ws[1:]}/ops/a/sub/s.go", f"{ws[1:]}/ops/b/b.go"])
        no_b = db("no_b", [f"{ws[1:]}/ops/a/a.go", f"{ws[1:]}/ops/a/sub/s.go", f"{ws[1:]}/ops/b/b.c"])
        only_sub = db("only_sub", [f"{ws[1:]}/ops/a/sub/s.go", f"{ws[1:]}/ops/b/b.go"])
        empty = db("empty", [])
        py = db("py", [f"{ws[1:]}/ops/x.py"])
        js = db("js", [f"{ws[1:]}/ops/x.js", f"{ws[1:]}/ops/y.yml", "usr/lib/node/z.js"])
        stray = db("stray", [f"{ws[1:]}/ops/x.py", f"{ws[1:]}/ops/notes.txt"])
        cases = [
            ("all modules present", problems("go", {"go": full}, mods, ws), []),
            ("a module with no .go file", problems("go", {"go": no_b}, mods, ws),
             ["go: module ops/b has no source in the CodeQL database"]),
            ("a nested module does not stand in for its parent", problems("go", {"go": only_sub}, mods, ws),
             ["go: module ops/a has no source in the CodeQL database"]),
            ("an empty database", problems("python", {"python": empty}, [], ws),
             ["python: the database holds no source file: the extractor read nothing"]),
            ("no database for the language", problems("rust", {}, [], ws),
             ["rust: the analyze step reported no database for this language"]),
            ("a combined matrix name finds its database", problems("javascript-typescript", {"javascript": js}, [], ws), []),
            ("a non-Go language with files", problems("python", {"python": py}, mods, ws), []),
            ("the list shape is accepted too", problems("go", {"go": [full]}, mods, ws), []),
            ("every file is an input; files outside the checkout are not checked",
             problems("javascript-typescript", {"javascript": js}, [], ws), []),
            ("a file the input list misses", problems("python", {"python": stray}, [], ws),
             ["python: ops/notes.txt is in the database but is not one of the language's inputs "
              "(ops/ci/codeql-language-inputs.py)"]),
        ]
        bad = 0
        for name, got, want in cases:
            ok = got == want
            bad += not ok
            print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f": got {got}, want {want}"))
    print("check-codeql-database-coverage self-test:", "ok" if not bad else f"{bad} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
