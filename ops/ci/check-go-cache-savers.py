#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-go-cache-savers.py: every Go cache key a job asks for has a saver.

usage: check-go-cache-savers.py [--repo DIR] [--list]

.github/actions/setup-go-main-cache keys main's one Go cache entry on the
runner OS, the runner architecture and the Go release (and the go.mod and
go.sum files, which every job shares). Jobs restore only; a step that passes
`save: 'true'` (actions-cache.yml's go job) is a saver. A job whose OS,
architecture or Go release no saver covers restores nothing, every run.

This reads every workflow, expands each job's matrix, and works out the
(OS, architecture, Go release) of every step that uses the action, from
`runs-on`, `go-version` or the `toolchain`/`go` line of `go-version-file`,
and a step `if:` that compares matrix values. It exits 1 naming each key no
saver covers that is not in UNCACHED, each UNCACHED entry that is now
covered or gone, and each step whose key it cannot work out. --list prints
every caller and saver key.
"""
import argparse
import itertools
import os
import re
import sys

import yaml

ACTION = "./.github/actions/setup-go-main-cache"

# (workflow file, job id): why the job runs with no Go cache, on purpose.
UNCACHED = {
    ("admit-audit-image.yml", "fips-probe"): (
        "Go 1.27.4, the image's toolchain; 99 runs in the 30 days to 2026-12-12 and about 20 s "
        "of build saved by a cache, so a 0.6 GB entry for it would cost more budget than it saves"
    ),
    ("advisory-watch-image.yml", "fips-probe"): (
        "Go 1.27.4, the image's toolchain, as admit-audit-image.yml's probe; it runs only when "
        "ops/advisory-watch or the stand-in changes, so a cache entry would cost more budget than it saves"
    ),
}

MATRIX_REF = re.compile(r"\$\{\{\s*matrix\.([A-Za-z0-9_-]+)\s*\}\}")
EXPR = re.compile(r"\$\{\{.*?\}\}")


def expand_matrix(strategy):
    """The matrix combinations of a job, as GitHub forms them; [{}] with no matrix.
    None when the matrix is an expression this cannot read."""
    m = (strategy or {}).get("matrix")
    if m is None:
        return [{}]
    if not isinstance(m, dict):
        return None
    include = m.get("include") or []
    exclude = m.get("exclude") or []
    keys = [k for k in m if k not in ("include", "exclude")]
    if any(not isinstance(m[k], list) for k in keys):
        return None
    combos = [dict(zip(keys, vals)) for vals in itertools.product(*(m[k] for k in keys))] if keys else []
    combos = [c for c in combos if not any(all(c.get(k) == v for k, v in e.items()) for e in exclude)]
    for inc in include:
        orig = {k: v for k, v in inc.items() if k in keys}
        hit = [c for c in combos if all(c.get(k) == v for k, v in orig.items())] if orig else []
        if hit and orig:
            for c in hit:
                for k, v in inc.items():
                    if k not in keys:
                        c[k] = v
        else:
            combos.append(dict(inc))
    return combos or [{}]


def subst(value, combo):
    """value with ${{ matrix.X }} replaced; None when another expression remains."""
    if value is None:
        return None
    combo = combo or {}
    s = str(value)
    s = MATRIX_REF.sub(lambda mo: str(combo.get(mo.group(1), mo.group(0))), s)
    return None if EXPR.search(s) or "${{" in s else s


def step_runs(cond, combo):
    """False only when the step's `if:` compares matrix values and they rule it out."""
    if cond is None or combo is None:
        return True
    s = str(cond).strip()
    if s.startswith("${{") and s.endswith("}}"):
        s = s[3:-2].strip()
    s = re.sub(r"\bmatrix\.([A-Za-z0-9_-]+)", lambda mo: repr(str(combo.get(mo.group(1), ""))), s)
    py = s.replace("&&", " and ").replace("||", " or ").replace("!=", " != ").replace("==", " == ")
    py = re.sub(r"!(?!=)", " not ", py)
    if not re.fullmatch(r"(?:\s|'[^']*'|\"[^\"]*\"|==|!=|\(|\)|\band\b|\bor\b|\bnot\b)*", py):
        return True
    try:
        return bool(eval(py, {"__builtins__": {}}, {}))  # noqa: S307 - only quoted strings and operators
    except Exception:
        return True


def runner(runs_on):
    """(OS, architecture) as RUNNER_OS and RUNNER_ARCH name them, or None."""
    labels = runs_on if isinstance(runs_on, list) else [runs_on]
    labels = [str(x) for x in labels if x is not None]
    if not labels or any("${{" in x for x in labels) or "self-hosted" in labels:
        return None
    lab = labels[0]
    if lab.startswith("ubuntu"):
        return ("Linux", "ARM64" if "arm" in lab else "X64")
    if lab.startswith("macos"):
        return ("macOS", "X64" if re.match(r"macos-1[0-3]\b", lab) or lab.endswith("-large") else "ARM64")
    if lab.startswith("windows"):
        return ("Windows", "ARM64" if "arm" in lab else "X64")
    return None


def go_release(with_, repo):
    """The Go release a step asks for: a version, 'stable', or None."""
    v = with_.get("go-version")
    if v not in (None, ""):
        return str(v)
    f = with_.get("go-version-file")
    if f:
        try:
            text = open(os.path.join(repo, f)).read()
        except OSError:
            return None
        tc = re.search(r"(?m)^toolchain\s+go(\S+)", text)
        gl = re.search(r"(?m)^go\s+(\S+)", text)
        return (tc or gl).group(1) if (tc or gl) else None
    return None


def keys(repo):
    """(callers, savers, unreadable): callers and savers map (OS, arch, release) to the
    set of (workflow, job) asking for it; unreadable lists (workflow, job, why)."""
    callers, savers, unreadable = {}, {}, []
    wdir = os.path.join(repo, ".github", "workflows")
    for name in sorted(os.listdir(wdir)):
        if not name.endswith((".yml", ".yaml")):
            continue
        doc = yaml.safe_load(open(os.path.join(wdir, name))) or {}
        for jid, job in (doc.get("jobs") or {}).items():
            steps = [s for s in (job.get("steps") or []) if str(s.get("uses", "")).startswith(ACTION)]
            if not steps:
                continue
            combos = expand_matrix(job.get("strategy"))
            if combos is None:
                # A matrix built by an expression: readable when neither runs-on nor
                # the action's inputs use a matrix value (a step `if:` on one is read
                # as "may run").
                used = str(job.get("runs-on")) + "".join(str(st.get("with")) for st in steps)
                if MATRIX_REF.search(used):
                    unreadable.append((name, jid, "its matrix is an expression and runs-on or the Go release uses it"))
                    continue
                combos = [None]
            for combo in combos:
                ro = job.get("runs-on")
                ro = [subst(x, combo) for x in ro] if isinstance(ro, list) else subst(ro, combo)
                rn = runner(ro)
                for st in steps:
                    if not step_runs(st.get("if"), combo):
                        continue
                    w = {k: subst(v, combo) for k, v in (st.get("with") or {}).items()}
                    rel = go_release(w, repo)
                    if rn is None or rel is None:
                        unreadable.append((name, jid, f"runs-on {ro!r} or the Go release cannot be read"))
                        continue
                    save = str(w.get("save", "false")).lower() == "true"
                    (savers if save else callers).setdefault((*rn, rel), set()).add((name, jid))
    return callers, savers, unreadable


def problems(repo, uncached=None):
    """Every problem, one line each: a caller key no saver covers and UNCACHED does
    not list, a stale UNCACHED entry, a step whose key cannot be read."""
    uncached = UNCACHED if uncached is None else uncached
    callers, savers, unreadable = keys(repo)
    bad, seen = [], set()
    for k, users in sorted(callers.items()):
        if k in savers:
            continue
        for u in sorted(users):
            seen.add(u)
            if u not in uncached:
                bad.append(f"{u[0]} job {u[1]}: no saver writes Go cache {'/'.join(k)}; "
                           "add it to actions-cache.yml's go job or to UNCACHED with the reason")
    for u in sorted(uncached):
        if u not in seen:
            bad.append(f"UNCACHED lists {u[0]} job {u[1]}, which now has a saver or no longer uses the action; remove it")
    bad += [f"{name} job {jid}: {why}" for name, jid, why in unreadable]
    return bad


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)
    callers, savers, _ = keys(a.repo)
    if a.list:
        for k in sorted(set(callers) | set(savers)):
            print("/".join(k), "saver" if k in savers else "NO SAVER", sorted(callers.get(k, ())))
    bad = problems(a.repo)
    for b in bad:
        print(f"::error title=go cache savers::{b}")
    if not bad:
        print(f"every Go cache key has a saver: {len(callers)} caller keys, {len(savers)} saver keys, "
              f"{len(UNCACHED)} job(s) uncached on purpose")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
