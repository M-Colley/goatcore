#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
#
# generate-envrc-example.py — derive .envrc.example from what the repo actually
# reads, instead of from what somebody remembered to write down.
#
# WHY THIS IS GENERATED. The hand-written file documented 7 of 537 live
# variables and 6 of those 7 named variables nothing consumes any
# more. A checklist that is 1% complete and 86% wrong is worse than no checklist,
# because someone standing up a goatnet will believe it. The consumers are the
# only honest source: a variable matters exactly when something reads it.
#
# WHAT IT READS
#   ansible   {{ lookup('env', 'NAME') }}          both quote styles
#   python    os.environ["NAME"] / .get("NAME") / os.getenv("NAME")
#   go        os.Getenv("NAME")
#   shell     ${NAME:?...} and ${NAME:-...}        the *required*/defaulted forms
#             only — a bare $NAME is unbounded noise and is deliberately missed
#
# WHAT IT DOES NOT READ, and therefore cannot promise: a variable consumed only
# through indirection (a name built at runtime, a var-of-vars) is invisible here.
# `--check` compares against the committed file so drift is caught; it cannot
# catch a variable no code names literally.
#
# WHAT --check COMPARES. Every variable, family template, goatnet prefix and
# each variable's own documentation, exactly. It does not compare the line
# above each singleton that names the files reading it: that line changes when
# any pull request adds or moves a reader, and comparing it made the committed
# file stale for every other open pull request at once. A regeneration still
# writes the reader lines; --check alone ignores them.
#
# THE PER-GOATNET SECTION is the part that matters for standing up a new
# environment. Most secrets come in families — ZAGROS_PROD_PG_PASS,
# VEGA_PG_PASS, NOVA_PG_PASS — so the file emits the FAMILY once as
# `<ENV>_PG_PASS` rather than once per goatnet, and lists the prefixes seen.
# That turns 537 lines nobody reads into a per-goatnet checklist somebody can.
#
# NO VALUES. This file names variables and points at their consumers. It never
# reads .envrc.local.d, which is gitignored and absent in CI by design.
#
# Usage:
#   ops/scripts/generate-envrc-example.py            # write .envrc.example
#   ops/scripts/generate-envrc-example.py --check    # CI: fail if it would change
#   ops/scripts/generate-envrc-example.py --stdout   # print, write nothing

import argparse
import difflib
import os
import re
import subprocess
import sys
import textwrap
from collections import defaultdict

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(REPO, ".envrc.example")

# Names that are the shell's, the OS's, or CI's — never ours to document.
NOT_OURS = {
    "PATH", "HOME", "USER", "SHELL", "TERM", "LANG", "LC_ALL", "PWD", "OLDPWD",
    "TMPDIR", "EDITOR", "VISUAL", "PAGER", "HOSTNAME", "LOGNAME", "SHLVL",
    "CI", "RUNNER_OS", "RUNNER_TEMP", "GITHUB_TOKEN", "GITHUB_ACTIONS",
    "GITHUB_WORKSPACE", "GITHUB_REPOSITORY", "GITHUB_SHA", "GITHUB_REF",
    "GITHUB_OUTPUT", "GITHUB_ENV", "GITHUB_EVENT_NAME", "GITHUB_RUN_ID",
    "GITHUB_STEP_SUMMARY",
    "PYTHONPATH", "PYTHONUNBUFFERED", "GOPATH", "GOCACHE", "GOFLAGS",
    "DOCKER_HOST", "DOCKER_BUILDKIT", "COLUMNS", "LINES", "TZ", "SSH_AUTH_SOCK",
    "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "DISPLAY",
    "AWS_REGION", "AWS_DEFAULT_REGION", "AWS_PROFILE", "AWS_VAULT",
    "OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "ANSIBLE_CONFIG", "ANSIBLE_FORCE_COLOR",
    "NO_COLOR", "FORCE_COLOR", "DEBUG", "VERBOSE", "TRACE",
    # Placeholders that appear in prose and examples, never as real names.
    "NAME", "VARNAME", "VALUE", "EXAMPLE", "YOUR_VAR", "SOME_VAR",
}

# Directories with no bearing on standing an environment up.
SKIP_DIRS = {".git", "node_modules", "vendor", "target", "dist", "build",
             ".claude", "testdata", "fixtures", "fixture-e2e", "tests", "archived",
             # A frozen copy of another tree (a byte-for-byte record kept beside
             # the tree it was taken from) reads nothing here: counting it lists
             # every variable twice, and only where the copy has been unpacked.
             "frozen",
             # An example site (group_vars/_examples, ops/scripts/example-site.py)
             # is no inventory group: no play reads it, so its variables are no
             # deployment's and this file would list a synthetic goatnet's.
             "_examples"}

