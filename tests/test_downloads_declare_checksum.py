#!/usr/bin/env python3
"""Every file a role or a goatbuilder-run playbook downloads is checked against a
digest the repository declares.

The site bundle (ADR 1277, ADR 1279 decision 5; docs/design/site-bundle.md section 3
and build step 1) carries each downloaded file and trusts it only through a check
that does not depend on the bundle. So each `get_url` task under
ops/ansible/roles/*/tasks, and in each playbook goatbuilder runs (named in
crates/goatbuilder/src, ops/scripts/goat-standup.sh or ops/goatbuilder), either

- declares its checksum: `checksum: sha256:<64 hex>`, or `sha256:{{ <var> }}` or
  `sha256:{{ <var>[<key>] }}` where <var> is declared in the role's defaults or the
  play's vars as a digest, or a mapping whose every value is one, or a mapping
  of release tags to such mappings (directly, or through one `set_fact` or vars
  entry that picks from such a variable). A mapping keyed by tag is named by an
  assert in the same file, which refuses a tag it declares no digest for; or
- is listed in VERIFIED_AFTER with the task in the same file that verifies what it
  downloaded, and that task exists.

A download whose checksum comes from a file fetched from the same place is not
declared.

A shell or command task that runs curl or wget against a literal https URL is a
download the checks above cannot see, so it is refused: it becomes a get_url with
a declared checksum. A curl or wget whose output goes to /dev/null is a probe,
not a download."""
import glob
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ANSIBLE = ROOT / "ops/ansible"
MODULES = ("get_url", "ansible.builtin.get_url")
DIGEST = re.compile(r"[0-9a-f]{64}")
LITERAL = re.compile(r"sha256:([0-9a-f]{64})")
TEMPLATED = re.compile(r"sha256:\{\{\s*(\w+)((?:\[[^\]]+\])*)\s*\}\}")

# (file under ops/ansible, task name): the task in the same file that verifies the download.
VERIFIED_AFTER = {
    ("roles/goat-get/tasks/goatbuilder.yml", "goat-get | goatbuilder | download each goatbuilder asset to the staging directory"):
        "goat-get | goatbuilder | every staged file agrees with the verified SHA256SUMS",
    ("roles/goat-get/tasks/goatbuilder.yml", "goat-get | goatbuilder | fetch SHA256SUMS and its bundle to the controller"):
        "goat-get | goatbuilder | verify the signature over SHA256SUMS with goatbuilder's own verifier",
}

SHELL_MODULES = ("shell", "command", "raw", "ansible.builtin.shell", "ansible.builtin.command",
                 "ansible.builtin.raw", "ansible.legacy.shell", "ansible.legacy.command")
FETCHER = re.compile(r"(?<![\w.-])(curl|wget)(?![\w.-])")
PROBE = re.compile(r"(-[a-zA-Z]*o|--output|-O|--output-document)[ =]?/dev/null|>\s*/dev/null|--spider")

class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor("!unsafe", lambda loader, node: loader.construct_scalar(node))
Loader.add_constructor("!vault", lambda loader, node: loader.construct_scalar(node))


def load(path):
    with open(path) as fh:
        return yaml.load(fh, Loader=Loader)


def run_playbooks():
    """Top-level playbooks goatbuilder runs: those named in its sources and scripts."""
    names = {p.name for p in ANSIBLE.glob("*.yml")}
    text = ""
    for pattern in ("crates/goatbuilder/src/**/*.rs", "ops/scripts/goat-standup.sh", "ops/goatbuilder/**/*.yaml"):
        for f in glob.glob(str(ROOT / pattern), recursive=True):
            if Path(f).is_file():
                text += Path(f).read_text(errors="replace")
    return sorted(ANSIBLE / n for n in names if re.search(r"(?<![\w.-])" + re.escape(n) + r"\b", text))


def files():
    roles = [Path(f) for f in glob.glob(str(ANSIBLE / "roles/*/tasks/**/*.yml"), recursive=True)]
    return sorted(roles) + run_playbooks()


