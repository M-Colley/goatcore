#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""check-secret-tasks-no-diff.py: a task that writes, edits or reads a secret
never prints its content in diff mode.

`ansible-playbook --diff` prints the before and after of every copy, template,
lineinfile, blockinfile and replace task that changes a file; a line editor prints
the whole file, not only the line it sets. For a file that holds a private key, a token, a
password or an .env file, that is the secret itself. Ansible's `diff: false` on
the task keeps the change reported and the content out of the output.

This check walks every task file, handler file and playbook under ops/ansible
and refuses such a task whose src, dest, path or inline content looks
secret-bearing without `diff: false`. A path named by a variable counts by the
variable's name (`{{ app_env_file }}`). The rule is deliberately broad: on a task
that turns out not to hold a secret, `diff: false` costs nothing but the diff.

usage: check-secret-tasks-no-diff.py [--repo DIR] [--list] [--self-test]
exit 0 clean, 1 a task needs diff: false, 2 cannot read the tree.
"""
import argparse
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("check-secret-tasks-no-diff: needs PyYAML")

# Every module that prints a file's content in diff mode: copy and template print
# the new file, the line editors print the whole file before and after.
MODULES = {f"{ns}{m}" for ns in ("", "ansible.builtin.", "ansible.legacy.")
           for m in ("copy", "template", "lineinfile", "blockinfile", "replace")}

# A path or name that holds a secret. Certificates, CA bundles and public keys
# are not secrets and are excluded below.
SECRET = re.compile(
    r"(\.key\b|[_.-]key(s)?\b|_key_|private|secret|token|passw|credential|"
    r"\.env\b|\.env\.j2\b|/env\b|\.env\.|env_file\b|htpasswd|keys\.txt|age[_-]?identity|psk\b|\.age\b)",
    re.IGNORECASE,
)
PUBLIC = re.compile(r"(\.crt\b|cert\.pem|-cert\b|_cert\b|ca\.pem|ca-bundle|\.pub\b|public|known_hosts|pubkey|authorized_keys)",
                    re.IGNORECASE)
# Inline content that pulls a secret from the environment.
ENV_SECRET = re.compile(r"lookup\(\s*['\"]env['\"]\s*,\s*['\"][A-Z0-9_]*(PASS|TOKEN|KEY|SECRET|CIPHER|COOKIE|PSK)",
                        re.IGNORECASE)


class Loader(yaml.SafeLoader):
    """SafeLoader that reads ansible's !unsafe and !vault tags as plain strings."""


for _tag in ("!unsafe", "!vault"):
    Loader.add_constructor(_tag, lambda loader, node: loader.construct_scalar(node))


def task_lists(node):
    """Every list of tasks reachable in a YAML document (play tasks, blocks, rescues)."""
    if isinstance(node, list):
        if any(isinstance(t, dict) for t in node):
            yield node
        for item in node:
            if isinstance(item, dict):
                yield from task_lists(item)
    elif isinstance(node, dict):
        for key in ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"):
            if key in node:
                yield from task_lists(node[key])


# An env lookup inside a path names where a path comes from, not an env file.
ENV_LOOKUP = re.compile(r"lookup\(\s*['\"](ansible\.builtin\.)?env['\"]\s*,\s*['\"][^'\"]*['\"]\s*\)")


def looks_secret(value):
    if not isinstance(value, str) or not value:
        return False
    value = ENV_LOOKUP.sub("", value)
    if SECRET.search(value) and not PUBLIC.search(value):
        return True
    return False


