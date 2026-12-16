#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-sensitive-workflows-owned: every workflow that can reach a secret, publish or sign is named in CODEOWNERS.

ADR 1324 decision 2. A person reviews only the changes that can reach a secret, publishing or signing.
CODEOWNERS matches paths, not contents, so it names each such workflow file. This check keeps that list
complete: it fails when a workflow under .github/workflows/ does any of the following and has no line of
its own in CODEOWNERS:

  - runs a job in an environment (`environment:`)
  - asks for `packages: write`, `id-token: write`, `contents: write` or `attestations: write`
  - reads a secret other than GITHUB_TOKEN (`${{ secrets.NAME }}`)
  - runs on `pull_request_target` or `workflow_run` (base-repository token and secrets)
  - creates, uploads or edits a release, attests, or signs with cosign

For each such workflow, the jobs that hold a secret, a write scope or an environment (every job under
pull_request_target, workflow_run or a workflow-level write scope) may run only local actions
(`uses: ./...`, called workflows included) and scripts that CODEOWNERS owns. A script is recognised by a
path under ops/, .github/, crates/, scripts/, signal-server/, tests/ or tools/ ending in .py, .sh, .bash,
.rb, .js, .mjs, .ts or .pl. Not recognised, and so left to review: a make target, a path reached through
`cd dir && ./x` or `working-directory:`, a script with no extension, `python -m module`, and a script
called by another script (those callees are owned by hand in CODEOWNERS).

Every job in every workflow that holds a write scope (or runs under pull_request_target, workflow_run or
workflow_call, with its caller's or the base repository's token) must check out with
`persist-credentials: false`, so the job's token is not left in .git/config for every later step to read;
a step that pushes is given the token itself. This rule covers every workflow, owned or not.

A new workflow that gains one of these, or an existing one that does, therefore fails until CODEOWNERS
names it, and the CODEOWNERS change itself needs a code owner's review. It also fails on a CODEOWNERS
line for a file under .github/workflows/ that does not exist, so the list does not drift.

Usage:
  check-sensitive-workflows-owned.py [--repo DIR]
  check-sensitive-workflows-owned.py --self-test
