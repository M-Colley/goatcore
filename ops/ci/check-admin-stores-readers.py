#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-admin-stores-readers: no reader of the three old admin databases is missed.

ADR 1296 moves the admin stores from three databases, portal_registry,
id_console_onboard and id_console_orgs, into one database, goat_admin, one
schema each with the same names. A role, script, test or document that still
opens one of the old databases keeps working only while
admin_stores_shared_database is false. This check makes every such file
visible, so the switch misses none.

Every file outside the migration tool that names one of the three as a word is
listed in ops/ci/admin-stores-readers.yaml (by `path`, or by `glob` for a
directory), with one class:

  pending       still opens the old database whatever the flag says; it is
                converted by a later change
  follows-flag  opens the old database only while the flag is false; the file
                names admin_stores_shared_database
  old-layout    describes or tests the old layout on purpose (a decision
                record, a completed runbook, a parser fixture); opens nothing
                on a goatnet
  schema        names only the schema in goat_admin, never a database

Each entry carries `why`. The check refuses:

  * a file that names one of the three and matches no entry, or two entries;
  * an entry that matches no file, or a file it matches that no longer names
    them (remove the entry);
  * a follows-flag file that does not name admin_stores_shared_database;
  * any pending entry while admin_stores_shared_database is set true outside
    a tests/ directory anywhere in the tree (a default, a new goatnet's
    value, a deployment overlay's group_vars), or with --flag-true.

So a change that turns the flag on for any goatnet, a new one included, fails
until every reader follows it. It reads every tracked file and runs on every
pull request (.github/workflows/admin-stores-readers.yml).

  check-admin-stores-readers.py              check this repository; exit 0 or 1
  check-admin-stores-readers.py --flag-true  also refuse any pending reader
  --repo DIR                                 the repository root
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import pathlib
import re
import subprocess
import sys

import yaml

REGISTRY = "ops/ci/admin-stores-readers.yaml"
NAMES = re.compile(r"(?<![A-Za-z0-9_])(portal_registry|id_console_onboard|id_console_orgs)(?![A-Za-z0-9_])")
FLAG = "admin_stores_shared_database"
FLAG_TRUE = re.compile(r"\badmin_stores_shared_database\b\s*[:=]\s*[\"']?(true|yes|on)\b[\"']?\s*(#.*)?$",
                       re.IGNORECASE | re.MULTILINE)
CLASSES = ("pending", "follows-flag", "old-layout", "schema")
# The migration tool and its ADR name the old databases by design; this check,
# its tests and its registry name them to describe them.
EXEMPT = (
    "ops/postgres/admin-stores-merge/**",
    "docs/adr/1296-*",
    REGISTRY,
    "ops/ci/check-admin-stores-readers.py",
    "ops/ci/test_check_admin_stores_readers.py",
)


def match(path: str, pattern: str) -> bool:
    if pattern.endswith("/**"):
        return path.startswith(pattern[:-2])
    return fnmatch.fnmatchcase(path, pattern)


def tracked(root: pathlib.Path) -> list[str]:
    if (root / ".git").exists():
        out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], check=True,
                             capture_output=True).stdout
        return sorted(p for p in out.decode().split("\0") if p)
    files = []
    for d, _, names in os.walk(root):
        for n in names:
            files.append(str((pathlib.Path(d) / n).relative_to(root)))
    return sorted(files)


def text(root: pathlib.Path, path: str) -> str | None:
    try:
        data = (root / path).read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def in_tests(path: str) -> bool:
    parts = path.split("/")
    return "tests" in parts[:-1] or "test" in parts[:-1] or parts[-1].startswith("test_")


