#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""vm-types-inputs.py: the repository files a vm-types run reads, derived from the code.

vm-types (.github/workflows/vm-types.yml) runs on a pull request only when the
change touches a path in its `pull_request.paths`. That filter is complete only
if it names every file the runs read. This script derives that list from the
code, so it is not traced by hand; tests/test_vm_types_inputs.py checks that
every path it prints starts the workflow.

What it follows:

  - The workflow. Every `run:` step of vm-types.yml and every local action it
    `uses:`.
  - Scripts. In each shell or Python file reached, a script the code runs is
    followed: in shell, a path at a command's position or after python3, bash,
    sh, exec or source, and every play on an `ansible-playbook`/`ansible` line;
    in Python, every .py or .sh path in the code, the files it loads by path
    (`parents[N] / ...`, `os.path.join(HERE, ...)`, and `HERE / ...` where
    HERE is bound to the script's directory) and its sibling imports.
    Any other repository file the code names is an input but is not followed.
    Comments, docstrings and message lines (echo, printf, print, raise) are
    dropped first.
  - goatbuilder's join-node, which run.sh and the type scripts drive. The
    phases a type runs are the `--from A --to B` ranges in ops/e2e/vm/run.sh
    and ops/e2e/vm/types/<type>.sh. Every row of those phases in
    crates/goatbuilder/src/joinnode/plan.rs is followed, with the command every
    play runs through (`pre`), and the `play:` entries of the type's target in
    ops/goatbuilder/targets/ (phase 13). Every repository path a string
    literal in the join-node modules names (`repo.join("ops/...")`,
    `{r}/ops/...`) is followed too, except in rows of phases no type runs and
    in functions no type reaches: the walk starts at the modules' entry points
    and, out of converge.rs's `builtin`, follows only the steps a vm-types
    target names (`builtin:`).
  - goatbuilder's federate, which fed-peering drives through
    ops/federation-e2e/live.sh (phases 1 to 14): its Rust sources under
    crates/goatbuilder/src/federate/, and every play and every repository path
    a string literal in them names, except in the backout and in tests.
  - Ansible. For every play reached: its roles (`roles:`, `include_role`,
    `import_role`, meta dependencies) with every file in them, task and
    playbook includes, and scripts built from `role_path`, `playbook_dir` or
    `../scripts/`. For every play: ops/ansible's ansible.cfg, group_vars and
    filter and callback plugins, and what the plugins load.

NOT_RUN names the branches a vm-types run does not take, each by the path and
the file that names it there, with the code that decides it. The path is left
out where that file names it, and so is what only that branch reaches; a path
some reached code names elsewhere is still followed. Paths are printed relative
to the repository root, one per line, sorted.

Usage:
  vm-types-inputs.py [--repo DIR]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

WORKFLOW = ".github/workflows/vm-types.yml"
VM = "ops/e2e/vm"
ANSIBLE = "ops/ansible"
PLAN = "crates/goatbuilder/src/joinnode/plan.rs"
FEDERATE = "crates/goatbuilder/src/federate"
TARGETS = "ops/goatbuilder/targets"

# Branches no vm-types run takes: (path, the file that names it there) -> the
# code that decides it. A path is left out only where that file names it; named
# anywhere a run does reach, it is followed.
JN = "crates/goatbuilder/src/joinnode"
FED = "crates/goatbuilder/src/federate"
PREFLIGHT = "ops/scripts/ansible-preflight.sh"
LUKS = "plan.rs runs it only under NodeLuks::Entries; run.sh declares luks_volumes_mgmt_host: []"
SEED = "phase 2 seeds the key only when key auth fails; the VM's cloud-init installs it"
PHONE = "a phone row; no vm-types target is a phone"
BUNDLE = "plan.rs runs it only with --bundle; run.sh passes none"
SAFETY = "ansible-preflight.sh's SAFETY_CRITICAL_PATHS, compared with the trunk; a vm-types clone is its own trunk"
DOOR = "only with --via door (plan.rs, execute.rs); run.sh passes no --via"
SLOT = ("run only with a slot registry (FED_SLOT_REGISTRY_DB, FED_SLOT_PG_SSH) or a group_vars "
        "<env>_hosts/zenoh-lazy-storage.yml; live.sh sets neither and no group_vars declares one")
SCRIPT_AVENUE = "the script avenue; fed-peering runs live.sh with --goatbuilder"
NOT_RUN = {
    ("ops/ansible/mgmt-host-luks.yml", f"{JN}/plan.rs"): LUKS,
    ("ops/ansible/site-cache-client.yml", f"{JN}/plan.rs"): LUKS,
    ("ops/scripts/seed-ssh-key.sh", f"{JN}/plan.rs"): SEED,
    ("ops/scripts/with-secrets", f"{JN}/plan.rs"): "phase 2 runs it only on its seed branch, with seed-ssh-key.sh; " + SEED.split("; ")[1],
    ("ops/scripts/phone-node-provision.sh", f"{JN}/plan.rs"): PHONE,
    ("ops/scripts/phone-node-ssh.sh", f"{JN}/reach.rs"): PHONE,
    ("ops/ansible/standup-bundle-sources.yml", f"{JN}/plan.rs"): BUNDLE,
    ("ops/ansible/standup-image-pull.yml", f"{JN}/plan.rs"): BUNDLE,
    **{(p, PREFLIGHT): SAFETY
       for p in ("ops/ansible/roles/traefik/tasks/main.yml", "ops/ansible/roles/admit-audit/tasks/main.yml",
                 "ops/ansible/roles/admit-audit/tasks/deploy.yml", "ops/ansible/roles/observability/tasks/main.yml",
                 "ops/ansible/mgmt-host.yml")},
    ("ops/ansible/one-role.yml", PREFLIGHT): "a case pattern in ansible-preflight.sh, which refuses it; no vm-types run plays it",
    ("ops/scripts/door-open.sh", f"{JN}/reach.rs"): DOOR,
    ("ops/federation/standup/probe-identities.sh", f"{FED}/probe_env.rs"):
        "supplied only when the operator gave no probe of their own; live.sh:326 sets FED_PROBE_THEIRS_REST",
    ("ops/scripts/sync-slot-anchors.py", f"{FED}/admit.rs"): "admit.rs's Slot: " + SLOT,
    ("ops/scripts/sync-slot-anchors.py", "ops/federation/standup/preflight_live.py"): "check_slot_anchors: " + SLOT,
    ("ops/scripts/join-site-secrets.py", f"{JN}/preflight.rs"):
        "joiner_site_secrets_step, which plan.rs pushes as a phase 3 row; run.sh does not run phase 3",
    ("ops/scripts/peering-standup.sh", "ops/federation-e2e/live.sh"): "live.sh:344, " + SCRIPT_AVENUE,
    ("ops/scripts/peering-standup.sh", "ops/federation-e2e/live-host.sh"): "live-host.sh drive's script case, " + SCRIPT_AVENUE,
    ("ops/scripts/peering-standup.sh", "ops/federation-e2e/lib/engine.sh"): "engine.sh's script case, " + SCRIPT_AVENUE,
    ("ops/scripts/peering-standup.sh", "ops/federation-e2e/run.sh"):
        "run.sh's driver checks, which run it only to see it refuse; fed-peering runs live.sh",
}

# A repository path as code names it: an optional variable or relative prefix,
# then path segments, ending in a file name.
PATH = (r"""(?:\$\{?[A-Za-z_][A-Za-z0-9_]*\}?/|\{\{\s*(?:role_path|playbook_dir)\s*\}\}/|\.\./|\./|\{r\}/)*"""
        r"""(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+(?:\.(?:sh|py|ya?ml|json5?|j2|txt|toml|cfg|ini|conf|sql)|(?=["'\s)]))""")
PATH_RX = re.compile(PATH)
# A word that names a file: it holds a / or ends in a file extension.
PATH_SHAPED = re.compile(r"/|\.(?:sh|py|ya?ml|json5?|j2|txt|toml|cfg|ini|conf|sql)$")
CMD_RX = re.compile(
    r"""(?:^|[;&|(]|\$\(|\bthen\b|\bdo\b|\belse\b|\bexec\b|\bpython3?\b(?:\s+-[A-Za-z]+)*|\bbash\b|\bsh\b|\bsource\b|\bsudo\b|\btimeout\s+\d+)"""
    r"""\s*["']?(?P<p>""" + PATH + ")"
)
PARENTS_RX = re.compile(r"""parents\[(\d)\]((?:\s*/\s*["'][^"']+["'])+)""")
JOIN_RX = re.compile(r"""os\.path\.join\(\s*[A-Za-z_]+\s*((?:,\s*["'][^"']+["'])+)\s*\)""")
# A name bound to the script's directory (`HERE = Path(__file__).resolve().parent`),
# and the files joined onto it (`HERE / "acceptance-tests.yaml"`).
DIR_NAME_RX = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*Path\(__file__\)(?:\.resolve\(\))?\.parent\s*$", re.M)
TEST_MOD = re.compile(r"#\[cfg\(test\)\]\s*mod\s+\w+\s*\{")
# Where a script finds the repository checkout on a host: live-host.sh runs
# from /opt/goat and from a copy under $D/src.
CHECKOUTS = ("opt/goat/", "src/")
# A Python line that loads or runs a file it names.
PY_USE = re.compile(r"open\(|read_text|read_bytes|safe_load|\bload\(|spec_from_file_location|subprocess|check_output|Popen|\brun\(|sys\.executable|[\"']python3?[\"']|[\"']bash[\"']|Path\(|os\.path\.join")
SHELL_MESSAGE = re.compile(r"""^\s*(?:echo|printf|die|warn|log|fail|info|note|usage)\b""")
PY_MESSAGE = ("print(", "raise ", "sys.exit(", "parser.error(", "problems.append(", "errors.append(")


def strip_shell(text: str) -> str:
    """Drop comments, message lines and here-document bodies (text, or code that
    runs on another machine)."""
    out, end = [], None
    for l in text.splitlines():
        if end is not None:
            if l.strip() == end:
                end = None
            continue
        if l.lstrip().startswith("#") or SHELL_MESSAGE.match(l):
            continue
        m = re.search(r"""<<-?\s*['"]?([A-Za-z_]+)['"]?""", l)
        if m:
            end = m.group(1)
        out.append(l)
    return "\n".join(out)


def strip_python(text: str) -> str:
    text = re.sub(r'(?s)("""|\'\'\').*?\1', '""', text)
    return "\n".join(l for l in text.splitlines()
                     if not l.lstrip().startswith("#") and not l.lstrip().startswith(PY_MESSAGE))


def strip_yaml(text: str) -> str:
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))


