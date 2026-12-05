#!/usr/bin/env python3
"""rollback-coverage-argv.py — roles whose tasks or handlers bring a compose
service up with the command given as a list (check-rollback-coverage.sh).

The shell check greps command strings. A task can instead give its command as
a YAML list — `argv: [docker, compose, up, -d, svc]` inline, or the same as a
block list one word per line — which no line-based pattern sees. This reads
every tasks/ and handlers/ YAML file under the roles directory, walks it, and
prints the name of each role in which some `argv:` (or a `cmd:` given as a
list) carries `compose` or `docker-compose` followed later by `up`.

usage: rollback-coverage-argv.py <roles dir>     one role per line
       rollback-coverage-argv.py --self-test
"""
import sys
from pathlib import Path

import yaml


def words(v):
    return [str(w).strip() for w in v] if isinstance(v, list) else []


def brings_up(argv):
    for i, w in enumerate(argv):
        base = w.rsplit("/", 1)[-1]
        if base in ("compose", "docker-compose") and "up" in argv[i + 1:]:
            return True
    return False


def lists(node):
    """Every list given as `argv:` (or `cmd:` as a list), anywhere in a document."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("argv", "cmd") and isinstance(v, list):
                yield words(v)
            yield from lists(v)
    elif isinstance(node, list):
        for v in node:
            yield from lists(v)


def roles(root):
    found = set()
    for sub in ("tasks", "handlers"):
        for f in sorted(Path(root).glob("*/%s/**/*.yml" % sub)) + sorted(Path(root).glob("*/%s/**/*.yaml" % sub)):
            try:
                docs = list(yaml.safe_load_all(f.read_text()))
            except (yaml.YAMLError, UnicodeDecodeError):
                continue
            if any(brings_up(a) for d in docs for a in lists(d)):
                found.add(f.relative_to(root).parts[0])
    return sorted(found)


def self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        cases = {
            "inline": "- command:\n    argv: [docker, compose, up, -d, --no-deps, svc]\n",
            "block": "- name: up\n  ansible.builtin.command:\n    argv:\n      - docker\n      - compose\n      - up\n      - -d\n",
            "legacy": "- command:\n    argv: [/usr/bin/docker-compose, -f, x.yml, up, -d]\n",
            "nested": "- block:\n    - command:\n        argv: [docker, compose, up, svc]\n",
            "pull_only": "- command:\n    argv: [docker, compose, pull, svc]\n",
            "up_word": "- command:\n    argv: [echo, up]\n",
        }
        for name, text in cases.items():
            (Path(t) / name / "tasks").mkdir(parents=True)
            (Path(t) / name / "tasks" / "main.yml").write_text(text)
        got = roles(t)
        want = ["block", "inline", "legacy", "nested"]
        if got != want:
            print("self-test FAILED: got %s, want %s" % (got, want))
            return 1
    print("self-test ok: inline, block, path-qualified and nested argv lists that bring a compose service up are found; pull and a bare `up` are not")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    if len(sys.argv) != 2:
        print(__doc__.strip().splitlines()[-2].strip())
        sys.exit(2)
    for r in roles(sys.argv[1]):
        print(r)
