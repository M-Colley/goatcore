#!/usr/bin/env python3
"""Check docs/security/threat-model.md against what goatcore ships (ADR 1312).

Fails, naming the row and the rule, when:
  1. a key under `components:` in ops/pins/fleet-pins.yaml has no row in the
     Components coverage table;
  2. a hop group in docs/design/validated-encryption-every-hop.md section 8.2
     has no row in the Hops coverage table, or that heading or table is gone;
  3. a coverage row names a component or hop group that does not exist, a
     section key no section declares, or a threat ID in no threats table;
  4. a threat row has a Control or Test cell that is blank, or that neither
     starts with `designed` / `not built` nor cites a repository path that
     exists; or any backticked path in the cell does not exist;
  5. a threat ID appears twice, or does not match its section's key; or a
     section other than Coverage has no `Key:` line, so its threats could not
     be checked. A table in a section whose header starts `ID` but is not
     ID | Threat | Control | Test fails rule 4.

Reads files only. `--self-test` runs the rules against planted documents.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
import tempfile
from pathlib import Path

DOC = "docs/security/threat-model.md"
PINS = "ops/pins/fleet-pins.yaml"
HOPS_DOC = "docs/design/validated-encryption-every-hop.md"
HOPS_HEADING = "### 8.2"
STATUS_WORDS = ("designed", "not built")
THREAT_HEADER = ["ID", "Threat", "Control", "Test"]
COMPONENT_HEADER = ["Component", "Sections", "Threats"]
HOP_HEADER = ["Hop group", "Sections", "Threats"]
KEY_LINE = re.compile(r"^Key: `([a-z][a-z0-9-]*)`\s*$")
PIN_KEY = re.compile(r"^  ([a-z0-9][a-z0-9-]*):\s*$")
TOP_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*:")
BACKTICK = re.compile(r"`([^`\s]+)`")
MD_LINK = re.compile(r"\]\(([^)\s#]+)(?:#[^)]*)?\)")


def cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def is_separator(line: str) -> bool:
    return bool(re.fullmatch(r"\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*", line.strip()))


def tables(lines: list[str]) -> list[tuple[int, list[str], list[tuple[int, list[str]]]]]:
    """Every markdown table: (header line number, header cells, [(line number, cells)])."""
    out = []
    i = 0
    while i < len(lines):
        if lines[i].lstrip().startswith("|") and i + 1 < len(lines) and is_separator(lines[i + 1]):
            header = cells(lines[i])
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                rows.append((j + 1, cells(lines[j])))
                j += 1
            out.append((i + 1, header, rows))
            i = j
        else:
            i += 1
    return out


def pinned_components(root: Path) -> list[str]:
    keys, inside = [], False
    for line in (root / PINS).read_text().splitlines():
        if line.startswith("components:"):
            inside = True
            continue
        if inside and TOP_KEY.match(line):
            break
        if inside:
            m = PIN_KEY.match(line)
            if m:
                keys.append(m.group(1))
    return keys


def hop_groups(root: Path, errors: list[str]) -> list[str]:
    lines = (root / HOPS_DOC).read_text().splitlines()
    start = next((i for i, l in enumerate(lines) if l.startswith(HOPS_HEADING + " ")), None)
    if start is None:
        errors.append(f"rule 2: {HOPS_DOC} has no heading '{HOPS_HEADING}'; the hop groups cannot be read")
        return []
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"^#{2,3} ", lines[i])), len(lines))
    found = tables(lines[start + 1:end])
    if not found or not found[0][2]:
        errors.append(f"rule 2: {HOPS_DOC} {HOPS_HEADING} holds no table rows; the hop groups cannot be read")
        return []
    return [r[0] for _, r in found[0][2] if r and r[0]]


def path_exists(root: Path, token: str) -> bool:
    token = re.sub(r":\d+(-\d+)?(,\d+(-\d+)?)*$", "", token).rstrip("/")
    return (root / token).exists()


def check_cell(root: Path, doc_dir: Path, where: str, name: str, cell: str, errors: list[str]) -> None:
    if not cell or cell in ("-", "—"):
        errors.append(f"rule 4: {where}: {name} is blank")
        return
    cited = False
    for token in BACKTICK.findall(cell):
        if "/" not in token:
            continue
        if path_exists(root, token):
            cited = True
        else:
            errors.append(f"rule 4: {where}: {name} cites `{token}`, which does not exist")
    for target in MD_LINK.findall(cell):
        if target.startswith(("http://", "https://")):
            continue
        if (doc_dir / target).exists():
            cited = True
        else:
            errors.append(f"rule 4: {where}: {name} links {target}, which does not exist")
    if not cited and not cell.lower().startswith(STATUS_WORDS):
        errors.append(f"rule 4: {where}: {name} cites no existing path and does not start with 'designed' or 'not built'")


def split_list(cell: str) -> list[str]:
    if cell in ("", "-", "—"):
        return []
    return [p.strip().strip("`") for p in cell.split(",") if p.strip()]


def check(root: Path) -> tuple[list[str], int]:
    errors: list[str] = []
    doc_path = root / DOC
    if not doc_path.exists():
        return [f"{DOC} does not exist"], 0
    lines = doc_path.read_text().splitlines()

    # Sections: each `## ` heading but Coverage, with its key line.
    sections: dict[str, tuple[int, int]] = {}
    heads = [i for i, l in enumerate(lines) if l.startswith("## ")]
    coverage = None
    for n, i in enumerate(heads):
        end = heads[n + 1] if n + 1 < len(heads) else len(lines)
        if lines[i].strip() == "## Coverage":
            coverage = (i, end)
            continue
        key = next((KEY_LINE.match(lines[j]).group(1) for j in range(i + 1, end) if KEY_LINE.match(lines[j])), None)
        if key is None:
            errors.append(f"rule 5: {DOC}:{i + 1}: section '{lines[i][3:].strip()}' has no Key: line, so its threats cannot be checked")
            continue
        if key in sections:
            errors.append(f"rule 3: section key `{key}` is declared twice (line {i + 1})")
        sections[key] = (i, end)

    # Threat rows, per section.
    ids: dict[str, int] = {}
    threats_in: dict[str, int] = {k: 0 for k in sections}
    for key, (start, end) in sections.items():
        for _, header, rows in tables(lines[start:end]):
            if header != THREAT_HEADER:
                if header[:1] == ["ID"]:
                    errors.append(f"rule 4: {DOC}: a threats table in section `{key}` has the header {' | '.join(header)}, not {' | '.join(THREAT_HEADER)}")
                continue
            for lineno, row in rows:
                lineno += start
                where = f"{DOC}:{lineno}"
                row = (row + [""] * 4)[:4]
                tid = row[0]
                if not re.fullmatch(rf"TM-{re.escape(key)}-\d+", tid):
                    errors.append(f"rule 5: {where}: ID '{tid}' is not TM-{key}-<n>")
                if tid in ids:
                    errors.append(f"rule 5: {where}: ID {tid} already used at line {ids[tid]}")
                ids[tid] = lineno
                threats_in[key] += 1
                check_cell(root, doc_path.parent, where, "Control", row[2], errors)
                check_cell(root, doc_path.parent, where, "Test", row[3], errors)

    if coverage is None:
        errors.append(f"rules 1-2: {DOC} has no '## Coverage' section")
        return errors, 0

    covered: dict[str, dict[str, list[str]]] = {"Components": {}, "Hops": {}}
    cov_lines = lines[coverage[0]:coverage[1]]
    for hline, header, rows in tables(cov_lines):
        kind = "Components" if header == COMPONENT_HEADER else "Hops" if header == HOP_HEADER else None
        if kind is None:
            continue
        for lineno, row in rows:
            lineno += coverage[0]
            row = (row + [""] * 3)[:3]
            name = row[0].strip("`")
            where = f"{DOC}:{lineno}"
            if name in covered[kind]:
                errors.append(f"rule 3: {where}: {name} has a second row")
            secs = split_list(row[1])
            covered[kind][name] = secs
            if not secs:
                errors.append(f"rule 3: {where}: {name} names no section")
            for s in secs:
                if s not in sections:
                    errors.append(f"rule 3: {where}: {name} names section `{s}`, which no section declares")
            for t in split_list(row[2]):
                if t not in ids:
                    errors.append(f"rule 3: {where}: {name} names threat {t}, which is in no threats table")

    components = pinned_components(root)
    if not components:
        errors.append(f"rule 1: {PINS} lists no components; the pin table cannot be read")
    for c in components:
        if c not in covered["Components"]:
            errors.append(f"rule 1: component `{c}` ({PINS}) has no row in the Components coverage table")
    for c in covered["Components"]:
        if c not in components:
            errors.append(f"rule 3: Components row `{c}` names no key under components: in {PINS}")

    hops = hop_groups(root, errors)
    for h in hops:
        if h not in covered["Hops"]:
            errors.append(f"rule 2: hop group '{h}' ({HOPS_DOC} {HOPS_HEADING}) has no row in the Hops coverage table")
    if hops:
        for h in covered["Hops"]:
            if h not in hops:
                errors.append(f"rule 3: Hops row '{h}' names no hop group in {HOPS_DOC} {HOPS_HEADING}")

    empty = sum(
        1
        for kind in covered.values()
        for secs in kind.values()
        if secs and all(threats_in.get(s, 0) == 0 for s in secs)
    )
    return errors, empty


# ---- self-test ---------------------------------------------------------------

PINS_OK = "goatnets: {}\ncomponents:\n  alpha:\n    var: a\n  beta:\n    var: b\nother: 1\n"
HOPS_OK = (
    "# Hops\n\n### 8.2 Hop groups\n\nText.\n\n| Hop group | Ends | Probes |\n|---|---|---|\n"
    "| One to two | a; b | x |\n| Two to three | b; c | y |\n\n## 9. Next\n"
)
DOC_OK = """# Threat model

