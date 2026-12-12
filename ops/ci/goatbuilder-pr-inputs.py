#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""goatbuilder-pr-inputs.py: the repository files a goatbuilder-pr run reads, derived from the code.

goatbuilder-pr (.github/workflows/goatbuilder-pr.yml) takes no top-level
`paths` filter: its `changes` job runs ops/ci/changed-paths.py with the globs
in its PATHS list and skips the other jobs when the change touches none of
them, on a pull request and in the merge queue alike. That filter is complete
only if it names every file the jobs read. This script derives that list from
the code, so it is not traced by hand; tests/test_goatbuilder_pr_inputs.py
checks that every path it prints starts the workflow.

What it follows:

  - The workflow. Every `run:` step and every string value of every step
    (`hashFiles(...)` keys among them) of every job, and every local action a
    step `uses:`, read relative to the repository root and to the step's
    working directory. The `changes` job's PATHS list is not read. The
    `macos` job is not followed: it runs on a pull request or a merge group
    only when the change touches `crates/*`, the workflow or the scope script
    (ops/ci/goatbuilder-pr-scope.sh --macos), and any of those that is an
    input is printed for the jobs below.
  - Cargo. The crates the steps' `cargo` commands name (`-p`, or every
    member of the workspace with `--workspace`; `cargo nextest archive`
    builds the tests as `cargo test` does), in the workspace of the step's
    directory or of a `cd DIR &&` before the command, and the
    binaries the steps run from `target/debug/`, with their path
    dependencies, dev-dependencies of the crates checked or tested, and the
    `[patch]` copies Cargo.lock uses: each crate directory whole. Then the
    workspace manifest and lock, each Cargo.toml above a package up to its
    workspace root. Configuration is listed whether or not the file exists
    today, since adding one changes the build: `.cargo/config.toml` and
    `rust-toolchain(.toml)` in each directory a cargo command runs in and
    above it; `clippy.toml` and `rustfmt.toml` above each crate a
    `cargo clippy` or `cargo fmt` reads, up to the first one present; and
    `.config/nextest.toml` at a workspace `cargo nextest` builds.
  - Rust sources. In every crate of that closure: every `include_str!`,
    `include_bytes!` and `include!` target, every rust-embed `#[folder]`, and
    every repository path a string literal names in `src/` and `build.rs`
    (the crates' code runs: the tests call it and the steps run the
    binaries against this tree). In the crates the steps test, the test
    targets they run, with the modules those targets declare. A script a
    test target names is followed; one only `src/` names is an input but is
    not followed: the steps run the binaries on plans, dry runs and the mock
    (`--plan`, `--dry-run`, `--mock`), which name the scripts a deploy runs
    without running them. Literals in comments, in calls that make or
    remove a directory or file (`create_dir_all`, `remove_file`), in
    `Regex::new` (a pattern) and in prefix and suffix comparisons
    (`starts_with`, `strip_prefix`) are dropped;
    a `///` doc comment in `src/` is text clap prints as `--help`, so a
    `docs/` path in one is an input (legibility.rs requires each docs/ path
    the tool prints to exist); where a Rust file checks that a path joined
    from a value exists (`root.join(path).exists()`), the values of the keys
    it reads just before (`p.read`, `m.builder`) in the data files it names
    are inputs (`ops/phases/catalog.yaml`, `ops/goatbuilder/families/*`);
    a name joined onto a directory other than the root or the crate (a
    temporary home) is not a repository path, and a path joined onto
    `CARGO_MANIFEST_DIR` is under the crate; `#[cfg(test)]` blocks count only in crates whose unit tests run.
  - Ansible. A play on an `ansible-playbook` command (in shell, at a command
    position; in Python, a list whose element is "ansible-playbook") runs:
    it is followed from the root, the file's directory or a directory holding
    ansible.cfg, into its task and playbook includes, its roles (whole, and
    their tasks, handlers, defaults, vars and meta), the scripts it runs and
    the paths it names, relative to the play's directory (`{{ playbook_dir }}`),
    the role (`{{ role_path }}`) and its own. Comments and message values
    (name, msg, fail_msg) are dropped. A test target that runs
    ansible-playbook runs the roles it names.
  - Walks and git pathspecs. A test target or script that walks directories
    (read_dir, os.walk, rglob) reads a top-level directory it joins onto the
    root or that a loop takes in turn (`for root in ["crates", "ops"]`), whole
    or as the one extension it keeps; one that walks the repository root
    itself (`walk(&root, ..)` with root bound to `repo_root()`, the crate's
    directory with its parents) reads every file of that extension
    (`**/*.rs`). A root bound to the crate's own directory is under the
    crate. A `git grep`/`git ls-files` reads its pathspecs whole
    (`docs/**`, `CLAUDE.md`).
  - Scripts. In each shell or Python file reached, every repository path it
    names is an input, and a named shell or Python file is followed in turn,
    except where a Python line only reads it (`.read_text()`, `open(`).
    A path is read relative to the repository root and to the file's own
    directory (`$HERE/...`); in Python, to each directory above it too
    (`HERE.parent / ...`, `parents[N] / ...`). A glob a followed file runs
    (`unittest discover -s DIR -p 'test_x_*.py'`) is followed into each file
    it matches; any other glob is a list of files read and is not followed. In shell, comments,
    message lines (echo, printf, die, ...), case patterns and the directories
    `mkdir` makes are dropped; in Python, comments,
    docstrings and the strings of print, raise and error calls. Python
    imports of a sibling module are followed.

A path is printed when it names a tracked file. A literal naming a directory
prints the directory whole (`dir/**`): the code walks or copies it. A
top-level directory (`ops`, `docs`) is a root the code builds paths on, not
printed whole, unless NARROW names the walk. A
literal built with a placeholder (`{name}`, `$x`) prints a glob, kept when it
matches a tracked file, fixes more than a top-level directory before its
first `*` and fixes part of its last segment (`ops/goatbuilder/*.yaml`,
`tests/test_x_*.py`; not `ops/*` or `.github/workflows/*`). Data files (YAML,
JSON, TOML) are inputs but are not followed, and neither are the files in a
directory printed whole.

NOT_RUN names the branches no goatbuilder-pr run takes, each by the path and
the file that names it there, with the code that decides it. The path is left
out where that file names it; a path some reached code names elsewhere is
still printed. NARROW names the directories a file names whole but reads
only some files of, by the directory and the file, with the files it reads.

Paths are printed relative to the repository root, one per line, sorted, with
every path a printed `dir/**` covers left out.

Usage:
  goatbuilder-pr-inputs.py [--repo DIR] [--why PATH] [--write]

