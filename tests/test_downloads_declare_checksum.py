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
  play's vars as a digest, or a mapping whose every value is one (directly, or
  through one `set_fact` or vars entry that picks from such a variable); or
- is listed in VERIFIED_AFTER with the task in the same file that verifies what it
  downloaded, and that task exists.

A download whose checksum comes from a file fetched from the same place is not
declared, and is listed in SERVED_UNVERIFIED with its reason until it is."""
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
TEMPLATED = re.compile(r"sha256:\{\{\s*(\w+)(?:\[[^\]]+\])?\s*\}\}")

# (file under ops/ansible, task name): the task in the same file that verifies the download.
VERIFIED_AFTER = {
    ("roles/goat-get/tasks/goatbuilder.yml", "goat-get | goatbuilder | download each goatbuilder asset to the staging directory"):
        "goat-get | goatbuilder | every staged file agrees with the verified SHA256SUMS",
    ("roles/goat-get/tasks/goatbuilder.yml", "goat-get | goatbuilder | fetch SHA256SUMS and its bundle to the controller"):
        "goat-get | goatbuilder | verify the signature over SHA256SUMS with goatbuilder's own verifier",
}

# (file under ops/ansible, task name): why it is not checked yet. Each is a release
# asset goat-get or goat-docs serves to clients, not a file run on the host.
SERVED_UNVERIFIED = {
    ("roles/goat-get/tasks/deploy.yml", "goat-get | download each release asset to the www dir"):
        "served as downloaded; the goat CLI's install checks its own signature, the server does not yet",
    ("roles/goat-get/tasks/deploy.yml", "goat-get | sdk | download each SDK asset to the www/sdk dir"):
        "served as downloaded, with no check on the server yet",
    ("roles/goat-get/tasks/deploy.yml", "goat-get | kmod | download each kmod asset to the www/kmod dir"):
        "served as downloaded, with no check on the server yet",
    ("roles/goat-get/tasks/deploy.yml", "goat-get | octo-pod | download each octo-pod asset to the www/octo-pod dir"):
        "served as downloaded, with no check on the server yet",
    ("roles/goat-docs/tasks/deploy.yml", "goat-docs | download the sha256 sidecar"):
        "the docs tarball's digest, fetched from the same release as the tarball",
    ("roles/goat-docs/tasks/deploy.yml", "goat-docs | download + verify the docs tarball"):
        "checked against the sidecar fetched from the same release, not a declared digest",
    ("roles/goat-docs/tasks/deploy.yml", "goat-docs | goatbuilder | download the sha256 sidecar"):
        "the goatbuilder docs tarball's digest, fetched from the same release as the tarball",
    ("roles/goat-docs/tasks/deploy.yml", "goat-docs | goatbuilder | download + verify the tarball"):
        "checked against the sidecar fetched from the same release, not a declared digest",
}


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


def declared(value):
    if isinstance(value, str):
        return bool(DIGEST.fullmatch(value))
    if isinstance(value, dict):
        return bool(value) and all(isinstance(v, str) and DIGEST.fullmatch(v) for v in value.values())
    return False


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
                if key in SERVED_UNVERIFIED:
                    continue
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
                if not declared(value):
                    problems.append(f"{rel}: {name!r}: {var} is not declared as a digest, or a mapping of digests, in the play's vars or the role's defaults")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_each_listed_download_still_exists(self):
        seen = {(str(f.relative_to(ANSIBLE)), name) for f, _doc, found in downloads() for name, _s, _v in found}
        for key in list(VERIFIED_AFTER) + list(SERVED_UNVERIFIED):
            self.assertIn(key, seen, f"{key} is no longer a download here; remove it from its list")

    def test_the_playbooks_goatbuilder_runs_are_found(self):
        names = {p.name for p in run_playbooks()}
        for p in ("site-rathole-client.yml", "pubsub-state-mirror-deploy.yml"):
            self.assertIn(p, names)


if __name__ == "__main__":
    unittest.main()
