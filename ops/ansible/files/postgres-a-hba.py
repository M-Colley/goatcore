#!/usr/bin/env python3
"""Keep goat's marked blocks in postgres-a's pg_hba.conf and pg_ident.conf.

usage: postgres-a-hba.py CONTAINER SPEC

SPEC is base64 of JSON:
  {"blocks": [{"name": NAME, "anchor": REGEX, "types": [TYPE, ...],
               "lines": [LINE, ...], "ident_lines": [LINE, ...]}, ...]}

pg_hba.conf is the server's hba_file (SHOW hba_file) and pg_ident.conf the
server's ident_file (SHOW ident_file), both edited in place. A block is kept
between two marker lines, `# --- BEGIN goat <NAME> ---` and
`# --- END goat <NAME> ---`. Its hba lines sit in pg_hba.conf above the first
line outside every block that matches its anchor, so its rules match before
that line's; its ident lines sit in a block of the same name in pg_ident.conf.

A run touches only the blocks SPEC names. A named block already in a file is
replaced between its markers where it stands (in pg_hba.conf, while it is
still above its anchor; otherwise it moves there); a new one is added above
its anchor, or at the end of pg_ident.conf. A block named with no lines is
taken out of that file. Every other line, every marked block SPEC does not
name and lines other tasks add included, stays as it is, so several callers
each keep their own blocks and a rerun adds nothing.

The block name postgres-a-local is refused: the postgres-spock image's
entrypoint keeps a block of that name in pg_ident.conf (the map its
`local all all peer map=postgres-a-local` rule reads) and writes it back on
every start, so no caller may own it.

Each line is refused, before anything is written, when it is not one of the
block's types, names `trust`, or is a `local` line for user `all` or
`postgres` (that would take over the socket login as postgres the roles make
with docker exec psql).
An ident line is MAP SYSTEM-USER PG-USER.

A file is written only when its content changes, in place, so its owner and
mode stay, and Postgres then reloads. When a named block has lines or was in
a file, the checks follow: no row of pg_hba_file_rules or
pg_ident_file_mappings has an error, and each line of each named hba block is
a rule, before the rule its block's anchor matches. When a check fails after a
write, the previous content of each file written goes back and Postgres
reloads again, so a file the server rejects is never left for its next start.

Prints {"hba_changed": BOOL, "ident_changed": BOOL} as one JSON line. Exits 1
with a message when a line is refused, an anchor is not found, a file's
markers do not pair up or a check fails; 2 on a usage error.
"""
import base64
import json
import re
import subprocess
import sys

MARKER = re.compile(r"# --- (BEGIN|END) goat ([a-z0-9-]+) ---")
# Blocks the postgres-spock image's entrypoint owns (build/goat-pg-local-ident).
IMAGE_BLOCKS = ("postgres-a-local",)


class Refused(Exception):
    pass


def begin(name):
    return f"# --- BEGIN goat {name} ---"


def end(name):
    return f"# --- END goat {name} ---"


def is_rule(line):
    s = line.strip()
    return bool(s) and not s.startswith("#")


def check_hba_line(block, line):
    tokens = line.split()
    if len(tokens) < 4:
        raise Refused(f"hba block {block['name']}: {line!r} has fewer than four fields")
    if tokens[0] not in block["types"]:
        raise Refused(f"hba block {block['name']}: {line!r} is not a {' or '.join(block['types'])} line")
    if "trust" in tokens:
        raise Refused(f"hba block {block['name']}: {line!r} names trust")
    if tokens[0] == "local" and {"all", "postgres"} & set(tokens[2].split(",")):
        raise Refused(f"hba block {block['name']}: {line!r} is a local line for user all or postgres, "
                      "the socket login every docker exec psql of the roles uses")


def check_ident_line(block, line):
    if len(line.split()) != 3:
        raise Refused(f"ident block {block['name']}: {line!r} is not MAP SYSTEM-USER PG-USER")


def normalise(spec):
    """SPEC's blocks with lines and ident_lines always present."""
    return [dict(b, lines=list(b.get("lines") or []), ident_lines=list(b.get("ident_lines") or []))
            for b in spec.get("blocks", [])]


