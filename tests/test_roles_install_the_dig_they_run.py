#!/usr/bin/env python3
"""A role whose task runs `dig` installs it first.

Ubuntu's cloud image ships dig (bind9-dnsutils); Debian 13's does not, and a phone
node's Linux VM is Debian. mesh-coredns's smoke test ran dig on such a node and
stopped join-node phase 13 with "No such file or directory: b'dig'". Every role
task that runs dig in a command or shell must come after a task, in the same file,
that installs bind9-dnsutils (comments and names do not count)."""
import re
import unittest
from pathlib import Path

import yaml


class Loader(yaml.SafeLoader):
    """Ansible's tags read as plain values."""


Loader.add_multi_constructor("!", lambda loader, suffix, node: loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode) else None)

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "ops/ansible/roles"
RUNS = ("ansible.builtin.command", "ansible.builtin.shell", "command", "shell")
INSTALLS = ("ansible.builtin.apt", "apt", "ansible.builtin.package", "package")


def runs_dig(task):
    for k in RUNS:
        v = task.get(k)
        cmd = v.get("cmd", "") if isinstance(v, dict) else (v or "")
        if re.search(r"(^|[\s;&|(])dig\s", str(cmd)):
            return True
    return False


def installs_dig(task, defaults):
    for k in INSTALLS:
        v = task.get(k)
        if isinstance(v, dict):
            names = v.get("name") or v.get("pkg") or []
            # A role names its packages by a variable of its defaults (tests/test_role_packages_declared.py).
            m = re.fullmatch(r"\{\{\s*(\w+)\s*\}\}", names.strip()) if isinstance(names, str) else None
            if m:
                names = defaults.get(m.group(1)) or []
            names = [names] if isinstance(names, str) else names
            if "bind9-dnsutils" in names or "dnsutils" in names:
                return True
    return False


def flat(tasks):
    for t in tasks or []:
        if isinstance(t, dict):
            yield t
            for k in ("block", "rescue", "always"):
                yield from flat(t.get(k))


class RolesInstallTheDigTheyRun(unittest.TestCase):
    def test_every_dig_runs_after_its_install(self):
        seen = 0
        for f in sorted(ROLES.glob("*/tasks/*.yml")):
            installed = False
            d = f.parent.parent / "defaults/main.yml"
            defaults = (yaml.load(d.read_text(), Loader=Loader) or {}) if d.is_file() else {}
            for t in flat(yaml.load(f.read_text(), Loader=Loader) or []):
                installed = installed or installs_dig(t, defaults)
                if runs_dig(t):
                    seen += 1
                    self.assertTrue(installed, f"{f.relative_to(ROOT)}: {t.get('name')!r} runs dig before any task installs bind9-dnsutils")
        self.assertGreaterEqual(seen, 2, "the CoreDNS roles' smoke tests run dig")


if __name__ == "__main__":
    unittest.main()