class Closure:
    def __init__(self, repo: Path):
        self.repo = repo.resolve()
        self.files: set[Path] = set()
        self.followed: set[Path] = set()
        self.roles: set[str] = set()
        self.queue: list[Path] = []
        self.why: dict[Path, str] = {}
        self.current = ""

    def rel(self, p: Path) -> str:
        return p.relative_to(self.repo).as_posix()

    def inside(self, p: Path) -> bool:
        try:
            p.relative_to(self.repo)
        except ValueError:
            return False
        return ".git" not in p.relative_to(self.repo).parts

    def add(self, p: Path | None, follow: bool = True) -> None:
        if p is None:
            return
        p = p.resolve()
        if not p.is_file() or not self.inside(p) or (self.rel(p), self.current) in NOT_RUN:
            return
        if p not in self.files:
            self.why[p] = self.current
        self.files.add(p)
        if follow and p not in self.followed:
            self.followed.add(p)
            self.queue.append(p)

    def resolve(self, token: str, base: Path) -> Path | None:
        token = token.strip().strip("'\"")
        if not PATH_SHAPED.search(token):
            return None  # a bare word (`env`, `bash`) names a command, not a file beside the script
        token = re.sub(r"^\{r\}/", "", token)
        role = re.match(r"^\{\{\s*role_path\s*\}\}/(.*)", token)
        if role:
            return self._file(base / role.group(1))
        token = re.sub(r"^\{\{\s*playbook_dir\s*\}\}/", "", token)
        stripped = re.sub(r"^(?:\$\{?[A-Za-z_][A-Za-z0-9_]*\}?/)+", "", token)
        tries = [token, stripped]
        for pre in CHECKOUTS:
            tries += [t[len(pre):] for t in (token, stripped) if t.startswith(pre)]
        for t in tries:
            if not t or t.startswith("/") or "$" in t or "{" in t or t.endswith(".md"):
                continue
            for b in (base, base.parent, self.repo, self.repo / "ops", self.repo / "ops/scripts", self.repo / ANSIBLE):
                f = self._file(b / t)
                if f:
                    return f
        return None

    def _file(self, p: Path) -> Path | None:
        try:
            p = p.resolve()
        except OSError:
            return None
        return p if p.is_file() and self.inside(p) else None

    @staticmethod
    def is_script(p: Path) -> bool:
        if p.suffix in (".sh", ".py"):
            return True
        if p.suffix:
            return False
        with p.open("rb") as fh:
            return fh.read(2) == b"#!"

    def add_tree(self, d: Path, follow: bool) -> None:
        for c in sorted(d.rglob("*")):
            if c.is_file() and "__pycache__" not in c.parts and not c.name.startswith("test_"):
                self.add(c, follow and c.suffix == ".py")

    # ---- followers
    def shell(self, f: Path, text: str) -> None:
        base = f.parent
        for line in text.splitlines():
            run = {m.group("p") for m in CMD_RX.finditer(line)}
            plays = re.search(r"ansible-playbook|\{pre\}|\bansible\s+-i\b", line)
            for m in PATH_RX.finditer(line):
                tok = m.group(0)
                c = self.resolve(tok, base)
                if not c:
                    continue
                is_play = plays and c.suffix == ".yml" and c.parent == self.repo / ANSIBLE
                self.add(c, follow=tok in run or is_play or self.is_script(c))

    def python(self, f: Path, text: str) -> None:
        base = f.parent
        for line in text.splitlines():
            if not PY_USE.search(line):
                continue
            plays = "ansible-playbook" in line
            for m in PATH_RX.finditer(line):
                c = self.resolve(m.group(0), base)
                if c:
                    is_play = plays and c.suffix == ".yml" and c.parent == self.repo / ANSIBLE
                    self.add(c, follow=c.suffix in (".py", ".sh") or is_play)
        for m in PARENTS_RX.finditer(text):
            b = f.resolve()
            for _ in range(int(m.group(1)) + 1):
                b = b.parent
            p = b.joinpath(*re.findall(r"""["']([^"']+)["']""", m.group(2)))
            self.add_tree(p, True) if p.is_dir() else self.add(p, p.suffix in (".py", ".sh"))
        for m in JOIN_RX.finditer(text):
            parts = re.findall(r"""["']([^"']+)["']""", m.group(1))
            if parts[-1] == "..":
                continue  # a directory above the script, such as the repository root: a base, not an input
            p = base.joinpath(*parts)
            self.add_tree(p, True) if p.is_dir() else self.add(p, p.suffix in (".py", ".sh"))
        for name in DIR_NAME_RX.findall(text):
            for m in re.finditer(r"\b" + name + r"""((?:\s*/\s*["'][^"']+["'])+)""", text):
                p = base.joinpath(*re.findall(r"""["']([^"']+)["']""", m.group(1)))
                self.add_tree(p, True) if p.is_dir() else self.add(p, p.suffix in (".py", ".sh"))
        for mod in re.findall(r"^\s*(?:from|import)\s+([A-Za-z_][A-Za-z0-9_]*)", text, re.M):
            self.add(self._file(base / f"{mod}.py"))

    def ansible(self, f: Path, text: str) -> None:
        a = self.repo / ANSIBLE
        parts = f.relative_to(a).parts if f.is_relative_to(a) else ()
        role_dir = a / "roles" / parts[1] if len(parts) > 2 and parts[0] == "roles" else None
        for r in re.findall(r"""(?:^\s*-\s*(?:role:\s*)?|\bname:\s*|\brole:\s*)["']?([a-z0-9][a-z0-9_-]+)["']?\s*$""", text, re.M):
            d = a / "roles" / r
            if d.is_dir() and r not in self.roles:
                self.roles.add(r)
                for c in sorted(d.rglob("*")):
                    if c.is_file() and not {"tests", "__pycache__"} & set(c.relative_to(d).parts):
                        self.add(c, follow=c.suffix in (".yml", ".yaml") and c.relative_to(d).parts[0] in ("tasks", "handlers", "meta"))
        for m in re.finditer(r"""(?:include_tasks|import_tasks|import_playbook|include_vars|vars_files|file)\s*:\s*\n?\s*-?\s*["']?([A-Za-z0-9_./-]+\.ya?ml)""", text):
            for b in ([role_dir / "tasks"] if role_dir else []) + [f.parent, a, a / "tasks"]:
                c = self._file(b / m.group(1))
                if c:
                    self.add(c, follow=m.group(0).lstrip().startswith(("include_tasks", "import_tasks", "import_playbook")))
                    break
        for m in re.finditer(r"""\b(?:src|template)\s*:\s*["']?([A-Za-z0-9_./-]+\.[A-Za-z0-9]+)""", text):
            bases = ([role_dir / "files", role_dir / "templates"] if role_dir else []) + [f.parent, a, a / "files", a / "templates"]
            for b in bases:
                c = self._file(b / m.group(1))
                if c:
                    self.add(c, follow=False)
                    break
        for m in re.finditer(r"""\{\{\s*(role_path|playbook_dir)\s*\}\}/([A-Za-z0-9_./-]+)""", text):
            b = role_dir if m.group(1) == "role_path" and role_dir else a
            c = self._file(b / m.group(2))
            self.add(c, follow=bool(c) and c.suffix in (".py", ".sh"))
        for m in re.finditer(r"""(?<![\w/.])\.\./(?:scripts|ci|release|consistency)/[A-Za-z0-9_./-]+""", text):
            self.add(self.resolve(m.group(0), a))

    def run(self) -> list[str]:
        a = self.repo / ANSIBLE
        while self.queue:
            f = self.queue.pop()
            self.current = self.rel(f)
            text = f.read_text(errors="ignore")
            if f.suffix in (".yml", ".yaml") and f.is_relative_to(a):
                self.ansible(f, strip_yaml(text))
            elif f.suffix == ".py":
                self.python(f, strip_python(text))
            elif f.suffix == ".sh" or (f.suffix == "" and text.startswith("#!")):
                self.shell(f, strip_shell(text))
        return sorted(self.rel(p) for p in self.files)


