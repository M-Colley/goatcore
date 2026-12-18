#!/usr/bin/env python3
"""mutants.py: mutation testing of the crates/ workspace with cargo-mutants.

  mutants.py diff [--base REF] [--out DIR]     mutants in the lines changed against REF
                                               (default origin/main): the pull-request run
  mutants.py scope NAME [--out DIR]            every mutant in a scope that baseline.json names:
                                               the scheduled run, one scope per job
  mutants.py scopes                            the scope names and their files
  mutants.py due [--last FILE] [--all]         the shards of the scopes to run now, as a workflow
                                               matrix: a scope never scored, scored 7 days ago or
                                               more, or whose files or definition changed since.
                                               FILE holds the last scores, from `score --save`
  mutants.py score --due NAMES [--last FILE] [--save FILE] DIR
                                               judge every scope: those in NAMES from their shard
                                               outputs DIR/mutants-<scope>-<shard>, the others by
                                               their last score; write the last scores to --save
  mutants.py check (--scope NAME | --diff) OUT...
                                               sum the outcomes of OUT (one or more shard
                                               outputs) and fail when the score is under the floor;
                                               a scope with an unfinished or missing shard is
                                               NOT SCORED and fails too
  mutants.py record --scope NAME OUT...        write a scope's measured numbers into
                                               baseline.json; refuses a lower score, and a scope
                                               with an unfinished or missing shard or no mutant
                                               caught or missed
  mutants.py ratchet [--base REF]              compare this tree's baseline.json with the one at
                                               merge-base(REF, HEAD) (default origin/main): fail
                                               when a scope score or diff_floor is lower, a scope
                                               is gone or its definition changed, crap.threshold
                                               is higher, a listed function's CRAP is higher, a
                                               listed function is dropped while its fn is still in
                                               its file, or a row is added for a file the change edits
                                               (a local tool for an author or reviewer; no
                                               workflow runs it, quality-rust.yml is report-only)

Score = caught / (caught + missed). Timeouts and unviable mutants are counted
apart and are not in the score. The floor for a scope is its score in
baseline.json; for a diff run it is `mutants.diff_floor`, the lowest score among
the scopes at or over it: a scope first measured under the floor keeps its own
score as its floor and does not lower the floor of every diff (`record`).

Each mutant is tested with `cargo test -p <package>` and the package's
arguments from baseline.json `test_args`.

Environment for `diff` and `scope`: MUTANTS_JOBS (parallel builds, default 4,
at most 16), MUTANTS_SHARD (`k/n`, run only shard k of n), MUTANTS_TIMEOUT_MULTIPLIER
(default 3). Needs cargo-mutants on PATH at the version baseline.json names.

The crates under crates/ read files from the rest of the repository
(`include_str!("../../../ops/...")`, the `../vendor` patch). cargo-mutants
builds each mutant in a copy of crates/ made under TMPDIR, so this script sets
TMPDIR to a directory that links every other top-level entry of the
repository: `../` from the copy then reads as it does from crates/.

That directory, and the crate copies in it, is removed however the run ends: a
normal exit, an error, SIGINT or SIGTERM. On a signal cargo-mutants is stopped
first, then the directory goes and the script exits 128 + the signal number.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CRATES = ROOT / "crates"
BASELINE = ROOT / "ops/quality/rust/baseline.json"
FINISHED = "finished.json"
RESCORE_DAYS = 7
MEASURED = ("total", "caught", "missed", "timeout", "unviable", "score", "measured_at")


def load() -> dict:
    return json.loads(BASELINE.read_text())


class Terminated(BaseException):
    """SIGTERM, raised where the script is so every `finally` runs."""

    def __init__(self, signum: int):
        super().__init__(signum)
        self.signum = signum


def _raise_terminated(signum, _frame):
    raise Terminated(signum)


def tmpdir_with_repo_links() -> str:
    d = tempfile.mkdtemp(prefix="goat-mutants-")
    try:
        for e in ROOT.iterdir():
            if e.name != "crates":
                os.symlink(e, os.path.join(d, e.name))
        # cargo-mutants runs cargo through $CARGO. This wrapper gives cargo, and so
        # the tests, the caller's TMPDIR back: a test's temporary folder must not
        # sit beside the repository links (a .git above it changes what it sees).
        w = os.path.join(d, ".cargo-with-caller-tmpdir")
        with open(w, "w") as f:
            f.write('#!/bin/sh\nTMPDIR="$GOAT_MUTANTS_CALLER_TMPDIR" exec "$GOAT_MUTANTS_CARGO" "$@"\n')
        os.chmod(w, 0o700)
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    return d


def run_stopping_on_exit(args: list[str], env: dict) -> int:
    """Run args to the end. Interrupted (an error or a signal raised while
    waiting), stop the child first so it writes nothing more: SIGTERM, which
    cargo-mutants answers by stopping its builds and tests, then SIGKILL after
    60 s."""
    with subprocess.Popen(args, env=env) as proc:
        try:
            return proc.wait()
        except BaseException:
            proc.terminate()
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            raise


def run_mutants(extra: list[str], out: Path, shard: bool = True) -> int:
    want = load()["tools"]["cargo-mutants"]
    have = subprocess.run(["cargo", "mutants", "--version"], capture_output=True, text=True).stdout.split()
    if have[-1:] != [want]:
        print(f"cargo-mutants {want} is needed (baseline.json), found {' '.join(have) or 'none'}:"
              f" cargo install --locked cargo-mutants@{want}", file=sys.stderr)
        return 2
    jobs = min(int(os.environ.get("MUTANTS_JOBS", "4")), 16)
    args = ["cargo-mutants", "mutants", "--dir", str(CRATES), "-o", str(out), "-j", str(jobs),
            "--timeout-multiplier", os.environ.get("MUTANTS_TIMEOUT_MULTIPLIER", "3"),
            "--cargo-arg=--locked"]
    if shard and os.environ.get("MUTANTS_SHARD"):
        args += ["--shard", os.environ["MUTANTS_SHARD"]]
    out.mkdir(parents=True, exist_ok=True)
    # at most 16 threads in all: the parallel builds share them
    per = str(max(1, 16 // jobs))
    links = tmpdir_with_repo_links()
    try:
        env = dict(os.environ, TMPDIR=links, CARGO_BUILD_JOBS=per,
                   RUST_TEST_THREADS=os.environ.get("RUST_TEST_THREADS", per),
                   CARGO=os.path.join(links, ".cargo-with-caller-tmpdir"),
                   GOAT_MUTANTS_CARGO=shutil.which("cargo") or "cargo",
                   GOAT_MUTANTS_CALLER_TMPDIR=os.environ.get("TMPDIR", tempfile.gettempdir()))
        print("+", " ".join(args + extra), flush=True)
        rc = run_stopping_on_exit(args + extra, env)
    finally:
        shutil.rmtree(links, ignore_errors=True)
    # cargo-mutants: 0 all caught, 2 some missed, 3 some timed out, 4 baseline failed
    return 0 if rc in (0, 2, 3) else rc


def package(scope: dict) -> str:
    return scope["files"][0].split("/")[0]


def test_args(pkg: str) -> list[str]:
    args = load()["test_args"].get(pkg, [])
    return ["--", *args] if args else []


def cmd_diff(a) -> int:
    """One cargo-mutants run per package the diff touches, each with that
    package's test arguments."""
    rc = 0
    for pkg in sorted(p.name for p in CRATES.iterdir() if (p / "Cargo.toml").exists()):
        diff = subprocess.run(
            ["git", "-C", str(ROOT), "diff", "--relative=crates", f"{a.base}...HEAD", "--", f"crates/{pkg}/src/*.rs"],
            check=True, capture_output=True, text=True).stdout
        if not diff.strip():
            continue
        with tempfile.NamedTemporaryFile("w", suffix=".diff", delete=False) as f:
            f.write(diff)
        try:
            rc = run_mutants(["--in-diff", f.name, "-p", pkg, *test_args(pkg)], Path(a.out) / pkg) or rc
        finally:
            os.unlink(f.name)
    return rc


