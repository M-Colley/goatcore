#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""codeql-language-inputs.py: which CodeQL languages a change needs analyzed.

codeql.yml analyzes a language only when that language's inputs changed
(docs/design/codeql-coverage.md, "A language is analyzed when its inputs
change"). A language's inputs are the files its extractor, its build or the
queries read; INPUTS below names them. They were set from the source archives
of real databases (the file types each extractor stored), and
ops/ci/check-codeql-database-coverage.py fails a run whose database holds a
file these rules do not match, so a file type the extractor starts reading
cannot stay out of the list unnoticed.

Every language is selected when the change touches SHARED (the workflow, the
CodeQL configuration and the scripts that select and check), and on the
schedule and manual runs.

Which change is read:
  pull_request  the pull request's diff (HEAD^1..HEAD of its merge commit);
  push          from the head of the last successful codeql.yml push run on
                main to this commit, so the changes of a run that failed, was
                cancelled or was dropped while waiting are analyzed by the next
                run. No such run among the last 100, or one whose commit is not
                an ancestor of this one: every language.
A moved file is listed by its old path as well as its new one (--no-renames),
so the language it left is analyzed too. Paths are read NUL-separated (-z), so
a name git would quote is read as it is. A diff that cannot be read selects
every language. A file a Go package embeds (//go:embed in a tracked .go file of
the checkout) is a Go input. A script named without an extension is a Python
input when its first line is a python shebang at either end of the diff, or
when that line cannot be read.

Usage:
  ops/ci/codeql-language-inputs.py select --event EVENT
      writes languages=<JSON list> to $GITHUB_OUTPUT (stdout without it) and
      logs, per language, the first input that selected it. For a push it
      reads GITHUB_API_URL, GITHUB_REPOSITORY, GITHUB_RUN_ID and GITHUB_TOKEN.
  ops/ci/codeql-language-inputs.py --self-test
"""
from __future__ import annotations

import fnmatch
import json
import os
import posixpath
import re
import subprocess
import sys
import urllib.request

LANGUAGES = ["go", "python", "javascript-typescript", "actions", "rust"]

SHARED = (
    ".github/workflows/codeql.yml",
    ".github/codeql/",
    "ops/ci/codeql-language-inputs.py",
    "ops/ci/check-codeql-database-coverage.py",
)

# .github/codeql/codeql-config.yml's paths-ignore: the languages read as source
# (Python, JavaScript/TypeScript) store nothing below these directories.
TEST_DIR = re.compile(r"(^|/)(tests|__tests__|testdata)/")
PY_SHEBANG = re.compile(rb"^#!.*\bpython[0-9.]*\b")

YAML = (".yml", ".yaml")
INPUTS = {
    # Go builds every module under the tracer: its sources, module files, the
    # C a cgo package compiles, the proto files signal-server's bindings are
    # generated from, and the two local actions the job runs before the build.
    # The Go extractor also stores every HTML file (html/template templates).
    "go": {
        "suffixes": (".go", ".c", ".h", ".s", ".S", ".html", ".htm", ".xhtml", ".xht"),
        "names": ("go.mod", "go.sum", "go.work", "go.work.sum"),
        "prefixes": ("signal-server/proto/", ".github/actions/setup-go-main-cache/",
                     ".github/actions/apt-failover/"),
        "skip_test_dirs": False,
    },
    # Python files, scripts named without .py that start with a python shebang,
    # and YAML: the extractor stores every YAML file, and the serverless model
    # reads handler definitions from it.
    "python": {
        "suffixes": (".py", ".pyi") + YAML,
        "names": (),
        "prefixes": (),
        "skip_test_dirs": True,
        "shebang": True,
    },
    # Script and markup files, and the configuration files the extractor
    # stores: js/empty-password-in-configuration-file reads every YAML and
    # JSON file in the database, and package.json and tsconfig.json shape
    # module resolution.
    "javascript-typescript": {
        "suffixes": (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue",
                     ".html", ".htm", ".xhtml", ".xht", ".hbs", ".ejs", ".njk", ".raml") + YAML,
        "names": ("package.json", "tsconfig.json"),
        "prefixes": (),
        "skip_test_dirs": True,
    },
    "actions": {
        "suffixes": (),
        "names": (),
        "prefixes": (".github/workflows/", ".github/actions/"),
        "skip_test_dirs": False,
    },
    # As before this list: Rust source, Cargo manifests and lock files,
    # toolchain files, .cargo/ and the tools workspace; and the local action
    # the job runs before the analysis.
    "rust": {
        "suffixes": (".rs",),
        "names": ("Cargo.toml", "Cargo.lock"),
        "prefixes": ("crates/", ".github/actions/free-runner-disk/"),
        "skip_test_dirs": False,
        "rust_extra": True,
    },
}


def is_shared(path: str) -> bool:
    return any(path == s or (s.endswith("/") and path.startswith(s)) for s in SHARED)


def is_input(language: str, path: str, first_line=lambda p: b"", embedded=lambda p: False) -> bool:
    """path (repository-relative) is one of language's inputs.

    first_line(path) returns the file's first line (bytes), or a list of the
    first lines at each revision that holds it, or None when it cannot be
    read; it is read only for a Python candidate whose name has no extension.
    embedded(path) says whether a Go package embeds the file.
    """
    rule = INPUTS[language]
    if language == "go" and embedded(path):
        return True
    if rule["skip_test_dirs"] and TEST_DIR.search(path):
        return False
    name = path.rsplit("/", 1)[-1]
    if rule["suffixes"] and path.endswith(rule["suffixes"]):
        return True
    if name in rule["names"] or (rule["prefixes"] and path.startswith(rule["prefixes"])):
        return True
    if rule.get("rust_extra") and (name.startswith("rust-toolchain") or "/.cargo/" in "/" + path):
        return True
    if rule.get("shebang") and "." not in name:
        lines = first_line(path)
        if lines is None:  # unreadable: analyze rather than skip
            return True
        if isinstance(lines, bytes):
            lines = [lines]
        return any(PY_SHEBANG.match(ln) for ln in lines)
    return False


def select(paths: list[str], first_line=lambda p: b"", embedded=lambda p: False) -> tuple[list[str], dict[str, str]]:
    """The languages paths need, in LANGUAGES order, and the input that chose each."""
    why: dict[str, str] = {}
    for p in paths:
        if is_shared(p):
            return list(LANGUAGES), {lang: p for lang in LANGUAGES}
        for lang in LANGUAGES:
            if lang not in why and is_input(lang, p, first_line, embedded):
                why[lang] = p
    return [lang for lang in LANGUAGES if lang in why], why


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def git_first_line(revs: list[str]):
    """Reads a path's first line at every one of revs that holds it: a list,
    or None when a revision holds the path and its content cannot be read."""
    def read(path: str):
        lines = []
        for rev in revs:
            # Trees only: the checkout fetches no blob until one is read.
            t = subprocess.run(["git", "ls-tree", "-z", rev, "--", path], capture_output=True)
            if t.returncode:
                return None
            if not t.stdout:
                continue  # not at this revision
            r = subprocess.run(["git", "show", f"{rev}:{path}"], capture_output=True)
            if r.returncode:
                return None
            lines.append(r.stdout.split(b"\n", 1)[0])
        return lines
    return read


EMBED = re.compile(r"^//go:embed\s+(.+)$")


def embed_patterns(lines) -> list[tuple[str, str]]:
    """(package directory, pattern) for each //go:embed line; lines are
    (path of the .go file, line text)."""
    out = []
    for path, text in lines:
        m = EMBED.match(text.strip())
        if not m:
            continue
        d = posixpath.dirname(path)
        for tok in re.findall(r'"[^"]*"|`[^`]*`|\S+', m.group(1)):
            tok = tok.strip('"`')
            if tok.startswith("all:"):
                tok = tok[4:]
            out.append((d, tok))
    return out


def embedded_by(patterns: list[tuple[str, str]]):
    """embedded(path): a pattern names the file or a directory above it."""
    def embedded(path: str) -> bool:
        for d, pat in patterns:
            rel = path[len(d) + 1:] if d else path
            if d and not path.startswith(d + "/"):
                continue
            parts = rel.split("/")
            for i in range(1, len(parts) + 1):
                if fnmatch.fnmatchcase("/".join(parts[:i]), pat):
                    return True
        return False
    return embedded


def checkout_embeds():
    """The //go:embed lines of the checkout's tracked .go files."""
    r = subprocess.run(["git", "grep", "-z", "-e", "^[[:space:]]*//go:embed", "--", "*.go"],
                       capture_output=True, text=True)
    if r.returncode not in (0, 1):
        raise RuntimeError(r.stderr.strip())
    lines = []
    for rec in r.stdout.split("\n"):
        if "\0" in rec:
            path, text = rec.split("\0", 1)
            lines.append((path, text))
    return embedded_by(embed_patterns(lines))


def last_successful_push_base(head: str) -> str | None:
    """The head of the newest successful codeql.yml push run on main that is
    an ancestor of head, other than this run."""
    url = (f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}"
           "/actions/workflows/codeql.yml/runs?branch=main&event=push&status=success&per_page=100")
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
        "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(req, timeout=30) as r:
        runs = json.load(r)["workflow_runs"]
    this_run = os.environ.get("GITHUB_RUN_ID", "")
    for run in runs:
        if str(run["id"]) == this_run:
            continue
        sha = run["head_sha"]
        if subprocess.run(["git", "merge-base", "--is-ancestor", sha, head]).returncode == 0:
            return sha
    return None