PATTERNS = [
    # (compiled regex, capture group index, source label)
    (re.compile(r"lookup\(\s*['\"]env['\"]\s*,\s*['\"]([A-Z][A-Z0-9_]{3,})['\"]"), 1, "ansible"),
    (re.compile(r"os\.environ(?:\.get)?\(?\[?\s*['\"]([A-Z][A-Z0-9_]{3,})['\"]"), 1, "python"),
    (re.compile(r"os\.getenv\(\s*['\"]([A-Z][A-Z0-9_]{3,})['\"]"), 1, "python"),
    (re.compile(r"os\.Getenv\(\s*\"([A-Z][A-Z0-9_]{3,})\""), 1, "go"),
    # Shell: only the forms that DECLARE a requirement or a default. A bare
    # $NAME would sweep in every loop variable in the repo.
    (re.compile(r"\$\{([A-Z][A-Z0-9_]{3,})(?::[?-])"), 1, "shell"),
]

SECRETISH = re.compile(
    r"(PASS|PASSWORD|SECRET|TOKEN|KEY|ENCKEY|PASSPHRASE|_PW$|CIPHER|COOKIE|"
    r"CSRF|SALT|CREDENTIAL|PRIVATE)"
)

def env_prefixes_from_repo():
    """The environment prefixes, taken from the repo's own list of goatnets.

    Inferring them from the variable names themselves does not work: HYDRA,
    KRATOS, RELAY and PORTAL all front several suffixes and look exactly like
    environment prefixes to a frequency heuristic, which is how a first cut of
    this script decided `<ENV>_ADMIN` was a per-goatnet variable "in use by
    HYDRA, KRATOS". They are COMPONENT prefixes.

    `ops/ansible/group_vars/<name>_hosts/` is the repo's actual register of
    goatnets and site groups, so a new goatnet updates this list by existing
    rather than by someone editing this file.
    """
    gv = os.path.join(REPO, "ops", "ansible", "group_vars")
    out = set()
    try:
        entries = os.listdir(gv)
    except OSError:
        return out
    for d in entries:
        if not os.path.isdir(os.path.join(gv, d)):
            continue
        base = re.sub(r"_(hosts|obs_hosts|standby_hosts)$", "", d)
        if base and base != d:
            out.add(base.upper())
    return out


# This file documents the patterns it searches for, so it matches itself: the
# `${NAME:?...}` in the header above is a five-character capture, and the first
# committed run duly reported a variable called NAME "in use by
# generate-envrc-example.py". Its own CI gate caught it. A scanner must not read
# its own examples as evidence.
SELF = os.path.relpath(os.path.abspath(__file__), REPO)


def tracked_files():
    # An assembled tree (.goat-assembled at its root) holds its layers
    # uncommitted over goatcore's HEAD, so their consumers are untracked there:
    # it is read as tracked plus untracked, ignored files left out, or a
    # deployment's own variables would drop out of the file it documents.
    cmd = ["git", "-C", REPO, "ls-files"]
    if os.path.isfile(os.path.join(REPO, ".goat-assembled")):
        cmd += ["-co", "--exclude-standard"]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    for rel in out.splitlines():
        if rel == SELF:
            continue
        parts = rel.split("/")
        if any(p in SKIP_DIRS for p in parts):
            continue
        if rel.endswith((".png", ".jpg", ".pdf", ".docx", ".pptx", ".zip",
                         ".gz", ".ico", ".woff", ".woff2", ".svg")):
            continue
        yield rel


def scan():
    """{VAR: {"sources": {label}, "files": {relpath}}}"""
    found = defaultdict(lambda: {"sources": set(), "files": set()})
    for rel in tracked_files():
        path = os.path.join(REPO, rel)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except (OSError, IsADirectoryError):
            continue
        for rx, grp, label in PATTERNS:
            for m in rx.finditer(text):
                name = m.group(grp)
                if name in NOT_OURS:
                    continue
                found[name]["sources"].add(label)
                found[name]["files"].add(rel)
    return found