def walk(node, vars_, out):
    """(task name, get_url spec, the vars in scope) for each get_url task under node."""
    if isinstance(node, list):
        for x in node:
            walk(x, vars_, out)
        return
    if not isinstance(node, dict):
        return
    scope = dict(vars_)
    if isinstance(node.get("vars"), dict):
        scope.update(node["vars"])
    for m in MODULES:
        if isinstance(node.get(m), dict):
            out.append((node.get("name", "(unnamed)"), node[m], scope))
    for k in ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"):
        walk(node.get(k), scope, out)


def set_facts(node, out):
    """Every set_fact entry in the file, by name: a checksum may be picked through one."""
    if isinstance(node, list):
        for x in node:
            set_facts(x, out)
    elif isinstance(node, dict):
        for m in ("set_fact", "ansible.builtin.set_fact"):
            if isinstance(node.get(m), dict):
                out.update(node[m])
        for k in ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"):
            set_facts(node.get(k), out)
    return out


PICK = re.compile(r"\{\{\s*(\w+)(?:\[[^\]]+\])?\s*\}\}")


def task_names(node, out):
    if isinstance(node, list):
        for x in node:
            task_names(x, out)
    elif isinstance(node, dict):
        if "name" in node:
            out.add(node["name"])
        for k in ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"):
            task_names(node.get(k), out)
    return out


def role_defaults(path):
    parts = path.relative_to(ANSIBLE).parts
    if parts[0] != "roles":
        return {}
    p = ANSIBLE / "roles" / parts[1] / "defaults/main.yml"
    return (load(p) or {}) if p.exists() else {}


def declared(value, depth=1):
    """A digest; a non-empty mapping of digests; or, at depth 2, a mapping of
    release tags to such mappings (empty when no tag's digests are declared: then
    every download of that kind is refused)."""
    if isinstance(value, str):
        return depth == 1 and bool(DIGEST.fullmatch(value))
    if isinstance(value, dict):
        if all(isinstance(v, str) for v in value.values()):
            return bool(value) and all(DIGEST.fullmatch(v) for v in value.values())
        return depth == 1 and all(isinstance(v, dict) and declared(v, 2) for v in value.values())
    return depth == 1 and False


def by_tag(value):
    return isinstance(value, dict) and (not value or all(isinstance(v, dict) for v in value.values()))


def asserts_naming(node, var, out):
    if isinstance(node, list):
        for x in node:
            asserts_naming(x, var, out)
    elif isinstance(node, dict):
        for m in ("assert", "ansible.builtin.assert"):
            if isinstance(node.get(m), dict) and re.search(r"\b" + var + r"\b", str(node[m].get("that"))):
                out.append(node.get("name"))
        for k in ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"):
            asserts_naming(node.get(k), var, out)
    return out


def shell_text(spec):
    if isinstance(spec, str):
        return spec
    if isinstance(spec, dict):
        argv = spec.get("argv")
        return " ".join(map(str, argv)) if isinstance(argv, list) else str(spec.get("cmd", ""))
    return ""


def shell_downloads(node, out):
    """(task name, command text) for each shell or command task that runs curl or
    wget against a literal https URL, except where every curl or wget is a probe."""
    if isinstance(node, list):
        for x in node:
            shell_downloads(x, out)
    elif isinstance(node, dict):
        for m in SHELL_MODULES:
            if m in node:
                text = shell_text(node[m]) or str((node.get("args") or {}).get("cmd", ""))
                joined = re.sub(r"\\\n", " ", text)
                calls = [seg for seg in re.split(r"\n|;|&&|\|\||\|", joined) if FETCHER.search(seg)]
                if "https://" in text and calls and not all(PROBE.search(c) for c in calls):
                    out.append((node.get("name", "(unnamed)"), text))
        for k in ("tasks", "pre_tasks", "post_tasks", "handlers", "block", "rescue", "always"):
            shell_downloads(node.get(k), out)
    return out


def downloads():
    for f in files():
        doc = load(f)
        found = []
        walk(doc, {}, found)
        yield f, doc, found