CHAR_LIT = re.compile(r"'(?:\\.|\\u\{[0-9a-fA-F]+\}|[^\\'])'")


def skip_literal(src: str, i: int) -> int:
    """If a Rust string, raw string or char literal starts at i, the index just
    after it; else i."""
    m = re.match(r'r(#*)"', src[i:])
    if m and (i == 0 or not (src[i - 1].isalnum() or src[i - 1] == "_")):
        end = src.find('"' + m.group(1), i + len(m.group(0)))
        return len(src) if end < 0 else end + 1 + len(m.group(1))
    if src[i] == '"':
        i += 1
        while i < len(src) and src[i] != '"':
            i += 2 if src[i] == "\\" else 1
        return i + 1
    if src[i] == "'":
        m = CHAR_LIT.match(src, i)
        if m:
            return m.end()
    return i


def strip_rust(text: str) -> str:
    return "\n".join(re.sub(r"//.*$", "", l) for l in text.splitlines())


RUST_PATH = re.compile(r"(?:\{r\}/|\.\./(?=scripts/))?((?:ops|crates)/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+|scripts/[A-Za-z0-9_.-]+)")


def row_spans(src: str) -> list[tuple[int, int, int]]:
    """(start, end, phase) of every `p(N, ...)` and `Phase { n: N, ... }` row."""
    spans = []
    for m in re.finditer(r"\bp\((\d+),|\bPhase\s*\{\s*n:\s*(\d+)", src):
        open_, close = ("(", ")") if m.group(1) else ("{", "}")
        depth, i = 0, src.index(open_, m.start())
        while i < len(src):
            j = skip_literal(src, i)
            if j != i:
                i = j
                continue
            if src[i] == open_:
                depth += 1
            elif src[i] == close:
                depth -= 1
                if depth == 0:
                    break
            i += 1
        spans.append((m.start(), i, int(m.group(1) or m.group(2))))
    return spans