def cmd_scope(a) -> int:
    """Run the scope, then say in OUT/finished.json which shard ran to its end.
    A run stopped on the way leaves outcomes of the mutants it got to, which
    read as a whole shard's without that file."""
    scopes = load()["mutants"]["scopes"]
    if a.name not in scopes:
        print(f"no scope {a.name}; scopes: {', '.join(scopes)}", file=sys.stderr)
        return 2
    finished = Path(a.out) / FINISHED
    finished.unlink(missing_ok=True)
    rc = run_scope(a, scopes)
    if rc == 0:
        finished.write_text(json.dumps({"scope": a.name, "shard": os.environ.get("MUTANTS_SHARD") or "0/1"}) + "\n")
    return rc


def unfinished(scope: str, outs: list[str]) -> str | None:
    """Why OUTS are not the whole scope, or None when every shard finished."""
    got = [json.loads(p.read_text()) for o in outs for p in sorted(Path(o).rglob(FINISHED))]
    shards = {d["shard"] for d in got if d["scope"] == scope}
    counts = {int(s.split("/")[1]) for s in shards}
    if not shards:
        return "no shard finished"
    if len(counts) > 1:
        return f"shards of different splits: {', '.join(sorted(shards))}"
    n = counts.pop()
    left = [f"{k}/{n}" for k in range(n) if f"{k}/{n}" not in shards]
    return f"unfinished shards: {', '.join(left)}" if left else None


