#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Split the restore of one pg_dump archive by who runs each part.

  pg-restore-owners.py plan DIR

DIR holds four `pg_restore -l` listings of the same archive: all.toc (no
section option), pre-data.toc, data.toc and post-data.toc. The plan:

  - every pre-data entry is restored as postgres, with --create (group 00);
  - every data and post-data entry owned by a role other than postgres is
    restored over that owner's own connection, so the rows it loads and the
    constraints and indexes it builds are checked as that owner;
  - every other data and post-data entry is restored as postgres.

Consecutive entries with the same role form one group, in the archive's own
order. Written: DIR/NN.list (a pg_restore -L list) for each group and
DIR/plan.txt, one line "NN role" per group in the order to run them.

An entry the section listings do not name (a comment or an access list)
belongs to the section of the entry before it. Refused (exit 1, the entry
named): a pre-data entry after a data or post-data entry, and an owner that is
not a plain role name. Exit 2: a listing could not be read.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
SUPERUSER = "postgres"


def entries(path: Path) -> list[tuple[int, str]]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith(";"):
            continue
        head, sep, _ = line.partition(";")
        if not sep or not head.strip().isdigit():
            raise ValueError(f"{path.name}: not a TOC line: {line}")
        out.append((int(head), line))
    return out


def plan(d: Path) -> int:
    try:
        every = entries(d / "all.toc")
        section = {}
        for s in ("pre-data", "data", "post-data"):
            for i, _ in entries(d / f"{s}.toc"):
                section[i] = s
    except (OSError, ValueError) as e:
        print(f"pg-restore-owners: {e}", file=sys.stderr)
        return 2
    groups: list[tuple[str, list[str]]] = [(SUPERUSER, [])]
    current, past_pre = "pre-data", False
    for i, line in every:
        current = section.get(i, current)
        if current == "pre-data":
            if past_pre:
                print(f"pg-restore-owners: pre-data entry after the data section: {line}", file=sys.stderr)
                return 1
            groups[0][1].append(line)
            continue
        past_pre = True
        owner = line.split()[-1]
        if owner == "-":
            owner = SUPERUSER
        if not ROLE.fullmatch(owner):
            print(f"pg-restore-owners: owner is not a plain role name: {line}", file=sys.stderr)
            return 1
        if len(groups) > 1 and groups[-1][0] == owner:
            groups[-1][1].append(line)
        else:
            groups.append((owner, [line]))
    lines = []
    for n, (role, members) in enumerate(groups):
        name = f"{n:02d}"
        (d / f"{name}.list").write_text("".join(m + "\n" for m in members), encoding="utf-8")
        lines.append(f"{name} {role}\n")
    (d / "plan.txt").write_text("".join(lines), encoding="utf-8")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] != "plan":
        print(__doc__, file=sys.stderr)
        return 2
    return plan(Path(argv[2]))


if __name__ == "__main__":
    sys.exit(main(sys.argv))