def split_families(names):
    """Return (families, singletons).

    A family is a set of variables that differ only by a leading environment
    prefix: ZAGROS_PROD_PG_PASS and NOVA_PG_PASS are one family, `<ENV>_PG_PASS`.
    The prefixes come from the repo's goatnet register, not from the variable
    names — see env_prefixes_from_repo() for why inference does not work here.
    """
    env_prefixes = env_prefixes_from_repo()
    families = defaultdict(set)
    for n in names:
        # Longest matching goatnet prefix wins: ZAGROS_PROD before ZAGROS, so
        # ZAGROS_PROD_PG_PASS is not filed under ZAGROS as "PROD_PG_PASS".
        for p in sorted(env_prefixes, key=len, reverse=True):
            if n.startswith(p + "_"):
                families[n[len(p) + 1:]].add(p)
                break
    families = {s: sorted(p) for s, p in families.items()}

    claimed = {f"{p}_{s}" for s, pfxs in families.items() for p in pfxs}
    singles = sorted(n for n in names if n not in claimed)
    return families, singles, sorted(env_prefixes)


# Variables a person supplies, with where the value comes from: a new goatnet's
# operator reads this file to learn what to set, and these have no other source.
SOURCES = {
    "OWNER_EMAIL": "the goatnet's first administrator's email address, the person who "
                   "signs in at standup phase 11; a grown goatnet may declare it as "
                   "deploy.owner in ops/goatbuilder/goatbuilder.yaml instead",
    "PLATFORM_ADMIN_SSH_PUBKEYS": "the platform administrators' SSH public keys, one per "
                                  "line: the people who SSH into the hosts. goatbuilder "
                                  "secrets init writes yours from ~/.ssh/*.pub",
}

# Variables a standup phase reads in a form the scan does not see: phase 5's command
# line expands a bare "$OWNER_EMAIL" (crates/goatbuilder/src/standup.rs,
# ops/scripts/goat-standup.sh), and phase 1 refuses the run without it.
ALSO_READ = {
    "OWNER_EMAIL": {"crates/goatbuilder/src/standup.rs", "ops/scripts/goat-standup.sh"},
}


def render(found):
    for n, files in ALSO_READ.items():
        found.setdefault(n, {"sources": set(), "files": set()})["files"].update(files)
    names = sorted(found)
    families, singles, env_prefixes = split_families(names)

    L = []
    a = L.append
    a("# .envrc.example — GENERATED. Do not edit by hand.")
    a("#")
    a("#   regenerate:  ops/scripts/generate-envrc-example.py")
    a("#   CI gate:     ops/scripts/generate-envrc-example.py --check")
    a("#")
    a("# Derived from what the repository actually reads — every ansible")
    a("# lookup('env'), python os.environ/getenv, go os.Getenv, and the shell")
    a("# ${VAR:?} / ${VAR:-} forms. A variable appears here because something")
    a("# consumes it, which is the only claim this file is entitled to make.")
    a("#")
    # No counts in this file. A total in the header changes with every added
    # variable, so every pull request that adds one conflicts with every other
    # on that line. `--check` prints the variable count instead.
    a("# THIS FILE HOLDS NO VALUES AND NEVER WILL. Credentials live in the store.")
    a("# .envrc.local.d/*.refs hold references, mode 0600 (ADR 1186).")
    a("# Legacy *.envrc values load only during the references-only migration.")
    a("# Layout and the file split: docs/operations/local-secrets-pattern.md.")
    a("# Blast radius, rotation cost and what cannot be rotated:")
    a("# docs/design/credential-inventory.md.")
    a("#")
    a("# A variable consumed only through indirection — a name assembled at")
    a("# runtime — is invisible to the scan and therefore absent here. This file")
    a("# is a floor, not a census.")
    a("")

    if families:
        a("# " + "=" * 74)
        a("# PER-GOATNET — the checklist for standing up a new environment.")
        a("#")
        a("# These come in families: one variable per goatnet, same suffix. Each")
        a("# line below is a template, commented out because <ENV> is not shell:")
        a("# set it, uncommented, with your environment's prefix in place of")
        a("# <ENV>. Prefixes currently in use:")
        a("#")
        # One prefix per line, so a new prefix adds a line instead of
        # reflowing a shared one.
        for pfx in env_prefixes:
            a("#   " + pfx)
        a("# " + "=" * 74)
        a("")
        for sfx in sorted(families):
            pfxs = families[sfx]
            mark = "  # SECRET" if SECRETISH.search(sfx) else ""
            a(f"# in use by: {', '.join(pfxs)}")
            # A comment, not an export: sourced, `export <ENV>_X=""` reads a
            # file named ENV and creates one named `_X=`.
            a(f"# export <ENV>_{sfx}=\"\"{mark}")
            a("")

    # Secrets first. An undifferentiated list of 800+ names buries the twenty
    # that decide whether a goatnet is compromised, and the reader who most
    # needs this file is looking for exactly those.
    sec = [n for n in singles if SECRETISH.search(n)]
    cfg = [n for n in singles if not SECRETISH.search(n)]

    for title, group, note in (
        ("SINGLETON SECRETS — one value for the operator laptop, not per goatnet.",
         sec,
         "Every line here is credential material. Blast radius and rotation cost "
         "per class: docs/design/credential-inventory.md."),
        ("SINGLETON CONFIGURATION — addresses, paths, toggles. Not secrets.",
         cfg,
         "Named here because something reads them, so a missing one breaks a run "
         "the same way a missing secret does."),
    ):
        a("# " + "=" * 74)
        a(f"# {title}")
        a("#")
        for line in [note[i:i + 72] for i in range(0, len(note), 72)]:
            a("# " + line)
        a("# " + "=" * 74)
        a("")
        for n in group:
            meta = found[n]
            where = sorted(meta["files"])[:2]
            mark = "  # SECRET" if SECRETISH.search(n) else ""
            a(f"# {', '.join(where)}" + (" …" if len(meta["files"]) > 2 else ""))
            if n in SOURCES:
                note = SOURCES[n]
                for line in textwrap.wrap(note, 66):
                    a("# source: " + line)
            a(f"export {n}=\"\"{mark}")
            a("")

    return "\n".join(L).rstrip() + "\n"