def block_end(src: str, i: int) -> int:
    """The index of the brace closing the block that opens at or after i."""
    depth, i = 0, src.index("{", i)
    while i < len(src):
        j = skip_literal(src, i)
        if j != i:
            i = j
            continue
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return i


FN_RX = re.compile(r"\bfn\s+([a-z_][a-z0-9_]*)\s*[<(]")
# A call of a free function or of a method on self; another value's method is
# not one of the modules' functions.
CALL_RX = re.compile(r"(?:(?<=\bself\.)|(?<![\w.]))([a-z_][a-z0-9_]*)\s*(?:::<[^>]*>)?\(")


def unreached_spans(srcs: dict[Path, str], builtins: set[str]) -> dict[Path, list[tuple[int, int]]]:
    """The functions, consts and statics of the join-node modules no vm-types run reaches.

    A target's phase-13 steps are `builtin:` names, which `builtin` in
    converge.rs dispatches with one `match` arm each. The walk starts at every
    function nothing in the modules calls (an entry point) and follows calls by
    name; out of `builtin` it follows only the arms of the names in `builtins`.
    A const or static is reached when a reached function names it."""
    bodies: dict[str, list[tuple[Path, int, int]]] = {}
    for f, src in srcs.items():
        for m in FN_RX.finditer(src):
            head = src[m.end():]
            if head.find("{") < 0 or 0 <= head.find(";") < head.find("{"):
                continue  # a declaration without a body
            bodies.setdefault(m.group(1), []).append((f, m.start(), block_end(src, m.end())))

    def callees(name: str, only_used_arms: bool) -> set[str]:
        out: set[str] = set()
        for f, a, b in bodies[name]:
            body = srcs[f][a:b]
            body = body[body.index("{"):]
            if name == "builtin" and only_used_arms:
                for arm in re.finditer(r'"([a-z0-9-]+)"\s*=>(.*?)(?=\n\s*"[a-z0-9-]+"\s*=>|\n\s*_\s*=>|\Z)', body, re.S):
                    if arm.group(1) in builtins:
                        out |= set(CALL_RX.findall(arm.group(2)))
            else:
                out |= set(CALL_RX.findall(body))
        return (out & set(bodies)) - {name}

    called = set().union(*(callees(n, False) for n in bodies)) if bodies else set()
    seen, todo = set(), [n for n in bodies if n not in called]
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo += list(callees(n, True))
    spans: dict[Path, list[tuple[int, int]]] = {}
    for n, defs in bodies.items():
        if n not in seen:
            for f, a, b in defs:
                spans.setdefault(f, []).append((a, b))
    reached_text = "".join(srcs[f][a:b] for n in seen for f, a, b in bodies[n])
    for f, src in srcs.items():
        for m in re.finditer(r"\b(?:const|static)\s+([A-Z_][A-Z0-9_]*)\b[^=;]*=", src):
            if not re.search(r"\b" + m.group(1) + r"\b", reached_text):
                spans.setdefault(f, []).append((m.start(), src.index(";", m.end())))
    return spans