def check_spec(blocks):
    names = [b["name"] for b in blocks]
    if len(set(names)) != len(names):
        raise Refused(f"block names must be distinct: {names}")
    for block in blocks:
        if not re.fullmatch(r"[a-z0-9-]+", block["name"]):
            raise Refused(f"block name {block['name']!r}: lower-case letters, digits and - only")
        if block["name"] in IMAGE_BLOCKS:
            raise Refused(f"block name {block['name']!r}: the postgres-spock entrypoint owns that block")
        if block["lines"] and not (block.get("anchor") and block.get("types")):
            raise Refused(f"hba block {block['name']}: lines need an anchor and types")
        for line in block["lines"]:
            check_hba_line(block, line)
        for line in block["ident_lines"]:
            check_ident_line(block, line)


def spans(lines):
    """{name: (begin index, end index)} of every marked block; refuses markers that do not pair up."""
    out, inside = {}, None
    for i, line in enumerate(lines):
        m = MARKER.fullmatch(line.strip())
        if not m:
            continue
        kind, name = m.groups()
        if kind == "BEGIN":
            if inside is not None:
                raise Refused(f"block {name} begins inside block {inside[0]}")
            if name in out:
                raise Refused(f"block {name} appears twice")
            inside = (name, i)
        elif inside is None or inside[0] != name:
            raise Refused(f"block {name} ends where it did not begin")
        else:
            out[name] = (inside[1], i)
            inside = None
    if inside is not None:
        raise Refused(f"block {inside[0]} has no END line")
    return out


def find_anchor(lines, block, after=0):
    """Index of the first line at or after `after`, outside every block, that matches the block's anchor."""
    inside = {i for b, e in spans(lines).values() for i in range(b, e + 1)}
    anchor = re.compile(block["anchor"])
    return next((i for i in range(after, len(lines)) if i not in inside and anchor.search(lines[i])), None)


def render_hba(text, blocks):
    """pg_hba.conf with each named block in place; returns (text, {name: (first, last, anchor) line numbers})."""
    lines = text.splitlines()
    spans(lines)
    for block in blocks:
        name, wanted = block["name"], block["lines"]
        new = [begin(name)] + wanted + [end(name)] if wanted else []
        at = None
        if wanted:
            at = find_anchor(lines, block)
            if at is None:
                raise Refused(f"hba block {name}: no line matches {block['anchor']!r} to put it above")
        here = spans(lines).get(name)
        if here and (not wanted or here[1] < at):
            lines[here[0]:here[1] + 1] = new
            continue
        if here:
            del lines[here[0]:here[1] + 1]
            at = find_anchor(lines, block)
        if wanted:
            lines[at:at] = new
    where, found = {}, spans(lines)
    for block in blocks:
        if not block["lines"]:
            continue
        b, e = found[block["name"]]
        where[block["name"]] = (b + 2, e, find_anchor(lines, block, e + 1) + 1)
    return ("\n".join(lines) + "\n") if lines else "", where


def render_ident(text, blocks):
    """pg_ident.conf with each named block's ident lines in place, or added at the end."""
    lines = text.splitlines()
    spans(lines)
    for block in blocks:
        name, wanted = block["name"], block["ident_lines"]
        new = [begin(name)] + wanted + [end(name)] if wanted else []
        here = spans(lines).get(name)
        if here:
            b, e = here
            lines[b:e + 1] = new
            if not new and b > 0 and not lines[b - 1].strip() and (b == len(lines) or not lines[b].strip()):
                del lines[b - 1]
        elif new:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ([""] if lines else []) + new
    while lines and not lines[-1].strip():
        lines.pop()
    return ("\n".join(lines) + "\n") if lines else ""