class DownloadsDeclareChecksum(unittest.TestCase):
    def test_every_download_is_checked_against_a_declared_digest(self):
        problems = []
        for f, doc, found in downloads():
            rel = str(f.relative_to(ANSIBLE))
            names = task_names(doc, set())
            for name, spec, scope in found:
                key = (rel, name)
                if key in VERIFIED_AFTER:
                    if VERIFIED_AFTER[key] not in names:
                        problems.append(f"{rel}: {name!r}: its verify task {VERIFIED_AFTER[key]!r} is not in the file")
                    continue
                ck = str(spec.get("checksum", "")).strip()
                if not ck:
                    problems.append(f"{rel}: {name!r} downloads {spec.get('url')!r} with no checksum")
                    continue
                if LITERAL.fullmatch(ck):
                    continue
                m = TEMPLATED.fullmatch(ck)
                if not m:
                    problems.append(f"{rel}: {name!r}: checksum {ck!r} is neither sha256:<digest> nor sha256:{{{{ var }}}}")
                    continue
                var = m.group(1)
                defaults, facts = role_defaults(f), set_facts(doc, {})
                value = scope.get(var, facts.get(var, defaults.get(var)))
                hop = PICK.fullmatch(value.strip()) if isinstance(value, str) else None
                if hop:
                    value = scope.get(hop.group(1), defaults.get(hop.group(1)))
                if by_tag(value) and not asserts_naming(doc, hop.group(1) if hop else var, []):
                    problems.append(f"{rel}: {name!r}: {hop.group(1) if hop else var} is keyed by release tag, and no assert in the file names it")
                if not (declared(value) or by_tag(value) and value == {}):
                    problems.append(f"{rel}: {name!r}: {var} is not declared as a digest, or a mapping of digests, in the play's vars or the role's defaults")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_no_shell_task_downloads_over_https(self):
        problems = []
        for f in files():
            rel = str(f.relative_to(ANSIBLE))
            for name, _text in shell_downloads(load(f), []):
                problems.append(f"{rel}: {name!r} runs curl or wget against an https URL; "
                                "make it a get_url with a declared checksum")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_the_rule_tells_a_download_from_a_probe(self):
        tasks = yaml.safe_load("""
        - name: key into gpg
          ansible.builtin.shell: |
            curl -fsSL https://example.org/gpg \\
              | gpg --dearmor -o /etc/apt/keyrings/x.gpg
        - name: through a function
          ansible.builtin.shell:
            cmd: |
              base="https://example.org/r"
              fetch() { curl -fsSL -o "$1" "$2"; }
              fetch x.deb "$base/x.deb"
        - name: wget argv
          ansible.builtin.command:
            argv: [wget, -q, -O, /tmp/x, https://example.org/x]
        - name: probe
          ansible.builtin.shell: curl -s -o /dev/null -w '%{http_code}' https://example.org/health
        - name: probe, short flags
          ansible.legacy.shell: curl -fso /dev/null https://example.org/health
        - name: probe, redirected
          ansible.builtin.shell: curl -fsS https://example.org/health >/dev/null
        - name: raw download
          ansible.builtin.raw: curl -fsSL https://example.org/i.sh | sh
        - name: local
          ansible.builtin.shell: curl -fsS http://127.0.0.1:9100/metrics
        """)
        self.assertEqual([n for n, _t in shell_downloads(tasks, [])],
                         ["key into gpg", "through a function", "wget argv", "raw download"])

    def test_each_listed_download_still_exists(self):
        seen = {(str(f.relative_to(ANSIBLE)), name) for f, _doc, found in downloads() for name, _s, _v in found}
        for key in VERIFIED_AFTER:
            self.assertIn(key, seen, f"{key} is no longer a download here; remove it from its list")

    def test_the_playbooks_goatbuilder_runs_are_found(self):
        names = {p.name for p in run_playbooks()}
        for p in ("site-rathole-client.yml", "pubsub-state-mirror-deploy.yml"):
            self.assertIn(p, names)


if __name__ == "__main__":
    unittest.main()
