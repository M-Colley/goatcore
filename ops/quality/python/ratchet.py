#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""ratchet.py: baseline.json and quality.toml may only tighten against the base branch's.

crap.py and mutate.py judge a tree against the baseline.json and quality.toml
in that tree, so a change could loosen the numbers it is judged by. No workflow
runs this: it is a local tool an author or reviewer runs on a change that edits
either file (quality-python.yml is report-only, nightly and on demand). It
reads both files at merge-base(REF, HEAD) and refuses (exit 1) when, in the
changed tree:

  baseline.json
    - crap_threshold rose;
    - a listed CRAP value rose;
    - a CRAP row was added for a file the change touches (a row added for a file
      the change leaves alone records the base's code: a re-measure);
    - a mutation scope was dropped, or its score fell.
  quality.toml
    - an exclude-operators pattern or a measure.skip entry was added;
    - a scope was dropped, or a file left a scope;
    - a scope's tests lost one, or its command (or a file's command) no longer
      starts with the base's (a test may be added, never taken away);
    - a scope's timeout was added or lowered.
A command that keeps the base's and appends a failing step is caught by
mutate.py check, which refuses a scope whose tests fail unmutated.

No baseline.json at the merge base: nothing to compare with, exit 0.

usage:
  ratchet.py --base REF [--root DIR]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASELINE = HERE / "baseline.json"
CONFIG = HERE / "quality.toml"
EPSILON = 1e-9


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def baseline_problems(base: dict, head: dict, touched_files: set[str]) -> list[str]:
    out = []
    bt, ht = base.get("crap_threshold", 30), head.get("crap_threshold", 30)
    if ht > bt + EPSILON:
        out.append(f"crap_threshold rose: {bt} -> {ht}")
    bc, hc = base.get("crap", {}), head.get("crap", {})
    for key, value in sorted(hc.items()):
        if key in bc:
            if value > bc[key] + EPSILON:
                out.append(f"CRAP raised: {key} {bc[key]} -> {value}")
        elif key.split("::", 1)[0] in touched_files:
            out.append(f"CRAP row added for a file this change touches: {key} {value}")
    bm, hm = base.get("mutation", {}), head.get("mutation", {})
    for name, entry in sorted(bm.items()):
        floor = (entry or {}).get("score")
        if name not in hm:
            out.append(f"mutation scope dropped from the baseline: {name}")
            continue
        now = (hm[name] or {}).get("score")
        if floor is not None and (now is None or now + EPSILON < floor):
            out.append(f"mutation score lowered: {name} {floor} -> {now}")
    return out


def config_problems(base: dict, head: dict) -> list[str]:
    out = []
    added = set(head.get("mutation", {}).get("exclude-operators", [])) - set(
        base.get("mutation", {}).get("exclude-operators", []))
    out += [f"exclude-operators pattern added: {p}" for p in sorted(added)]
    skips = set(head.get("measure", {}).get("skip", {})) - set(base.get("measure", {}).get("skip", {}))
    out += [f"measure.skip entry added: {p}" for p in sorted(skips)]
    bs, hs = base.get("scope", {}), head.get("scope", {})
    for name, b in sorted(bs.items()):
        h = hs.get(name)
        if h is None:
            out.append(f"scope dropped from quality.toml: {name}")
            continue
        for f in sorted(set(b.get("files", [])) - set(h.get("files", []))):
            out.append(f"file left scope {name}: {f}")
        for t in sorted(set(b.get("tests", [])) - set(h.get("tests", []))):
            out.append(f"test left scope {name}: {t}")
        if "command" in b and not str(h.get("command", "")).startswith(b["command"]):
            out.append(f"scope {name}'s command no longer starts with the base's: {b['command']!r}")
        bt, ht = b.get("timeout"), h.get("timeout")
        if ht is not None and (bt is None or ht < bt):
            out.append(f"scope {name}'s timeout added or lowered: {bt} -> {ht} (a short bound times every mutant out)")
        for f, cmd in sorted((b.get("commands") or {}).items()):
            if not str((h.get("commands") or {}).get(f, "")).startswith(cmd):
                out.append(f"scope {name}'s command for {f} no longer starts with the base's: {cmd!r}")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", required=True)
    ap.add_argument("--root", default=str(HERE.parents[2]))
    args = ap.parse_args(argv)
    root = Path(args.root)
    mb = git(root, "merge-base", args.base, "HEAD")
    if mb.returncode:
        print(f"ratchet.py: no merge base with {args.base}: {mb.stderr.strip()}", file=sys.stderr)
        return 2
    mb = mb.stdout.strip()

    def at_base(path: Path) -> str | None:
        r = git(root, "show", f"{mb}:{path.resolve().relative_to(root.resolve()).as_posix()}")
        return r.stdout if r.returncode == 0 else None

    base_json = at_base(BASELINE)
    if base_json is None:
        print(f"ratchet.py: {mb[:9]} has no baseline.json: nothing to compare with")
        return 0
    touched = set(git(root, "diff", "--name-only", f"{mb}...HEAD", "--", "*.py").stdout.split())
    problems = baseline_problems(json.loads(base_json), json.loads(BASELINE.read_text()), touched)
    base_toml = at_base(CONFIG)
    if base_toml is not None:
        problems += config_problems(tomllib.loads(base_toml), tomllib.loads(CONFIG.read_text()))
    for p in problems:
        print(p)
    print(f"ratchet.py: baseline.json and quality.toml against {mb[:9]}: {'refused' if problems else 'no looser'}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