def rust_paths(c: "Closure", f: Path, run_phases: set[int] | None,
               skip_fns: list[tuple[int, int]] | None = None) -> None:
    """Follow every repository path a string literal in f names (`repo.join("ops/...")`,
    `{r}/ops/...`, `../scripts/...`), outside test modules, comments, the
    functions in skip_fns and, when run_phases is given, rows of a phase no run
    takes."""
    c.current = c.rel(f)
    src = strip_rust(TEST_MOD.split(f.read_text())[0])
    skip = [(a, b) for a, b, n in row_spans(src) if run_phases is not None and n not in run_phases]
    skip += skip_fns or []
    for lit in re.finditer(r'"((?:[^"\\]|\\.)*)"', src):
        if any(a <= lit.start() < b for a, b in skip):
            continue
        for m in RUST_PATH.finditer(lit.group(1)):
            rel = m.group(1)
            p = c.repo / ("ops/" + rel if rel.startswith("scripts/") else rel)
            c.add(c._file(p), follow=p.suffix in (".py", ".sh", "") or p.parent == c.repo / ANSIBLE)


def phases(text: str) -> set[int]:
    got: set[int] = set()
    for a, b in re.findall(r"--from\s+(\d+)\s+--to\s+(\d+)", text):
        got |= set(range(int(a), int(b) + 1))
    return got