def run_scope(a, scopes: dict) -> int:
    extra = []
    for f in scopes[a.name]["files"]:
        extra += ["-f", f]
    for f in scopes[a.name].get("exclude", []):
        extra += ["-e", f]
    for r in scopes[a.name].get("re", []):
        extra += ["--re", r]
    pkg = package(scopes[a.name])
    out = Path(a.out)
    flt = scopes[a.name].get("test_filter")
    if not flt:
        return run_mutants(extra + ["-p", pkg, *test_args(pkg)], out)
    # Pass 1: only the tests whose names contain one of the filters (the module's
    # own tests), which catch most mutants in seconds. Pass 2: the mutants pass 1
    # missed, against the package's whole unit-test run. A mutant is missed only
    # when pass 2 misses it too.
    args = test_args(pkg) or ["--"]
    rc = run_mutants(extra + ["-p", pkg, *args, "--", *flt], out / "pass1")
    missed = out / "pass1/mutants.out/missed.txt"
    names = [m for m in missed.read_text().splitlines() if m] if missed.exists() else []
    if rc or not names:
        return rc
    rerun = ["--re", "^(?:" + "|".join(re.escape(n) for n in names) + ")$"]
    for f in scopes[a.name]["files"]:
        rerun += ["-f", f]
    # pass 1 was the shard; pass 2 retests all of its missed mutants
    return run_mutants(rerun + ["-p", pkg, *test_args(pkg)], out / "pass2", shard=False)


def cmd_scopes(_a) -> int:
    for name, s in load()["mutants"]["scopes"].items():
        print(f"{name:24} {' '.join(s['files'])}")
    return 0