def check_loaded(rules, ident_errors, where, hba_lines_by_block):
    """rules: [(line_number, error)] from pg_hba_file_rules; the messages of every failed check."""
    problems = [f"pg_hba.conf line {n}: {e}" for n, e in rules if e]
    problems += [f"pg_ident.conf: {e}" for e in ident_errors]
    loaded = {n for n, e in rules if not e}
    for name, (first, last, anchor_at) in where.items():
        numbers = [first + i for i, l in enumerate(hba_lines_by_block[name]) if is_rule(l)]
        missing = [n for n in numbers if n not in loaded]
        if missing:
            problems.append(f"hba block {name}: lines {missing} are not loaded rules")
        if anchor_at not in loaded:
            problems.append(f"hba block {name}: its anchor (line {anchor_at}) is not a loaded rule")
        elif numbers and max(numbers) >= anchor_at:
            problems.append(f"hba block {name}: not above its anchor (line {anchor_at})")
    return problems


# --- the container ------------------------------------------------------------

def docker(*args, stdin=None):
    r = subprocess.run(["docker", *args], input=stdin, capture_output=True, text=True)
    if r.returncode != 0:
        raise Refused(f"docker {' '.join(args[:3])} ...: {r.stderr.strip()}")
    return r.stdout


def psql(container, sql):
    return docker("exec", "-u", "postgres", container, "psql", "-X", "-U", "postgres",
                  "-d", "postgres", "-qtA", "-F", "\t", "-c", sql)


def read_file(container, path):
    return docker("exec", "-u", "0", container, "sh", "-c", 'if [ -e "$1" ]; then cat "$1"; fi', "sh", path)


def write_file(container, path, text):
    docker("exec", "-i", "-u", "0", container, "sh", "-c", 'cat > "$1"', "sh", path, stdin=text)


def loaded_problems(container, blocks, where):
    rules = []
    for row in psql(container, "SELECT line_number, coalesce(error, '') FROM pg_hba_file_rules "
                               "WHERE file_name = current_setting('hba_file')").splitlines():
        n, _, e = row.partition("\t")
        rules.append((int(n), e))
    ident_errors = [e for e in psql(container, "SELECT error FROM pg_ident_file_mappings "
                                               "WHERE error IS NOT NULL").splitlines() if e]
    return check_loaded(rules, ident_errors, where, {b["name"]: b["lines"] for b in blocks})


def reload(container):
    """Reload the server's configuration with pg_ctl, which signals the
    postmaster through its pid file: no login, so no hba rule a block wrote
    can stop the reload that takes it back out."""
    docker("exec", "-u", "postgres", container, "sh", "-c", 'pg_ctl reload -s -D "$PGDATA"')


def restore(container, written):
    """Write back each (path, old text), then reload: a file the server
    rejects would stop postgres-a from starting at its next restart."""
    for path, old in written:
        write_file(container, path, old)
    reload(container)


def main(argv):
    if len(argv) != 3:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    container = argv[1]
    try:
        blocks = normalise(json.loads(base64.b64decode(argv[2])))
        check_spec(blocks)
        hba_path = psql(container, "SHOW hba_file").strip()
        ident_path = psql(container, "SHOW ident_file").strip()
        hba_old, ident_old = read_file(container, hba_path), read_file(container, ident_path)
        names = {b["name"] for b in blocks}
        present = names & (set(spans(hba_old.splitlines())) | set(spans(ident_old.splitlines())))
        if not present and not any(b["lines"] or b["ident_lines"] for b in blocks):
            print(json.dumps({"hba_changed": False, "ident_changed": False}))
            return 0
        hba_new, where = render_hba(hba_old, blocks)
        ident_new = render_ident(ident_old, blocks)
        hba_changed, ident_changed = hba_new != hba_old, ident_new != ident_old
        written = []
        try:
            for changed, path, old, new in ((hba_changed, hba_path, hba_old, hba_new),
                                            (ident_changed, ident_path, ident_old, ident_new)):
                if changed:
                    written.append((path, old))
                    write_file(container, path, new)
            if written:
                reload(container)
            problems = loaded_problems(container, blocks, where)
            if problems:
                raise Refused("; ".join(problems))
        except Refused as e:
            if not written:
                raise
            restore(container, written)
            raise Refused(f"{e}; the previous files are written back") from e
    except Refused as e:
        print(f"postgres-a-hba: {container}: {e}", file=sys.stderr)
        return 1
    print(json.dumps({"hba_changed": hba_changed, "ident_changed": ident_changed}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
