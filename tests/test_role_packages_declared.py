#!/usr/bin/env python3
"""Every package a role installs is declared in one variable of the role's defaults.

The site bundle (ADR 1277; issue 1565, build step 1) gathers a site's packages before
the visit. It reads them from the roles' declarations, so a role may install only
what it declares: each install task under ops/ansible/roles/*/tasks names exactly
one variable (`name: "{{ <var> }}"`), the variable's name says `packages`, and the
role's defaults/main.yml gives it as a list of plain package names, with no
template in them. A task that removes packages (`state: absent`) installs nothing
and is not read. The one install a static list cannot name is listed below with
its reason."""
import glob
import os
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
MODULES = ("apt", "ansible.builtin.apt", "package", "ansible.builtin.package")
# (role, the task's package value): why it is not a declared list.
NOT_STATIC = {
    ("goat-relay-host-tuning", "linux-tools-{{ ansible_kernel }}"):
        "it follows the running kernel; the bundle resolves it for the image's kernel",
    ("network-tap-machine", "linux-modules-extra-{{ ansible_facts.kernel }}"):
        "only where a declared watchdog module is not on an Ubuntu machine; it follows the running kernel",
    ("network-tap-machine", "linux-image-extra-virtual{{ item | regex_replace('^linux-image-virtual', '') }}"):
        "only where a declared watchdog module is not on an Ubuntu machine: the extras meta matching each installed virtual kernel meta, so later kernels carry the module",
}


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor("!unsafe", lambda loader, node: loader.construct_scalar(node))
Loader.add_constructor("!vault", lambda loader, node: loader.construct_scalar(node))


def load(path):
    with open(path) as fh:
        return yaml.load(fh, Loader=Loader)


def package_tasks(tasks, out):
    if not isinstance(tasks, list):
        return
    for t in tasks:
        if not isinstance(t, dict):
            continue
        for k in ("block", "rescue", "always"):
            package_tasks(t.get(k), out)
        for m in MODULES:
            spec = t.get(m)
            if isinstance(spec, dict) and (spec.get("name") or spec.get("pkg")) is not None:
                out.append((t.get("name", "(unnamed)"), spec))


def installs():
    """(role, task file, task name, package value) for every install task."""
    for f in sorted(glob.glob(str(ROOT / "ops/ansible/roles/*/tasks/*.yml"))):
        role = Path(f).parts[-3]
        found = []
        package_tasks(load(f), found)
        for name, spec in found:
            if str(spec.get("state", "present")) == "absent":
                continue
            yield role, Path(f).name, name, spec.get("name") or spec.get("pkg")


def defaults(role):
    p = ROOT / "ops/ansible/roles" / role / "defaults/main.yml"
    return (load(p) or {}) if p.exists() else {}


class RolePackagesDeclared(unittest.TestCase):
    def test_every_install_names_one_declared_list_of_plain_package_names(self):
        problems = []
        for role, tf, task, value in installs():
            if isinstance(value, str) and (role, value) in NOT_STATIC:
                continue
            m = re.fullmatch(r"\{\{\s*(\w+)\s*\}\}", str(value)) if isinstance(value, str) else None
            where = f"{role}/tasks/{tf}: {task!r}"
            if not m:
                problems.append(f"{where} installs {value!r}: name one variable, declared in the role's defaults")
                continue
            var = m.group(1)
            if "packages" not in var:
                problems.append(f"{where}: the variable {var} does not say 'packages'")
            declared = defaults(role).get(var)
            if not isinstance(declared, list) or not declared:
                problems.append(f"{where}: {var} is not a list in {role}/defaults/main.yml")
            elif not all(isinstance(x, str) and re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", x) for x in declared):
                problems.append(f"{where}: {var} holds something other than plain package names: {declared}")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_each_exception_still_exists(self):
        seen = {(role, value) for role, _tf, _t, value in installs() if isinstance(value, str)}
        for key, why in NOT_STATIC.items():
            self.assertIn(key, seen, f"{key} is no longer installed; remove it from NOT_STATIC ({why})")


if __name__ == "__main__":
    unittest.main()