def tally(outs: list[str]) -> dict:
    t = {"total": 0, "caught": 0, "missed": 0, "timeout": 0, "unviable": 0}
    missed: list[str] = []
    found = [p for o in outs for p in sorted(Path(o).rglob("outcomes.json"))]
    if not found:
        print(f"no outcomes.json under {' '.join(outs)}", file=sys.stderr)
    for p in found:
        if "pass2" in p.parts:
            continue  # counted with its pass 1
        d = json.loads(p.read_text())
        t["total"] += d.get("total_mutants", 0)
        for k in ("caught", "timeout", "unviable"):
            t[k] += d.get(k, 0)
        mt = p.parent / "missed.txt"
        p2 = Path(*["pass2" if x == "pass1" else x for x in p.parts]) if "pass1" in p.parts else None
        if p2 is not None and p2.exists():
            # pass 2 retested pass 1's missed mutants against the whole unit-test
            # run. Count by name: cargo-mutants can add mutants the name filter
            # did not select, and a pass 1 mutant pass 2 did not report stays missed.
            def names(f: Path) -> set[str]:
                return {x for x in f.read_text().splitlines() if x} if f.exists() else set()
            first = names(mt)
            got = {k: names(p2.parent / f"{k}.txt") & first for k in ("caught", "timeout", "unviable")}
            for k, v in got.items():
                t[k] += len(v)
            left = first - set().union(*got.values())
            t["missed"] += len(left)
            missed += sorted(left)
            continue
        t["missed"] += d.get("missed", 0)
        if mt.exists():
            missed += [line for line in mt.read_text().splitlines() if line]
    tested = t["caught"] + t["missed"]
    t["score"] = round(t["caught"] / tested, 4) if tested else None
    t["missed_mutants"] = sorted(missed)
    return t


def show(t: dict) -> None:
    s = "n/a" if t["score"] is None else f"{t['score']:.2%}"
    print(f"mutants {t['total']}: caught {t['caught']}, missed {t['missed']}, timeout {t['timeout']},"
          f" unviable {t['unviable']}; score {s}")
    for m in t["missed_mutants"]:
        print("  missed:", m)


def cmd_check(a) -> int:
    t = tally(a.out)
    show(t)
    m = load()["mutants"]
    floor = m["diff_floor"] if a.diff else m["scopes"][a.scope].get("score")
    if a.diff and floor is None:
        print("FAIL: baseline.json has no mutants.diff_floor; `mutants.py record` sets it from the scope scores")
        return 1
    what = "the diff" if a.diff else a.scope
    why = None if a.diff else unfinished(a.scope, a.out)
    if why is None and not a.diff and floor is not None and t["score"] is None:
        why = "no mutant was caught or missed"
    if why:
        print(f"NOT SCORED: {what}: {why}")
        return 1
    return judge(what, t["score"], floor)


def judge(what: str, score: float | None, floor: float | None) -> int:
    if score is None or floor is None or score + 1e-9 >= floor:
        return 0
    print(f"FAIL: {what}: score {score:.2%} is under the floor {floor:.2%}: add the assertion that kills"
          " each missed mutant of its last run")
    return 1


def definition(scope: dict) -> dict:
    """What a scope mutates and tests with. The number of shards does not change a score."""
    tools = load()["tools"]
    return {**{k: v for k, v in scope.items() if k not in MEASURED and k != "shards"},
            "test_args": test_args(package(scope)), "rust": tools["rust"], "cargo-mutants": tools["cargo-mutants"]}


def last_scores(path: str | None) -> dict:
    return json.loads(Path(path).read_text()) if path and Path(path).exists() else {}


def due(scope: dict, last: dict | None, today: date) -> str | None:
    """Why a scope is mutated now, or None when its last score still stands."""
    if last is None:
        return "never scored"
    if last["definition"] != definition(scope):
        return "its definition changed"
    if (today - date.fromisoformat(last["on"])).days >= RESCORE_DAYS:
        return f"last scored on {last['on']}"
    same = subprocess.run(["git", "-C", str(ROOT), "diff", "--quiet", last["sha"], "HEAD", "--",
                           *(f":(glob)crates/{f}" for f in scope["files"])], capture_output=True)
    return None if same.returncode == 0 else f"its files changed since {last['sha'][:10]}"


def cmd_due(a) -> int:
    last = last_scores(a.last)
    rows = []
    for name, s in load()["mutants"]["scopes"].items():
        why = "every scope was asked for" if a.all else due(s, last.get(name), date.today())
        print(f"{name}: {why or 'not due, last scored on ' + last[name]['on']}", file=sys.stderr)
        if why:
            rows += [{"scope": name, "shard": k, "of": s["shards"]} for k in range(s["shards"])]
    print(json.dumps({"include": rows}))
    return 0


