#!/usr/bin/env python3
"""Every caller of the Kratos admin API's identity, credential and recovery
endpoints is listed, with the owner check it relies on (ADR 1205 D6).

A file in the tree that calls those endpoints (by URL path, or through the
id console's Kratos client methods that write) must have an entry in
ops/ci/kratos-admin-callers.yaml naming how its writes keep to the
identity's owner site, and the entry's `count` must equal the number of
matching lines in the file. A new caller, or a new call in a listed file,
fails until its entry says how it keeps to the owner.

    python3 ops/ci/check-kratos-admin-callers.py            # the repository
    python3 ops/ci/check-kratos-admin-callers.py --root DIR --allow FILE
    python3 ops/ci/check-kratos-admin-callers.py --print     # counts per file
"""

import argparse
import os
import re
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
ALLOW = REPO / "ops" / "ci" / "kratos-admin-callers.yaml"

SUFFIXES = {".go", ".rs", ".py", ".sh", ".yml", ".yaml", ".j2", ".bash"}
SKIP_DIRS = {".git", "target", "node_modules", "vendor", "docs", "tests", "test", "testdata", "fixtures"}

CALL = re.compile(
    r"/admin/identities"
    r"|/admin/recovery/(?:link|code)"
    r"|\.(?:MintRecoveryLink|DeleteIdentityCredential|CreateIdentity|PatchGroups|PatchState|DeleteIdentity)\("
)


def is_test(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return (name.endswith("_test.go") or name.startswith("test_") or name.endswith("_test.py")
            or name.endswith("_test.rs"))


def scan(root: Path, exclude: set) -> dict:
    found = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for f in filenames:
            p = Path(dirpath) / f
            if p.suffix not in SUFFIXES:
                continue
            rel = p.relative_to(root).as_posix()
            if rel in exclude or is_test(rel):
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if p.suffix == ".rs" and "#[cfg(test)]" in text:
                text = text.split("#[cfg(test)]", 1)[0]
            n = sum(1 for line in text.splitlines() if CALL.search(line))
            if n:
                found[rel] = n
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=REPO)
    ap.add_argument("--allow", type=Path, default=ALLOW)
    ap.add_argument("--print", action="store_true")
    a = ap.parse_args()
    allow_rel = a.allow.resolve().relative_to(a.root.resolve()).as_posix() if a.allow.resolve().is_relative_to(a.root.resolve()) else ""
    exclude = {"ops/ci/check-kratos-admin-callers.py", allow_rel}
    found = scan(a.root, exclude)
    if a.print:
        for rel in sorted(found):
            print(f"{found[rel]:4d} {rel}")
        return 0
    entries = (yaml.safe_load(a.allow.read_text()) or {}).get("callers", [])
    listed = {}
    bad = []
    for e in entries:
        path, count, check = e.get("path", ""), e.get("count"), str(e.get("check", "")).strip()
        if path in listed:
            bad.append(f"{path}: listed twice")
        listed[path] = e
        if not check:
            bad.append(f"{path}: the entry names no owner check")
        if path not in found:
            bad.append(f"{path}: listed, but no longer calls the Kratos admin API (remove its entry)")
        elif count != found[path]:
            bad.append(f"{path}: {found[path]} matching lines, the entry says {count}: "
                       "say in its check how the new call keeps to the owner, then set count")
    for rel in sorted(set(found) - set(listed)):
        bad.append(f"{rel}: calls the Kratos admin API ({found[rel]} lines) and has no entry in "
                   f"{a.allow.name}: add one naming how its writes keep to the identity's owner site")
    for b in bad:
        print("check-kratos-admin-callers: " + b, file=sys.stderr)
    if bad:
        return 1
    print(f"check-kratos-admin-callers: {len(found)} files, each listed with its owner check")
    return 0


if __name__ == "__main__":
    sys.exit(main())
