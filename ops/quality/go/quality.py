#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""quality.py: the Go mutation score and CRAP checks against ops/quality/go/baseline.json.

Two subcommands, each fed by files the shell drivers beside it write:

  score  reads gremlins JSON reports, one per scope (<scope>.json), and
         prints per scope: mutants total, killed, lived, not covered,
         timed out, not viable, and the score
             killed / (killed + lived + not covered)
         A lived or not-covered mutant is a missed one: the tests pass with
         it in place. Timeouts and unviable mutants are counted apart and
         do not enter the score. It exits 1 when a scope's score is below
         the score recorded for it in the baseline.

  crap   joins per-function cyclomatic complexity (gocyclo) with
         per-function statement coverage (`go tool cover -func`) and
         computes   CRAP = comp^2 * (1 - cov)^3 + comp.
         It prints the top offenders and exits 1 when
           - a function new or changed against --base is over the threshold,
           - a function over the threshold is not listed in the baseline, or
           - a listed function's CRAP rose above its baseline value.
         Only modules measured in this run are judged against the baseline.

  ratchet  compares baseline.json and scopes.tsv with the versions at
         merge-base(REF, HEAD), so a change cannot loosen the numbers it is
         judged by. No workflow runs it (quality-go.yml is report-only,
         nightly and on demand): it is a local tool for an author or reviewer. It exits 1 when the CRAP threshold rose, a scope was
         dropped from the baseline or scopes.tsv (or its module or package
         changed), a scope's score fell, a listed CRAP value rose, or a CRAP
         row was added for a module whose Go code the change touches. A row
         added for a module the change leaves alone records main's code (a
         re-measure) and is allowed.

--write records the measured numbers in the baseline instead of judging them.

Usage:
  quality.py score   --results DIR [--baseline FILE] [--write]
  quality.py crap    --data DIR [--base REF] [--baseline FILE] [--top N] [--write]
  quality.py ratchet --base REF [--root DIR]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_BASELINE = HERE / "baseline.json"
EPSILON = 1e-9

# ---------------------------------------------------------------- baseline


def load_baseline(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text())
    return {"crap_threshold": 30, "scopes": {}, "crap": {}}


def save_baseline(path: Path, data: dict) -> None:
    data["crap"] = dict(sorted(data.get("crap", {}).items()))
    data["scopes"] = dict(sorted(data.get("scopes", {}).items()))
    path.write_text(json.dumps(data, indent=2) + "\n")


# ---------------------------------------------------------------- mutation score

STATUS_KEYS = {
    "KILLED": "killed",
    "LIVED": "lived",
    "NOT COVERED": "not_covered",
    "TIMED OUT": "timed_out",
    "NOT VIABLE": "not_viable",
}


def tally(report: dict) -> tuple[dict, list[str]]:
    """Count a gremlins report's mutants by outcome; list the missed ones."""
    counts = {k: 0 for k in STATUS_KEYS.values()}
    missed: list[str] = []
    for f in report.get("files") or []:
        for m in f.get("mutations") or []:
            key = STATUS_KEYS.get(m.get("status", ""))
            if key is None:
                continue
            counts[key] += 1
            if key in ("lived", "not_covered"):
                missed.append(f"{f.get('file_name')}:{m.get('line')}:{m.get('column')} {m.get('type')} {m.get('status')}")
    counts["total"] = sum(counts[k] for k in STATUS_KEYS.values())
    caught, miss = counts["killed"], counts["lived"] + counts["not_covered"]
    counts["score"] = round(caught / (caught + miss), 4) if caught + miss else None
    return counts, missed


def cmd_score(args: argparse.Namespace) -> int:
    base = load_baseline(args.baseline)
    scopes = base.setdefault("scopes", {})
    failed = False
    rows = []
    for path in sorted(Path(args.results).glob("*.json")):
        scope = path.stem
        counts, missed = tally(json.loads(path.read_text()))
        floor = (scopes.get(scope) or {}).get("score")
        verdict = "ok"
        if args.write:
            entry = scopes.setdefault(scope, {})
            entry.update(counts)
            verdict = "recorded"
        elif floor is not None and counts["score"] is not None and counts["score"] + EPSILON < floor:
            verdict = f"BELOW BASELINE {floor}"
            failed = True
        rows.append((scope, counts, verdict, missed))
    print(f"{'scope':40} {'total':>6} {'killed':>6} {'lived':>6} {'nocov':>6} {'tmout':>6} {'unviab':>6} {'score':>7}  verdict")
    for scope, c, verdict, _ in rows:
        s = "-" if c["score"] is None else f"{c['score']:.4f}"
        print(f"{scope:40} {c['total']:>6} {c['killed']:>6} {c['lived']:>6} {c['not_covered']:>6} {c['timed_out']:>6} {c['not_viable']:>6} {s:>7}  {verdict}")
    for scope, _, _, missed in rows:
        for line in missed[: args.list_missed]:
            print(f"missed  {scope}  {line}")
    if args.write:
        save_baseline(args.baseline, base)
    return 1 if failed else 0