"""
from __future__ import annotations

import argparse
import re
import sys
import tempfile
from pathlib import Path

REASONS = [
    ("environment", r"^\s*environment:\s*\S"),
    ("packages: write", r"packages:\s*write"),
    ("id-token: write", r"id-token:\s*write"),
    ("contents: write", r"contents:\s*write"),
    ("attestations: write", r"attestations:\s*write"),
    ("a secret", r"\$\{\{\s*secrets\.(?!GITHUB_TOKEN\b)[A-Za-z_]|secrets\[|toJSON\(\s*secrets\s*\)|secrets:\s*inherit"),
    ("write-all", r"permissions:\s*write-all"),
    ("pull_request_target", r"^\s*pull_request_target:"),
    ("workflow_run", r"^\s*workflow_run:"),
    ("a release", r"gh release (create|upload|edit)|action-gh-release"),
    ("an attestation", r"actions/attest|attest-image"),
    ("a signature", r"cosign (sign|attest)"),
]


def sensitive(text: str) -> list[str]:
    return [name for name, rx in REASONS if re.search(rx, text, re.M)]


SCRIPT = re.compile(r"(?<![\w./-])\.?/?((?:ops|\.github|crates|scripts|signal-server|tests|tools)/[\w./-]+\.(?:py|sh|bash|rb|js|mjs|ts|pl))\b")
LOCAL_USES = re.compile(r"uses:\s*\./([^\s@#'\"]+)")


def patterns(codeowners: str) -> list[str]:
    out = []
    for line in codeowners.splitlines():
        line = line.split("#", 1)[0].strip()
        parts = line.split()
        if len(parts) >= 2 and parts[0].startswith("/"):
            out.append(parts[0][1:])
    return out


def is_owned(path: str, pats: list[str]) -> bool:
    path = path.rstrip("/")
    return any(path == p.rstrip("/") or (p.endswith("/") and path.startswith(p)) for p in pats)


def strings_of(node) -> list[str]:
    """Every string value under a loaded job, as written (run: blocks keep their own lines)."""
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        out = []
        for k, v in node.items():
            if isinstance(v, (str, int, float, bool)) or v is None:
                out.append(f"{k}: {v}")  # `uses: ./x` stays one string, so LOCAL_USES sees it
                if isinstance(v, str) and "\n" in v:
                    out.append(v)  # a run: block, also read line by line as written
            else:
                out.extend(strings_of(k) + strings_of(v))
        return out
    if isinstance(node, list):
        return [x for v in node for x in strings_of(v)]
    return []


def job_texts(text: str) -> list[str]:
    """The text of each job that holds a secret, a write scope, an environment or the base token.

    A workflow on pull_request_target or workflow_run gives every job the base repository's token and
    secrets, and so does a workflow-level write scope; otherwise a job counts when its own keys and
    values match a reason. Each job's text is its loaded keys and values joined by newlines, so a run:
    block is read line by line as written. Without PyYAML the whole workflow counts, which only ever
    asks for more."""
    try:
        import yaml
    except ImportError:
        return [text]
    try:
        doc = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return [text]
    jobs = doc.get("jobs") or {}
    top = {k: v for k, v in doc.items() if k != "jobs"}
    # A called workflow (workflow_call) runs with its caller's token and secrets, so every job in an
    # owned callee counts.
    whole = bool(re.search(r"^\s*(pull_request_target|workflow_run|workflow_call):", text, re.M)) or bool(
        re.search(r":\s*write|write-all", yaml.safe_dump(top.get("permissions") or {})))
    out = []
    for job in jobs.values():
        jt = yaml.safe_dump({k: v for k, v in job.items() if k in ("permissions", "environment", "secrets")},
                            width=10_000) + "\n" + "\n".join(strings_of(job))
        if whole or sensitive(jt):
            out.append(jt)
    return out


def persisted_checkouts(text: str) -> list[str]:
    """Jobs that hold a write scope (or every job under pull_request_target or workflow_run) and check
    out with the token left in .git/config: actions/checkout without `persist-credentials: false`."""
    import yaml  # PyYAML is installed in the job that runs this check
    try:
        doc = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        return [f"(the workflow does not parse: {e})"]
    top = doc.get("permissions") or {}
    # A called workflow (workflow_call) runs with its caller's token, so each of its jobs counts.
    whole = bool(re.search(r"^\s*(pull_request_target|workflow_run|workflow_call):", text, re.M))
    out = []
    for name, job in (doc.get("jobs") or {}).items():
        perms = job.get("permissions", top) or {}
        write = perms == "write-all" or (isinstance(perms, dict) and "write" in perms.values())
        if not (write or whole):
            continue
        for step in job.get("steps") or []:
            if str(step.get("uses", "")).startswith("actions/checkout@") and \
                    (step.get("with") or {}).get("persist-credentials") is not False:
                out.append(name)
    return out


def runs_unowned(repo: Path, text: str, pats: list[str], tracked: set[str]) -> list[str]:
    found = set()
    for jt in job_texts(text):
        for m in LOCAL_USES.finditer(jt):
            found.add(m.group(1).rstrip("/"))
        for m in SCRIPT.finditer(jt):
            if m.group(1) in tracked:
                found.add(m.group(1))
    return sorted(f for f in found if not is_owned(f, pats))


def owned_paths(codeowners: str) -> set[str]:
    out = set()
    for line in codeowners.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[0].startswith("/.github/workflows/"):
            out.add(parts[0].lstrip("/"))
    return out


def check(repo: Path) -> list[str]:
    co = repo / "CODEOWNERS"
    owned = owned_paths(co.read_text()) if co.exists() else set()
    problems = []
    wf = sorted((repo / ".github/workflows").glob("*.y*ml"))
    for p in wf:
        rel = p.relative_to(repo).as_posix()
        why = sensitive(p.read_text(errors="replace"))
        if why and rel not in owned:
            problems.append(f"{rel}: uses {', '.join(why)}; add `/{rel} @USAREUR-AF/goat-owners` to CODEOWNERS")
    pats = patterns(co.read_text()) if co.exists() else []
    tracked = {p.relative_to(repo).as_posix() for p in repo.rglob("*") if p.is_file() and ".git" not in p.parts}
    for p in wf:
        rel = p.relative_to(repo).as_posix()
        for job in persisted_checkouts(p.read_text(errors="replace")):
            problems.append(f"{rel}: job {job} holds a write scope and checks out with persisted credentials; "
                            "set `persist-credentials: false` and pass the token to the step that pushes")
        if rel not in owned:
            continue
        for f in runs_unowned(repo, p.read_text(errors="replace"), pats, tracked):
            problems.append(f"{rel}: a job that holds a secret or a write scope runs /{f}, which CODEOWNERS "
                            "does not own; add it to CODEOWNERS")
    # Any file there counts, not only workflows: the lock file (actions.lock) is owned too.
    present = {p.relative_to(repo).as_posix() for p in (repo / ".github/workflows").iterdir() if p.is_file()}
    for rel in sorted(owned - present):
        problems.append(f"CODEOWNERS names /{rel}, which does not exist; remove the line")
    return problems


def self_test() -> int:
    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        (t / ".github/workflows").mkdir(parents=True)
        (t / ".github/workflows/plain.yml").write_text("on: push\npermissions:\n  contents: read\n")
        (t / ".github/workflows/pub.yml").write_text("jobs:\n  b:\n    permissions:\n      packages: write\n")
        (t / ".github/workflows/sec.yml").write_text("env:\n  X: ${{ secrets.TOKEN }}\n")
        (t / ".github/workflows/tok.yml").write_text("env:\n  X: ${{ secrets.GITHUB_TOKEN }}\n")
        (t / ".github/workflows/inh.yml").write_text("jobs:\n  c:\n    uses: ./.github/workflows/x.yml\n    secrets: inherit\n")
        (t / "ops").mkdir()
        (t / "ops/build.sh").write_text("")
        (t / "ops/lint.sh").write_text("")
        (t / ".github/workflows/pub.yml").write_text(
            "jobs:\n  b:\n    permissions:\n      packages: write\n    steps:\n      - run: bash ops/build.sh\n"
            "  l:\n    permissions:\n      contents: read\n    steps:\n      - run: bash ops/lint.sh\n")
        (t / "ops/scan.sh").write_text("")
        (t / ".github/workflows/prt.yml").write_text(
            "on:\n  pull_request_target:\njobs:\n  s:\n    steps:\n      - run: |\n          # scan \u2014 every commit \n"
            "          bash ops/scan.sh \\\n            --all\n")
        (t / ".github/workflows/act.yml").write_text(
            "jobs:\n  a:\n    permissions:\n      packages: write\n    steps:\n      - uses: ./ops/x/act\n"
            "  c:\n    permissions:\n      packages: write\n    uses: ./.github/workflows/_x.yml\n    secrets: inherit\n")
        (t / ".github/workflows/_x.yml").write_text("on:\n  workflow_call:\njobs:\n  r:\n    steps:\n      - run: |\n"
                                                    "          echo start \u2014 now\n          ops/edge.sh\n")
        (t / "ops/edge.sh").write_text("")
        (t / ".github/workflows/co.yml").write_text(
            "jobs:\n  w:\n    permissions:\n      contents: write\n    steps:\n      - uses: actions/checkout@abc\n"
            "  ok:\n    permissions:\n      contents: write\n    steps:\n      - uses: actions/checkout@abc\n"
            "        with:\n          persist-credentials: false\n")
        (t / ".github/workflows/un.yml").write_text(
            "jobs:\n  u:\n    permissions:\n      issues: write\n    steps:\n      - uses: actions/checkout@abc\n")
        (t / ".github/workflows/_c.yml").write_text(
            "on:\n  workflow_call:\njobs:\n  k:\n    steps:\n      - uses: actions/checkout@abc\n")
        (t / ".github/workflows/actions.lock").write_text("version: 'v0.0.3'\n")
        (t / "CODEOWNERS").write_text("/.github/workflows/pub.yml @o\n/.github/workflows/gone.yml @o\n"
                                      "/.github/workflows/actions.lock @o\n"
                                      "/.github/workflows/prt.yml @o\n/.github/workflows/act.yml @o\n"
                                      "/.github/workflows/_x.yml @o\n/.github/workflows/co.yml @o\n")
        got = check(t)
        want = ["sec.yml", "inh.yml", "gone.yml", "ops/build.sh", "ops/scan.sh", "/ops/x/act", "/ops/edge.sh", "job w ",
                "un.yml: job u ", "_c.yml: job k "]
        if len(got) != 10 or not all(any(w in g for g in got) for w in want) or any(
                "plain" in g or "tok.yml" in g or "lint.sh" in g or "job ok " in g or "actions.lock" in g for g in got):
            print("[self-test FAIL] expected refusals for sec.yml, inh.yml, gone.yml, ops/build.sh, ops/scan.sh, ops/x/act, ops/edge.sh, co.yml job w, unowned un.yml job u and unowned callee _c.yml job k only, got:", got)
            return 1
    print("[self-test ok] an unowned sensitive workflow, an unowned script a write-scoped job runs, persisted checkout credentials in any write-scoped job, owned or not, and a stale line are refused")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    problems = check(Path(a.repo))
    for p in problems:
        print(p)
    if problems:
        print(f"check-sensitive-workflows-owned: {len(problems)} problem(s) (ADR 1324 decision 2)")
        return 1
    print("check-sensitive-workflows-owned: ok, every workflow that can reach a secret, publish or sign is in CODEOWNERS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
