#!/usr/bin/env python3
"""The site bundle's package set (docs/design/site-bundle.md section 4, build step 2).

ops/scripts/bundle-packages.py lists every package a stand-up or a join can
install: each `<role>_packages*` list in the defaults of every role a playbook
goatbuilder runs applies (with the roles those depend on), and the packages and
package lists of each class in ops/goatbuilder/node-classes.yaml. A role no such
playbook reaches adds nothing."""
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/scripts/bundle-packages.py"


def write(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(text))


def fixture(root):
    write(root, "crates/goatbuilder/src/phases.rs", 'const PLAY: &str = "site.yml";\n')
    write(root, "ops/ansible/site.yml", """\
        - hosts: all
          roles:
            - web
          tasks:
            - ansible.builtin.include_role:
                name: clock
        """)
    write(root, "ops/ansible/unused.yml", "- hosts: all\n  roles: [orphan]\n")
    write(root, "ops/ansible/roles/web/defaults/main.yml", "web_packages: [nginx, curl]\nweb_port: 80\n")
    write(root, "ops/ansible/roles/web/meta/main.yml", "dependencies:\n  - role: tls\n")
    write(root, "ops/ansible/roles/tls/defaults/main.yml", "tls_packages_extra: [openssl]\n")
    write(root, "ops/ansible/roles/clock/defaults/main.yml", "clock_packages: [chrony]\n")
    write(root, "ops/ansible/roles/orphan/defaults/main.yml", "orphan_packages: [never-installed]\n")
    write(root, "ops/ansible/roles/luks/defaults/main.yml", "luks_packages_base: [cryptsetup]\n")
    write(root, "ops/goatbuilder/node-classes.yaml", """\
        classes:
          small:
            packages: [openssh-server, curl]
            package_lists: [luks:luks_packages_base]
        """)


def run(root, *args):
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(root), *args], capture_output=True, text=True)


class BundlePackages(unittest.TestCase):
    def test_the_set_is_every_reached_roles_lists_and_the_node_classes(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fixture(root)
            r = run(root)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.split(), ["chrony", "cryptsetup", "curl", "nginx", "openssh-server", "openssl"])

    def test_json_names_where_each_package_comes_from(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            fixture(root)
            got = json.loads(run(root, "--json").stdout)
            self.assertEqual(got["curl"], ["node-classes.yaml:small", "web:web_packages"])
            self.assertEqual(got["openssl"], ["tls:tls_packages_extra"])
            self.assertNotIn("never-installed", got)

    def test_the_repository_set_is_not_empty_and_holds_the_baseline(self):
        r = run(ROOT)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = set(r.stdout.split())
        self.assertIn("chrony", got)
        self.assertIn("openssh-server", got)


if __name__ == "__main__":
    unittest.main()