def findings(repo):
    """(file, task name, line, why) for each copy/template task that needs diff: false."""
    root = repo / "ops" / "ansible"
    files = sorted(set(root.rglob("*.yml")) | set(root.rglob("*.yaml")))
    out = []
    for f in files:
        # Templates and files are content, not tasks; a role's tests/ plays run
        # only on CI scratch values.
        if any(part in f.as_posix() for part in ("/templates/", "/files/", "/tests/")):
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        try:
            doc = yaml.load(text, Loader=Loader)
        except yaml.YAMLError:
            continue
        seen = set()
        for tasks in task_lists(doc):
            for t in tasks:
                if not isinstance(t, dict) or id(t) in seen:
                    continue
                seen.add(id(t))
                mod = next((m for m in MODULES if m in t), None)
                if mod is None:
                    continue
                args = t[mod] if isinstance(t[mod], dict) else {}
                why = None
                for key in ("dest", "src", "path"):
                    if looks_secret(args.get(key)):
                        why = f"{key}: {args.get(key)}"
                        break
                if why is None and isinstance(args.get("content"), str) and ENV_SECRET.search(args["content"]):
                    why = "content: reads a secret from the environment"
                if why is None:
                    continue
                if t.get("diff") is False or str(t.get("diff")).lower() in ("false", "no"):
                    continue
                name = t.get("name", "(unnamed)")
                line = next((i + 1 for i, l in enumerate(text.splitlines()) if name in l), 0)
                out.append((f.relative_to(repo).as_posix(), name, line, why))
    return out


def self_test():
    ok = True
    def case(task, want, label):
        nonlocal ok
        tmp = Path(__import__("tempfile").mkdtemp())
        (tmp / "ops/ansible/roles/r/tasks").mkdir(parents=True)
        (tmp / "ops/ansible/roles/r/tasks/main.yml").write_text(yaml.safe_dump([task]))
        got = bool(findings(tmp))
        if got != want:
            ok = False
            print(f"FAIL self-test {label}: got {got}, want {want}")
    case({"name": "k", "ansible.builtin.copy": {"src": "a", "dest": "/etc/x/leaf.key"}}, True, "a key without diff")
    case({"name": "k", "ansible.builtin.copy": {"src": "a", "dest": "/etc/x/leaf.key"}, "diff": False}, False, "a key with diff false")
    case({"name": "c", "ansible.builtin.copy": {"src": "a", "dest": "/etc/x/leaf.crt"}}, False, "a certificate")
    case({"name": "e", "ansible.builtin.template": {"src": "app.env.j2", "dest": "/opt/a/.env"}}, True, "an env render")
    # Built at run time so the repository's env-variable listing never reads
    # this synthetic name as one the repo uses.
    inline = "{{ lookup('env', '" + "SELFTEST" + "_PG_PASS') }}"
    case({"name": "i", "ansible.builtin.copy": {"dest": "/opt/a/x", "content": inline}}, True, "inline secret")
    case({"name": "p", "ansible.builtin.copy": {"src": "a", "dest": "/etc/ssh/id.pub"}}, False, "a public key")
    case({"name": "l", "ansible.builtin.lineinfile": {"path": "/opt/a/.env", "line": "A=b"}}, True, "a line edit of an env file")
    case({"name": "v", "ansible.builtin.lineinfile": {"path": "{{ a_env_file }}", "line": "A=b"}}, True, "an env file named by a variable")
    print("self-test ok" if ok else "self-test FAILED")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--list", action="store_true", help="print every finding and exit 0")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    repo = Path(a.repo)
    if not (repo / "ops" / "ansible").is_dir():
        print(f"check-secret-tasks-no-diff: no ops/ansible under {repo}", file=sys.stderr)
        return 2
    found = findings(repo)
    for f, name, line, why in found:
        print(f"{'NOTE' if a.list else 'FAIL'}  {f}:{line}  {name}  ({why})")
    if a.list:
        print(f"check-secret-tasks-no-diff: {len(found)} task(s)")
        return 0
    if found:
        print(f"check-secret-tasks-no-diff: {len(found)} task(s) touch a secret without diff: false. "
              "Add 'diff: false' to each, so --diff never prints the content.")
        return 1
    print("check-secret-tasks-no-diff: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