## Edge
Key: `edge`

| ID | Threat | Control | Test |
|---|---|---|---|
| TM-edge-1 | A thing | `ops/ctl/guard.sh` | `tests/test_guard.py` |
| TM-edge-2 | Another | not built: design in [x](../adr/0001-x.md) | designed |

## State
Key: `state`

| ID | Threat | Control | Test |
|---|---|---|---|

## Coverage

### Components

| Component | Sections | Threats |
|---|---|---|
| `alpha` | `edge` | TM-edge-1 |
| `beta` | `state` | — |

### Hops

| Hop group | Sections | Threats |
|---|---|---|
| One to two | `edge` | TM-edge-1, TM-edge-2 |
| Two to three | `edge`, `state` | — |
"""


def _tree(doc: str = DOC_OK, pins: str = PINS_OK, hops: str = HOPS_OK) -> Path:
    root = Path(tempfile.mkdtemp(prefix="threat-model-selftest-"))
    for rel, text in (
        (DOC, doc),
        (PINS, pins),
        (HOPS_DOC, hops),
        ("ops/ctl/guard.sh", ""),
        ("tests/test_guard.py", ""),
        ("docs/adr/0001-x.md", ""),
    ):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


def self_test() -> int:
    cases = [
        ("a correct tree passes", {}, None),
        ("an unrowed component fails rule 1", {"pins": PINS_OK.replace("other: 1", "  gamma:\n    var: g\nother: 1")}, "rule 1: component `gamma`"),
        ("an unrowed hop group fails rule 2", {"hops": HOPS_OK.replace("\n\n## 9.", "\n| Three to four | c; d | z |\n\n## 9.")}, "rule 2: hop group 'Three to four'"),
        ("a missing 8.2 heading fails rule 2", {"hops": HOPS_OK.replace("### 8.2", "### 8.3")}, "rule 2:"),
        ("a removed component fails rule 3", {"pins": PINS_OK.replace("  beta:\n    var: b\n", "")}, "rule 3: Components row `beta`"),
        ("an undeclared section fails rule 3", {"doc": DOC_OK.replace("| `beta` | `state` |", "| `beta` | `fed` |")}, "section `fed`"),
        ("an unknown threat ID fails rule 3", {"doc": DOC_OK.replace("| `alpha` | `edge` | TM-edge-1 |", "| `alpha` | `edge` | TM-edge-9 |")}, "threat TM-edge-9"),
        ("a blank Test cell fails rule 4", {"doc": DOC_OK.replace("| `tests/test_guard.py` |", "|  |")}, "rule 4:"),
        ("a moved control fails rule 4", {"doc": DOC_OK.replace("`ops/ctl/guard.sh`", "`ops/ctl/moved.sh`")}, "`ops/ctl/moved.sh`, which does not exist"),
        ("a prose-only cell fails rule 4", {"doc": DOC_OK.replace("| designed |", "| checked by hand |")}, "cites no existing path"),
        ("a duplicate ID fails rule 5", {"doc": DOC_OK.replace("| TM-edge-2 |", "| TM-edge-1 |")}, "already used"),
        ("an ID with the wrong key fails rule 5", {"doc": DOC_OK.replace("| TM-edge-2 |", "| TM-state-2 |")}, "is not TM-edge-<n>"),
        ("a section with no Key: line fails", {"doc": DOC_OK.replace("## Coverage", "## Unkeyed boundary\n\n| ID | Threat | Control | Test |\n|---|---|---|---|\n| bogus | x |  |  |\n\n## Coverage")}, "has no Key: line"),
        ("a threats table with another header fails rule 4", {"doc": DOC_OK.replace("Key: `state`\n\n| ID | Threat | Control | Test |", "Key: `state`\n\n| ID | Threat | Control | Tests |")}, "not ID | Threat | Control | Test"),
    ]
    failed = 0
    for name, kwargs, expect in cases:
        root = _tree(**kwargs)
        try:
            errors, empty = check(root)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        joined = "\n".join(errors)
        ok = (not errors) if expect is None else (expect in joined)
        if expect is None and ok and empty != 1:
            ok, joined = False, f"expected 1 row with no threats yet, got {empty}"
        print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f"\n     {joined or 'no error raised'}"))
        failed += not ok
    print(f"check-threat-model self-test: {len(cases) - failed} of {len(cases)} pass")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    errors, empty = check(Path(args.root))
    for e in errors:
        print(f"check-threat-model: {e}", file=sys.stderr)
    if errors:
        print(f"check-threat-model: {len(errors)} problem(s); see ADR 1312", file=sys.stderr)
        return 1
    print(f"check-threat-model: ok; {empty} coverage row(s) name only sections with no threat rows yet")
    return 0


if __name__ == "__main__":
    sys.exit(main())