def cmd_score(a) -> int:
    """A due scope that is not scored loses its last entry, so it is due again."""
    last = last_scores(a.last)
    # actions/download-artifact unpacks a single matching artifact into the
    # directory itself, not into a folder of the artifact's name.
    flat = Path(a.dir).is_dir() and not any(Path(a.dir).glob("mutants-*-[0-9]*"))
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout.strip()
    rc = 0
    for name, s in load()["mutants"]["scopes"].items():
        print(f"== {name}")
        floor = s.get("score")
        if name in a.due.split():
            outs = [a.dir] if flat else [str(p) for p in sorted(Path(a.dir).glob(f"mutants-{name}-[0-9]*"))]
            rc |= cmd_check(argparse.Namespace(diff=False, scope=name, out=outs))
            t = tally(outs)
            if unfinished(name, outs) is None and (t["score"] is not None or floor is None):
                last[name] = {"sha": head, "on": date.today().isoformat(), "definition": definition(s),
                              "score": t["score"]}
            else:
                last.pop(name, None)
        elif name in last:
            old = last[name]
            print(f"not run: unchanged since it was scored on {old['on']}, "
                  + ("no mutant tested" if old["score"] is None else f"score {old['score']:.2%}"))
            rc |= judge(name, old["score"], floor)
        else:
            print(f"NOT SCORED: {name}: it was not run and has no last score")
            rc = 1
    if a.save:
        Path(a.save).write_text(json.dumps(last, indent=1) + "\n")
    return rc


def next_floor(floor: float | None, scores: list[float]) -> float | None:
    """diff_floor after a record: the lowest score among the scopes at or over the
    current floor. A scope under it, which can only have entered under it (record
    refuses a lower score), neither lowers the floor every diff is held to nor
    holds it down; its own score is its floor. No floor yet: the lowest score."""
    kept = [x for x in scores if floor is None or x + 1e-9 >= floor]
    return min(kept) if kept else floor


def cmd_record(a) -> int:
    t = tally(a.out)
    show(t)
    b = load()
    s = b["mutants"]["scopes"][a.scope]
    why = unfinished(a.scope, a.out) or ("no mutant was caught or missed" if t["score"] is None else None)
    if why:
        print(f"refused: {a.scope} is not scored: {why}")
        return 1
    if s.get("score") is not None and t["score"] + 1e-9 < s["score"]:
        print(f"refused: {t['score']:.2%} is lower than the recorded {s['score']:.2%}")
        return 1
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    s.update({k: t[k] for k in ("total", "caught", "missed", "timeout", "unviable", "score")}, measured_at=head)
    scores = [x["score"] for x in b["mutants"]["scopes"].values() if x.get("score") is not None]
    b["mutants"]["diff_floor"] = next_floor(b["mutants"].get("diff_floor"), scores)
    BASELINE.write_text(json.dumps(b, indent=2) + "\n")
    return 0


