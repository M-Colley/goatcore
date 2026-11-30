#!/usr/bin/env python3
"""check-hardware-commands.py: the tutorials' hardware sections parse against a binary.

    ops/tutorials/check-hardware-commands.py <goatbuilder binary> [tutorial.md ...]

Gate row C2 (docs/design/goatbuilder-v1-gate.md) is each tutorial followed on
real machines from its published text. Before that run, every command the text
asks for must at least be one the binary accepts. For tutorials 1, 2 and 3
(2 and 3 are the two row C2 follows on hardware), or the tutorials named, this
reads the sections headed "Before
the real run" and "Run it on your hardware", and every section under them, and:

  * runs every `goatbuilder ...` command in them, in a fenced block or an
    inline code span, with its placeholders (`<env>`, `<peering>`, ...) filled
    with synthetic values and `--help` appended. clap reads every argument
    before `--help` takes effect, so an unknown command, an unknown flag or a
    value a flag does not take exits 2, and nothing runs;
  * checks that every script and play they name (a path under ops/scripts/,
    ops/validation/, ops/tutorials/ or ops/ansible/playbooks/) exists, unless
    it holds a placeholder. Files a deployment writes for itself (its
    goatbuilder.yaml, its inventories) are not goatcore's and are not checked.

The rehearsals are checked by ops/tutorials/check.sh; this check covers the
sections a rehearsal cannot run. It reads the tutorials and never edits them.
Exit 0 when every command parses and every path exists, 1 when one does not,
2 on a usage error.
"""

import os
import re
import shlex
import subprocess
import sys
import tempfile

C2_TUTORIALS = ("02-first-federated-node.md", "03-boundary-node.md")
# Read too, though row C2 does not follow it on hardware.
DEFAULT_TUTORIALS = ("01-new-goatnet.md",) + C2_TUTORIALS

# Commands known not to parse with `--help`, each with its open issue. A known
# command that fails is reported and not counted; one that starts to pass is a
# failure, so the entry is removed with the fix.
KNOWN = {
    "goatbuilder secrets init": "#1609, `secrets init` hands `--help` to posture.py, which refuses it",
}


def known(cmd):
    return next((why for prefix, why in KNOWN.items() if cmd == prefix or cmd.startswith(prefix + " ")), None)
SHIPPED = ("ops/scripts/", "ops/validation/", "ops/tutorials/", "ops/ansible/playbooks/")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SECTIONS = ("Before the real run", "Run it on your hardware")

# A placeholder's synthetic value, by the words inside its angle brackets.
# Anything not listed is a name: a token clap accepts for any name or path.
FILL = (
    (re.compile(r"phase"), "1"),
    (re.compile(r"hash|digest"), "0" * 64),
    (re.compile(r"address"), "192.0.2.10"),
    (re.compile(r"url"), "https://example.org"),
    (re.compile(r"seconds|minutes|count|number"), "1"),
)


def fill(text):
    def one(m):
        words = m.group(1).lower()
        for pat, value in FILL:
            if pat.search(words):
                return value
        return "zagros-" + re.sub(r"[^a-z0-9]+", "-", words).strip("-")

    return re.sub(r"<([^<>]+)>", one, text)


def sections(text):
    """The lines of every section headed by one of SECTIONS, with its subsections."""
    out, level = [], None
    infence = False
    for line in text.splitlines():
        if line.startswith("```"):
            infence = not infence
        m = None if infence else re.match(r"^(#+)\s+(.*?)\s*$", line)
        if m:
            depth = len(m.group(1))
            title = re.sub(r"^\d+\.\s*", "", m.group(2))
            if level is not None and depth <= level:
                level = None
            if level is None and title in SECTIONS:
                level = depth
                continue
        if level is not None:
            out.append(line)
    return out


def commands_and_paths(lines):
    """`goatbuilder ...` command lines and the ops/ paths named, from fenced
    blocks (backslash continuations joined) and from inline code spans."""
    cmds, paths = [], []
    infence, pending = False, ""
    for line in lines:
        if line.startswith("```"):
            infence = not infence
            pending = ""
            continue
        if infence:
            s = line.strip()
            if s.endswith("\\"):
                pending += s[:-1] + " "
                continue
            s, pending = pending + s, ""
            spans = [s]
        else:
            spans = re.findall(r"`([^`]+)`", line)
        for s in spans:
            paths += re.findall(r"(?<![\w/.-])(ops/[\w./<>-]+)", s)
            words = s.split()
            while words and words[0] in ("ops/scripts/with-secrets", "$", "env"):
                words = words[1:]
            if len(words) >= 2 and words[0] == "goatbuilder":
                cmds.append(" ".join(words))
    return cmds, paths


def check(binary, tutorial):
    with open(tutorial, encoding="utf-8") as f:
        text = f.read()
    lines = sections(text)
    cmds, paths = commands_and_paths(lines)
    name = os.path.relpath(tutorial, ROOT)
    bad = 0
    if not lines:
        return 0, 0
    with tempfile.TemporaryDirectory() as scratch:
        env = dict(os.environ, GOAT_NO_FUN="1", GOAT_LANG="en", HOME=scratch)
        env.pop("GOAT_EXPLAIN", None)
        for cmd in dict.fromkeys(cmds):
            try:
                argv = shlex.split(fill(cmd))
            except ValueError as e:
                print(f"FAIL {name}: `{cmd}` does not split as a shell line: {e}")
                bad += 1
                continue
            r = subprocess.run(
                [binary] + argv[1:] + ["--help"],
                cwd=ROOT,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=60,
            )
            issue = known(cmd)
            if issue and r.returncode != 0:
                print(f"known {name}: `{cmd}` exits {r.returncode} ({issue})")
            elif issue:
                print(f"FAIL {name}: `{cmd}` now parses; remove its entry from KNOWN ({issue})")
                bad += 1
            elif r.returncode != 0:
                why = (r.stderr or r.stdout).strip().splitlines()
                print(f"FAIL {name}: `{cmd}` exits {r.returncode}: {why[0] if why else ''}")
                for w in why[1:4]:
                    print(f"     {w}")
                bad += 1
            else:
                print(f"ok   {name}: `{cmd}`")
    for p in dict.fromkeys(paths):
        p = p.rstrip(".,;:")
        if "<" in p or "*" in p or not p.startswith(SHIPPED):
            continue
        if os.path.exists(os.path.join(ROOT, p)):
            print(f"ok   {name}: {p} exists")
        else:
            print(f"FAIL {name}: {p} is named and does not exist")
            bad += 1
    return len(cmds), bad


def main(argv):
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    binary = os.path.abspath(argv[1])
    if not (os.path.isfile(binary) and os.access(binary, os.X_OK)):
        print(f"check-hardware-commands: {argv[1]} is not an executable goatbuilder", file=sys.stderr)
        return 2
    tutorials = argv[2:] or [os.path.join(ROOT, "docs/tutorials", t) for t in DEFAULT_TUTORIALS]
    total = failed = 0
    for t in tutorials:
        n, bad = check(binary, t)
        total += n
        failed += bad
    if total == 0:
        print("check-hardware-commands: no command found in any hardware section", file=sys.stderr)
        return 1
    print(f"check-hardware-commands: {failed} failure(s); {total} command line(s) read")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