def names(z: str) -> list[str]:
    return [p for p in z.split("\0") if p]


def changed(event: str) -> tuple[list[str] | None, str, list[str]]:
    """(changed paths or None for every language, what was diffed, revisions to read from)."""
    if event == "pull_request":
        try:
            return names(git("diff", "--no-renames", "--name-only", "-z", "HEAD^1", "HEAD")), "HEAD^1..HEAD", ["HEAD", "HEAD^1"]
        except subprocess.CalledProcessError as e:
            return None, f"the pull request's diff could not be read ({e.stderr.strip()})", []
    if event == "push":
        head = git("rev-parse", "HEAD").strip()
        try:
            base = last_successful_push_base(head)
        except Exception as e:  # any failure to find the base analyzes everything
            return None, f"the last successful push run could not be read ({e})", []
        if base is None:
            return None, "no successful codeql.yml push run on main is an ancestor of this commit", []
        try:
            return names(git("diff", "--no-renames", "--name-only", "-z", base, head)), f"{base}..{head}", [head, base]
        except subprocess.CalledProcessError as e:
            return None, f"{base}..{head} could not be read ({e.stderr.strip()})", []
    return None, f"{event} analyzes every language", []


def cmd_select(event: str) -> int:
    paths, what, revs = changed(event)
    if paths is None:
        langs, why = list(LANGUAGES), {}
        print(f"every language: {what}")
    else:
        try:
            embedded = checkout_embeds()
        except Exception as e:  # cannot read the embeds: every file counts for Go
            print(f"the //go:embed lines could not be read ({e}): Go is analyzed")
            embedded = lambda p: True
        langs, why = select(paths, git_first_line(revs), embedded)
        print(f"{event}: {len(paths)} changed files in {what}")
        for lang in LANGUAGES:
            print(f"  {lang}: " + (f"analyzed ({why[lang]})" if lang in why else "no input changed, left out"))
    line = f"languages={json.dumps(langs, separators=(',', ':'))}"
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(line + "\n")
    else:
        print(line)
    return 0


