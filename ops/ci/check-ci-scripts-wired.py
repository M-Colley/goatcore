#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-ci-scripts-wired.py — a guard script that nothing runs is not a guard.

THE FAILURE THIS EXISTS FOR. A guard written for a finding lands green and is
never executed again when nothing invokes it. A mention of its name in a
comment, a README or a workflow's `paths:` filter looks like wiring to a text
search and runs nothing.

WHAT IT CHECKS. Every `ops/ci/check-*`, `ops/ci/test-*` and `ops/ci/test_*`
file must be invoked by something that runs:

  - a workflow's code: a step's `run:` script, or a `with:` value handed to a
    reusable workflow (job level) or to a local composite action (step level),
    in .github/workflows/*.yml; another action's `with:` runs nothing;
  - a local composite action a workflow `uses:` (its `runs.steps[].run`);
  - a test program under tests/ (ci.yml runs `bats tests/` and pytest over
    tests/); a data file there, such as a YAML or JSON fixture, runs nothing;
  - a Makefile target that one of the above runs with `make <target>`;
  - another file under ops/ that is itself invoked, followed transitively
    (a wired script that calls a sibling wires the sibling).

Only code counts. Comments (`#`, `//`), Python docstrings, Markdown and text
files, and workflow keys other than `run:` and `with:` (so `paths:` filters
and step names) are dropped before the names are searched.

THE ALLOWLIST. ops/ci/ci-scripts-wired-allowlist.txt names the files that are
known-unwired today, grouped by why. It is shrink-only: a file on the list that
becomes wired makes its line stale and this guard refuses until the line is
removed, and a new unwired file fails on its own PR. docs/design/ci-discipline.md
has the rule.

Usage:
  ops/ci/check-ci-scripts-wired.py            # verdict, exit 1 on failure
  ops/ci/check-ci-scripts-wired.py --report   # print every file and its wiring
  ops/ci/check-ci-scripts-wired.py --self-test
"""
from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import tempfile
import tokenize

import yaml

ALLOWLIST = "ops/ci/ci-scripts-wired-allowlist.txt"
WORKFLOWS = ".github/workflows"
TESTS = "tests"
MAKEFILE = "Makefile"
# Files under these directories are followed when a wired caller names them.
FOLLOW_DIRS = ["ops"]
PATTERN = re.compile(r"^(check-.*|test-.*|test_.*)$")
TEXT_EXT = {".md", ".txt", ".rst", ".adoc", ".html", ".svg", ".png", ".jpg", ".json5"}
SLASH_COMMENT_EXT = {".js", ".mjs", ".cjs", ".ts", ".go", ".rs", ".c", ".h"}
# Followed callers are programs; a data file (YAML, JSON) naming a script runs nothing.
PROGRAM_EXT = {".sh", ".bash", ".bats", ".py", ".js", ".mjs", ".cjs", ".ts"}


def repo_root() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return os.getcwd()


def candidates(root: str) -> list[str]:
    out = []
    for name in sorted(os.listdir(os.path.join(root, "ops/ci"))):
        p = os.path.join(root, "ops/ci", name)
        if PATTERN.match(name) and os.path.isfile(p) and (os.path.splitext(name)[1] in PROGRAM_EXT or _has_shebang(p)):
            out.append(name)
    return out


def strip_hash_comments(text: str) -> str:
    """Drop `#` comment lines and trailing ` # ...` comments (shell, YAML, Makefile)."""
    out = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        out.append(re.sub(r"\s#\s.*$", "", line))
    return "\n".join(out)


def strip_slash_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return "\n".join(re.sub(r"(^|\s)//.*$", "", ln) for ln in text.splitlines())


def strip_python(text: str) -> str:
    """Python source without comments and docstrings (a string that is a whole statement)."""
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return strip_hash_comments(text)
    out = []
    prev = tokenize.NEWLINE
    for tok in toks:
        if tok.type == tokenize.COMMENT:
            continue
        if tok.type == tokenize.STRING and prev in (tokenize.NEWLINE, tokenize.NL, tokenize.INDENT, tokenize.DEDENT):
            continue
        if tok.type not in (tokenize.NL, tokenize.COMMENT):
            prev = tok.type
        out.append(tok.string)
    return " ".join(out)


def code_of(path: str) -> str:
    """The executable text of a file: comments, docstrings and prose dropped."""
    ext = os.path.splitext(path)[1].lower()
    if ext in TEXT_EXT or os.path.basename(path).upper().startswith("README"):
        return ""
    try:
        with open(path, "rb") as fh:
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return ""
    if ext == ".py" or text.startswith("#!/usr/bin/env python"):
        return strip_python(text)
    if ext in SLASH_COMMENT_EXT:
        return strip_slash_comments(text)
    # A Python heredoc inside a shell script keeps its docstrings in """ blocks.
    return strip_hash_comments(re.sub(r'"""(?:.|\n)*?"""', "", text))


def _yaml(path: str):
    try:
        with open(path) as fh:
            return yaml.safe_load(fh)
    except (OSError, yaml.YAMLError):
        return None


def _strings(v) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [s for x in v.values() for s in _strings(x)]
    if isinstance(v, list):
        return [s for x in v for s in _strings(x)]
    return []


def action_code(root: str, uses: str, seen: set[str]) -> list[str]:
    """run: scripts of a local composite action (`uses: ./path`), nested actions included."""
    d = os.path.normpath(os.path.join(root, uses[2:]))
    if d in seen:
        return []
    seen.add(d)
    for name in ("action.yml", "action.yaml"):
        doc = _yaml(os.path.join(d, name))
        if isinstance(doc, dict):
            return steps_code(root, (doc.get("runs") or {}).get("steps") or [], seen)
    return []


def steps_code(root: str, steps, seen: set[str]) -> list[str]:
    out = []
    for st in steps if isinstance(steps, list) else []:
        if not isinstance(st, dict):
            continue
        if isinstance(st.get("run"), str):
            out.append(strip_hash_comments(st["run"]))
        uses = st.get("uses")
        if isinstance(uses, str) and uses.startswith("./") and "/.github/workflows/" not in "/" + uses[2:]:
            # A local composite action's inputs reach its own run steps; another
            # action's `with:` (a path to upload, a file to lint) runs nothing.
            out += _strings(st.get("with"))
            out += action_code(root, uses, seen)
    return out


def workflow_code(root: str) -> str:
    out = []
    wdir = os.path.join(root, WORKFLOWS)
    if not os.path.isdir(wdir):
        return ""
    for f in sorted(os.listdir(wdir)):
        if not f.endswith((".yml", ".yaml")):
            continue
        doc = _yaml(os.path.join(wdir, f))
        if not isinstance(doc, dict):
            continue
        for job in (doc.get("jobs") or {}).values():
            if not isinstance(job, dict):
                continue
            out += _strings(job.get("with"))
            out += steps_code(root, job.get("steps"), set())
    return "\n".join(out)


def tests_code(root: str) -> str:
    """The test programs under tests/; data files there (YAML, JSON fixtures) run nothing."""
    out = []
    for dirpath, _, files in os.walk(os.path.join(root, TESTS)):
        for f in files:
            p = os.path.join(dirpath, f)
            if os.path.splitext(f)[1] in PROGRAM_EXT or _has_shebang(p):
                out.append(code_of(p))
    return "\n".join(out)


def make_targets(root: str) -> dict[str, str]:
    """Makefile target -> recipe code plus its prerequisite names (one line each)."""
    p = os.path.join(root, MAKEFILE)
    if not os.path.isfile(p):
        return {}
    targets: dict[str, list[str]] = {}
    variables: dict[str, str] = {}
    cur = None
    with open(p) as fh:
        lines = fh.read().replace("\\\n", " ").splitlines()
    for ln in lines:
        if ln.startswith("\t"):
            if cur:
                for t in cur:
                    targets[t].append(ln)
            continue
        if ln.lstrip().startswith("#") or not ln.strip():
            continue
        m = re.match(r"^([A-Za-z0-9_]+)\s*[:+?]?=\s*(.*)$", ln)
        if m:
            variables[m.group(1)] = m.group(2)
            cur = None
            continue
        m = re.match(r"^([A-Za-z0-9_.\- ]+):(?!=)\s*([^#]*)", ln)
        if m and not ln.startswith("."):
            cur = m.group(1).split()
            for t in cur:
                targets.setdefault(t, []).append("PREREQS " + m.group(2))
        elif m:
            cur = None
    out = {}
    for t, body in targets.items():
        text = strip_hash_comments("\n".join(body))
        text = re.sub(r"\$[({]([A-Za-z0-9_]+)[)}]", lambda mm: variables.get(mm.group(1), ""), text)
        out[t] = text
    return out


def _has_shebang(path: str) -> bool:
    if os.path.splitext(path)[1]:
        return False
    try:
        with open(path, "rb") as fh:
            return fh.read(2) == b"#!"
    except OSError:
        return False


def _names_in(text: str) -> set[str]:
    """Every file-name-shaped token in code text, plus `import x` / `from x` module names as x.py."""
    out = {t.rstrip(".") for t in re.findall(r"[\w.\-]+", text)}
    out |= {m + ".py" for m in re.findall(r"\b(?:import|from)\s+(\w+)", text)}
    return out


def _make_calls(text: str) -> set[str]:
    return {w for line in re.findall(r"\bmake\b([^\n;&|]*)", text) for w in line.split()}


def wired_set(root: str, via: dict[str, str] | None = None) -> set[str]:
    """Names of ops/ files invoked, followed transitively from workflows and tests/.

    When `via` is given, it is filled with name -> the caller that first invoked it."""
    targets = make_targets(root)
    followable: dict[str, list[str]] = {}
    for d in FOLLOW_DIRS:
        for dirpath, dirs, files in os.walk(os.path.join(root, d)):
            dirs[:] = [x for x in dirs if x not in ("node_modules", ".venv", "__pycache__", "target")]
            for f in files:
                p = os.path.join(dirpath, f)
                if os.path.splitext(f)[1] in PROGRAM_EXT or _has_shebang(p):
                    followable.setdefault(f, []).append(p)
    wired: set[str] = set()
    made: set[str] = set()
    pending = [(WORKFLOWS, workflow_code(root)), (TESTS, tests_code(root))]
    while pending:
        src, chunk = pending.pop()
        for t in _make_calls(chunk):
            if t in targets and t not in made:
                made.add(t)
                body = targets[t]
                prereqs = body.splitlines()[0].replace("PREREQS", "").split() if body else []
                pending.append((f"make {t}", body + "\n" + "\n".join("make " + x for x in prereqs)))
        for name in _names_in(chunk):
            if name in followable and name not in wired:
                wired.add(name)
                if via is not None:
                    via[name] = src
                pending.extend((os.path.relpath(p, root), code_of(p)) for p in followable[name])
    return wired


def read_allowlist(root: str) -> list[str]:
    p = os.path.join(root, ALLOWLIST)
    if not os.path.isfile(p):
        return []
    with open(p) as fh:
        return [ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")]


def verdict(root: str, report: bool = False) -> int:
    via: dict[str, str] = {}
    wired = wired_set(root, via)
    allow = read_allowlist(root)
    names = candidates(root)
    unwired = [n for n in names if n not in wired]
    if report:
        for n in names:
            print(f"  {'unwired' if n in unwired else 'wired  '}  {n}" + (f"  <- {via[n]}" if n in via else ""))
    new = [n for n in unwired if n not in allow]
    stale = [n for n in allow if n not in unwired]
    rc = 0
    if new:
        rc = 1
        print(f"REFUSED: {len(new)} ops/ci script(s) are invoked by nothing:")
        for n in new:
            print(f"  ops/ci/{n}")
        print("Invoke each one from a workflow `run:` step, a composite action, a tests/ suite,")
        print("or a wired script, in this PR, or delete it. A mention in a comment, a README or a")
        print(f"`paths:` filter is not an invocation. Listing it in {ALLOWLIST} is for a guard")
        print("that cannot run in this repository's CI, with the reason; see docs/design/ci-discipline.md.")
    if stale:
        rc = 1
        present = set(names)
        print(f"REFUSED: {len(stale)} allowlist entr{'y is' if len(stale)==1 else 'ies are'} stale (remove the line):")
        for n in stale:
            print(f"  {n}  ({'now wired' if n in present else 'no such file in ops/ci'})")
    if rc == 0:
        print(f"ok: {len(names) - len(unwired)} ops/ci scripts wired; {len(unwired)} on the shrink-only allowlist.")
    return rc


def self_test() -> int:
    import contextlib

    cases = [
        # (description, files to write, script expected wired?)
        ("a workflow run: step invokes it", {".github/workflows/x.yml": "jobs:\n  a:\n    steps:\n      - run: bash ops/ci/check-x.sh\n"}, True),
        ("a mention in a workflow comment only", {".github/workflows/x.yml": "# runs ops/ci/check-x.sh\njobs:\n  a:\n    steps:\n      - run: echo hi  # not check-x.sh\n"}, False),
        ("a mention in a paths: filter only", {".github/workflows/x.yml": "on:\n  pull_request:\n    paths: ['ops/ci/check-x.sh']\njobs:\n  a:\n    steps:\n      - name: check-x.sh\n        run: echo hi\n"}, False),
        ("a mention in a README only", {"ops/ci/README.md": "Run ops/ci/check-x.sh before a push.\n", ".github/workflows/x.yml": "jobs:\n  a:\n    steps:\n      - run: cat ops/ci/README.md\n"}, False),
        ("a tests/ suite calls it", {"tests/x.bats": 'run "$REPO/ops/ci/check-x.sh"\n'}, True),
        ("a tests/ suite mentions it in a comment only", {"tests/x.bats": "# see ops/ci/check-x.sh\n"}, False),
        ("a YAML fixture under tests/ names it", {"tests/fixtures/zz/data.yaml": "script: ops/ci/check-x.sh\n"}, False),
        ("another action's with: names it", {".github/workflows/x.yml": "jobs:\n  a:\n    steps:\n      - uses: actions/upload-artifact@v4\n        with:\n          path: ops/ci/check-x.sh\n"}, False),
        ("a reusable workflow gets it as a job-level with:", {
            ".github/workflows/r.yml": "on:\n  workflow_call:\n    inputs:\n      script: {type: string}\njobs:\n  a:\n    steps:\n      - run: bash ${{ inputs.script }}\n",
            ".github/workflows/x.yml": "jobs:\n  a:\n    uses: ./.github/workflows/r.yml\n    with:\n      script: ops/ci/check-x.sh\n"}, True),
        ("a local composite action gets it as a step with:", {
            ".github/actions/a/action.yml": "inputs:\n  script: {}\nruns:\n  using: composite\n  steps:\n    - run: bash ${{ inputs.script }}\n      shell: bash\n",
            ".github/workflows/x.yml": "jobs:\n  a:\n    steps:\n      - uses: ./.github/actions/a\n        with:\n          script: ops/ci/check-x.sh\n"}, True),
        ("a composite action a workflow uses runs it", {
            ".github/actions/a/action.yml": "runs:\n  using: composite\n  steps:\n    - run: bash ops/ci/check-x.sh\n      shell: bash\n",
            ".github/workflows/x.yml": "jobs:\n  a:\n    steps:\n      - uses: ./.github/actions/a\n"}, True),
        ("a wired script calls it", {
            "ops/ci/run-all.sh": "#!/bin/sh\nbash ops/ci/check-x.sh\n",
            ".github/workflows/x.yml": "jobs:\n  a:\n    steps:\n      - run: bash ops/ci/run-all.sh\n"}, True),
        ("a wired script names it in a comment only", {
            "ops/ci/run-all.sh": "#!/bin/sh\n# ops/ci/check-x.sh is a sibling\ntrue\n",
            ".github/workflows/x.yml": "jobs:\n  a:\n    steps:\n      - run: bash ops/ci/run-all.sh\n"}, False),
        ("a wired Python script names it in its docstring only", {
            "ops/ci/run_all.py": '"""Sibling of check-x.sh."""\nprint(1)\n',
            ".github/workflows/x.yml": "jobs:\n  a:\n    steps:\n      - run: python3 ops/ci/run_all.py\n"}, False),
        ("an unwired script calls it", {"ops/ci/run-all.sh": "#!/bin/sh\nbash ops/ci/check-x.sh\n"}, False),
        ("a Makefile target a workflow runs calls it", {
            "Makefile": "S := ops/ci/check-x.sh\nci: lint\nlint:\n\tbash $(S)\n",
            ".github/workflows/x.yml": "jobs:\n  a:\n    steps:\n      - run: make ci\n"}, True),
        ("a Makefile target no workflow runs", {"Makefile": "lint:\n\tbash ops/ci/check-x.sh\n"}, False),
    ]
    fails = 0
    for desc, files, want in cases:
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, "ops/ci"))
            with open(os.path.join(t, "ops/ci/check-x.sh"), "w") as fh:
                fh.write("#!/bin/sh\n")
            for rel, body in files.items():
                os.makedirs(os.path.dirname(os.path.join(t, rel)) or t, exist_ok=True)
                with open(os.path.join(t, rel), "w") as fh:
                    fh.write(body)
            got = "check-x.sh" in wired_set(t)
            if got == want:
                print(f"  ok    {desc}: {'wired' if want else 'unwired'}")
            else:
                fails += 1
                print(f"  FAIL  {desc}: expected {'wired' if want else 'unwired'}, got {'wired' if got else 'unwired'}")
    total = len(cases)
    # verdict: refuses an unwired script, accepts a listed one, names stale and missing entries.
    with tempfile.TemporaryDirectory() as t:
        os.makedirs(os.path.join(t, "ops/ci"))
        os.makedirs(os.path.join(t, WORKFLOWS))
        for n in ("check-wired.sh", "check-planted.sh", "check-listed.sh"):
            with open(os.path.join(t, "ops/ci", n), "w") as fh:
                fh.write("#!/bin/sh\n")
        with open(os.path.join(t, WORKFLOWS, "x.yml"), "w") as fh:
            fh.write("jobs:\n  a:\n    steps:\n      - run: ops/ci/check-wired.sh\n")
        checks = [
            ("check-listed.sh\n", lambda rc, out: rc == 1 and "ops/ci/check-planted.sh" in out and "check-listed.sh" not in out,
             "refuses a planted unwired script and accepts the listed one"),
            ("check-listed.sh\ncheck-planted.sh\ncheck-wired.sh\n", lambda rc, out: rc == 1 and "check-wired.sh  (now wired)" in out,
             "refuses a stale allowlist entry"),
            ("check-listed.sh\ncheck-planted.sh\ncheck-gone.sh\n", lambda rc, out: rc == 1 and "check-gone.sh  (no such file in ops/ci)" in out,
             "names a listed file that no longer exists"),
            ("check-listed.sh\ncheck-planted.sh\n", lambda rc, out: rc == 0, "passes when every unwired script is listed"),
        ]
        for allow, ok, desc in checks:
            with open(os.path.join(t, ALLOWLIST), "w") as fh:
                fh.write(allow)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = verdict(t)
            total += 1
            if ok(rc, buf.getvalue()):
                print(f"  ok    {desc}")
            else:
                fails += 1
                print(f"  FAIL  {desc}\n{buf.getvalue()}")
    print(f"  {total - fails} passed, {fails} failed")
    return 1 if fails else 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    sys.exit(verdict(repo_root(), report="--report" in sys.argv))