# ---------------------------------------------------------------- CRAP

COVER_LINE = re.compile(r"^(?P<file>\S+?\.go):(?P<line>\d+):\s+(?P<func>\S+)\s+(?P<pct>[\d.]+)%$")
CYCLO_LINE = re.compile(r"^(?P<comp>\d+)\s+\S+\s+(?P<func>\S+)\s+(?P<file>\S+?\.go):(?P<line>\d+):\d+$")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(?P<start>\d+)(?:,(?P<count>\d+))? @@")


def crap_value(comp: int, cov: float) -> float:
    return comp * comp * (1.0 - cov) ** 3 + comp


def module_path(gomod: Path) -> str:
    for line in gomod.read_text().splitlines():
        if line.startswith("module "):
            return line.split()[1]
    raise ValueError(f"no module line in {gomod}")


def func_end(lines: list[str], start: int) -> int:
    """Last line of the top-level func starting at 1-based `start` (gofmt layout)."""
    first = lines[start - 1].rstrip()
    if first.endswith("}"):
        return start
    for i in range(start, len(lines)):
        if lines[i].rstrip() == "}":
            return i + 1
    return len(lines)


def measure_module(root: Path, module: str, cover_txt: str, cyclo_txt: str) -> list[dict]:
    """One row per function of `module` (repo-relative dir): key, comp, cov, crap, span."""
    modpath = module_path(root / module / "go.mod")
    cov: dict[tuple[str, int], float] = {}
    for line in cover_txt.splitlines():
        m = COVER_LINE.match(line.strip())
        if not m or not m["file"].startswith(modpath + "/"):
            continue
        rel = f"{module}/{m['file'][len(modpath) + 1:]}"
        cov[(rel, int(m["line"]))] = float(m["pct"]) / 100.0
    rows: list[dict] = []
    seen: dict[str, int] = {}
    sources: dict[str, list[str]] = {}
    for line in cyclo_txt.splitlines():
        m = CYCLO_LINE.match(line.strip())
        if not m or m["file"].endswith("_test.go"):
            continue
        f = m["file"][2:] if m["file"].startswith("./") else m["file"]
        rel = f"{module}/{f}"
        start = int(m["line"])
        if rel not in sources:
            sources[rel] = (root / rel).read_text().splitlines()
        key = f"{rel}:{m['func']}"
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            key = f"{key}#{seen[key]}"
        comp = int(m["comp"])
        c = cov.get((rel, start), 0.0)
        rows.append({
            "key": key, "file": rel, "start": start, "end": func_end(sources[rel], start),
            "comp": comp, "cov": c, "crap": round(crap_value(comp, c), 2),
        })
    return rows


def changed_lines(root: Path, base: str) -> dict[str, set[int]]:
    """New-side line numbers touched per .go file between merge-base(base, HEAD) and HEAD."""
    out = subprocess.run(
        ["git", "-C", str(root), "diff", "-U0", "--no-color", f"{base}...HEAD", "--", "*.go"],
        check=True, capture_output=True, text=True,
    ).stdout
    return parse_diff(out)


def parse_diff(diff: str) -> dict[str, set[int]]:
    touched: dict[str, set[int]] = {}
    cur = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else None
            continue
        m = HUNK.match(line)
        if m and cur:
            start = int(m["start"])
            count = 1 if m["count"] is None else int(m["count"])
            # a pure deletion (count 0) touches the line it sits at
            touched.setdefault(cur, set()).update(range(start, start + max(count, 1)))
    return touched


def judge_crap(rows: list[dict], baseline: dict, threshold: float, touched: dict[str, set[int]] | None) -> list[str]:
    problems: list[str] = []
    listed = baseline.get("crap", {})
    for r in rows:
        over = r["crap"] > threshold
        if touched is not None and over:
            lines = touched.get(r["file"], set())
            if any(r["start"] <= n <= r["end"] for n in lines):
                problems.append(f"changed function over CRAP {threshold:g}: {r['key']} crap={r['crap']} comp={r['comp']} cov={r['cov']:.2f}")
                continue
        if over and r["key"] not in listed:
            problems.append(f"function over CRAP {threshold:g} not in the baseline: {r['key']} crap={r['crap']}")
        elif r["key"] in listed and r["crap"] > listed[r["key"]] + EPSILON:
            problems.append(f"CRAP rose: {r['key']} {listed[r['key']]} -> {r['crap']}")
    return problems