# The line render() writes above a singleton: the files that read it, comma-
# separated, " …" when there are more. A first line of any other shape (a note
# written by hand) is compared, not dropped.
READER_LINE = re.compile(r"# ([^\s,]+(?:, [^\s,]+)*)(?: …)?")


def is_reader_line(line, readers):
    """True when `line` lists files: each entry holds a "/" or a "." (a path),
    or is a file the scan found reading a variable (a root file: Makefile)."""
    m = READER_LINE.fullmatch(line)
    return bool(m) and all("/" in f or "." in f or f in readers
                           for f in m.group(1).split(", "))


def without_reader_lines(text, readers=frozenset()):
    """`text` minus each singleton's reader-file line, for --check.

    A singleton is a blank-line-separated block whose last line is
    `export NAME=""`; render() writes the files that read NAME as its first
    line. Only a line of that shape is dropped: `# source:` notes and any
    other comment stay and are compared. Family templates end in a commented
    `# export <ENV>_...` and are left whole. The text's trailing newlines are
    kept, so a lost or added final newline still differs.
    """
    body = text.rstrip("\n")
    tail = text[len(body):]
    out = []
    for b in body.split("\n\n"):
        lines = b.split("\n")
        if (len(lines) >= 2 and lines[-1].startswith("export ")
                and is_reader_line(lines[0], readers)):
            lines = lines[1:]
        out.append("\n".join(lines))
    return "\n\n".join(out) + tail


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true",
                    help="exit 1 if the committed file is not what this would write")
    ap.add_argument("--stdout", action="store_true", help="print, write nothing")
    args = ap.parse_args()

    found = scan()
    body = render(found)
    readers = frozenset(f for meta in found.values() for f in meta["files"])

    if args.stdout:
        sys.stdout.write(body)
        return 0

    if args.check:
        try:
            with open(OUT, encoding="utf-8") as fh:
                current = fh.read()
        except FileNotFoundError:
            print("FAIL: .envrc.example is missing. Run "
                  "ops/scripts/generate-envrc-example.py", file=sys.stderr)
            return 1
        want = without_reader_lines(body, readers)
        have = without_reader_lines(current, readers)
        if want != have:
            print("FAIL: .envrc.example is stale — the repo reads a different set "
                  "of environment variables than the file documents.\n"
                  "      Run: ops/scripts/generate-envrc-example.py",
                  file=sys.stderr)
            diff = difflib.unified_diff(have.splitlines(), want.splitlines(),
                                        ".envrc.example (committed)",
                                        ".envrc.example (generated)", lineterm="", n=1)
            for line in list(diff)[:60]:
                print(line, file=sys.stderr)
            return 1
        n = body.count("\nexport ") + body.count("\n# export <ENV>_")
        print(f"ok: .envrc.example matches the {n} variables the repo reads")
        return 0

    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(body)
    n = body.count("\nexport ") + body.count("\n# export <ENV>_")
    print(f"wrote {OUT} ({n} variables)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