def check(root: pathlib.Path, flag_true: bool = False) -> list[str]:
    root = pathlib.Path(root)
    problems: list[str] = []
    reg_text = text(root, REGISTRY)
    if reg_text is None:
        return [f"{REGISTRY}: missing"]
    try:
        reg = yaml.safe_load(reg_text) or {}
    except yaml.YAMLError as e:
        return [f"{REGISTRY}: not YAML: {e}"]
    entries = reg.get("files") or []
    for i, e in enumerate(entries):
        where = e.get("path") or e.get("glob") or f"entry {i + 1}"
        if bool(e.get("path")) == bool(e.get("glob")):
            problems.append(f"{REGISTRY}: {where}: give one of path or glob")
        if e.get("class") not in CLASSES:
            problems.append(f"{REGISTRY}: {where}: class must be one of {', '.join(CLASSES)}, not {e.get('class')!r}")
        why = str(e.get("why") or "").strip()
        if not why or why.startswith("<"):
            problems.append(f"{REGISTRY}: {where}: give its why, in your own words")

    files = tracked(root)
    naming: dict[str, str] = {}
    flag_on: list[str] = []
    for f in files:
        if any(match(f, x) for x in EXEMPT):
            continue
        t = text(root, f)
        if t is None:
            continue
        if NAMES.search(t):
            naming[f] = t
        if not in_tests(f) and FLAG_TRUE.search(t):
            flag_on.append(f)

    hits: dict[int, list[str]] = {i: [] for i in range(len(entries))}
    for f, t in naming.items():
        mine = [i for i, e in enumerate(entries)
                if (e.get("path") and f == e["path"]) or (e.get("glob") and match(f, e["glob"]))]
        if not mine:
            cls = "old-layout" if in_tests(f) else "pending"
            problems.append(
                f"{f}: names an old admin database ({NAMES.search(t).group(1)}) and is not listed in {REGISTRY}. "
                f"Add this entry to the list there (ADR 1296), with your own reason:\n"
                f"  - path: {f}\n    class: {cls}\n    why: <what the file does with the old database>\n"
                f"Use class old-layout only for a test, fixture or record that opens no database on a goatnet; "
                f"pending for anything that still opens the old database; follows-flag once it reads "
                f"admin_stores_shared_database. The classes: the top of ops/ci/check-admin-stores-readers.py.")
            continue
        if len(mine) > 1:
            problems.append(f"{f}: matched by two entries in {REGISTRY}; keep one")
        for i in mine:
            hits[i].append(f)
            if entries[i].get("class") == "follows-flag" and FLAG not in t:
                problems.append(f"{f}: listed as follows-flag but does not name {FLAG}")

    for i, e in enumerate(entries):
        if hits[i]:
            continue
        key = e.get("path") or e.get("glob")
        if e.get("path") and e["path"] in files:
            problems.append(f"{REGISTRY}: {key} no longer names an old admin database; remove its entry")
        else:
            problems.append(f"{REGISTRY}: {key} matches no file that names an old admin database; remove its entry")

    pending = sorted({f for i, e in enumerate(entries) if e.get("class") == "pending" for f in hits[i]})
    if pending and (flag_true or flag_on):
        why = "--flag-true" if flag_true and not flag_on else ", ".join(flag_on)
        problems.append(f"{FLAG} is set true ({why}) while {len(pending)} reader(s) are pending in {REGISTRY}: "
                        + ", ".join(pending))
    return problems


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=str(pathlib.Path(__file__).resolve().parents[2]))
    ap.add_argument("--flag-true", action="store_true")
    a = ap.parse_args(argv[1:])
    problems = check(pathlib.Path(a.repo), flag_true=a.flag_true)
    for p in problems:
        print(f"check-admin-stores-readers: {p}")
    if problems:
        return 1
    with open(pathlib.Path(a.repo) / REGISTRY) as fh:
        reg = yaml.safe_load(fh) or {}
    n = len(reg.get("files") or [])
    pend = sum(1 for e in reg.get("files") or [] if e.get("class") == "pending")
    print(f"check-admin-stores-readers: ok, every file naming an old admin database is listed ({n} entries, "
          f"{pend} pending)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