def cmd_crap(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    base = load_baseline(args.baseline)
    threshold = float(base.get("crap_threshold", 30))
    data = Path(args.data)
    rows: list[dict] = []
    modules: list[str] = []
    for modfile in sorted(data.glob("*.module")):
        module = modfile.read_text().strip()
        slug = modfile.stem
        modules.append(module)
        rows += measure_module(root, module, (data / f"{slug}.cover").read_text(), (data / f"{slug}.cyclo").read_text())
    if not modules:
        print(f"no measured modules in {data}", file=sys.stderr)
        return 2
    rows.sort(key=lambda r: -r["crap"])
    print(f"{'CRAP':>9} {'comp':>5} {'cov':>6}  function")
    for r in rows[: args.top]:
        print(f"{r['crap']:>9.1f} {r['comp']:>5} {r['cov'] * 100:>5.1f}%  {r['key']}")
    over = [r for r in rows if r["crap"] > threshold]
    print(f"{len(rows)} functions in {len(modules)} module(s); {len(over)} over CRAP {threshold:g}")
    if args.write:
        crap = base.setdefault("crap", {})
        for k in [k for k in crap if any(k.startswith(m + "/") for m in modules)]:
            del crap[k]
        for r in over:
            crap[r["key"]] = r["crap"]
        save_baseline(args.baseline, base)
        return 0
    touched = changed_lines(root, args.base) if args.base else None
    problems = judge_crap(rows, base, threshold, touched)
    for p in problems:
        print(p)
    return 1 if problems else 0


# ---------------------------------------------------------------- ratchet

SCOPES_TSV = HERE / "scopes.tsv"


def parse_scopes(text: str) -> dict[str, tuple[str, ...]]:
    """scopes.tsv: scope -> the rest of its row."""
    out: dict[str, tuple[str, ...]] = {}
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        cols = line.split("\t")
        out[cols[0]] = tuple(c.strip() for c in cols[1:])
    return out


def ratchet(base: dict, head: dict, base_scopes: dict, head_scopes: dict, touched_modules: set[str]) -> list[str]:
    """Why the head's baseline and scopes are looser than the base's; empty when they are not."""
    problems: list[str] = []
    bt, ht = base.get("crap_threshold", 30), head.get("crap_threshold", 30)
    if ht > bt + EPSILON:
        problems.append(f"crap_threshold rose: {bt} -> {ht}")
    for name, row in base_scopes.items():
        if name not in head_scopes:
            problems.append(f"scope dropped from scopes.tsv: {name}")
        elif head_scopes[name] != row:
            problems.append(f"scope changed in scopes.tsv: {name} {row} -> {head_scopes[name]}")
    bs, hs = base.get("scopes", {}), head.get("scopes", {})
    for name, entry in bs.items():
        floor = (entry or {}).get("score")
        if name not in hs:
            problems.append(f"scope dropped from the baseline: {name}")
            continue
        now = (hs[name] or {}).get("score")
        if floor is not None and (now is None or now + EPSILON < floor):
            problems.append(f"score lowered: {name} {floor} -> {now}")
    bc, hc = base.get("crap", {}), head.get("crap", {})
    for key, value in hc.items():
        if key in bc:
            if value > bc[key] + EPSILON:
                problems.append(f"CRAP raised: {key} {bc[key]} -> {value}")
        elif any(key.startswith(m + "/") for m in touched_modules):
            problems.append(f"CRAP row added for a module this change touches: {key} {value}")
    return problems


def git_show(root: Path, ref: str, path: Path) -> str | None:
    rel = path.resolve().relative_to(root.resolve()).as_posix()
    r = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{rel}"], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def cmd_ratchet(args: argparse.Namespace) -> int:
    root = Path(args.root)
    mb = subprocess.run(["git", "-C", str(root), "merge-base", args.base, "HEAD"],
                        check=True, capture_output=True, text=True).stdout.strip()
    base_text = git_show(root, mb, DEFAULT_BASELINE)
    if base_text is None:
        print(f"ratchet: {mb[:9]} has no baseline.json: nothing to compare with")
        return 0
    base = json.loads(base_text)
    head = load_baseline(DEFAULT_BASELINE)
    base_scopes = parse_scopes(git_show(root, mb, SCOPES_TSV) or "")
    head_scopes = parse_scopes(SCOPES_TSV.read_text()) if SCOPES_TSV.exists() else {}
    modules = {str(m.parent.relative_to(root)) for m in root.glob("**/go.mod") if "/vendor/" not in str(m)}
    touched = {m for m in modules for f in changed_lines(root, args.base) if f.startswith(m + "/")}
    problems = ratchet(base, head, base_scopes, head_scopes, touched)
    for p in problems:
        print(p)
    print(f"ratchet: baseline and scopes against {mb[:9]}: {'refused' if problems else 'no looser'}")
    return 1 if problems else 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score")
    s.add_argument("--results", required=True)
    s.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    s.add_argument("--write", action="store_true")
    s.add_argument("--list-missed", type=int, default=200)
    c = sub.add_parser("crap")
    c.add_argument("--data", required=True)
    c.add_argument("--root", default=str(HERE.parents[2]))
    c.add_argument("--base")
    c.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    c.add_argument("--top", type=int, default=15)
    c.add_argument("--write", action="store_true")
    r = sub.add_parser("ratchet")
    r.add_argument("--base", required=True)
    r.add_argument("--root", default=str(HERE.parents[2]))
    args = ap.parse_args(argv)
    return {"score": cmd_score, "crap": cmd_crap, "ratchet": cmd_ratchet}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