def self_test() -> int:
    shebang = {"ops/scripts/tool": b"#!/usr/bin/env python3", "ops/scripts/sh-tool": b"#!/bin/bash"}
    fl = lambda p: shebang.get(p, b"")
    cases = [
        ("docs only", ["docs/a.md", "README.md"], []),
        ("a Python file", ["ops/x/y.py"], ["python"]),
        ("a Python file under tests/", ["tests/test_y.py", "ops/a/tests/b.py"], []),
        ("a python-shebang script without .py", ["ops/scripts/tool"], ["python"]),
        ("a shell script without an extension", ["ops/scripts/sh-tool"], []),
        ("YAML is read by Python and JavaScript", ["ansible/roles/r/tasks/main.yml"],
         ["python", "javascript-typescript"]),
        ("a workflow is Actions, and YAML", [".github/workflows/x.yml"],
         ["python", "javascript-typescript", "actions"]),
        ("a composite action", [".github/actions/a/run.sh"], ["actions"]),
        ("a Go file", ["ops/enrollment/main.go"], ["go"]),
        ("go.sum", ["signal-server/go.sum"], ["go"]),
        ("signal-server's proto", ["signal-server/proto/x.proto"], ["go"]),
        ("an HTML template is read by Go and JavaScript", ["ops/goat-id-console/web/index.html"],
         ["go", "javascript-typescript"]),
        ("a TypeScript file", ["ops/goat-id-console/web/src/a.tsx"], ["javascript-typescript"]),
        ("package.json", ["ops/x/package.json"], ["javascript-typescript"]),
        ("a .rs file", ["relay/src/main.rs"], ["rust"]),
        ("anything under crates/", ["crates/README.md"], ["rust"]),
        ("a Cargo lock file", ["Cargo.lock"], ["rust"]),
        ("a toolchain file", ["rust-toolchain.toml"], ["rust"]),
        ("a .cargo entry", ["x/.cargo/config.toml"], ["rust"]),
        ("the CodeQL config selects all", [".github/codeql/codeql-config.yml"], LANGUAGES),
        ("codeql.yml selects all", [".github/workflows/codeql.yml"], LANGUAGES),
        ("this script selects all", ["ops/ci/codeql-language-inputs.py"], LANGUAGES),
        ("the coverage check selects all", ["ops/ci/check-codeql-database-coverage.py"], LANGUAGES),
    ]
    bad = 0
    for name, paths, want in cases:
        got, _ = select(paths, fl)
        ok = got == want
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f": got {got}, want {want}"))
    emb = embedded_by(embed_patterns([
        ("ops/a/store.go", "//go:embed schema.sql"),
        ("ops/b/db.go", "//go:embed migrations/*.sql"),
        ("ops/c/web.go", '//go:embed all:static "install.sh"'),
    ]))
    lines = {"ops/scripts/was-py": [b"#!/bin/bash", b"#!/usr/bin/env python3"],
             "ops/scripts/unread": None, "ops/scripts/gone": []}
    more = [
        ("an embedded file selects Go", ["ops/a/schema.sql"], emb, fl, ["go"]),
        ("an embedded glob selects Go", ["ops/b/migrations/001.sql"], emb, fl, ["go"]),
        ("a file the glob does not name", ["ops/b/other.sql"], emb, fl, []),
        ("a file under an embedded directory", ["ops/c/static/a.css"], emb, fl, ["go"]),
        ("a quoted embed name", ["ops/c/install.sh"], emb, fl, ["go"]),
        ("the same name in another package", ["ops/z/schema.sql"], emb, fl, []),
        ("python at one end of the diff", ["ops/scripts/was-py"], emb, lines.get, ["python"]),
        ("a first line that cannot be read", ["ops/scripts/unread"], emb, lines.get, ["python"]),
        ("a script at neither end", ["ops/scripts/gone"], emb, lines.get, []),
    ]
    for name, paths, e, f, want in more:
        got, _ = select(paths, f, e)
        ok = got == want
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f": got {got}, want {want}"))
    print("codeql-language-inputs self-test:", "ok" if not bad else f"{bad} failed")
    return 1 if bad else 0


def main() -> int:
    a = sys.argv[1:]
    if a == ["--self-test"]:
        return self_test()
    if len(a) == 3 and a[0] == "select" and a[1] == "--event":
        return cmd_select(a[2])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
