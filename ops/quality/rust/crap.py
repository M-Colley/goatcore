#!/usr/bin/env python3
"""crap.py: the CRAP score of every Rust function in the crates/ workspace.

CRAP(fn) = comp^2 * (1 - cov)^3 + comp
  comp  cyclomatic complexity of the function, from rust-code-analysis-cli
        (the `cyclomatic.sum` of its space: the function plus any closures in it)
  cov   line coverage of the function, 0..1: lines in its span that the test run
        executed, over lines in its span that carry coverage counters (lcov from
        cargo-llvm-cov). A function with no counted line (never instantiated,
        compiled out) counts as coverage 0.

Functions inside a `#[cfg(test)]` module, and files that a `#[cfg(test)] mod x;`
declaration pulls in, are test code and are left out.

Usage (from the repository root):
  crap.py report --lcov LCOV [--top N] [--json OUT]
  crap.py check  --lcov LCOV [--base REF] [--baseline ops/quality/rust/baseline.json]
  crap.py baseline --lcov LCOV [--baseline ops/quality/rust/baseline.json]
  crap.py --self-test

`check` fails (exit 1) when
  - a function baseline.json does not list has CRAP over the threshold. The
    baseline lists every function over it, so this one is new, changed, renamed
    or lost tests since; or
  - a function baseline.json lists has a CRAP more than 1% higher than the
    recorded one;
and, in both cases, under 80% of its lines are covered. At 80% or more the
function is printed as `COVERED:` and does not fail the check.
With --base, a local check of one branch, an unlisted function counts only when
its span touches a line changed against REF. The nightly run does not give it:
a rename or a lost test changes no line of the function.
`baseline` rewrites the `crap` section of baseline.json from this measurement.
A row may carry a `reason`, written by hand: why its function has no tests.
`baseline` keeps it.
Every command needs rust-code-analysis-cli on PATH (version in baseline.json).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CRATES = ROOT / "crates"
BASELINE = ROOT / "ops/quality/rust/baseline.json"
# At this line coverage or more, a CRAP over its limit is printed and does not fail `check`.
COVERED = 0.80


def crap(comp: float, cov: float) -> float:
    return comp * comp * (1.0 - cov) ** 3 + comp


# ---------------------------------------------------------------- test code


def _strip_code(src: str) -> str:
    """Blank out comments, string and char literals, keeping newlines and length,
    so braces in them do not count."""
    out = list(src)
    i, n = 0, len(src)

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
        elif src.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if src.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif src.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            blank(i, j)
            i = j
        elif c == "r" and re.match(r'r#*"', src[i:i + 300]) and (i == 0 or not (src[i - 1].isalnum() or src[i - 1] == "_")):
            hashes = re.match(r'r(#*)"', src[i:]).group(1)
            end = src.find('"' + hashes, i + len(hashes) + 2)
            end = n if end < 0 else end + 1 + len(hashes)
            blank(i, end)
            i = end
        elif c == '"':
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            blank(i, j + 1)
            i = j + 1
        elif c == "'":
            m = re.match(r"'(\\(x[0-9a-fA-F]{2}|u\{[0-9a-fA-F]+\}|.)|[^\\'])'", src[i:i + 12])
            if m:
                blank(i, i + m.end())
                i += m.end()
            else:  # a lifetime
                i += 1
        else:
            i += 1
    return "".join(out)


CFG_TEST = re.compile(
    r"#\[cfg\(test\)\]\s*(?:#\[[^\]]*\]\s*)*(?:pub(?:\([^)]*\))?\s+)?"
    r"(?:mod\s+(\w+)\s*([;{])|(?:(?:const|async|unsafe)\s+)*fn\s+\w+)")


def test_ranges(src: str) -> tuple[list[tuple[int, int]], list[str]]:
    """Line ranges of `#[cfg(test)] mod x { ... }` blocks and `#[cfg(test)] fn`
    items, and the names of `#[cfg(test)] mod x;` declarations."""
    code = _strip_code(src)
    ranges, decls = [], []
    for m in CFG_TEST.finditer(code):
        if m.group(2) == ";":
            decls.append(m.group(1))
            continue
        j = m.end()
        if m.group(2) is None:  # a function: its body starts at the next brace
            j = code.find("{", j)
            if j < 0:
                continue
            j += 1
        depth = 1
        while j < len(code) and depth:
            if code[j] == "{":
                depth += 1
            elif code[j] == "}":
                depth -= 1
            j += 1
        ranges.append((code.count("\n", 0, m.start()) + 1, code.count("\n", 0, j) + 1))
    return ranges, decls


def test_only_files(files: list[Path]) -> set[Path]:
    """Files a `#[cfg(test)] mod x;` declaration pulls in, and everything under them."""
    out: set[Path] = set()
    for f in files:
        _, decls = test_ranges(f.read_text(encoding="utf-8", errors="replace"))
        base = f.parent if f.name in ("main.rs", "lib.rs", "mod.rs") else f.parent / f.stem
        for d in decls:
            out.add(base / f"{d}.rs")
            out.add(base / d)
    return out


# ---------------------------------------------------------------- inputs


def source_files() -> list[Path]:
    return sorted(p for p in CRATES.glob("*/src/**/*.rs") if "/target/" not in str(p))


def rca(paths: list[Path]) -> list[dict]:
    """rust-code-analysis-cli on each file: one JSON object per file."""
    from concurrent.futures import ThreadPoolExecutor

    def one(p: Path) -> dict:
        r = subprocess.run(["rust-code-analysis-cli", "-m", "-O", "json", "-p", str(p)],
                           check=True, capture_output=True, text=True)
        o = json.loads(r.stdout)
        o["name"] = str(p)
        return o

    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as ex:
        return list(ex.map(one, paths))


def functions(objs: list[dict], skip_files: set[Path]) -> list[dict]:
    out = []
    for o in objs:
        path = Path(o["name"]).resolve()
        if any(path == s or s in path.parents for s in skip_files):
            continue
        rel = str(path.relative_to(CRATES))
        src = path.read_text(encoding="utf-8", errors="replace")
        tranges, _ = test_ranges(src)

        def walk(space: dict, prefix: list[str]) -> None:
            for s in space.get("spaces", []):
                kind, name = s.get("kind"), s.get("name") or ""
                named = name and not name.startswith("<")
                if kind == "function" and named:
                    a, b = s["start_line"], s["end_line"]
                    if not any(ta <= a and b <= tb for ta, tb in tranges):
                        out.append({
                            "file": rel,
                            "function": "::".join(prefix + [name]),
                            "start": a,
                            "end": b,
                            "complexity": int(s["metrics"]["cyclomatic"]["sum"]),
                        })
                    walk(s, prefix + [name])
                elif kind in ("impl", "trait") and named:
                    walk(s, prefix + [name])
                else:
                    walk(s, prefix)

        walk(o, [])
    # the same name twice in a file (two impls of a trait for one type): number them
    seen: dict[tuple[str, str], int] = {}
    for f in sorted(out, key=lambda f: (f["file"], f["start"])):
        k = (f["file"], f["function"])
        seen[k] = seen.get(k, 0) + 1
        if seen[k] > 1:
            f["function"] += f"#{seen[k]}"
    return out


def lcov(path: Path) -> dict[str, dict[int, int]]:
    hits: dict[str, dict[int, int]] = {}
    cur = None
    for line in path.read_text().splitlines():
        if line.startswith("SF:"):
            p = Path(line[3:]).resolve()
            try:
                cur = hits.setdefault(str(p.relative_to(CRATES)), {})
            except ValueError:
                # a copy of crates/ elsewhere (cargo-mutants, CI cache): keep the part after crates/
                m = re.search(r"(?:^|/)crates/(.+)$", line[3:])
                cur = hits.setdefault(m.group(1), {}) if m else None
        elif line.startswith("DA:") and cur is not None:
            ln, cnt = line[3:].split(",")[:2]
            cur[int(ln)] = max(cur.get(int(ln), 0), int(float(cnt)))
    return hits


def measure(lcov_path: Path) -> list[dict]:
    files = source_files()
    fns = functions(rca(files), test_only_files(files))
    hits = lcov(lcov_path)
    for f in fns:
        h = hits.get(f["file"], {})
        lines = [h[i] for i in range(f["start"], f["end"] + 1) if i in h]
        f["coverage"] = round(sum(1 for c in lines if c > 0) / len(lines), 4) if lines else 0.0
        f["crap"] = round(crap(f["complexity"], f["coverage"]), 2)
    fns.sort(key=lambda f: (-f["crap"], f["file"], f["function"]))
    return fns


def changed_lines(base: str) -> dict[str, set[int]]:
    diff = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "-U0", "--relative=crates", f"{base}...HEAD", "--", "crates"],
        # a changed test fixture can hold bytes that are not UTF-8; only the headers are read
        check=True, capture_output=True, encoding="utf-8", errors="replace").stdout
    out: dict[str, set[int]] = {}
    cur = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            cur = None if line[4:] == "/dev/null" else out.setdefault(line[6:], set())
        elif line.startswith("@@") and cur is not None:
            m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", line)
            a, n = int(m.group(1)), int(m.group(2) or 1)
            # a pure deletion marks the line after it, so the function it was in counts as changed
            cur.update(range(a, a + n) if n else (a,))
    return out


def table(fns: list[dict], top: int) -> str:
    rows = [f"{'CRAP':>9} {'comp':>5} {'cov':>6}  file:function"]
    for f in fns[:top]:
        rows.append(f"{f['crap']:9.1f} {f['complexity']:5d} {f['coverage']:6.1%}  {f['file']}:{f['function']}")
    return "\n".join(rows)


# ---------------------------------------------------------------- commands


def cmd_report(a) -> int:
    fns = measure(Path(a.lcov))
    print(table(fns, a.top))
    thr = json.loads(Path(a.baseline).read_text())["crap"]["threshold"]
    print(f"\n{len(fns)} functions, {sum(1 for f in fns if f['crap'] > thr)} over CRAP {thr}")
    if a.json:
        Path(a.json).write_text(json.dumps(fns, indent=1) + "\n")
    return 0


def cmd_check(a) -> int:
    base = json.loads(Path(a.baseline).read_text())
    thr = base["crap"]["threshold"]
    listed = {(f["file"], f["function"]): f["crap"] for f in base["crap"]["functions"]}
    fns = measure(Path(a.lcov))
    changed = changed_lines(a.base) if a.base else {}

    def touches(f: dict) -> bool:
        return bool(changed.get(f["file"], set()) & set(range(f["start"], f["end"] + 1)))

    bad, covered = [], []
    for f in fns:
        k = (f["file"], f["function"])
        # 1% for run-to-run noise in coverage (a test's timing can take another branch)
        if k in listed and f["crap"] > listed[k] * 1.01 + 0.01:
            why = f"CRAP {f['crap']} rose above its baseline {listed[k]}"
        elif k not in listed and f["crap"] > thr and (not a.base or touches(f)):
            why = f"(not in the baseline) CRAP {f['crap']} > {thr}"
        else:
            continue
        (covered if f["coverage"] >= COVERED else bad).append(
            f"{f['file']}:{f['function']} {why} (complexity {f['complexity']}, coverage {f['coverage']:.2%})")
    if a.base:
        touched = [f for f in fns if touches(f)]
        print(f"functions changed against {a.base}: {len(touched)}")
        if touched:
            print(table(touched, 40))
    for c in covered:
        print("COVERED:", c)
    for b in bad:
        print("FAIL:", b)
    print(f"{len(bad)} over their limit and under {COVERED:.0%} coverage (red), "
          f"{len(covered)} over it at {COVERED:.0%} or more (printed only)")
    return 1 if bad else 0


def cmd_baseline(a) -> int:
    path = Path(a.baseline)
    base = json.loads(path.read_text())
    thr = base["crap"]["threshold"]
    fns = measure(Path(a.lcov))
    base["crap"]["measured_at"] = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    reasons = {(f["file"], f["function"]): {"reason": f["reason"]} for f in base["crap"]["functions"] if "reason" in f}
    base["crap"]["functions"] = [
        {k: f[k] for k in ("file", "function", "complexity", "coverage", "crap")}
        | reasons.get((f["file"], f["function"]), {}) for f in fns if f["crap"] > thr]
    path.write_text(json.dumps(base, indent=2) + "\n")
    print(f"{len(base['crap']['functions'])} functions over CRAP {thr} written to {path}")
    return 0


def self_test() -> int:
    assert crap(1, 1.0) == 1 and crap(10, 0.0) == 110 and abs(crap(10, 0.5) - 22.5) < 1e-9
    src = '''fn a() { let s = "}"; let c = '}'; }
// }
#[cfg(test)]
mod tests {
    fn t<'a>(x: &'a str) { let r = r#"{"#; }
}
#[cfg(test)] mod helpers;
fn b() {}
#[cfg(test)]
pub(crate) fn only_in_tests(x: Vec<u8>) -> usize {
    x.len()
}
'''
    ranges, decls = test_ranges(src)
    assert ranges == [(3, 6), (9, 12)], ranges
    assert decls == ["helpers"], decls
    print("crap.py: self-test ok")
    return 0


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("report", "check", "baseline"):
        s = sub.add_parser(name)
        s.add_argument("--lcov", required=True)
        s.add_argument("--baseline", default=str(BASELINE))
        if name == "report":
            s.add_argument("--top", type=int, default=25)
            s.add_argument("--json")
        if name == "check":
            s.add_argument("--base")
    a = p.parse_args()
    return {"report": cmd_report, "check": cmd_check, "baseline": cmd_baseline}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