def ratchet(base: dict, head: dict, repo: Path, touched: frozenset = frozenset()) -> list[str]:
    """What head's baseline loosens against base's: the baseline only improves.
    touched: repository paths the pull request changes (crates/<file>)."""
    out = []
    bm, hm = base.get("mutants", {}), head.get("mutants", {})
    if bm.get("diff_floor") is not None and (hm.get("diff_floor") is None or hm["diff_floor"] + 1e-9 < bm["diff_floor"]):
        out.append(f"mutants.diff_floor {hm.get('diff_floor')} is lower than the base's {bm['diff_floor']}")
    for name, b in bm.get("scopes", {}).items():
        h = hm.get("scopes", {}).get(name)
        if h is None:
            out.append(f"scope {name} is in the base's baseline and not in this one")
            continue
        if {k: v for k, v in b.items() if k not in MEASURED} != {k: v for k, v in h.items() if k not in MEASURED}:
            out.append(f"scope {name}: its definition (files, shards, test_filter) changed")
        if b.get("score") is not None and (h.get("score") is None or h["score"] + 1e-9 < b["score"]):
            out.append(f"scope {name}: score {h.get('score')} is lower than the base's {b['score']}")
    bc, hc = base.get("crap", {}), head.get("crap", {})
    if bc.get("threshold") is not None and (hc.get("threshold") is None or hc["threshold"] > bc["threshold"]):
        out.append(f"crap.threshold {hc.get('threshold')} is higher than the base's {bc['threshold']}")
    bf = {(f["file"], f["function"]): f for f in bc.get("functions", [])}
    hf = {(f["file"], f["function"]): f for f in hc.get("functions", [])}
    for key, f in bf.items():
        h = hf.get(key)
        if h is None:
            src = repo / "crates" / f["file"]
            short = f["function"].split("::")[-1]
            if src.is_file() and f"fn {short}" in src.read_text(encoding="utf-8", errors="replace"):
                out.append(f"CRAP: {f['file']}:{f['function']} is dropped from the list while its fn is still in the file")
        elif h["crap"] > f["crap"] + 1e-6:
            out.append(f"CRAP: {f['file']}:{f['function']} {h['crap']} is higher than the base's {f['crap']}")
    for key, h in hf.items():
        if key not in bf and f"crates/{h['file']}" in touched:
            out.append(f"CRAP: {h['file']}:{h['function']} is added to the list in a change that edits its file;"
                       " a new or changed function meets the threshold instead")
    return out


def cmd_ratchet(a) -> int:
    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
    mb = git("merge-base", a.base, "HEAD")
    if mb.returncode != 0:
        print(f"FAIL: no merge base of {a.base} and HEAD: {mb.stderr.strip()}")
        return 1
    mb = mb.stdout.strip()
    shown = git("show", f"{mb}:{BASELINE.relative_to(ROOT).as_posix()}")
    if shown.returncode != 0:
        print(f"ratchet: the merge base {mb[:9]} has no baseline.json: nothing to compare")
        return 0
    touched = frozenset(git("diff", "--name-only", f"{mb}...HEAD").stdout.split())
    found = ratchet(json.loads(shown.stdout), load(), ROOT, touched)
    for line in found:
        print("FAIL: " + line)
    if not found:
        print(f"ratchet: ok, the baseline is the merge base's ({mb[:9]}) or better")
    return 1 if found else 0

def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("diff")
    d.add_argument("--base", default=os.environ.get("BASE_REF", "origin/main"))
    d.add_argument("--out", default="mutants-diff")
    s = sub.add_parser("scope")
    s.add_argument("name")
    s.add_argument("--out")
    sub.add_parser("scopes")
    u = sub.add_parser("due")
    u.add_argument("--last")
    u.add_argument("--all", action="store_true")
    k = sub.add_parser("score")
    k.add_argument("--due", required=True)
    k.add_argument("--last")
    k.add_argument("--save")
    k.add_argument("dir")
    c = sub.add_parser("check")
    g = c.add_mutually_exclusive_group(required=True)
    g.add_argument("--scope")
    g.add_argument("--diff", action="store_true")
    c.add_argument("out", nargs="+")
    r = sub.add_parser("record")
    r.add_argument("--scope", required=True)
    r.add_argument("out", nargs="+")
    t = sub.add_parser("ratchet")
    t.add_argument("--base", default=os.environ.get("BASE_REF", "origin/main"))
    a = p.parse_args()
    if a.cmd == "scope" and not a.out:
        a.out = f"mutants-{a.name}"
    signal.signal(signal.SIGTERM, _raise_terminated)
    try:
        return {"diff": cmd_diff, "scope": cmd_scope, "scopes": cmd_scopes, "check": cmd_check,
                "record": cmd_record, "ratchet": cmd_ratchet, "due": cmd_due, "score": cmd_score}[a.cmd](a)
    except KeyboardInterrupt:
        return 128 + signal.SIGINT
    except Terminated as t:
        return 128 + t.signum


if __name__ == "__main__":
    sys.exit(main())