--why PATH prints the files that name PATH. --write replaces the `changes`
job's PATHS list in the workflow with this script's output.
"""
from __future__ import annotations

import argparse
import io
import posixpath
import re
import subprocess
import sys
import tokenize
import tomllib
from pathlib import Path

import yaml

WORKFLOW = ".github/workflows/goatbuilder-pr.yml"
SKIP_JOBS = {"macos"}

NOT_RUN: dict[tuple[str, str], str] = {}

NARROW = {
    (".github/workflows/**", "crates/goatbuilder/src/update.rs"):
        ((".github/workflows/goatbuilder-release.yml", ".github/workflows/_release-binary.yml"),
         "its test reads the first release signer's two workflows, signature::RELEASE_WORKFLOW and SIGNING_WORKFLOW"),
}

CARGO_CONFIGS = (".cargo/config.toml", ".cargo/config")
TOOLCHAIN_FILES = ("rust-toolchain.toml", "rust-toolchain")
CLIPPY_FILES = ("clippy.toml", ".clippy.toml")
RUSTFMT_FILES = ("rustfmt.toml", ".rustfmt.toml")
DATA_EXT = (".yaml", ".yml", ".json", ".toml")
EXISTS_VAR_RX = re.compile(r"\.join\(\s*&?\s*[a-z_][\w.]*\s*\)\s*\.(?:exists|is_file|is_dir)\(\)")
# Printed paths a test requires to exist: crates/goatbuilder/tests/legibility.rs
# (check_d) requires each docs/ path the tool prints, its --help included, to be a file.
PRINTED_DOCS = ("docs/",)
SCRIPT_EXT = (".sh", ".bash", ".py")
SKIP_DIRS = {".git", "target", "node_modules", "__pycache__", ".venv"}

SEG = r"[A-Za-z0-9_.@+*{}$-]"
PATH_RX = re.compile(
    r"(?<![A-Za-z0-9_.@+*{}$/-])"
    r"((?:\$\{\{[^}]*\}\}/|\{\{\s*[A-Za-z_][A-Za-z0-9_]*\s*\}\}/|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?/|\$\([^()]*\)/|\{[a-z_]*\}/)*)"
    rf"((?:\.\.?/)*{SEG}+(?:/{SEG}+)*/?)"
)
MKDIR_SH = re.compile(r"\bmkdir\b[^;&|\n]*")
# Calls whose string arguments name no file read: a directory made or a file
# removed, a pattern, a prefix or suffix compared.
NOT_READ_RS = re.compile(r"\b(?:create_dir(?:_all)?|remove_(?:file|dir(?:_all)?)|Regex::new)\s*\("
                         r"|\.(?:starts_with|ends_with|strip_prefix|strip_suffix|trim_start_matches|trim_end_matches)\s*\(")
CASE_ARM = re.compile(r"^\s*\(?[^\s()|]+(?:\s*\|\s*[^\s()|]+)*\)(?:\s|$)")
SHELL_MESSAGE = re.compile(r"^\s*(?:echo|printf|die|warn|log|fail|info|note|usage|say|err)\b")
DISCOVER_RX = re.compile(r"discover\s+-s\s+(\S+)\s+-p\s+['\"]?([^'\"\s]+)")
CARGO_RX = re.compile(r"\bcargo\s+(?:\+\S+\s+)?(test|check|clippy|build|run|nextest\s+archive)\b([^\n;&|)]*)")
BIN_RX = re.compile(r"target/debug/([A-Za-z0-9_-]+)\b")
PY_MESSAGE_CALLS = {"print", "error", "exit", "fail", "warn", "warning", "skipTest"}
INCLUDE_RX = re.compile(r"\binclude(?:_str|_bytes)?!\s*\(\s*\"((?:[^\"\\]|\\.)*)\"")
FOLDER_RX = re.compile(r"#\[folder\s*=\s*\"([^\"]+)\"")
RUST_JOIN_RX = re.compile(r"((?:\.join\(\s*\"(?:[^\"\\]|\\.)*\"\s*\)\s*)+)")
MOD_RX = re.compile(r"(?:#\[path\s*=\s*\"([^\"]+)\"\]\s*)?(?:pub(?:\([^)]*\))?\s+)?mod\s+([a-z_][a-z0-9_]*)\s*;")
CFG_TEST_RX = re.compile(r"#\[cfg\(test\)\]\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+\w+\s*\{")
GIT_READ_RX = re.compile(r"\bgit\b[^\n;|&]*?\s(?:grep|ls-files)\b[^\n;|&]*?\s--\s+([^\n;|&]*)")
WALK_RX = re.compile(r"\bread_dir\b|WalkDir|\bos\.walk\(|\.rglob\(|\.walk\(")
WALK_EXT_RX = re.compile(r"""extension\(\)[^;{]{0,80}?["'](\w+)["']|\.suffix\s*==\s*["']\.(\w+)["']|ends_?with\(\s*["']\.(\w+)["']\s*\)|rglob\(\s*["']\*\.(\w+)["']\s*\)""")
PLAY_RX = re.compile(r"""[\w.{}$/-]+\.ya?ml\b""")
ANSIBLE_INCLUDE_RX = re.compile(r"""(?:include_tasks|import_tasks|import_playbook|include_vars|include|vars_files|file)\s*:\s*["']?([^"'\s]+\.ya?ml)|^\s*-\s*["']?([^"'\s:]+\.ya?ml)["']?\s*$""", re.M)
ANSIBLE_ROLE_RX = re.compile(r"""(?:\brole|\bname)\s*:\s*["']?([A-Za-z0-9_.-]+)["']?\s*$|^\s*-\s+["']?([A-Za-z0-9_.-]+)["']?\s*$""", re.M)
# The directories a loop takes in turn: `for root in ["crates", "ops"]`.
ROOT_LIST_RX = re.compile(r"""\bin\s+&?[\[(]\s*((?:["'][^"'\n]+["']\s*,\s*)*["'][^"'\n]+["'])\s*,?\s*[\])]""")
REPO_NAME = r"(?:repo|root|repo_root|REPO|ROOT|REPO_ROOT)\b(?:\(\))?"
# A top-level directory joined onto the repository root, ending the join.
ROOT_JOIN_RX = re.compile(REPO_NAME + r"""\s*(?:\.join\(|/)\s*["']([^"'/\n]+)["'](?!\s*(?:/|\)\s*\.join\()\s*["'])""")
# The root joined with a variable: `for root in ["crates", "ops"] { repo().join(root) }`.
ROOT_VAR_JOIN_RX = re.compile(REPO_NAME + r"""\s*(?:\.join\(\s*&?|/\s*)[a-z_]\w*\b""")
# A root bound to the crate's own directory: `let root = Path::new(env!("CARGO_MANIFEST_DIR"));`.
CRATE_ROOT_RX = re.compile(r"\blet\s+" + REPO_NAME + r"[^=;]*=\s*([^;]*CARGO_MANIFEST_DIR[^;]*);")
ROOT_ARG_RX = r"\(\s*&?\s*" + REPO_NAME + r"\s*[,)]"
FN_RX = re.compile(r"\b(?:fn|def)\s+([a-z_]\w*)\s*\(")
ANSIBLE_MESSAGE_RX = re.compile(r"^(\s*)(?:-\s+)?(?:name|msg|fail_msg|success_msg|description)\s*:\s*(.*)$")
PY_READ = re.compile(r"\.read_(?:text|bytes)\(|\bopen\(|safe_load|json\.load")
PY_RUN = re.compile(r"subprocess|check_output|Popen|\brun\(|spec_from_file_location|\bexec|[\"']bash[\"']|[\"']sh[\"']|python")
PY_IMPORT_RX = re.compile(r"^\s*(?:from\s+([A-Za-z_][\w.]*)\s+import|import\s+([A-Za-z_][\w.]*(?:\s*,\s*[A-Za-z_][\w.]*)*))", re.M)


# --- the tree -------------------------------------------------------------

class Tree:
    def __init__(self, root: Path):
        self.root = root
        try:
            out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True).stdout
            files = [f for f in out.decode().split("\0") if f]
        except (OSError, subprocess.CalledProcessError):
            files = []
        if not files:
            files = [p.relative_to(root).as_posix() for p in root.rglob("*")
                     if p.is_file() and not SKIP_DIRS.intersection(p.relative_to(root).parts)]
        self.files = set(files)
        self.dirs = {posixpath.dirname(f) for f in files}
        for d in list(self.dirs):
            while d:
                d = posixpath.dirname(d)
                self.dirs.add(d)
        self.dirs.discard("")
        self.top = {f.split("/")[0] for f in files}

    def text(self, rel: str) -> str:
        try:
            return (self.root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def under(self, d: str) -> list[str]:
        return [f for f in self.files if f.startswith(d + "/")]


def glob_rx(glob: str) -> re.Pattern:
    out = ""
    for part in re.split(r"(\*\*/|\*\*|\*)", glob):
        out += ("(?:.*/)?" if part == "**/" else ".*" if part == "**"
                else "[^/]*" if part == "*" else re.escape(part))
    return re.compile(out + "$")


def placeholders(p: str) -> str:
    """`{name}`, `${x}`, `$x`, `$(cmd)` and `${{ expr }}` become `*`."""
    p = re.sub(r"\$\{\{[^}]*\}\}|\$\{[^}]*\}|\$\([^()]*\)|\$[A-Za-z_][A-Za-z0-9_]*|\{[^{}/]*\}", "*", p)
    return re.sub(r"\*+", "*", p)


def resolve(tree: Tree, raw: str, bases: list[str]) -> str | None:
    """The input a path names: a tracked file, `dir/**` for a tracked directory,
    or a glob with a fixed first segment that matches a tracked file."""
    raw = placeholders(raw.strip().rstrip(".,:;"))
    if not raw or raw in (".", ".."):
        return None
    for base in bases:
        p = posixpath.normpath(posixpath.join(base, raw)) if base else posixpath.normpath(raw)
        if p.startswith("..") or p.startswith("/") or p == ".":
            continue
        if "*" not in p:
            if p in tree.files:
                return p
            if p in tree.dirs:
                return p + "/**"
            continue
        fixed = p.split("*")[0]
        if fixed.split("/")[0] not in tree.top or fixed.count("/") < (2 if fixed.endswith("/") else 1):
            continue
        if p.rsplit("/", 1)[-1] == "*":  # `dir/{}`: a name the code is given, as often a URL or a message
            continue
        rx = glob_rx(p)
        if any(rx.match(f) for f in tree.files):
            return p
    return None


# --- language strippers -----------------------------------------------------

def strip_shell(text: str) -> str:
    out = []
    for line in text.splitlines():
        s = line.lstrip()
        if s.startswith("#") or SHELL_MESSAGE.match(line):
            continue
        if CASE_ARM.match(line):  # a case pattern matches a name; it reads nothing
            continue
        line = re.sub(r"(^|\s)#[^'\"]*$", "", line)
        out.append(MKDIR_SH.sub(" ", line))
    return "\n".join(out)


def is_root_expr(expr: str, root_fns: set[str]) -> bool:
    """Whether an expression is the repository root: the crate's directory
    with its parents (`Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")`),
    a function returning that (`repo_root()`), the parent directories of a
    Python file (`Path(__file__).resolve().parents[2]`) or `git rev-parse
    --show-toplevel`, with nothing joined on after."""
    up = r"(?:parent\(\)|\.\./|\.\.\"|parents\[\d\]|\.parent\b)"
    for lit in re.findall(r"""\.join\(\s*"([^"]+)"|/\s*["']([^"']+)["']""", expr):
        if any(seg not in ("..", ".", "") for seg in "".join(lit).split("/")):
            return False  # a directory under the root
    if ("CARGO_MANIFEST_DIR" in expr or "__file__" in expr) and re.search(up, expr):
        return True
    if "--show-toplevel" in expr:
        return True
    return any(re.search(r"(?<![\w.])" + re.escape(f) + r"\(\)", expr) for f in root_fns)


def strip_ansible(text: str) -> str:
    """Drop comments and message values (name, msg, fail_msg, success_msg),
    with the block scalars under them."""
    out, block = [], None
    for line in text.splitlines():
        indent = len(line) - len(line.lstrip())
        if block is not None:
            if line.strip() and indent <= block:
                block = None
            else:
                continue
        if line.lstrip().startswith("#"):
            continue
        m = ANSIBLE_MESSAGE_RX.match(line)
        if m:
            if m.group(2).strip()[:1] in ("|", ">") or not m.group(2).strip():
                block = len(m.group(1))
            continue
        out.append(line)
    return "\n".join(out)


def python_strings(text: str) -> tuple[list[str], list[str]]:
    """The string literals of Python code outside comments, docstrings and
    message calls, and the paths built by joining literals (`root / "a" / "b"`,
    `os.path.join(x, "a", "b")`, `Path("a", "b")`), each with its line."""
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return [(text, 0)], []
    lines = text.splitlines(keepends=True)
    offs = [0]
    for ln in lines:
        offs.append(offs[-1] + len(ln))

    def at(pos):
        return offs[pos[0] - 1] + pos[1]

    fstart = getattr(tokenize, "FSTRING_START", None)
    fend = getattr(tokenize, "FSTRING_END", None)
    items = []  # (kind, value) with kind in {"s", "op", "name", "nl"}
    rows = []  # the line of each item
    i = 0
    while i < len(toks):
        t = toks[i]
        if t.type == tokenize.STRING:
            items.append(("s", t.string)); rows.append(t.start[0])
        elif fstart is not None and t.type == fstart:
            depth, j = 1, i + 1
            while j < len(toks) and depth:
                depth += (toks[j].type == fstart) - (toks[j].type == fend)
                j += 1
            items.append(("s", text[at(t.start):at(toks[j - 1].end)])); rows.append(t.start[0])
            i = j
            continue
        elif t.type == tokenize.OP:
            items.append(("op", t.string)); rows.append(t.start[0])
        elif t.type == tokenize.NAME:
            items.append(("name", t.string)); rows.append(t.start[0])
        elif t.type in (tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER):
            items.append(("nl", "")); rows.append(t.start[0])
        i += 1

    def value(s: str) -> str:
        m = re.match(r"(?i)([rbuf]*)(\"\"\"|'''|\"|')", s)
        if not m:
            return s
        body = s[m.end():len(s) - len(m.group(2))]
        return body

    strings, joins = [], []
    skip_until_depth = None
    depth = 0
    raise_line = False
    for k, (kind, v) in enumerate(items):
        prev = items[k - 1] if k else ("nl", "")
        nxt = items[k + 1] if k + 1 < len(items) else ("nl", "")
        if kind == "nl":
            raise_line = False
            continue
        if kind == "name" and v == "raise":
            raise_line = True
        if kind == "op" and v in "([{":
            depth += 1
            if skip_until_depth is None and prev[0] == "name" and prev[1] in PY_MESSAGE_CALLS:
                skip_until_depth = depth
        elif kind == "op" and v in ")]}":
            if skip_until_depth == depth:
                skip_until_depth = None
            depth -= 1
        if kind != "s":
            continue
        if skip_until_depth is not None or raise_line:
            continue
        if prev[0] == "nl" and nxt[0] == "nl":  # a docstring or a bare string statement
            continue
        strings.append((value(v), rows[k]))
    # Joined literals: `/` chains and join()/Path() argument lists.
    k = 0
    while k < len(items):
        kind, v = items[k]
        if kind == "op" and v == "/" and k + 1 < len(items) and items[k + 1][0] == "s":
            parts, j = [], k
            while j + 1 < len(items) and items[j][1] == "/" and items[j + 1][0] == "s":
                parts.append(value(items[j + 1][1]))
                j += 2
            joins.append(("/".join(parts), rows[k]))
            k = j
            continue
        if kind == "name" and v in ("join", "Path", "PurePath", "PurePosixPath") and k + 1 < len(items) and items[k + 1][1] == "(":
            parts, j, d = [], k + 2, 1
            while j < len(items) and d:
                if items[j][1] in ("(", "[", "{"):
                    d += 1
                elif items[j][1] in (")", "]", "}"):
                    d -= 1
                elif d == 1 and items[j][0] == "s":
                    parts.append(value(items[j][1]))
                j += 1
            if parts:
                joins.append(("/".join(parts), rows[k]))
            k = j
            continue
        k += 1
    return strings, joins


def rust_lex(text: str) -> tuple[str, list[tuple[int, str]]]:
    """Rust source with comments blanked, and its string literals with their offsets."""
    out = list(text)
    lits = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
            continue
        if text.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if text.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif text.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            for k in range(i, j):
                if out[k] != "\n":
                    out[k] = " "
            i = j
            continue
        m = re.match(r"b?r(#*)\"", text[i:i + 70]) if c in "br" and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")) else None
        if m:
            close = "\"" + m.group(1)
            j = text.find(close, i + m.end())
            j = n if j < 0 else j
            lits.append((i, text[i + m.end():j]))
            i = j + len(close)
            continue
        if c == "\"" or (c == "b" and text.startswith("b\"", i) and (i == 0 or not text[i - 1].isalnum())):
            s = i + (2 if c == "b" else 1)
            j = s
            while j < n and text[j] != "\"":
                j += 2 if text[j] == "\\" else 1
            lits.append((i, text[s:j]))
            i = j + 1
            continue
        if c == "'":
            m = re.match(r"'(?:\\.|\\u\{[0-9a-fA-F]+\}|\\x[0-9a-fA-F]{2}|[^\\'])'", text[i:i + 12])
            if m:
                i += m.end()
                continue
        i += 1
    return "".join(out), lits


def _closing(src: str, i: int, opening: str, closing: str) -> int:
    """The offset after the bracket that closes the one at i, skipping string
    and character literals (a pattern's `\\(` is not a bracket)."""
    depth, j, n = 0, i, len(src)
    while j < n:
        c = src[j]
        m = re.match(r"b?r(#*)\"", src[j:j + 70]) if c in "br" and (j == 0 or not (src[j - 1].isalnum() or src[j - 1] == "_")) else None
        if m:
            k = src.find("\"" + m.group(1), j + m.end())
            j = n if k < 0 else k + 1 + len(m.group(1))
            continue
        if c == "\"":
            j += 1
            while j < n and src[j] != "\"":
                j += 2 if src[j] == "\\" else 1
            j += 1
            continue
        if c == "'":
            m = re.match(r"'(?:\\.|\\u\{[0-9a-fA-F]+\}|\\x[0-9a-fA-F]{2}|[^\\'])'", src[j:j + 12])
            if m:
                j += m.end()
                continue
        if c == opening:
            depth += 1
        elif c == closing:
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return n


def paren_end(src: str, i: int) -> int:
    return _closing(src, i, "(", ")")


def block_end(src: str, i: int) -> int:
    return _closing(src, i, "{", "}")


# --- the walk ---------------------------------------------------------------

class Inputs:
    def __init__(self, tree: Tree, not_run: dict | None = None, narrow: dict | None = None,
                 holding: dict | None = None):
        self.tree = tree
        self.not_run = NOT_RUN if not_run is None else not_run
        self.narrow = NARROW if narrow is None else narrow
        self.holding = holding or {}
        self.named: dict[str, set[str]] = {}  # input -> files naming it
        self.followed: set[str] = set()
        self.queue: list[str] = []
        self.plays: list[tuple[str, str]] = []  # (ansible file, the directory its play runs from)
        self.ansible_dirs = sorted(posixpath.dirname(f) for f in tree.files if posixpath.basename(f) == "ansible.cfg")

    def add(self, path: str | None, by: str, follow: bool = True, runs_glob: bool = False, walk: bool = False) -> None:
        if not path:
            return
        key = (path, by)
        if key in self.not_run:
            return
        hold = self.holding.get(key)
        if hold:
            rx, kept = glob_rx(path), re.compile(hold[0])
            for f in sorted(f for f in self.tree.files if rx.match(f) and kept.search(self.tree.text(f))):
                self.named.setdefault(f, set()).add(by)
            return
        narrow = self.narrow.get(key)
        if narrow:
            for p in narrow[0]:
                self.named.setdefault(p, set()).add(by)
            return
        if path.endswith("/**") and "/" not in path[:-3] and not walk:
            return  # a top-level directory is a root to build paths on, not a walk
        self.named.setdefault(path, set()).add(by)
        if not follow or path.endswith("/**"):
            return
        # A glob the code runs (`unittest discover -p 'test_x_*.py'`) runs each
        # file it matches; any other glob is a list of files read, not run.
        if "*" in path and not runs_glob:
            return
        rx = glob_rx(path) if "*" in path else None
        for f in sorted(f for f in self.tree.files if rx.match(f)) if rx else [path]:
            if f not in self.followed and self.is_script(f):
                self.followed.add(f)
                self.queue.append(f)

    def is_script(self, rel: str) -> bool:
        if rel.endswith(SCRIPT_EXT):
            return True
        if "." in posixpath.basename(rel):
            return False
        head = self.tree.text(rel)[:80]
        return head.startswith("#!") and re.search(r"\b(?:ba|z)?sh\b|python", head.splitlines()[0] if head else "") is not None

    def paths_in(self, text: str, by: str, bases: list[str], follow: bool = True) -> None:
        for m in PATH_RX.finditer(text):
            prefix, raw = m.group(1), m.group(2)
            if prefix:  # `$HERE/x`, `{r}/x`: the file's own directory first
                self.add(resolve(self.tree, raw, [b for b in bases if b] + [""]), by, follow)
            elif "/" in raw.rstrip("/"):
                self.add(resolve(self.tree, raw, bases), by, follow)
        for m in DISCOVER_RX.finditer(text):
            for b in bases:
                self.add(resolve(self.tree, f"{m.group(1)}/{m.group(2)}", [b]), by, follow, runs_glob=True)

    def drain(self) -> None:
        while self.queue:
            f = self.queue.pop()
            here = posixpath.dirname(f)
            text = self.tree.text(f)
            first = text.splitlines()[0] if text else ""
            if f.endswith(".py") or (not f.endswith((".sh", ".bash")) and "python" in first):
                self.python(f, here)
                code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
            else:
                code = strip_shell(text).replace("\\\n", " ")
                self.paths_in(code, f, ["", here])
                self.git_reads(code, f)
            self.runs_plays(code, f, here)
            self.walks(code, f)
            while self.plays:
                self.ansible(*self.plays.pop())
        while self.plays:
            self.ansible(*self.plays.pop())

    def git_reads(self, code: str, by: str) -> None:
        """`git grep ... -- 'docs/**' 'CLAUDE.md'`: the pathspecs are read whole.
        A git pathspec's `*` crosses `/`; `:!` excludes are left out (read elsewhere maybe)."""
        for m in GIT_READ_RX.finditer(code):
            for tok in m.group(1).split():
                tok = tok.strip("'\"")
                if not tok or tok[0] in ":$-":
                    continue
                spec = re.sub(r"(?<!\*)\*(?!\*)", "**", tok) if "*" in tok else tok
                if "*" in spec:
                    rx = glob_rx(spec)
                    if any(rx.match(f) for f in self.tree.files):
                        self.add(spec, by, follow=False, walk=True)
                else:
                    self.add(resolve(self.tree, spec, [""]), by, follow=False, walk=True)

    def walks(self, code: str, by: str) -> None:
        """A test or script that walks directories (read_dir, os.walk, rglob) and
        joins or lists a top-level directory (`repo.join("docs")`,
        `for root in ["crates", "ops"]`) reads it whole, or only the files of
        the one extension it keeps (`ends_with(".rs")`, `extension() == "md"`).
        The directory must be joined onto the root (`repo`, `root`, `REPO`,
        `ROOT`) or listed where the root is joined with a variable."""
        if not WALK_RX.search(code):
            return
        roots = [m.group(1) for m in CRATE_ROOT_RX.finditer(code)]
        if roots and not any("parent" in r or ".." in r for r in roots):
            return  # the root is the crate's directory, which is an input whole
        exts = {next(g for g in m.groups() if g) for m in WALK_EXT_RX.finditer(code)}
        # A walk of the repository root itself: `walk(&root, ...)` where the
        # function called walks and root is bound to the repository root.
        walkers = {"read_dir", "walk", "WalkDir::new", "os.walk"}
        root_fns = set()
        for m in FN_RX.finditer(code):
            if m.group(0).startswith("fn"):
                o = code.find("{", m.end())
                body = code[o:block_end(code, o)] if o >= 0 else ""
                if is_root_expr(body.strip("{} \n"), set()):
                    root_fns.add(m.group(1))
            else:  # a Python def: its indented lines
                body = re.split(r"\n(?=\S)", code[m.end():], maxsplit=1)[0]
            if WALK_RX.search(body):
                walkers.add(m.group(1))
        call = re.compile(r"(?<![\w.])(?:" + "|".join(re.escape(w) for w in sorted(walkers)) + r")\(\s*&?\s*([A-Za-z_]\w*)(\(\))?\s*[,)]")
        for m in call.finditer(code):
            name, called = m.group(1), m.group(2)
            if called:
                hit = name in root_fns
            else:
                binds = list(re.finditer(r"(?:\blet\s+(?:mut\s+)?|^\s*)" + re.escape(name) + r"\s*(?::[^=\n]+)?=(?!=)\s*([^;\n]+)", code[:m.start()], re.M))
                hit = bool(binds) and is_root_expr(binds[-1].group(1), root_fns)
            if hit:
                self.add(f"**/*.{next(iter(exts))}" if len(exts) == 1 else "**", by, follow=False, walk=True)
                break
        literals = set(ROOT_JOIN_RX.findall(code))
        if ROOT_VAR_JOIN_RX.search(code):
            for m in ROOT_LIST_RX.finditer(code):
                literals |= set(re.findall(r"""["']([^"'\n]+)["']""", m.group(1)))
        for lit in literals:
            if lit in self.tree.top and f"{lit}" in self.tree.dirs:
                self.add(f"{lit}/**/*.{next(iter(exts))}" if len(exts) == 1 else f"{lit}/**", by, follow=False, walk=True)

    def runs_plays(self, code: str, by: str, here: str) -> None:
        """A play on an `ansible-playbook` line runs: it is followed, from the
        root, the file's directory or a directory holding ansible.cfg."""
        py = by.endswith(".py") or "python" in (self.tree.text(by).splitlines() or [""])[0]
        for line in code.splitlines():
            i = line.find("ansible-playbook")
            if i < 0:
                continue
            if py and not re.search(r"""["']ansible-playbook["']""", line):
                continue  # in Python, the command is a list whose element is the bare name
            if not py and (line[:i].count('"') % 2 or line[:i].count("'") % 2):
                continue  # in shell, at a command position, not inside a string
            for tok in PLAY_RX.findall(line):
                for b in ["", here] + self.ansible_dirs:
                    r = resolve(self.tree, tok, [b])
                    if r and not r.endswith("/**") and "*" not in r:
                        self.add(r, by, follow=False)
                        self.play(r, posixpath.dirname(r))
                        break

    def play(self, f: str, play_dir: str) -> None:
        key = "play:" + f
        if key not in self.followed:
            self.followed.add(key)
            self.plays.append((f, play_dir))

    def role(self, ansible_dir: str, name: str, by: str) -> None:
        d = f"{ansible_dir}/roles/{name}"
        if d not in self.tree.dirs:
            return
        self.add(d + "/**", by, follow=False)
        for f in sorted(self.tree.under(d)):
            if f.endswith((".yml", ".yaml")) and f.split("/")[len(d.split("/"))] in ("tasks", "handlers", "defaults", "vars", "meta"):
                self.play(f, ansible_dir)

    def ansible(self, f: str, play_dir: str) -> None:
        """A play or tasks file that runs: its includes, its roles (whole, and
        their tasks), the scripts it runs, and the paths it names, relative to
        the play's directory (`{{ playbook_dir }}`) and its own."""
        text = strip_ansible(self.tree.text(f))
        here = posixpath.dirname(f)
        m = re.match(r"(.*)/roles/([^/]+)/", f)
        bases = [b for b in ([f"{m.group(1)}/roles/{m.group(2)}"] if m else []) + [play_dir, here] if b]
        self.paths_in(text, f, bases + [""])
        for i in ANSIBLE_INCLUDE_RX.finditer(text):
            r = resolve(self.tree, i.group(1) or i.group(2), [here, play_dir] + ([f"{m.group(1)}/roles/{m.group(2)}/tasks"] if m else []))
            if r and r.endswith((".yml", ".yaml")):
                self.add(r, f, follow=False)
                self.play(r, play_dir)
        adir = m.group(1) if m else play_dir
        for i in ANSIBLE_ROLE_RX.finditer(text):
            self.role(adir, i.group(1) or i.group(2), f)
        for extra in ("ansible.cfg", "group_vars", "filter_plugins", "callback_plugins", "library"):
            self.add(resolve(self.tree, extra, [adir]), f, follow=False)

    def python(self, f: str, here: str) -> None:
        text = self.tree.text(f)
        strings, joins = python_strings(text)
        dirs = {here}
        # HERE / "x", HERE.parent / "x", parents[N] / "x": the file's directory and each above it.
        ups = [here]
        while ups[-1]:
            ups.append(posixpath.dirname(ups[-1]))
        lines = text.splitlines()

        def runs(row: int) -> bool:
            """False where the line only reads the file (`.read_text()`, `open(`)."""
            line = lines[row - 1] if 0 < row <= len(lines) else ""
            return not PY_READ.search(line) or bool(PY_RUN.search(line))

        for s, row in strings:
            self.paths_in(s, f, ["", here], runs(row))
        for j, row in joins:
            for b in ups:
                r = resolve(self.tree, j, [b])
                self.add(r, f, runs(row))
                if r and r.endswith("/**"):
                    dirs.add(r[:-3])
        for m in PY_IMPORT_RX.finditer(text):
            names = [m.group(1)] if m.group(1) else [x.strip() for x in m.group(2).split(",")]
            for name in names:
                mod = name.split(".")[0]
                for d in dirs:
                    for cand in (f"{d}/{mod}.py", f"{d}/{mod}/__init__.py"):
                        if cand.lstrip("/") in self.tree.files:
                            self.add(cand.lstrip("/"), f)


def cargo_closure(tree: Tree, cargo_dir: str, wanted: dict[str, dict]) -> tuple[dict[str, str], set[str]]:
    """Package name -> directory for every crate the build compiles, and the
    names of those whose dev-dependencies are compiled."""
    ws = tomllib.loads(tree.text(posixpath.join(cargo_dir, "Cargo.toml")) or "")
    members = {}
    for m in ws.get("workspace", {}).get("members", []):
        d = posixpath.normpath(posixpath.join(cargo_dir, m))
        man = tomllib.loads(tree.text(f"{d}/Cargo.toml") or "")
        if "package" in man:
            members[man["package"]["name"]] = d
    ws_deps = ws.get("workspace", {}).get("dependencies", {})
    lock = tree.text(posixpath.join(cargo_dir, "Cargo.lock"))
    # A [patch] copy is built when the lock holds that package with no source.
    locked = {m.group(1) for m in re.finditer(r'(?ms)^\[\[package\]\]\nname = "([^"]+)"\n(.*?)(?=^\[\[|\Z)', lock)
              if "source = " not in m.group(2)}
    patches = {}
    for table in ws.get("patch", {}).values():
        for name, spec in table.items():
            if isinstance(spec, dict) and "path" in spec and name in locked:
                patches[name] = posixpath.normpath(posixpath.join(cargo_dir, spec["path"]))

    def deps(d: str, dev: bool) -> dict[str, str]:
        man = tomllib.loads(tree.text(f"{d}/Cargo.toml") or "")
        tables = [man.get("dependencies", {}), man.get("build-dependencies", {})]
        if dev:
            tables.append(man.get("dev-dependencies", {}))
        for t in man.get("target", {}).values():
            tables += [t.get("dependencies", {}), t.get("build-dependencies", {})]
            if dev:
                tables.append(t.get("dev-dependencies", {}))
        out = {}
        for t in tables:
            for name, spec in t.items():
                if not isinstance(spec, dict):
                    continue
                pkg = spec.get("package", name)
                if spec.get("workspace"):
                    spec = ws_deps.get(name, {}) if isinstance(ws_deps.get(name), dict) else {}
                    if "path" in spec:
                        out[pkg] = posixpath.normpath(posixpath.join(cargo_dir, spec["path"]))
                elif "path" in spec:
                    out[pkg] = posixpath.normpath(f"{d}/{spec['path']}")
        return out

    crates: dict[str, str] = {}
    dev_crates = {n for n, w in wanted.items() if w["dev"]}
    todo = [(n, members.get(n), n in dev_crates) for n in wanted if n in members]
    while todo:
        name, d, dev = todo.pop()
        if not d or name in crates:
            continue
        crates[name] = d
        for dn, dd in deps(d, dev).items():
            todo.append((dn, patches.get(dn, dd), False))
    for name, d in patches.items():
        crates.setdefault(name, d)
    return crates, dev_crates


def rust_test_files(tree: Tree, d: str, targets: set[str] | None) -> list[str]:
    """The root file of each test target run (all of them when targets is
    None) and the modules each declares, recursively."""
    man = tomllib.loads(tree.text(f"{d}/Cargo.toml") or "")
    declared = {t["name"]: f"{d}/{t['path']}" for t in man.get("test", []) if "path" in t}
    roots = []
    if targets is None:
        roots = [f for f in tree.files if f.startswith(f"{d}/tests/") and f.count("/") == d.count("/") + 2 and f.endswith(".rs")]
        roots += [f for f in tree.files if re.fullmatch(re.escape(d) + r"/tests/[^/]+/main\.rs", f)]
        roots += list(declared.values())
    else:
        for t in targets:
            for cand in (declared.get(t), f"{d}/tests/{t}.rs", f"{d}/tests/{t}/main.rs"):
                if cand and cand in tree.files:
                    roots.append(cand)
                    break
    out, todo = [], [(r, True) for r in roots]
    while todo:
        f, is_root = todo.pop()
        if f in out:
            continue
        out.append(f)
        src, _ = rust_lex(tree.text(f))
        here = posixpath.dirname(f)
        own = here if is_root or posixpath.basename(f) == "mod.rs" else f[:-3]
        for m in MOD_RX.finditer(src):
            if m.group(1):
                cands = [posixpath.normpath(f"{here}/{m.group(1)}")]
            else:
                cands = [f"{own}/{m.group(2)}.rs", f"{own}/{m.group(2)}/mod.rs"]
            for c in cands:
                if c in tree.files:
                    todo.append((c, False))
                    break
    return out


def rust_file(inp: Inputs, f: str, crate_dir: str, literals: bool, cfg_test: bool, follow: bool = False) -> None:
    tree = inp.tree
    text = tree.text(f)
    src, lits = rust_lex(text)
    here = posixpath.dirname(f)
    for m in INCLUDE_RX.finditer(src):
        inp.add(resolve(tree, m.group(1), [here]), f)
    for m in FOLDER_RX.finditer(src):
        inp.add(resolve(tree, m.group(1), [crate_dir]), f)
    if not literals:
        return
    if not follow:
        # A `///` doc comment in src/ is text the tool prints: clap makes it
        # the `--help` of the item it documents, and a test requires every
        # docs/ path the tool prints to exist (PRINTED_DOCS).
        for m in re.finditer(r"(?m)^[ \t]*///(?!/)(.*)$", text):
            for pm in PATH_RX.finditer(m.group(1)):
                if pm.group(2).startswith(PRINTED_DOCS):
                    inp.add(resolve(tree, pm.group(2), [""]), f, follow=False)
    skip = [(m.start(), paren_end(src, m.end() - 1)) for m in NOT_READ_RS.finditer(src)]
    if not cfg_test:
        for m in CFG_TEST_RX.finditer(src):
            skip.append((m.start(), block_end(src, m.end() - 1)))
    bases = ["", crate_dir, here]
    for off, lit in lits:
        if any(a <= off < b for a, b in skip):
            continue
        lit = lit.replace("\\\n", "")
        if re.match(r"^/(?:\.\./)+", lit):  # concat!(env!("CARGO_MANIFEST_DIR"), "/../../ops/...")
            lit = lit[1:]
        for m in PATH_RX.finditer(lit):
            if "/" not in m.group(2).rstrip("/"):
                continue
            inp.add(resolve(tree, m.group(2), bases if m.group(2).startswith("..") else ["", crate_dir]), f, follow)
    for m in RUST_JOIN_RX.finditer(src):
        if any(a <= m.start() < b for a, b in skip):
            continue
        parts = re.findall(r"\"((?:[^\"\\]|\\.)*)\"", m.group(1))
        joined = "/".join(p.strip("/") for p in parts)
        # The expression the chain joins onto, back to the statement's start.
        base = re.split(r"[;{}]", src[max(0, m.start() - 300):m.start()])[-1]
        up = re.search(r"parent\(\)|\.\.", base)
        if "CARGO_MANIFEST_DIR" in base and not up and not joined.startswith(".."):
            bases = [crate_dir]  # under the crate, which is an input whole
        elif "/" not in joined and not (up or re.search(r"CARGO_MANIFEST_DIR|" + REPO_NAME, base)):
            continue  # one name joined onto some other directory (a temporary home)
        else:
            bases = [crate_dir, ""] if joined.startswith("..") else ["", crate_dir]
        r = resolve(tree, joined, bases)
        inp.add(r, f, follow)
        # A test that runs ansible-playbook runs the roles it names.
        rm = re.match(r"(.*)/roles/([^/]+)/\*\*$", r or "")
        if rm and follow and "ansible-playbook" in src:
            inp.role(rm.group(1), rm.group(2), f)
    if follow:  # a test target: what it walks
        inp.walks(src, f)
    while inp.plays:
        inp.ansible(*inp.plays.pop())


def ancestors(d: str) -> list[str]:
    """d and each directory above it, the root ("") last."""
    out = []
    d = "" if d in (".", "./") else d
    while True:
        out.append(d)
        if not d:
            return out
        d = posixpath.dirname(d)


def workspace_root(tree: Tree, d: str) -> str | None:
    """The directory of the Cargo workspace a cargo command run in d uses."""
    while True:
        man = posixpath.join(d, "Cargo.toml")
        if man in tree.files and re.search(r"(?m)^\[workspace\]", tree.text(man)):
            return d
        if not d:
            return None
        d = posixpath.dirname(d)


def derive(repo: Path, why: dict | None = None) -> list[str]:
    return derive_jobs(repo, WORKFLOW, lambda name: name not in SKIP_JOBS, why)


def derive_jobs(repo: Path, workflow: str, keep, why: dict | None = None,
                not_run: dict | None = None, narrow: dict | None = None,
                holding: dict | None = None) -> list[str]:
    """The inputs of the jobs of one workflow for which keep(job name) holds,
    with NOT_RUN and NARROW tables of the caller's own (this file's by
    default), and a HOLDING table: the files a walk reads only when their
    text matches, by the walk's glob and the file walking, with the pattern."""
    tree = Tree(repo)
    inp = Inputs(tree, not_run, narrow, holding)
    WORKFLOW = workflow
    wf_text = tree.text(WORKFLOW)
    wf = yaml.safe_load(wf_text) or {}
    inp.add(WORKFLOW, WORKFLOW, follow=False)
    default_wd = (wf.get("defaults", {}) or {}).get("run", {}).get("working-directory", "") or ""
    wanted: dict[str, dict] = {}  # package -> what is done with it
    whole: dict[str, dict] = {}   # workspace directory -> what `--workspace` does with every member
    workspaces: set[str] = set()
    run_bins: set[str] = set()
    step_dirs = {default_wd} if default_wd else set()

    fmt_roots: set[str] = set()      # workspaces `cargo fmt` checks
    nextest_roots: set[str] = set()  # workspaces `cargo nextest` builds or runs

    def fresh() -> dict:
        return {"dev": False, "tests": set(), "all_tests": False, "lib_tests": False, "clippy": False}

    for name, job in (wf.get("jobs") or {}).items():
        if not keep(name):
            continue
        job_wd = (job.get("defaults", {}) or {}).get("run", {}).get("working-directory", default_wd) or ""
        for step in job.get("steps", []) or []:
            wd = step.get("working-directory", job_wd) or ""
            if "${{" in wd:
                wd = ""
            step_dirs.add(wd)
            bases = ["", wd] if wd else [""]
            uses = step.get("uses", "")
            if isinstance(uses, str) and uses.startswith("./"):
                action = posixpath.normpath(uses[2:])
                inp.add(resolve(tree, action, [""]), WORKFLOW, follow=False)
                for af in ("action.yml", "action.yaml"):
                    if f"{action}/{af}" in tree.files:
                        a = yaml.safe_load(tree.text(f"{action}/{af}")) or {}
                        for s in (a.get("runs", {}) or {}).get("steps", []) or []:
                            if isinstance(s.get("run"), str):
                                inp.paths_in(strip_shell(s["run"]), f"{action}/{af}", ["", action])
            texts = []
            for k, v in step.items():
                if k in ("name", "uses", "if"):
                    continue
                if k == "env" and isinstance(v, dict):
                    texts += [str(x) for kk, x in v.items() if kk != "PATHS"]
                elif isinstance(v, dict):
                    texts += [str(x) for x in v.values()]
                else:
                    texts.append(str(v))
            body = strip_shell("\n".join(texts).replace("\\\n", " "))
            inp.paths_in(body, WORKFLOW, bases)
            for m in CARGO_RX.finditer(body):
                verb, args = m.group(1), m.group(2).split(" -- ")[0].split()
                if verb.startswith("nextest"):
                    verb = "test"  # `cargo nextest archive` builds every test it will run
                # `(cd crates && cargo build ...)` runs in crates.
                cds = re.findall(r"\bcd\s+([^\s;&|()$]+)\s*(?:&&|;)", body[body.rfind("\n", 0, m.start()) + 1:m.start()])
                root = workspace_root(tree, re.sub(r"^\.$", "", posixpath.normpath(posixpath.join(wd, cds[-1]))) if cds else wd)
                if root is not None:
                    workspaces.add(root)
                if verb == "test" and m.group(0).split()[1].startswith("nextest") and root is not None:
                    nextest_roots.add(root)
                pkgs, tests, sel, all_t = [], set(), False, False
                for i, a in enumerate(args):
                    if a in ("-p", "--package") and i + 1 < len(args):
                        pkgs.append(args[i + 1])
                    elif a.startswith("-p") and len(a) > 2:
                        pkgs.append(a[2:])
                    elif a == "--test" and i + 1 < len(args):
                        tests.add(args[i + 1])
                        sel = True
                    elif a in ("--lib", "--bins", "--bin", "--doc", "--examples"):
                        sel = True
                    elif a == "--all-targets":
                        all_t = True
                if not pkgs and root is not None and ("--workspace" in args or "--all" in args):
                    pkgs = [whole.setdefault(root, fresh())]
                for p in pkgs:
                    w = p if isinstance(p, dict) else wanted.setdefault(p, fresh())
                    if verb == "clippy":
                        w["clippy"] = True
                    if verb in ("test", "check", "clippy") and (verb == "test" or all_t):
                        w["dev"] = True
                    if verb == "test":
                        w["tests"] |= tests
                        w["lib_tests"] = True
                        if not sel:
                            w["all_tests"] = True
            run_bins |= set(BIN_RX.findall(body))
            for m in re.finditer(r"\bcargo\s+(?:\+\S+\s+)?(fmt|nextest)\b", body):
                root = workspace_root(tree, wd)
                if root is not None:
                    (fmt_roots if m.group(1) == "fmt" else nextest_roots).add(root)
    inp.drain()

    crates: dict[str, str] = {}
    crate_sources: set[str] = set()
    for cargo_dir in sorted(workspaces):
        ws = tomllib.loads(tree.text(posixpath.join(cargo_dir, "Cargo.toml")) or "")
        for m in ws.get("workspace", {}).get("members", []):
            d = posixpath.normpath(posixpath.join(cargo_dir, m))
            man = tomllib.loads(tree.text(f"{d}/Cargo.toml") or "")
            if "package" not in man:
                continue
            pkg = man["package"]["name"]
            if cargo_dir in whole:
                w = wanted.setdefault(pkg, fresh())
                for k, v in whole[cargo_dir].items():
                    w[k] = w[k] | v if isinstance(v, set) else (w[k] or v)
            bins = {b.get("name") for b in man.get("bin", [])} | {pkg}
            if bins & run_bins:
                wanted.setdefault(pkg, fresh())
        found, _ = cargo_closure(tree, cargo_dir, wanted)
        crates.update(found)
        for f in ("Cargo.toml", "Cargo.lock"):
            inp.add(resolve(tree, posixpath.join(cargo_dir, f), [""]), WORKFLOW, follow=False)
    # Configuration is listed whether or not the file exists today: adding one
    # changes what the jobs do. Cargo and rustup read theirs from each
    # directory a command runs in, upward to the root; nextest reads
    # .config/nextest.toml at the workspace root.
    for wd in sorted(step_dirs | workspaces):
        for d in ancestors(wd):
            for c in CARGO_CONFIGS + TOOLCHAIN_FILES:
                inp.add(posixpath.join(d, c), "cargo", follow=False)
    for root in sorted(nextest_roots):
        inp.add(posixpath.join(root, ".config/nextest.toml"), "nextest", follow=False)
    for name, d in sorted(crates.items()):
        inp.add(f"{d}/**" if f"{d}/Cargo.toml" in tree.files else None, "cargo", follow=False, walk=True)
        # Cargo reads each Cargo.toml above a package up to its workspace root.
        up = d
        while True:
            man = f"{up}/Cargo.toml" if up else "Cargo.toml"
            if man in tree.files:
                inp.add(man, "cargo", follow=False)
                if re.search(r"(?m)^\[workspace\]", tree.text(man)):
                    break
            if not up:
                break
            up = posixpath.dirname(up)
        w = wanted.get(name)
        # clippy uses the first clippy.toml above the crate and rustfmt the
        # first rustfmt.toml above each file: every place one could be added
        # up to that one (the crate directory itself is listed whole).
        for tool, names, runs in (("clippy", CLIPPY_FILES, bool(w and w["clippy"])),
                                  ("rustfmt", RUSTFMT_FILES, workspace_root(tree, d) in fmt_roots)):
            if not runs:
                continue
            for c in ancestors(posixpath.dirname(d)):
                found = False
                for x in names:
                    inp.add(posixpath.join(c, x), tool, follow=False)
                    found |= posixpath.join(c, x) in tree.files
                if found:
                    break
        lib_tests = bool(w and w["lib_tests"])
        runtime = [f for f in tree.under(d) if f.endswith(".rs") and (f.startswith(f"{d}/src/") or f == f"{d}/build.rs")]
        tests = rust_test_files(tree, d, None if (w and w["all_tests"]) else (w["tests"] if w else set())) if w else []
        for f in sorted(set(tree.under(d)) - set(runtime) - set(tests)):
            if f.endswith(".rs"):
                rust_file(inp, f, d, literals=False, cfg_test=False)
        for f in runtime:
            rust_file(inp, f, d, literals=True, cfg_test=lib_tests)
        for f in tests:
            rust_file(inp, f, d, literals=True, cfg_test=True, follow=True)
        crate_sources |= set(runtime) | set(tests)
    inp.drain()
    # A data file the Rust code reads names paths it may require to exist:
    # where a Rust file checks a path joined from a value
    # (`root.join(path).exists()`), the values of the keys it reads just
    # before (`p.read`, `m.builder`, `m.directions`) in the data files it
    # names are inputs, not followed (ops/phases/catalog.yaml's `read:`, a
    # family's `builder:` and `directions:`).
    for f in sorted(crate_sources):
        src = rust_lex(tree.text(f))[0]
        keys = set()
        for m in EXISTS_VAR_RX.finditer(src):
            before = src[max(0, src.rfind("\n", 0, max(0, m.start() - 1200))):m.start()]
            keys |= set(re.findall(r"\.([a-z_][a-z0-9_]*)\b(?!\s*\()", before))
        if not keys:
            continue
        data = set()
        for p, bys in list(inp.named.items()):
            if f not in bys:
                continue
            if p.endswith("/**"):
                data |= {x for x in tree.under(p[:-3]) if x.endswith(DATA_EXT) and x.count("/") - p.count("/") <= 1}
            elif p.endswith(DATA_EXT) and p in tree.files:
                data.add(p)
        key_rx = re.compile(r"(?m)^\s*-?\s*[\"']?(" + "|".join(sorted(keys)) + r")[\"']?\s*:\s*[\"']?([^\"'#\n]+)")
        for df in sorted(data):
            for m in key_rx.finditer(tree.text(df)):
                for pm in PATH_RX.finditer(m.group(2)):
                    if "/" in pm.group(2).rstrip("/") and "*" not in pm.group(2):
                        inp.add(resolve(tree, pm.group(2), ["", posixpath.dirname(df)]), df, follow=False)

    if why is not None:
        why.update(inp.named)
    return collapse(sorted(inp.named))


def collapse(paths: list[str]) -> list[str]:
    """Leave out every path a printed `dir/**` covers, and every `dir/**/*.x`
    a printed `**/*.x` covers."""
    dirs = sorted({p[:-3] for p in paths if p.endswith("/**")}, key=len)
    every = {p[3:] for p in paths if p.startswith("**/")}
    keep = []
    for p in paths:
        stem = p[:-3] if p.endswith("/**") else p
        if any(stem != d and (stem + "/").startswith(d + "/") for d in dirs):
            continue
        if not p.startswith("**/") and "/**/" in p and p.split("/**/", 1)[1] in every:
            continue
        if p.endswith(".rs") and "*.rs" in every and "*" not in p:
            continue
        keep.append(p)
    return keep


def write(repo: Path, paths: list[str]) -> bool:
    wf = repo / WORKFLOW
    text = wf.read_text(encoding="utf-8")
    m = re.search(r"(?m)^( *)PATHS: \|\n((?:\1  .*\n)+)", text)
    if not m:
        raise SystemExit(f"{WORKFLOW}: no PATHS: | block")
    pad = m.group(1) + "  "
    new = text[:m.start(2)] + "".join(f"{pad}{p}\n" for p in paths) + text[m.end(2):]
    if new != text:
        wf.write_text(new, encoding="utf-8")
    return new != text


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--why", help="print the files that name this path")
    ap.add_argument("--write", action="store_true", help="replace the changes job's PATHS list in the workflow")
    a = ap.parse_args()
    why: dict = {}
    out = derive(Path(a.repo), why)
    if a.why:
        for by in sorted(why.get(a.why, ())):
            print(by)
        return 0 if a.why in why else 1
    if a.write:
        print(f"{WORKFLOW}: {'rewritten' if write(Path(a.repo), out) else 'unchanged'} ({len(out)} paths)", file=sys.stderr)
        return 0
    sys.stdout.write("".join(p + "\n" for p in out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
