#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""mutate.py: mutation testing of goatcore's Python with cosmic-ray, per named
scope or on the lines a change touched, and the check against the baseline.

A scope (quality.toml, [scope.NAME]) is a set of source files and the tests
that carry them, given one of three ways:
  tests = [...]                  pytest over these files, for every file of the scope
  command = "..."                one shell command for every file of the scope
  command = "... {file} ..."     one command per file ({file} is the file's path)
  [scope.NAME.commands]          a command of its own for each file (file = "command")
cosmic-ray makes each mutant (one operator at one place), runs the tests
against it, and records the outcome:

  caught      a test failed                         (cosmic-ray: killed)
  missed      every test passed                     (cosmic-ray: survived)
  timeout     the tests ran past the bound          (cosmic-ray: killed, output "timeout")
  unviable    the mutant could not be run           (cosmic-ray: incompetent)

score = caught / (caught + missed). Timeouts and unviable mutants are listed
apart and count in neither. The operators [mutation] exclude-operators names
are not run: they rewrite an operator into one that raises a TypeError at
once (`%` on a string into `>>`), which says nothing about the tests.

usage:
  mutate.py list
  mutate.py matrix                                 the scheduled run's jobs, JSON
  mutate.py scope NAME [--shard K/N] [--workers N] [--out DIR]
  mutate.py changed --base REF [--workers N] [--out DIR]
  mutate.py check --results DIR [--baseline baseline.json] [--merged OUT] [--every-scope]

`scope` mutates every file of the scope (shard K of N: every Nth mutant from the
Kth, in a fixed order). `changed` mutates the lines that changed against REF in
every changed file that belongs to a scope. Both write DIR/<scope>.<K>of<N>.json:
counts per file, and each missed mutant with its line and diff. `check` merges
the shards of each scope and refuses (exit 1) when a scope scores below its
baseline, the mutants on a change's lines score below the baseline of the
file's scope, a scope run in shards lacks one, (with --every-scope) a scope
has no result, a scope's tests failed unmutated ("not mutated"), or every mutant
of a scope with a baseline timed out. A line marked "# pragma: no mutate" (an equivalent mutant a
person has read) is not mutated. Workers run in hard-linked copies of the tree (`cp -al`, Linux),
one per worker; every file of the scope is a real copy there.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "quality.toml"
DEFAULT_BASELINE = HERE / "baseline.json"
COUNTS = ("caught", "missed", "timeout", "unviable", "error")


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def units(scope: dict, files: list[str]) -> list[tuple[list[str], str]]:
    """(files, test command) pairs: one cosmic-ray session each."""
    if "commands" in scope:
        return [([f], "bash -c " + shlex.quote(scope["commands"][f])) for f in files]
    if "command" in scope and "{file}" in scope["command"]:
        return [([f], "bash -c " + shlex.quote(scope["command"].replace("{file}", f))) for f in files]
    if "command" in scope:
        return [(files, "bash -c " + shlex.quote(scope["command"]))]
    return [(files, "python -m pytest -x -q -p no:cacheprovider " + " ".join(shlex.quote(t) for t in scope["tests"]))]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def changed_lines(root: Path, base: str) -> dict[str, set[int]]:
    out: dict[str, set[int]] = {}
    path = None
    for line in git("diff", "-U0", f"{base}...HEAD", "--", "*.py", cwd=root).splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@") and path:
            m = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", line)
            start, count = int(m.group(1)), int(m.group(2) or "1")
            out.setdefault(path, set()).update(range(start, start + count))
    return out


class Workers:
    """N cosmic-ray http-workers, each in its own hard-linked copy of the tree."""

    def __init__(self, root: Path, files: list[str], n: int):
        self.dir = Path(tempfile.mkdtemp(prefix="mutate-"))
        self.procs = []
        self.urls = []
        for i in range(n):
            copy = self.dir / f"w{i}"
            subprocess.run(["cp", "-al", str(root), str(copy)], check=True)
            for f in files:  # a mutation rewrites the file: never through a shared inode
                (copy / f).unlink()
                shutil.copy2(root / f, copy / f)
            port = free_port()
            log = open(self.dir / f"w{i}.log", "w")
            self.procs.append(subprocess.Popen(["cosmic-ray", "http-worker", "--port", str(port)],
                                               cwd=copy, stdout=log, stderr=log, stdin=subprocess.DEVNULL))
            self.urls.append(f"http://127.0.0.1:{port}")
        deadline = time.time() + 60
        for url in self.urls:
            port = int(url.rsplit(":", 1)[1])
            while True:
                try:
                    socket.create_connection(("127.0.0.1", port), timeout=1).close()
                    break
                except OSError:
                    if time.time() > deadline:
                        raise SystemExit(f"mutate.py: worker on {url} did not start; see {self.dir}")
                    time.sleep(0.3)

    def close(self):
        for p in self.procs:
            p.terminate()
        for p in self.procs:
            p.wait(timeout=20)
        shutil.rmtree(self.dir, ignore_errors=True)


class Unrunnable(Exception):
    """The tests fail before any mutation: nothing can be learned from mutants."""


def unmutated_seconds(root: Path, command: str) -> float:
    start = time.time()
    r = subprocess.run(shlex.split(command), cwd=root, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    took = time.time() - start
    if r.returncode != 0:
        print((r.stdout + r.stderr)[-1500:], file=sys.stderr)
        raise Unrunnable(f"the tests fail unmutated (exit {r.returncode}): {command}")
    return took


def run_session(root: Path, pool: Workers, files: list[str], command: str, scope: dict,
                exclude: list[re.Pattern], only_lines: dict[str, set[int]] | None, shard: tuple[int, int]) -> dict:
    from cosmic_ray.work_db import WorkDB, use_db
    from cosmic_ray.work_item import WorkerOutcome, WorkResult

    took = unmutated_seconds(root, command)
    timeout = float(scope.get("timeout", max(30.0, 5 * took)))
    work = Path(tempfile.mkdtemp(prefix="cr-"))
    try:
        session = work / "session.sqlite"
        cfg = work / "cr.toml"
        cfg.write_text(
            "[cosmic-ray]\n"
            f"module-path = {json.dumps(files)}\n"
            f"timeout = {timeout}\n"
            "excluded-modules = []\n"
            f"test-command = {json.dumps(command)}\n"
            "[cosmic-ray.distributor]\nname = \"http\"\n"
            f"[cosmic-ray.distributor.http]\nworker-urls = [{', '.join(json.dumps(u) for u in pool.urls)}]\n")
        subprocess.run(["cosmic-ray", "init", str(cfg), str(session)], cwd=root, check=True,
                       stdout=subprocess.DEVNULL)
        with use_db(str(session), WorkDB.Mode.open) as db:
            everything = list(db.pending_work_items)
            # a fixed order (file, place, operator, occurrence): shard K of N is the same set every run
            kept = sorted((it for it in everything
                           if not any(e.match(m.operator_name) for e in exclude for m in it.mutations)),
                          key=lambda it: [(m.module_path, tuple(m.start_pos), m.operator_name, m.occurrence)
                                          for m in it.mutations])
            # A line marked "# pragma: no mutate" holds an equivalent mutant a
            # person has read: none of its mutants is run (and the mark shows in
            # the diff a reviewer reads).
            marked = no_mutate_lines(root, files)
            kept = [it for it in kept if not any(m.start_pos[0] in marked.get(str(m.module_path), ())
                                                 for m in it.mutations)]
            k, n = shard
            run = [it for i, it in enumerate(kept) if i % n == k]
            if only_lines is not None:
                run = [it for it in run if any(
                    only_lines.get(str(m.module_path), set()) & set(range(m.start_pos[0], m.end_pos[0] + 1))
                    for m in it.mutations)]
            ids = {it.job_id for it in run}
            skip = [it.job_id for it in everything if it.job_id not in ids]
            if skip:
                db.set_multiple_results(skip, WorkResult(output="not run: operator left out, another shard,"
                                                                " or not on a changed line",
                                                         worker_outcome=WorkerOutcome.SKIPPED))
        start = time.time()
        subprocess.run(["cosmic-ray", "exec", str(cfg), str(session)], cwd=root, check=True,
                       stdout=subprocess.DEVNULL)
        result = summarize(session, files)
        result["sessions"] = [{"files": files, "command": command, "unmutated_seconds": round(took, 1),
                               "timeout": timeout, "mutants": len(ids),
                               "wall_seconds": round(time.time() - start, 1)}]
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)


NO_MUTATE = re.compile(r"#\s*pragma:\s*no mutate\b")


def no_mutate_lines(root: Path, files: list[str]) -> dict[str, set[int]]:
    """Per file, the lines marked "# pragma: no mutate"."""
    out: dict[str, set[int]] = {}
    for f in files:
        try:
            text = (root / f).read_text(encoding="utf-8")
        except OSError:
            continue
        out[f] = {n for n, line in enumerate(text.splitlines(), 1) if NO_MUTATE.search(line)}
    return out


def empty_counts() -> dict:
    return {**{k: 0 for k in COUNTS}, "missed_mutants": []}


def summarize(session: Path, files: list[str]) -> dict:
    import sqlite3
    db = sqlite3.connect(session)
    rows = db.execute(
        "select m.module_path, m.start_pos_row, m.operator_name, m.definition_name,"
        " r.worker_outcome, r.test_outcome, r.output, r.diff"
        " from mutation_specs m join work_results r on r.job_id = m.job_id").fetchall()
    per = {f: empty_counts() for f in files}
    for path, line, op, defn, worker, test, output, diff in rows:
        c = per.setdefault(path, empty_counts())
        worker, test = (worker or "").lower(), (test or "").lower()
        if worker == "skipped":
            continue
        if worker != "normal":
            c["error"] += 1
        elif test == "incompetent":
            c["unviable"] += 1
        elif test == "killed" and (output or "").strip() == "timeout":
            c["timeout"] += 1
        elif test == "killed":
            c["caught"] += 1
        else:
            c["missed"] += 1
            c["missed_mutants"].append({"line": line, "operator": op, "in": defn, "diff": "\n".join(
                l for l in (diff or "").splitlines() if l[:1] in "+-" and l[:3] not in ("+++", "---"))})
    return {"files": per}


def score(c: dict) -> float | None:
    n = c["caught"] + c["missed"]
    return round(c["caught"] / n, 4) if n else None


def merge(results: list[dict]) -> dict[str, dict]:
    """One result per scope from its sessions and shards: counts add, missed mutants join."""
    out: dict[str, dict] = {}
    for r in results:
        m = out.setdefault(r["scope"], {"scope": r["scope"], "lines_only": r.get("lines_only", False),
                                        "files": {}, "sessions": [], "shards": [], "unrunnable": []})
        m["sessions"] += r.get("sessions", [])
        m["unrunnable"] += [u for u in r.get("unrunnable", []) if u not in m["unrunnable"]]
        if r.get("shard"):
            m["shards"].append(r["shard"])
        for path, c in r["files"].items():
            t = m["files"].setdefault(path, empty_counts())
            for k in COUNTS:
                t[k] += c[k]
            t["missed_mutants"] = sorted(t["missed_mutants"] + c["missed_mutants"], key=lambda x: x["line"])
    for m in out.values():
        for k in COUNTS:
            m[k] = sum(t[k] for t in m["files"].values())
        m["score"] = score(m)
        for t in m["files"].values():
            t["score"] = score(t)
    return out


def run_scope(root: Path, name: str, scope: dict, files: list[str], workers: int, exclude: list[re.Pattern],
              only_lines: dict[str, set[int]] | None, shard: tuple[int, int]) -> dict:
    pool = Workers(root, files, workers)
    try:
        parts = []
        unrunnable = []
        todo = units(scope, files)
        for unit_files, command in todo:
            print(f"{name}: {' '.join(unit_files)}", flush=True)
            try:
                r = run_session(root, pool, unit_files, command, scope, exclude, only_lines, shard)
            except Unrunnable as e:
                if len(todo) == 1:
                    raise SystemExit(f"mutate.py: {name}: {e}")
                print(f"{name}: not mutated, {e}", flush=True)  # one file's tests need a tool this host lacks
                unrunnable.append({"files": unit_files, "why": str(e)})
                continue
            parts.append({"scope": name, **r})
    finally:
        pool.close()
    result = merge(parts or [{"scope": name, "files": {}}])[name]
    result.update(shard=f"{shard[0]}/{shard[1]}", lines_only=only_lines is not None, workers=workers,
                  unrunnable=unrunnable)
    return result


def write(out: Path, name: str, result: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.{result['shard'].replace('/', 'of')}.json").write_text(
        json.dumps(result, indent=1, sort_keys=True))
    print(f"{name}: caught {result['caught']} missed {result['missed']} timeout {result['timeout']} "
          f"unviable {result['unviable']} error {result['error']} score {result['score']}", flush=True)


def scope_of(scopes: dict, path: str) -> str | None:
    for name, s in scopes.items():
        if path in s["files"]:
            return name
    return None


def cmd_list(args, config) -> int:
    for name, s in config["scope"].items():
        print(f"{name}: {len(s['files'])} files, {s.get('shards', 1)} shard(s)")
    return 0


def cmd_matrix(args, config) -> int:
    print(json.dumps([{"scope": name, "shard": f"{k}/{s.get('shards', 1)}"}
                      for name, s in config["scope"].items() for k in range(s.get("shards", 1))],
                     separators=(",", ":")))
    return 0


def exclusions(config: dict) -> list[re.Pattern]:
    return [re.compile(r) for r in config.get("mutation", {}).get("exclude-operators", [])]


def cmd_scope(args, config) -> int:
    scopes = config["scope"]
    if args.name not in scopes:
        raise SystemExit(f"mutate.py: no scope {args.name}; `mutate.py list` names them")
    k, n = (int(x) for x in args.shard.split("/"))
    if not 0 <= k < n:
        raise SystemExit("mutate.py: --shard K/N needs 0 <= K < N")
    s = scopes[args.name]
    write(Path(args.out), args.name, run_scope(Path(args.root).resolve(), args.name, s, s["files"], args.workers,
                                               exclusions(config), None, (k, n)))
    return 0


def cmd_changed(args, config) -> int:
    root = Path(args.root).resolve()
    scopes = config["scope"]
    lines = changed_lines(root, args.base)
    by_scope: dict[str, list[str]] = {}
    for path in sorted(lines):
        name = scope_of(scopes, path)
        if name:
            by_scope.setdefault(name, []).append(path)
        elif not re.search(r"(^|/)(test_[^/]*\.py|tests/)", path):
            print(f"not in a mutation scope, not mutated: {path}")
    if not by_scope:
        print("no changed file belongs to a mutation scope")
    for name, files in by_scope.items():
        write(Path(args.out), name, run_scope(root, name, scopes[name], files, args.workers, exclusions(config),
                                              {f: lines[f] for f in files}, (0, 1)))
    return 0


def missing_shards(config: dict, merged: dict[str, dict], every_scope: bool) -> list[str]:
    """A scope run in shards is judged only on all of them; with every_scope, a scope
    with no result at all is missing too (a shard that timed out leaves none)."""
    out = []
    scopes = config.get("scope", {})
    for name, s in scopes.items():
        n = s.get("shards", 1)
        r = merged.get(name)
        if r is None:
            if every_scope:
                out.append(f"{name}: no result: every one of its {n} shard(s) is missing")
            continue
        if r.get("lines_only"):
            continue
        gone = sorted(set(f"{k}/{n}" for k in range(n)) - set(r.get("shards", [])))
        if gone:
            out.append(f"{name}: shard(s) {', '.join(gone)} missing; the scope is not judged on part of its mutants")
    return out


def cmd_check(args, config) -> int:
    base = json.loads(Path(args.baseline).read_text()).get("mutation", {})
    merged = merge([json.loads(f.read_text()) for f in sorted(Path(args.results).rglob("*.json"))])
    if args.merged:
        Path(args.merged).write_text(json.dumps(merged, indent=1, sort_keys=True))
    failures = missing_shards(config, merged, args.every_scope)
    for r in merged.values():
        for path, c in sorted(r["files"].items()):
            for m in c["missed_mutants"]:
                print(f"missed {path}:{m['line']} {m['operator']} in {m['in']}\n    "
                      + m["diff"].replace("\n", "\n    "))
        for u in r["unrunnable"]:
            # The scope's tests failed before any mutant: nothing was judged. The
            # job installs every tool the tests need, so this is a broken scope.
            failures.append(f"{r['scope']}: not mutated: {' '.join(u['files'])}: {u['why']}")
        if r["error"]:
            failures.append(f"{r['scope']}: {r['error']} mutant(s) the workers could not run")
        floor = base.get(r["scope"], {}).get("score")
        what = "the changed lines" if r["lines_only"] else "the scope"
        if floor is not None and r["score"] is None and r["timeout"]:
            failures.append(f"{r['scope']}: {what}: every mutant timed out ({r['timeout']}), so nothing was scored")
        elif floor is None or r["score"] is None:
            print(f"{r['scope']}: {what} score {r['score']}, no baseline")
        elif r["score"] < floor:
            failures.append(f"{r['scope']}: {what} score {r['score']:.4f}, below the baseline {floor:.4f}")
        else:
            print(f"{r['scope']}: {what} score {r['score']:.4f}, baseline {floor:.4f}")
    for line in failures:
        print(line)
    return 1 if failures else 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    sub.add_parser("matrix")
    p = sub.add_parser("scope")
    p.add_argument("name")
    p.add_argument("--shard", default="0/1", help="K/N: every Nth mutant from the Kth (0-based)")
    p2 = sub.add_parser("changed")
    p2.add_argument("--base", required=True)
    for q in (p, p2):
        q.add_argument("--workers", type=int, default=min(16, os.cpu_count() or 1))
        q.add_argument("--out", default="mutation-results")
        q.add_argument("--root", default=".")
    c = sub.add_parser("check")
    c.add_argument("--results", required=True)
    c.add_argument("--baseline", default=str(DEFAULT_BASELINE))
    c.add_argument("--merged", help="write the merged per-scope results here")
    c.add_argument("--every-scope", action="store_true",
                   help="refuse a quality.toml scope with no result (the scheduled run of every scope)")
    args = ap.parse_args(argv)
    # a TERM (a job's time bound) unwinds through Workers.close, so no worker outlives the run
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    config = tomllib.loads(CONFIG.read_text())
    return {"list": cmd_list, "matrix": cmd_matrix, "scope": cmd_scope, "changed": cmd_changed,
            "check": cmd_check}[args.command](args, config)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
