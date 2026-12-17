#!/usr/bin/env python3
"""check-pip-installs-hashed.py: every pip install in a workflow is held by hash.

A workflow step that runs `pip install pyyaml` installs whatever PyPI serves
that day, and nothing records what ran. Every install in .github/workflows/
therefore reads a requirement set from ops/ci/pip/ with --require-hashes:

    python3 -m pip install --quiet --require-hashes --no-deps -r ops/ci/pip/ci-python.txt

The sets, how they are made and how to change one: ops/ci/pip/README.md.

Each install that did not do so when this check landed is listed in
ops/ci/pip-installs-unhashed.allow, keyed by workflow file and the install's
arguments. That list only SHRINKS: a new unhashed install fails, and so does
an allow line that matches no install any more, so a fix cannot leave its line
behind. The check also fails when a hashed install names a set file that does
not exist, or a set's .in has no .txt beside it. A set path is resolved from the
step's working-directory (the step's own, else the job's or the workflow's
defaults.run), as the runner resolves it; a step whose working-directory is an
expression or lies outside the checkout names its set from
"$GITHUB_WORKSPACE/ops/ci/pip/<set>.txt".

  check-pip-installs-hashed.py              check the tree
  check-pip-installs-hashed.py --self-test  prove the check red on each defect
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

WORKFLOWS = os.path.join(".github", "workflows")
ALLOW = os.path.join("ops", "ci", "pip-installs-unhashed.allow")
SETS = os.path.join("ops", "ci", "pip")

# `pip install`, `pip3 install`, `python -m pip install`, `python3 -I -m pip install`.
INSTALL = re.compile(r"(?:^|[\s;&|(])(?:python3?(?:\s+-I)?\s+-m\s+)?pip3?\s+install\b")
# The install's arguments end at the next shell separator, redirect or comment.
ARGS_END = re.compile(r"\s(?:\|\||&&|;|\||[12]?>|#)|\)\s*;?\s*then\b|$")
REQ_FILE = re.compile(r"(?:^|\s)-r\s+(['\"]?\$\{\{\s*[\w.]+\s*\}\}\S*|\S+)")
WORKSPACE = re.compile(r"^(?:\$\{\{\s*github\.workspace\s*\}\}|\$\{?GITHUB_WORKSPACE\}?)(?=/|$)")


def _get(node, key):
    """The value node of `key` in a YAML mapping node, or None."""
    if isinstance(node, yaml.MappingNode):
        for k, v in node.value:
            if k.value == key:
                return v
    return None


def _run_wd(node):
    run = _get(_get(node, "defaults"), "run")
    wd = _get(run, "working-directory")
    return wd.value if isinstance(wd, yaml.ScalarNode) else None


def step_dirs(path):
    """Map each line of every `run:` step to the working-directory it runs in."""
    with open(path, encoding="utf-8") as f:
        doc = yaml.compose(f)
    dirs = {}
    top = _run_wd(doc) or "."
    jobs = _get(doc, "jobs")
    for _, job in (jobs.value if isinstance(jobs, yaml.MappingNode) else []):
        job_wd = _run_wd(job) or top
        steps = _get(job, "steps")
        for step in (steps.value if isinstance(steps, yaml.SequenceNode) else []):
            run = _get(step, "run")
            if run is None:
                continue
            wd = _get(step, "working-directory")
            wd = wd.value if isinstance(wd, yaml.ScalarNode) else job_wd
            for line in range(run.start_mark.line + 1, run.end_mark.line + 2):
                dirs[line] = wd
    return dirs


def resolve_set(root, wd, req):
    """The set file a -r path names, as a path under root, or None when unknowable."""
    m = WORKSPACE.match(req)
    if m:
        return os.path.normpath(os.path.join(root, req[m.end():].lstrip("/")))
    if os.path.isabs(req) or "${{" in req or "$" in req:
        return None
    m = WORKSPACE.match(wd)
    if m:
        wd = wd[m.end():].lstrip("/") or "."
    if os.path.isabs(wd) or "${{" in wd or "$" in wd:
        return None
    full = os.path.normpath(os.path.join(root, wd, req))
    return full if full == root or full.startswith(root + os.sep) else None


def installs(path):
    """Yield (line number, argument text) for each pip install in a workflow."""
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if re.match(r"\s*(#|(- )?name:)", line):
                continue
            for m in INSTALL.finditer(line):
                rest = line[m.end():].rstrip("\n")
                end = ARGS_END.search(rest)
                yield n, " ".join(rest[: end.start()].split())


def load_allow(root):
    allow = {}
    path = os.path.join(root, ALLOW)
    if not os.path.exists(path):
        return allow
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            body = line.split("   #", 1)[0].strip()
            if not body or body.startswith("#"):
                continue
            wf, _, args = body.partition(" ")
            allow[(wf, " ".join(args.split()))] = n
    return allow


def check(root):
    problems = []
    allow = load_allow(root)
    used = set()
    wf_dir = os.path.join(root, WORKFLOWS)
    for name in sorted(os.listdir(wf_dir)):
        if not name.endswith((".yml", ".yaml")):
            continue
        rel = os.path.join(WORKFLOWS, name)
        dirs = step_dirs(os.path.join(root, rel))
        for n, args in installs(os.path.join(root, rel)):
            if "--require-hashes" in args.split():
                wd = dirs.get(n, ".")
                for req in REQ_FILE.findall(args):
                    req = req.strip("'\"")
                    full = resolve_set(root, wd, req)
                    if full is None:
                        problems.append(
                            f"{rel}:{n}: -r {req} from working-directory {wd} cannot be resolved; "
                            f"name the set as \"$GITHUB_WORKSPACE/{SETS}/<set>.txt\"")
                    elif not os.path.isfile(full):
                        problems.append(
                            f"{rel}:{n}: -r {req} from working-directory {wd} is "
                            f"{os.path.relpath(full, root)}, which does not exist")
                continue
            key = (rel, args)
            if key in allow:
                used.add(key)
                continue
            problems.append(
                f"{rel}:{n}: pip install {args} is not held by hash; install a set "
                f"from {SETS}/ with --require-hashes --no-deps -r (README.md there)"
            )
    problems = list(dict.fromkeys(problems))
    for key, n in sorted(allow.items(), key=lambda kv: kv[1]):
        if key not in used:
            problems.append(f"{ALLOW}:{n}: '{key[0]} {key[1]}' matches no unhashed install; remove the line")
    sets = os.path.join(root, SETS)
    if os.path.isdir(sets):
        for name in sorted(os.listdir(sets)):
            if name.endswith(".in") and not os.path.exists(os.path.join(sets, name[:-3] + ".txt")):
                problems.append(f"{SETS}/{name}: no {name[:-3]}.txt beside it; compile it (README.md)")
    return problems


def self_test():
    cases = [
        ("unhashed install", "run: python3 -m pip install --quiet pyyaml\n", "", True),
        ("second install after ||",
         "run: pip install -q --require-hashes --no-deps -r ops/ci/pip/s.txt || pip install pyyaml\n", "", True),
        ("missing set file", "run: pip install --require-hashes --no-deps -r ops/ci/pip/gone.txt\n", "", True),
        ("stale allow line", "run: pip install --require-hashes --no-deps -r ops/ci/pip/s.txt\n",
         ".github/workflows/w.yml --quiet pyyaml   # seed\n", True),
        ("hashed install", "run: python3 -I -m pip install --require-hashes --no-deps -r ops/ci/pip/s.txt\n", "", False),
        ("allowed install", "run: pip install --quiet pyyaml   # why\n",
         ".github/workflows/w.yml --quiet pyyaml   # seed\n", False),
        ("comment line", "# a bare `pip install` would not be hashed\n", "", False),
        ("step name", "- name: pip install is checked\n", "", False),
        ("set path not resolved from the job's working-directory",
         "defaults:\n  run:\n    working-directory: crates\njobs:\n  j:\n    steps:\n"
         "      - run: pip install --require-hashes --no-deps -r ops/ci/pip/s.txt\n", "", True),
        ("set path resolved from the job's working-directory",
         "jobs:\n  j:\n    defaults:\n      run:\n        working-directory: crates\n    steps:\n"
         "      - run: pip install --require-hashes --no-deps -r ../ops/ci/pip/s.txt\n", "", False),
        ("step working-directory overrides the default",
         "defaults:\n  run:\n    working-directory: crates\njobs:\n  j:\n    steps:\n"
         "      - working-directory: .\n        run: |\n          echo first\n"
         "          pip install --require-hashes --no-deps -r ops/ci/pip/s.txt\n", "", False),
        ("set path from the workspace",
         "defaults:\n  run:\n    working-directory: crates\njobs:\n  j:\n    steps:\n"
         "      - run: pip install --require-hashes --no-deps -r ${{ github.workspace }}/ops/ci/pip/s.txt\n",
         "", False),
        ("set path from $GITHUB_WORKSPACE",
         "defaults:\n  run:\n    working-directory: crates\njobs:\n  j:\n    steps:\n"
         "      - run: pip install --require-hashes --no-deps -r \"$GITHUB_WORKSPACE/ops/ci/pip/s.txt\"\n",
         "", False),
        ("relative set path from an expression working-directory",
         "jobs:\n  j:\n    steps:\n      - working-directory: ${{ matrix.dir }}\n"
         "        run: pip install --require-hashes --no-deps -r ../ops/ci/pip/s.txt\n", "", True),
    ]
    failed = 0
    for label, workflow, allow, want_red in cases:
        tmp = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(tmp, WORKFLOWS))
            os.makedirs(os.path.join(tmp, SETS))
            os.makedirs(os.path.join(tmp, "crates"))
            files = {os.path.join(SETS, "s.in"): "pyyaml\n",
                     os.path.join(SETS, "s.txt"): "pyyaml==6.0.3\n",
                     os.path.join(WORKFLOWS, "w.yml"): workflow}
            if allow:
                files[ALLOW] = allow
            for rel, text in files.items():
                with open(os.path.join(tmp, rel), "w", encoding="utf-8") as f:
                    f.write(text)
            red = bool(check(tmp))
        finally:
            shutil.rmtree(tmp)
        if red != want_red:
            failed += 1
            print(f"SELF-TEST FAILED: {label}: check was {'red' if red else 'green'}")
    if failed:
        return 1
    print(f"check-pip-installs-hashed self-test: {len(cases)} cases ok")
    return 0


def main():
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    if sys.argv[1:]:
        print(__doc__)
        return 2
    root = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True,
                          text=True, check=True).stdout.strip()
    problems = check(root)
    for p in problems:
        print(f"FAIL {p}")
    if problems:
        print(f"{len(problems)} problem(s)")
        return 1
    print("pip installs: every workflow install is held by hash or listed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