def plan_rows(src: str, wanted: set[int]) -> list[str]:
    """The text of every `p(N, ...)` row in plan.rs whose phase is wanted."""
    rows = []
    for m in re.finditer(r"\bp\((\d+),", src):
        if int(m.group(1)) not in wanted:
            continue
        depth, i = 0, m.end() - 1
        while i < len(src):
            j = skip_literal(src, i)  # a literal's text may hold parentheses
            if j != i:
                i = j
                continue
            if src[i] == "(":
                depth += 1
            elif src[i] == ")":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        rows.append(src[m.start():i + 1])
    return rows


def target_file(repo: Path, type_script: Path) -> Path | None:
    """The goatbuilder target a type runs: its script's --target or TARGET=, else its name."""
    m = re.search(r"(?:--target[ =]|^TARGET=)([a-z][a-z0-9-]*)", type_script.read_text(), re.M)
    tf = repo / TARGETS / f"{m.group(1) if m else type_script.stem}.yaml"
    return tf if tf.is_file() else None


def derive(repo: Path) -> list[str]:
    c = Closure(repo)
    r, a = c.repo, c.repo / ANSIBLE
    c.current = WORKFLOW
    wf = (r / WORKFLOW).read_text()
    c.add(r / WORKFLOW, follow=False)
    for m in re.finditer(r"uses:\s*\./(\S+)", wf):
        c.add_tree(r / m.group(1), False)
        for s in (r / m.group(1)).glob("*.sh"):
            c.add(s)
    runs = []
    for m in re.finditer(r"^(\s*(?:-\s+)?)run:\s*(\|?)(.*)$", wf, re.M):
        if m.group(2):
            ind = len(m.group(1))
            block = []
            for line in wf[m.end():].splitlines()[1:]:
                if line.strip() and len(line) - len(line.lstrip()) <= ind:
                    break
                block.append(line)
            runs.append("\n".join(block))
        else:
            runs.append(m.group(3))
    c.shell(r / "x", strip_shell("\n".join(runs)))

    # Every repository path the join-node modules name, outside rows of phases no
    # type runs.
    runs_all: set[int] = phases((r / VM / "run.sh").read_text())
    for t in sorted((r / VM / "types").glob("*.sh")):
        runs_all |= phases(t.read_text())
    jn = [f for f in [r / "crates/goatbuilder/src/joinnode.rs"] + sorted((r / "crates/goatbuilder/src/joinnode").rglob("*.rs")) if f.is_file()]
    used = set()
    for t in sorted((r / VM / "types").glob("*.sh")):
        tf = target_file(r, t)
        if tf:
            used |= set(re.findall(r"builtin:\s*([a-z0-9-]+)", tf.read_text()))
    unreached = unreached_spans({f: strip_rust(TEST_MOD.split(f.read_text())[0]) for f in jn}, used)
    for f in jn:
        rust_paths(c, f, runs_all, unreached.get(f))

    # The type scripts: run.sh sources ops/e2e/vm/types/<type>.sh for the matrix type.
    c.current = f"{VM}/run.sh"
    for t in sorted((r / VM / "types").glob("*.sh")):
        c.add(t)

    # join-node: every row of the phases each type runs, and its target's plays.
    run_sh = (r / VM / "run.sh").read_text()
    c.current = PLAN
    plan = strip_rust((r / PLAN).read_text())
    pre = re.search(r'let pre = format!\("([^"]*)"', plan)
    if pre:
        c.shell(a / "x", pre.group(1).replace("{}", ""))
    for t in sorted((r / VM / "types").glob("*.sh")):
        text = t.read_text()
        c.current = PLAN
        for row in plan_rows(plan, phases(run_sh) | phases(text)):
            if "{r}/" not in row and ".yml" not in row:
                continue
            for name in re.findall(r"([A-Za-z0-9_-]+\.yml)", row):
                c.add(c._file(a / name))
            c.shell(a / "x", row.replace("{r}/", ""))
        tf = target_file(r, t)
        if tf:
            c.current = c.rel(t)
            c.add(tf, follow=False)
            c.current = c.rel(tf)
            for name in re.findall(r"play:\s*([A-Za-z0-9_.-]+\.yml)", tf.read_text()):
                c.add(c._file(a / name))

    # federate, for fed-peering: its sources, and every play a string literal in
    # them names, outside the backout and outside test modules.
    for f in sorted((r / FEDERATE).rglob("*.rs")):
        if any(part.startswith("backout") for part in f.relative_to(r / FEDERATE).parts):
            continue
        code = strip_rust(TEST_MOD.split(f.read_text())[0])
        c.current = "ops/federation-e2e/live.sh"
        c.add(f, follow=False)
        c.current = c.rel(f)
        for name in sorted(set(re.findall(r'"([A-Za-z0-9_-]+\.yml)"', code))):
            c.add(c._file(a / name))
        rust_paths(c, f, None)

    # What every play loads.
    c.current = "ops/scripts/ansible-preflight.sh"
    c.add(a / "ansible.cfg", follow=False)
    for d in ("group_vars", "filter_plugins", "callback_plugins"):
        for f in sorted((a / d).rglob("*")):
            if f.is_file() and not {"_examples", "__pycache__"} & set(f.parts) and not f.name.startswith("test_"):
                c.add(f, follow=f.suffix == ".py")
    return c.run()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=Path(__file__).resolve().parents[2], type=Path)
    args = ap.parse_args()
    for p in derive(args.repo):
        print(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
