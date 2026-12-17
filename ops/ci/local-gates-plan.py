#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""local-gates-plan.py: the CI gates a change faces, and how each runs here.

ops/ci/local-gates.sh runs this, then runs the plan it writes. It never
decides on its own which gates a change needs: it reads the workflows.

  1. The change: every file that differs between the merge base of BASE and
     HEAD and the working tree, plus untracked files (git add them or not:
     CI sees them once they are committed).
  2. Which workflows start: each workflow under .github/workflows that runs on
     `pull_request` (or `merge_group` with --queue), filtered by its own
     `paths` / `paths-ignore`, in GitHub's glob syntax.
  3. Which jobs run: a job's `if:` is evaluated. A job whose outputs other
     jobs read (ci.yml's `changes`, contract-gates.yml's `changes`,
     goatbuilder-pr.yml's `scope`) is run here first, its own steps as written,
     with `git` answering for the pull request's merge commit (bin/git below):
     HEAD^1 is the merge base, HEAD^2 and HEAD are the working tree.
  4. How each job runs here: its `run:` steps, as written, in bash with
     `-eo pipefail` (Actions' default shell). A step that installs tools is
     skipped (the tools are the workstation's). A step that needs the runner
     (sudo, containers, an unknown `${{ }}` value, GITHUB_ENV) is listed as
     ci-only and not run. A few jobs have a local form in LOCAL below, because
     the CI job runs a whole workspace or builds its tools first.

Writes into OUT: plan.tsv (one line per gate step: id, gate, job, status,
slow, why) and NNN.sh per runnable step; prints nothing else unless asked.

Usage: local-gates-plan.py --out DIR [--base REF] [--queue] [--only GATE] [--files FILE]
  --only GATE   plan the gates GATE names alone; exit 3 and say why when the
                change selects none of them
  --files FILE  take the change's file list from FILE instead of git (tests)
"""
from __future__ import annotations

import argparse
import itertools
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WORKFLOWS = os.path.join(ROOT, ".github", "workflows")
UNKNOWN = object()

# --- the change --------------------------------------------------------------


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def changed_files(base: str) -> tuple[str, list[str]]:
    mb = git("merge-base", base, "HEAD").strip()
    tracked = git("diff", "--no-renames", "--name-only", mb).splitlines()
    untracked = git("ls-files", "--others", "--exclude-standard").splitlines()
    return mb, sorted(set(tracked) | set(untracked))


# --- GitHub's `paths` filter ------------------------------------------------


def glob_rx(glob: str) -> re.Pattern:
    """GitHub's filter glob: `**/` is zero or more directories, any other `**`
    crosses segments, `*` stays within one, `?` is one character."""
    out = ""
    for part in re.split(r"(\*\*/|\*\*|\*|\?)", glob):
        out += {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}.get(part, re.escape(part))
    return re.compile(out + "$")


def filter_hits(files: list[str], patterns: list[str]) -> list[str]:
    """Files a `paths` list selects: a leading `!` excludes; the last match wins."""
    rxs = [(not p.startswith("!"), glob_rx(p.lstrip("!"))) for p in patterns]
    hits = []
    for f in files:
        keep = False
        for include, rx in rxs:
            if rx.match(f):
                keep = include
        if keep:
            hits.append(f)
    return hits


def triggers(wf: dict) -> dict:
    on = wf.get("on", wf.get(True))
    if isinstance(on, str):
        return {on: None}
    if isinstance(on, list):
        return {k: None for k in on}
    return on or {}


def workflow_starts(wf: dict, event: str, files: list[str]) -> tuple[bool, str, str]:
    """Whether a pull request (or a merge-queue entry) starts this workflow, why,
    and the event it starts on: a pull request starts both `pull_request` and
    `pull_request_target` workflows."""
    on = triggers(wf)
    events = [event] if event == "merge_group" else ["pull_request", "pull_request_target"]
    hit = next((e for e in events if e in on), None)
    if hit is None:
        return False, f"no {event} trigger", event
    if hit == "merge_group":
        return True, "runs on every merge-queue entry", hit
    spec = on[hit] or {}
    # A pull request into main: a branches filter that main does not match keeps it out.
    if "branches" in spec and not filter_hits(["main"], [str(b) for b in spec["branches"]]):
        return False, f"its {hit} trigger is for other branches", hit
    if "branches-ignore" in spec and filter_hits(["main"], [str(b) for b in spec["branches-ignore"]]):
        return False, f"its {hit} trigger ignores main", hit
    started, why = filter_starts(spec, files)
    return started, (why if hit == "pull_request" else f"{why} (pull_request_target)"), hit


def filter_starts(spec: dict, files: list[str]) -> tuple[bool, str]:
    if "paths" in spec:
        hits = filter_hits(files, spec["paths"])
        if not hits:
            return False, "no changed file matches its paths filter"
        more = f" and {len(hits) - 1} more" if len(hits) > 1 else ""
        return True, f"paths filter matches {hits[0]}{more}"
    if "paths-ignore" in spec:
        left = [f for f in files if f not in filter_hits(files, spec["paths-ignore"])]
        if not left:
            return False, "every changed file is in its paths-ignore"
        return True, f"{left[0]} is outside its paths-ignore"
    return True, "runs on every pull request"


# --- expressions -------------------------------------------------------------


class Ctx:
    def __init__(self, event: str, base: str):
        self.event = event
        self.base = base
        self.env: dict[str, str] = {}
        self.needs: dict[str, dict] = {}
        self.steps: dict[str, dict] = {}
        self.matrix: dict | None = None

    def lookup(self, name: str):
        n = name.strip()
        if n == "github.event_name":
            return self.event
        if n in ("github.workspace",):
            return ROOT
        if n == "github.ref":
            return "refs/pull/0/merge" if self.event == "pull_request" else "refs/heads/gh-readonly-queue/main"
        if n in ("github.base_ref",):
            return "main"
        if n in ("github.repository", "github.event.pull_request.head.repo.full_name"):
            return "USAREUR-AF/goatcore"
        if n == "github.event.merge_group.base_sha":
            return self.base
        if n == "runner.temp":
            return os.environ.get("RUNNER_TEMP", tempfile.gettempdir())
        if n == "runner.os":
            return "Linux"
        if n.startswith("vars."):
            return ""
        if n.startswith("env."):
            v = self.env.get(n[4:], "")
            return v
        m = re.fullmatch(r"needs\.([\w-]+)\.outputs\.([\w-]+)", n)
        if m:
            return self.needs.get(m.group(1), {}).get(m.group(2), UNKNOWN)
        m = re.fullmatch(r"needs\.([\w-]+)\.result", n)
        if m:
            return "success"
        m = re.fullmatch(r"steps\.([\w-]+)\.outputs\.([\w-]+)", n)
        if m:
            return self.steps.get(m.group(1), {}).get(m.group(2), UNKNOWN)
        m = re.fullmatch(r"matrix\.([\w-]+)", n)
        if m and self.matrix is not None and m.group(1) in self.matrix:
            return str(self.matrix[m.group(1)])
        return UNKNOWN


TOKEN = re.compile(r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<op>==|!=|&&|\|\||!|\(|\))|(?P<call>[a-zA-Z]+\(\))|(?P<num>\d+)|(?P<name>[A-Za-z_][\w.\-]*))")


def evaluate(expr: str, ctx: Ctx):
    """A GitHub expression of names, quoted strings, ==, !=, !, &&, || and
    parentheses, and always()/success()/cancelled(). UNKNOWN when any name is
    unknown or the expression is outside that subset."""
    expr = expr.strip()
    if expr.startswith("${{") and expr.endswith("}}"):
        expr = expr[3:-2].strip()
    py, pos = [], 0
    while pos < len(expr):
        m = TOKEN.match(expr, pos)
        if not m or m.end() == pos:
            return UNKNOWN
        pos = m.end()
        if m.group("str") is not None:
            py.append(repr(m.group("str")[1:-1].replace("''", "'")))
        elif m.group("op"):
            py.append({"&&": " and ", "||": " or ", "!": " not "}.get(m.group("op"), m.group("op")))
        elif m.group("call"):
            c = m.group("call")
            if c in ("always()", "success()"):
                py.append("True")
            elif c in ("cancelled()", "failure()"):
                py.append("False")
            else:
                return UNKNOWN
        elif m.group("num"):
            py.append(m.group("num"))
        else:
            name = m.group("name")
            if name in ("true", "false"):
                py.append("True" if name == "true" else "False")
                continue
            v = ctx.lookup(name)
            if v is UNKNOWN:
                return UNKNOWN
            py.append(repr(v))
    try:
        return eval("".join(py), {"__builtins__": {}}, {})  # noqa: S307 - built from the tokens above only
    except Exception:
        return UNKNOWN


def truthy(v) -> bool:
    return v not in (False, "", "false", 0, None)


def substitute(text: str, ctx: Ctx) -> tuple[str, list[str]]:
    """Replaces each ${{ }} in text with its value; returns the text and the
    expressions that could not be evaluated."""
    unknown: list[str] = []

    def one(m):
        v = evaluate(m.group(1), ctx)
        if v is UNKNOWN:
            unknown.append(m.group(1).strip())
            return m.group(0)
        if v is True or v is False:
            return "true" if v else "false"
        return str(v)

    return re.sub(r"\$\{\{(.*?)\}\}", one, str(text), flags=re.S), unknown


def condition(raw, ctx: Ctx) -> tuple[bool, str]:
    """Whether an `if:` holds. An unknown condition is taken to hold, and says so."""
    if raw is None:
        return True, ""
    if isinstance(raw, bool):
        return raw, ""
    v = evaluate(str(raw), ctx)
    if v is UNKNOWN:
        return True, f"assumed to run (if: {str(raw).strip()})"
    return truthy(v), ""


# --- steps -------------------------------------------------------------------

INSTALL_LINE = re.compile(
    r"^\s*(?:sudo\s+)?(?:python3?\s+-m\s+pip\s+install|pip3?\s+install|pipx\s+install|go\s+install|"
    r"npm\s+(?:ci|install)|cargo\s+install|rustup\b|apt-get\b|brew\s+install|ansible-galaxy\b|"
    r"(?:bash\s+)?ops/ci/ansible-collections\.sh\s+install|(?:bash\s+)?ops/ci/install-bats\.sh)")
SETUP_NAME = re.compile(r"(?i)^\s*(deps\b|install|set ?up|restore|save|cache)")
# A command at the start of a line, of a pipeline element or of a $( ): a
# mention of the word in a pattern or a message does not count.
CMD = r"(?:^|[;&|(]|\$\(|\bthen|\bdo|\bif|\b!)\s*(?:timeout\s+\d+\s+)?"
CI_ONLY = [
    (re.compile(CMD + r"sudo\b", re.M), "needs root on the runner"),
    (re.compile(CMD + r"(?:docker|podman|kind|qemu-system\S*)\s", re.M), "needs containers or VMs"),
    (re.compile(CMD + r"(?:modprobe|systemctl|ip\s+netns|nft)\s", re.M), "needs the runner's kernel"),
    (re.compile(r"\$\{?GITHUB_(ENV|PATH)\b"), "sets up later steps through the runner"),
    (re.compile(CMD + r"(?:curl|wget)\s", re.M), "reads from the network"),
    (re.compile(CMD + r"gh\s+(?:api|pr|run|release)\s", re.M), "reads the GitHub API"),
]
# A deciding step may hold a `gh api` call in a branch for another event (a push);
# every other runner need applies.
DECIDER_CI_ONLY = CI_ONLY[:-1]
# A script the step runs: after `bash`/`sh`, or as the command of a line, of a
# `;`, `&&`, `then` or `do` clause or of a `$( )`. A path in a `case` pattern is data.
SCRIPT_REF = re.compile(r"(?:\b(?:bash|sh)\s+|(?:^|;|&&|\bthen|\bdo|\$\()\s*)((?:\./)?[\w./-]+\.(?:sh|bash))\b", re.M)
SLOW = re.compile(r"\b(cargo\s+(test|build|nextest)|pytest|go\s+test|bats\s|govulncheck|npm\s+test|playwright)\b")
# Actions that do a job's work (not set-up): a job that uses one runs in CI alone.
WORK_ACTIONS = r"(github/codeql-action|docker/|actions/dependency-review-action|aquasecurity/|ossf/)"
DROPPED_ENV = re.compile(r"github\.token|secrets\.")


def strip_installs(script: str) -> str:
    """The step without its install lines. Each becomes `:` so an `if` or a
    loop around it stays valid; a step of installs alone becomes empty."""
    out, skipping, kept = [], False, False
    for line in script.splitlines():
        if skipping or INSTALL_LINE.match(line):
            if not skipping:
                out.append(line[: len(line) - len(line.lstrip())] + ":  # an install: this machine's tools")
            skipping = line.rstrip().endswith("\\")
            continue
        out.append(line)
        kept = kept or bool(line.strip()) and not line.lstrip().startswith("#")
    return "\n".join(out).strip() if kept else ""


def script_needs_runner(script: str, wd: str = ".") -> str:
    """One level down: a script this step calls that needs root or containers.
    A check-* script reads files and holds such commands only as data, so it is
    not read."""
    for rel in SCRIPT_REF.findall(script):
        p = next((c for c in (os.path.join(ROOT, wd, rel), os.path.join(ROOT, rel)) if os.path.isfile(c)), None)
        if p is None or os.path.basename(rel).startswith("check-"):
            continue
        with open(p, encoding="utf-8", errors="replace") as fh:
            body = "\n".join(l for l in fh.read().splitlines() if not l.lstrip().startswith("#"))
        for rx, why in CI_ONLY[:3]:
            if rx.search(body):
                return f"{rel} {why}"
    return ""


class Step:
    def __init__(self, gate, job, name, status, slow, why, script="", workdir=ROOT, env=None, step_id=None):
        self.gate, self.job, self.name, self.status, self.slow, self.why = gate, job, name, status, slow, why
        self.script, self.workdir, self.env, self.step_id = script, workdir, env or {}, step_id
        self.sel = why
        self.timeout = None  # minutes; the job's, else 30


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:48] or "step"


# Actions that set up the runner, move files between jobs, or publish: the
# workstation has its own tools and nothing is published from here.
SETUP_ACTIONS = re.compile(
    r"^(actions/(checkout|setup-[\w-]+|cache(/\w+)?|upload-artifact|download-artifact|attest[\w-]*)|"
    r"\./\.github/actions/(apt-failover|setup-go-main-cache|attest-[\w-]+)|dtolnay/rust-toolchain|"
    r"actions-rust-lang/setup-rust-toolchain|Swatinem/rust-cache|docker/(setup-[\w-]+|login-action|metadata-action)|"
    r"sigstore/cosign-installer|ilammy/setup-nasm|peaceiris/actions-mdbook|softprops/action-gh-release|"
    r"peter-evans/create-pull-request)(@|$)")


def plan_action(gate, job, name, step, ctx, job_dir):
    """A `uses:` step: set-up is left out; golangci-lint and cargo-deny run as the
    action runs them; any other action is a ci-only row, so it is never lost."""
    uses = str(step["uses"])
    if SETUP_ACTIONS.match(uses):
        return None
    w = step.get("with") or {}
    action = uses.split("@")[0]
    cmd = None
    if action == "golangci/golangci-lint-action":
        args, unknown = substitute(w.get("args", ""), ctx)
        if not unknown:
            cmd = f"golangci-lint run {args}".strip()
        wd = w.get("working-directory", job_dir)
    elif action == "EmbarkStudios/cargo-deny-action":
        cmd = f"cargo deny {w.get('arguments', '')} {w.get('command', 'check')}".replace("  ", " ").strip()
        wd = w.get("manifest-path", "").rsplit("/", 1)[0] if "/" in str(w.get("manifest-path", "")) else job_dir
    if cmd is None:
        return Step(gate, job, name, "ci-only", False, f"the action {action} runs it")
    wd, unknown = substitute(wd, ctx)
    if unknown:
        return Step(gate, job, name, "ci-only", False, f"the action {action} runs it")
    st = Step(gate, job, f"{name} ({cmd.split()[0]}, as {action} runs it)", "run", False, "", cmd, os.path.join(ROOT, wd))
    st.timeout = int(step.get("timeout-minutes") or 0) or None
    return st


def plan_step(gate: str, job: str, step: dict, ctx: Ctx, job_dir: str, decider: bool = False) -> Step | None:
    name = step.get("name") or (step.get("run") or step.get("uses") or "").strip().splitlines()[0][:60]
    ok, note = condition(step.get("if"), ctx)
    if not ok:
        return None
    if "uses" in step:
        return plan_action(gate, job, name, step, ctx, job_dir)
    if SETUP_NAME.match(name):
        return None
    env = {}
    for k, v in (step.get("env") or {}).items():
        if DROPPED_ENV.search(str(v)):
            continue
        val, unknown = substitute(v, ctx)
        if unknown and decider:
            val = ""  # a value the event does not carry (a push's `before`) is empty on the runner too
        elif unknown:
            return Step(gate, job, name, "ci-only", False, f"env {k} needs {unknown[0]}")
        env[k] = val
    script, unknown = substitute(step["run"], ctx)
    if unknown:
        return Step(gate, job, name, "ci-only", False, f"needs the runner's value of {unknown[0]}")
    # The runner filter reads the step as written: an install it needs root for
    # (sudo apt-get) makes it ci-only rather than vanish with the install lines.
    for rx, why in DECIDER_CI_ONLY if decider else CI_ONLY:
        if rx.search(script):
            return Step(gate, job, name, "ci-only", False, why)
    script = strip_installs(script)
    if not script:
        return None
    wd0, _ = substitute(step.get("working-directory", job_dir), ctx)
    deep = script_needs_runner(script, wd0)
    if deep:
        return Step(gate, job, name, "ci-only", False, deep)
    wd, unknown = substitute(step.get("working-directory", job_dir), ctx)
    if unknown:
        return Step(gate, job, name, "ci-only", False, f"working directory needs {unknown[0]}")
    slow = bool(SLOW.search(script)) or int(step.get("timeout-minutes") or 0) >= 10
    st = Step(gate, job, name, "run", slow, note, script, os.path.join(ROOT, wd), env, step.get("id"))
    st.timeout = int(step.get("timeout-minutes") or 0) or None
    return st


# --- local forms of jobs -----------------------------------------------------


def cargo_packages(files: list[str]) -> dict[str, list[str]]:
    """workspace dir ('.' or 'crates') -> touched package names; a workspace
    manifest, lock file or toolchain change touches every package ('*')."""
    out: dict[str, list[str]] = {}
    for f in files:
        if not (f.endswith((".rs", ".toml", ".lock")) or "/src/" in f or "/tests/" in f or "/i18n/" in f):
            continue
        ws = "crates" if f.startswith("crates/") else "."
        if f in ("Cargo.toml", "Cargo.lock", "crates/Cargo.toml", "crates/Cargo.lock") or "rust-toolchain" in f:
            out.setdefault(ws, []).append("*")
            continue
        d = os.path.dirname(f)
        while d and d not in (".", "crates"):
            manifest = os.path.join(ROOT, d, "Cargo.toml")
            if os.path.isfile(manifest):
                with open(manifest, encoding="utf-8") as fh:
                    m = re.search(r'^\[package\][^\[]*?^name\s*=\s*"([^"]+)"', fh.read(), re.M | re.S)
                if m:
                    out.setdefault(ws, []).append(m.group(1))
                break
            d = os.path.dirname(d)
    return {ws: sorted(set(p)) for ws, p in out.items()}


def libs(ws: str, pkgs: list[str]) -> str:
    """The -p arguments of the packages with a library (doc tests need one)."""
    if "*" in pkgs:
        return "--workspace"
    out = []
    for p in pkgs:
        for d in (os.path.join(ROOT, ws, p), os.path.join(ROOT, p)):
            if os.path.isfile(os.path.join(d, "src", "lib.rs")):
                out.append(f"-p {p}")
                break
    return " ".join(out)


def rust_test_cmd(ws: str, pkgs: list[str], sel: str) -> str:
    relay = ws == "."  # the source-IP steering test needs kernel features; CI skips it the same way
    nextest = f"cargo nextest run --locked {sel} --no-tests=pass"
    if relay:
        nextest += " -E 'not test(end_to_end_steering_pins_same_src_to_same_socket)'"
    plain = f"cargo test --locked {sel}" + (" -- --skip end_to_end_steering_pins_same_src_to_same_socket" if relay else "")
    doc = f"\n  cargo test --locked {libs(ws, pkgs)} --doc" if libs(ws, pkgs) else ""
    return f"if command -v cargo-nextest >/dev/null 2>&1; then\n  {nextest}{doc}\nelse\n  {plain}\nfi"


def local_rust(files):
    steps = []
    for ws, pkgs in sorted(cargo_packages(files).items()):
        sel = "--workspace" if "*" in pkgs else " ".join(f"-p {p}" for p in pkgs)
        what = "every package" if "*" in pkgs else ", ".join(pkgs)
        wd = os.path.join(ROOT, ws)
        steps += [
            ("rust-fmt", f"cargo fmt --check in {ws} ({what})", False, f"cargo fmt --check {'--all' if '*' in pkgs else sel}", wd),
            ("rust-clippy", f"cargo clippy -D warnings in {ws} ({what})", False, f"cargo clippy --locked {sel} --all-targets -- -D warnings", wd),
            ("rust-test", f"tests in {ws} ({what}), with cargo-nextest when it is installed, as CI runs them; "
             "CI tests both whole workspaces", True, rust_test_cmd(ws, pkgs, sel), wd),
        ]
    if not steps:
        steps.append(("rust-test", "CI's rust-build and rust-test jobs build and test both workspaces on any code change; "
                      "this change touches no crate, so no cargo gate runs here", False, None, ROOT))
    steps.append(("rust-i18n-floor", "no released binary is built with i18n-embed-fl below 0.10", False,
                  "bash ops/ci/check-i18n-embed-fl-floor.sh", ROOT))
    return steps


def local_python_tests(files):
    targets = set()
    for f in files:
        if not os.path.exists(os.path.join(ROOT, f)):
            continue
        base = os.path.basename(f)
        if f.endswith(".py") and (base.startswith("test_") or base.endswith("_test.py")):
            targets.add(f)
            continue
        parts = f.split("/")
        if parts[0] == "ops" and len(parts) > 2:
            comp = "/".join(parts[:2])
            if git("ls-files", comp + "/**/test_*.py", comp + "/test_*.py").strip():
                targets.add(comp)
    if not targets:
        return []
    t = " ".join(shlex.quote(x) for x in sorted(targets))
    xdist = "-n auto " if subprocess.run([sys.executable, "-c", "import xdist"], capture_output=True).returncode == 0 else ""
    return [("python-tests", f"pytest over the touched directories ({len(targets)}); CI's python-tests shards run the whole tree", True,
             f'export PYTHONPATH="$PWD/ops/consistency/python"\npython3 -m pytest -q {xdist}{t}', ROOT)]


def local_bats(files):
    return [("bats-bash32", "the Bats suite under GNU Bash 3.2.57 (macOS /bin/bash, or ops/ci/build-bash32.sh's build)", True,
             'if /bin/bash -c \'test "${BASH_VERSINFO[0]}.${BASH_VERSINFO[1]}.${BASH_VERSINFO[2]}" = 3.2.57\'; then\n'
             '  export BASH_UNDER_TEST=/bin/bash\n'
             'else\n'
             '  b32="${XDG_CACHE_HOME:-$HOME/.cache}/goat-ci-bash32"\n'
             '  [ -x "$b32/bin/bash" ] || bash ops/ci/build-bash32.sh "$b32"\n'
             '  export BASH_UNDER_TEST="$b32/bin/bash"\n'
             'fi\n'
             'export HOST_BASH_UNDER_TEST="$(command -v bash)"\n'
             'bash ops/ci/check-bats-bash32.sh\n'
             'bats tests/', ROOT)]


def local_go(files):
    mods = []
    for gm in git("ls-files", "*go.mod").splitlines():
        d = os.path.dirname(gm)
        if any(f == d or f.startswith(d + "/") for f in files):
            mods.append(d)
    out = []
    for d in sorted(mods):
        test = "" if d == "ops/grant-crypto/sdk/bindings/go" else " && go test ./..."
        out.append(("go", f"go build, vet and test in {d}", True, f"go build ./... && go vet ./...{test}", os.path.join(ROOT, d)))
    return out


def local_actionlint(files):
    return [("actionlint", "actionlint over .github/workflows (shellcheck at warning)", False,
             "SHELLCHECK_OPTS=--severity=warning actionlint -color", ROOT)]


def local_actions_lock(files):
    # CI downloads a pinned gh-actions-lock and verifies each entry against the
    # action repositories over the API; the install step is network, so a local run
    # would have no binary to call.
    return [("workflow-lint.yml/actions-lock",
             "every workflow the lock file lists matches its entries, and every entry verifies upstream",
             False, None, ROOT)]


def local_identity(files):
    return [("identity-spillage", "no keys, equipment addresses or live values in the changed files", False,
             'bash ops/ci/check-no-identity-spillage.sh "$@"', ROOT)]


def local_agent_references(files):
    # The workflow computes its range from the pull request event and fetches the
    # head; here the range is the merge base to HEAD, and the files are the change's.
    # The script reads the lines a range adds, so uncommitted and untracked work is
    # first written as a snapshot commit (a temporary index; no ref, branch or
    # working-tree file changes) and the range ends there.
    b = shlex.quote(PLAN_BASE)
    snap = ('idx=$(mktemp); cp "$(git rev-parse --git-path index)" "$idx"\n'
            'GIT_INDEX_FILE="$idx" git add -A\n'
            'tree=$(GIT_INDEX_FILE="$idx" git write-tree); rm -f "$idx"\n'
            'snap=$(git -c user.name=local-gates -c user.email=local-gates@example.org -c commit.gpgsign=false '
            'commit-tree "$tree" -p HEAD -m "local-gates: the working tree")\n')
    return [("agent-references.yml/agent-references", "no agent-tooling reference in the changed files, committed or not", False,
             snap + f'AGENT_REF_RANGE_BASE={b} AGENT_REF_RANGE_HEAD="$snap" bash ops/ci/check-no-agent-references.sh -- "$@"', ROOT),
            ("agent-references.yml/agent-references", "no agent-tooling reference in the change's commit messages", False,
             f"bash ops/ci/check-no-agent-references-in-commits.sh {b} HEAD", ROOT),
            ("agent-references.yml/agent-references", "every commit of the change names a person and credits no AI or bot", False,
             f"bash ops/ci/check-no-ai-commit-credit.sh {b} HEAD", ROOT)]


PLAN_BASE = "HEAD"

LOCAL = {
    "agent-references.yml/agent-references": local_agent_references,
    "ci.yml/rust": local_rust,
    "ci.yml/rust-build": local_rust,
    "ci.yml/rust-test": local_rust,
    "ci.yml/python-tests-shards": local_python_tests,
    "ci.yml/bats-bash32": local_bats,
    "ci.yml/go": local_go,
    "ci.yml/no-identifiers": local_identity,
    "workflow-lint.yml/actionlint": local_actionlint,
    "workflow-lint.yml/actions-lock": local_actions_lock,
}
# The gate names the local forms above and always() give, which no workflow holds.
LOCAL_GATES = ("rust-fmt", "rust-clippy", "rust-test", "rust-i18n-floor", "python-tests", "bats-bash32", "go",
               "identity-spillage", "actionlint", "live-secret")

# --- jobs --------------------------------------------------------------------


def job_order(jobs: dict) -> list[str]:
    done, order = set(), []

    def visit(j):
        if j in done:
            return
        done.add(j)
        needs = jobs[j].get("needs") or []
        for n in [needs] if isinstance(needs, str) else needs:
            if n in jobs:
                visit(n)
        order.append(j)

    for j in jobs:
        visit(j)
    return order


def is_decider(name: str, jobs: dict) -> bool:
    return any(f"needs.{name}.outputs" in yaml.safe_dump(j.get("if", "")) + yaml.safe_dump(j.get("env", {}))
               + yaml.safe_dump(j.get("steps", []) or []) for j in jobs.values())


def is_result(job: dict) -> bool:
    """A result job reports the others, which are planned themselves."""
    return bool(re.search(r"needs\.\*\.result|toJSON\(needs\)", yaml.safe_dump(job.get("steps") or [])))


def gate_names(fn: str, wf: dict) -> list[str]:
    """The gates this workflow can give a pull request or a queue entry, whatever the change."""
    if not {"pull_request", "pull_request_target", "merge_group"} & set(triggers(wf)):
        return []
    jobs = wf.get("jobs") or {}
    out = []
    for name, job in jobs.items():
        if is_decider(name, jobs):
            # A deciding job is run to plan the others; one that cannot run here is listed as ci-only.
            gate = not is_result(job) and ci_only_job(job) is not None
        else:
            gate = f"{fn}/{name}" in LOCAL or not is_result(job)
        if gate:
            out.append(f"{fn}/{name}")
    return out


def ci_only_job(job: dict) -> tuple[str, str] | None:
    """(step name, reason) for a job that as a whole runs in CI alone, else None."""
    if "uses" in job:
        return f"reusable workflow {job['uses']}", "a reusable workflow; see its own file"
    if job.get("container") or job.get("services"):
        return "(whole job)", "runs in a service or job container"
    for st in job.get("steps") or []:
        if re.match(WORK_ACTIONS, str(st.get("uses", ""))):
            return "(whole job)", f"its work is the action {st['uses'].split('@')[0]}"
    runs_on = str(job.get("runs-on", ""))
    if re.search(r"windows|macos", runs_on) and "ubuntu" not in runs_on:
        return "(whole job)", f"runs on {runs_on}"
    return None


def names_gate(only: str, *names: str) -> bool:
    """Whether --only ONLY names a gate: its name or job is ONLY, or ONLY followed by "/" or " ("."""
    return any(n == only or n.startswith((only + "/", only + " (")) for n in names)


def matrices(job: dict) -> list[dict | None]:
    m = (job.get("strategy") or {}).get("matrix")
    if not isinstance(m, dict) or any(k in m for k in ("include", "exclude")):
        return [None]
    keys = list(m)
    if not all(isinstance(m[k], list) for k in keys):
        return [None]
    combos = [dict(zip(keys, vals)) for vals in itertools.product(*(m[k] for k in keys))]
    return combos if 0 < len(combos) <= 24 else [None]


def run_decider(steps: list[Step], ctx: Ctx, gitbin: str) -> dict:
    """Runs a decider job's steps here and returns its step outputs."""
    outputs: dict[str, dict] = {}
    for s in steps:
        if s.status != "run":
            continue
        with tempfile.NamedTemporaryFile("r", delete=False) as out:
            path = out.name
        env = dict(os.environ, **s.env, GITHUB_OUTPUT=path,
                   PATH=os.pathsep.join([gitbin, refuse_dir(gitbin), os.environ["PATH"]]),
                   RUNNER_TEMP=os.environ["RUNNER_TEMP"], GITHUB_WORKSPACE=ROOT)
        try:
            subprocess.run([find_bash(), "-eo", "pipefail", "-c", s.script], cwd=s.workdir, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        except subprocess.TimeoutExpired:
            pass  # its outputs stay unknown, so the conditions that read them hold
        vals = {}
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if "=" in line:
                    k, v = line.rstrip("\n").split("=", 1)
                    vals[k] = v
        os.unlink(path)
        if s.step_id:
            outputs[s.step_id] = vals
    return outputs


REFUSED_WHILE_PLANNING = ("docker", "podman", "buildx", "sudo", "systemctl", "modprobe", "curl", "wget", "gh", "kind")


def refuse_dir(gitbin: str) -> str:
    """Stand-ins that refuse, ahead of PATH while a deciding step runs: a step the
    filter missed still cannot start a container or reach the network from a plan."""
    d = os.path.join(os.path.dirname(gitbin), "refuse")
    if not os.path.isdir(d):
        os.makedirs(d)
        for tool in REFUSED_WHILE_PLANNING:
            path = os.path.join(d, tool)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(f"#!/bin/sh\necho 'local-gates: {tool} is not run while planning' >&2\nexit 127\n")
            os.chmod(path, 0o700)
    return d


def find_bash() -> str:
    """A bash 4 or later for workflow steps (they are written for the runner's
    bash 5); /bin/bash otherwise."""
    for b in ["/opt/homebrew/bin/bash", "/usr/local/bin/bash", "/usr/bin/bash", "/bin/bash"]:
        if b and os.access(b, os.X_OK):
            r = subprocess.run([b, "-c", "echo ${BASH_VERSINFO[0]}"], capture_output=True, text=True)
            if r.stdout.strip() >= "4":
                return b
    return "/bin/bash"


GIT_SHIM = r"""#!/bin/sh
# git as a pull request's merge commit sees it: HEAD^1 is the base, HEAD^2 the
# change; a diff ending at HEAD reads the working tree (local-gates-plan.py).
# The real git and the base are written in at plan time: a test may run this
# with an empty environment (env -i) or through a symlink in a PATH of its own.
real=@REAL_GIT@
LG_BASE=@BASE@
# Only this checkout is the pull request: a test's own scratch repository keeps
# its own HEAD^.
cdir=""; prev=""
for a in "$@"; do
  [ "$prev" = -C ] && cdir=$a
  prev=$a
done
top=$("$real" ${cdir:+-C "$cdir"} rev-parse --show-toplevel 2>/dev/null)
[ "$top" = @ROOT@ ] || exec "$real" "$@"
sub=""; skip=no; cdir=""; wantdir=no; diffhead=no
n=$#; i=0
for a in "$@"; do
  i=$((i + 1))
  if [ -z "$sub" ]; then
    # Global options come before the subcommand; -C and -c take a value.
    if [ "$skip" = yes ]; then
      skip=no
      [ "$wantdir" = yes ] && cdir=$a && wantdir=no
      set -- "$@" "$a"; continue
    fi
    case "$a" in
      -C) skip=yes; wantdir=yes ;;
      -c|--git-dir|--work-tree|--namespace) skip=yes ;;
      -*) ;;
      *) sub=$a ;;
    esac
    set -- "$@" "$a"; continue
  fi
  case "$a" in
    HEAD^|HEAD~1) a=$LG_BASE ;;
    HEAD^1*) a="$LG_BASE${a#HEAD^1}" ;;
    HEAD^2*) a="HEAD${a#HEAD^2}" ;;
    HEAD) if [ "$sub" = diff ] && [ "$i" = "$n" ]; then diffhead=yes; continue; fi ;;
  esac
  set -- "$@" "$a"
done
shift "$n"
if [ "$diffhead" = yes ]; then
  "$real" "$@" || exit $?
  case " $* " in
    *" --name-only "*) "$real" ${cdir:+-C "$cdir"} ls-files --others --exclude-standard ;;
    *" --name-status "*) "$real" ${cdir:+-C "$cdir"} ls-files --others --exclude-standard | sed 's/^/A\t/' ;;
  esac
  exit 0
fi
exec "$real" "$@"
"""


def plan(event: str, base_ref: str, files_from: str | None, out: str) -> tuple[list[Step], list[str]]:
    """The steps of every gate the change selects, and the name of every gate there is."""
    if files_from:
        with open(files_from, encoding="utf-8") as fh:
            files = [l.strip() for l in fh if l.strip()]
        base = git("merge-base", base_ref, "HEAD").strip()
    else:
        base, files = changed_files(base_ref)
    global PLAN_BASE
    PLAN_BASE = base
    gitbin = os.path.join(out, "bin")
    os.makedirs(gitbin, exist_ok=True)
    shim = os.path.join(gitbin, "git")
    real_git = shutil.which("git", path=os.pathsep.join(d for d in os.environ["PATH"].split(os.pathsep) if d != gitbin))
    with open(shim, "w", encoding="utf-8") as fh:
        fh.write(GIT_SHIM.replace("@REAL_GIT@", shlex.quote(real_git)).replace("@BASE@", shlex.quote(base))
                 .replace("@ROOT@", shlex.quote(os.path.realpath(ROOT))))
    os.chmod(shim, os.stat(shim).st_mode | stat.S_IXUSR)
    if files_from:
        # A test's file list replaces git's answer for the diff.
        with open(shim, "w", encoding="utf-8") as fh:
            fh.write(f"#!/bin/sh\nreal={shlex.quote(real_git)}\n"
                     f"case \"$1 $*\" in diff*--name-status*) sed 's/^/M\\t/' {shlex.quote(files_from)}; exit 0;; "
                     f"diff*) cat {shlex.quote(files_from)}; exit 0;; esac\nexec \"$real\" \"$@\"\n")
    with open(os.path.join(out, "changed.txt"), "w", encoding="utf-8") as fh:
        fh.write("".join(f + "\n" for f in files))

    steps: list[Step] = []
    known = list(LOCAL_GATES)
    for fn in sorted(os.listdir(WORKFLOWS)):
        if not fn.endswith((".yml", ".yaml")) or fn.startswith("_"):
            continue
        with open(os.path.join(WORKFLOWS, fn), encoding="utf-8") as fh:
            wf = yaml.safe_load(fh)
        known += gate_names(fn, wf)
        starts, why, wf_event = workflow_starts(wf, event, files)
        if not starts:
            continue
        jobs = wf.get("jobs") or {}
        ctx = Ctx(wf_event, base)
        wf_env = {k: v for k, v in (wf.get("env") or {}).items() if not DROPPED_ENV.search(str(v))}
        for jname in job_order(jobs):
            job = jobs[jname]
            key = f"{fn}/{jname}"
            ctx.env = dict(wf_env)
            ok, note = condition(job.get("if"), ctx)
            if not ok:
                continue
            jwhy = "; ".join(x for x in (why, note) if x)
            first = len(steps)
            decider = is_decider(jname, jobs)
            if key in LOCAL and not decider:
                for gate, gwhy, slow, cmd, wd in LOCAL[key](files):
                    if cmd is None:
                        steps.append(Step(gate, key, gwhy, "ci-only", False, "CI only"))
                        steps[-1].sel = jwhy
                    else:
                        steps.append(Step(gate, key, gwhy, "run", slow, jwhy, cmd, wd))
                    steps[-1].sel = jwhy
                continue
            if is_result(job):
                continue
            whole = ci_only_job(job)
            if whole:
                steps.append(Step(key, key, whole[0], "ci-only", False, whole[1]))
                continue
            jdir = (((job.get("defaults") or {}).get("run") or {}).get("working-directory")
                    or ((wf.get("defaults") or {}).get("run") or {}).get("working-directory") or ".")
            for mx in matrices(job):
                ctx.matrix = mx
                ctx.env = dict(wf_env)
                for k, v in (job.get("env") or {}).items():
                    if not DROPPED_ENV.search(str(v)):
                        val, unknown = substitute(v, ctx)
                        ctx.env[k] = UNKNOWN if unknown else val
                ctx.env = {k: v for k, v in ctx.env.items() if v is not UNKNOWN}
                label = key
                jsteps = []
                ctx.steps = {}
                unset: set[str] = set()  # variables a ci-only step hands on through GITHUB_ENV
                job_text = yaml.safe_dump(job.get("steps") or [])
                for st in job.get("steps") or []:
                    if "run" not in st and "uses" not in st:
                        continue
                    # A step whose outputs a later step's `if:` reads decides
                    # within the job: it runs now, as a decider job does.
                    inner = bool(st.get("id")) and f"steps.{st['id']}.outputs" in job_text and "run" in st
                    p = plan_step(label, key, st, ctx, jdir, decider or inner)
                    if inner and not decider:
                        if p:
                            ctx.steps.update(run_decider([p], ctx, gitbin))
                        continue
                    if p and mx:
                        p.name += f" ({', '.join(str(v) for v in mx.values())})"
                    if p and p.status == "run":
                        needs = sorted(v for v in unset if re.search(r"\$\{?" + v + r"\b", p.script))
                        if needs:
                            p.status, p.why = "ci-only", f"reads {needs[0]}, which a ci-only step sets"
                    if p and p.status == "ci-only" and "run" in st:
                        unset.update(re.findall(r"\b([A-Z_][A-Z0-9_]*)=[^\n]*>>\s*\"?\$\{?GITHUB_ENV", str(st["run"])))
                    if p:
                        p.timeout = p.timeout or int(job.get("timeout-minutes") or 30)
                        p.env = {**ctx.env, **p.env}
                        p.why = "; ".join(x for x in (jwhy if p.status == "run" else "", p.why) if x)
                        jsteps.append(p)
                if decider:
                    ctx.steps.update(run_decider(jsteps, ctx, gitbin))
                    outs = {}
                    for k, v in (job.get("outputs") or {}).items():
                        val, unknown = substitute(v, ctx)
                        if not unknown:
                            outs[k] = val
                    ctx.needs[jname] = outs
                    ctx.steps = {}
                    continue
                steps.extend(jsteps)
            ctx.matrix = None
            for st in steps[first:]:
                st.sel = jwhy
    steps.extend(always(files))
    return steps, known


def always(files):
    return [Step("live-secret", "local (pre-commit)", "no committed value is a live secret from this workstation's environment",
                 "run", False, "every change; CI cannot run it (ops/ci/check-no-live-secret.sh)",
                 'bash ops/ci/check-no-live-secret.sh "$@"', ROOT)]


def write(steps: list[Step], out: str) -> None:
    seen = set()
    with open(os.path.join(out, "plan.tsv"), "w", encoding="utf-8") as tsv:
        for i, s in enumerate(steps, 1):
            key = (s.workdir, s.script, tuple(sorted(s.env.items()))) if s.status == "run" else (s.gate, s.name, s.why)
            dup = key in seen
            seen.add(key)
            status = "duplicate" if dup else s.status
            # bash's read joins empty tab-separated fields, so an empty one is "-".
            clean = lambda x: re.sub(r"[\t\n]+", " ", str(x)).strip() or "-"
            tsv.write("\t".join([f"{i:03d}", clean(s.gate), clean(s.job), status, "slow" if s.slow else "fast",
                                 clean(s.name), clean(s.why), clean(s.sel)]) + "\n")
            if status != "run":
                continue
            with open(os.path.join(out, f"{i:03d}.timeout"), "w", encoding="utf-8") as fh:
                # Three times the runner's bound: a laptop starts processes far slower than a runner.
                fh.write(f"{(s.timeout or 30) * 60 * 3}\n")
            with open(os.path.join(out, f"{i:03d}.sh"), "w", encoding="utf-8") as fh:
                fh.write(f"cd {shlex.quote(s.workdir)}\n")
                for k, v in s.env.items():
                    fh.write(f"export {k}={shlex.quote(str(v))}\n")
                fh.write(s.script + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--queue", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--files")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    os.environ.setdefault("RUNNER_TEMP", os.path.join(a.out, "tmp"))
    os.makedirs(os.environ["RUNNER_TEMP"], exist_ok=True)
    steps, known = plan("merge_group" if a.queue else "pull_request", a.base, a.files, a.out)
    if a.only:
        # Before write() marks duplicates: a step shared with a gate left out still runs.
        steps = [s for s in steps if names_gate(a.only, s.gate, s.job)]
        if not steps:
            why = ("a known gate, but this change does not select it (--list shows what it selects)"
                   if any(names_gate(a.only, k) for k in known) else
                   "no gate is named that. A gate name is an unindented line of --list; a step name is not one")
            print(f"local-gates: --only {a.only}: {why}. Nothing ran.", file=sys.stderr)
            return 3
    write(steps, a.out)
    with open(os.path.join(a.out, "bash"), "w", encoding="utf-8") as fh:
        fh.write(find_bash() + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
