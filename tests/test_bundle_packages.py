#!/usr/bin/env python3
"""The site bundle's package set (docs/design/site-bundle.md section 4, build step 2).

ops/scripts/bundle-packages.py lists every package a stand-up or a join can
install: each `<role>_packages*` list in the defaults of every role a playbook
goatbuilder runs applies (with the roles those depend on), and the packages and
package lists of each class in ops/goatbuilder/node-classes.yaml. A role no such
playbook reaches adds nothing.

With a site's variables (--group, --vars), a role's list that every task using it
gates on a condition the site's variables make false is left out: the site never
installs it. --sources prints the apt sources other than the archive
(ops/goatbuilder/apt-sources.yaml) whose packages are in the set, each with the
sha256 its role pins for the source's signing key."""
import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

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


GATED_ROLE = """\
    - name: vpn | package
      when: vpn_installed | bool
      block:
        - name: vpn | apt key
          ansible.builtin.get_url:
            url: https://pkgs.example.org/vpn.gpg
            dest: /usr/share/keyrings/vpn.gpg
            checksum: "sha256:{{ vpn_key_sha256 }}"
        - name: vpn | installed
          ansible.builtin.apt:
            name: "{{ vpn_packages }}"
    - name: vpn | extras
      ansible.builtin.include_tasks: extras.yml
      when: vpn_extras | bool
    """


def gated(root):
    """A reached role whose package lists are each used only under a condition."""
    fixture(root)
    write(root, "ops/ansible/site.yml", "- hosts: all\n  roles: [web, vpn]\n")
    write(root, "ops/ansible/roles/vpn/defaults/main.yml",
          "vpn_installed: false\nvpn_extras: false\nvpn_key_sha256: \"" + "ab" * 32 + "\"\n"
          "vpn_packages: [vpn-client]\nvpn_packages_extras: [vpn-extras]\n")
    write(root, "ops/ansible/roles/vpn/tasks/main.yml", GATED_ROLE)
    write(root, "ops/ansible/roles/vpn/tasks/extras.yml",
          "- ansible.builtin.apt:\n    name: \"{{ vpn_packages_extras }}\"\n")
    write(root, "ops/goatbuilder/apt-sources.yaml", """\
        sources:
          vpn:
            uri: https://pkgs.example.org/ubuntu
            suite: "{codename}"
            components: [main]
            key_url: https://pkgs.example.org/vpn.gpg
            key_sha256: vpn:vpn_key_sha256
            packages: vpn:vpn_packages
        """)
    write(root, "ops/ansible/group_vars/pasture_hosts.yml", "web_port: 8080\n")
    write(root, "ops/ansible/group_vars/vpnsite_hosts/main.yml", "vpn_installed: true\n")


def breakglass_and_docker(root):
    """The repository's docker-engine and breakglass-node roles (defaults and tasks)
    and its apt sources, reached by one playbook goatbuilder names."""
    for role in ("docker-engine", "breakglass-node"):
        for part in ("defaults", "tasks"):
            shutil.copytree(ROOT / "ops/ansible/roles" / role / part, root / "ops/ansible/roles" / role / part)
    write(root, "ops/goatbuilder/apt-sources.yaml", (ROOT / "ops/goatbuilder/apt-sources.yaml").read_text())
    write(root, "crates/goatbuilder/src/phases.rs", 'const PLAY: &str = "site.yml";\n')
    write(root, "ops/ansible/site.yml", "- hosts: all\n  roles: [docker-engine, breakglass-node]\n")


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
        r = run(ROOT, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        self.assertIn("chrony", got)
        self.assertIn("openssh-server", got)
        # The playbooks goatbuilder runs reach the roles the breakglass test copies,
        # and no other role installs tailscale: the breakglass test's tree holds
        # every role that can put it on a site.
        self.assertIn("docker-ce", got)
        self.assertEqual(got.get("tailscale"), ["breakglass-node:breakglass_node_packages"])


    def test_with_no_site_every_list_is_in_the_set(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            gated(root)
            got = run(root).stdout.split()
            self.assertIn("vpn-client", got)
            self.assertIn("vpn-extras", got)

    def test_a_list_the_site_switches_off_is_left_out(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            gated(root)
            r = run(root, "--group", "pasture_hosts")
            self.assertEqual(r.returncode, 0, r.stderr)
            got = r.stdout.split()
            self.assertNotIn("vpn-client", got, "used only under vpn_installed, which the site leaves false")
            self.assertNotIn("vpn-extras", got, "used only in a file included under vpn_extras")
            self.assertIn("nginx", got, "an ungated list stays")

    def test_a_list_the_site_switches_on_is_in_the_set(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            gated(root)
            got = run(root, "--group", "vpnsite_hosts").stdout.split()
            self.assertIn("vpn-client", got)
            self.assertNotIn("vpn-extras", got)
            vars_file = root / "site.yml.vars"
            vars_file.write_text("vpn_extras: true\n")
            got = run(root, "--group", "pasture_hosts", "--vars", str(vars_file)).stdout.split()
            self.assertIn("vpn-extras", got)
            self.assertNotIn("vpn-client", got)

    def test_sources_names_each_source_whose_packages_the_site_installs_with_its_pinned_key(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            gated(root)
            self.assertEqual(json.loads(run(root, "--group", "pasture_hosts", "--sources").stdout), [])
            got = json.loads(run(root, "--group", "vpnsite_hosts", "--sources").stdout)
            self.assertEqual(got, [{"name": "vpn", "uri": "https://pkgs.example.org/ubuntu", "suite": "{codename}",
                                    "components": ["main"], "key_url": "https://pkgs.example.org/vpn.gpg",
                                    "key_sha256": "ab" * 32, "packages": ["vpn-client"]}])

    def test_a_source_whose_key_pin_is_missing_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            gated(root)
            defaults = root / "ops/ansible/roles/vpn/defaults/main.yml"
            defaults.write_text(defaults.read_text().replace("vpn_key_sha256", "vpn_key_other"))
            r = run(root, "--sources")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("vpn:vpn_key_sha256", r.stderr)

    def test_a_site_without_the_breakglass_flag_gets_docker_and_not_tailscale(self):
        # The zero-SaaS lab's site sets no breakglass flag: Docker's packages are in
        # its set and Docker's source is carried; tailscale's are not. The tree holds
        # the repository's two roles that decide this and its apt sources, reached by
        # one playbook, so the run reads a few files and not the whole repository.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "repo"
            breakglass_and_docker(root)
            v = Path(d) / "site.yml"
            v.write_text("site_id: zagros\n")
            got = run(root, "--vars", str(v)).stdout.split()
            self.assertIn("docker-ce", got)
            self.assertNotIn("tailscale", got)
            sources = {s["name"]: s for s in json.loads(run(root, "--vars", str(v), "--sources").stdout)}
            self.assertEqual(sorted(sources), ["docker"])
            self.assertEqual(sources["docker"]["key_sha256"], "1500c1f56fa9e26b9b8f42452a553675796ade0807cdce11975eb98170b3a570")
            self.assertEqual(sorted(sources["docker"]["packages"]),
                             ["containerd.io", "docker-buildx-plugin", "docker-ce", "docker-ce-cli", "docker-compose-plugin"])
            v.write_text("breakglass_tailscale_installed: true\n")
            self.assertIn("tailscale", run(root, "--vars", str(v)).stdout.split())
            self.assertIn("tailscale", [s["name"] for s in json.loads(run(root, "--vars", str(v), "--sources").stdout)])

    def test_each_declared_source_names_its_role_s_key_pin_and_package_list(self):
        decl = yaml.safe_load((ROOT / "ops/goatbuilder/apt-sources.yaml").read_text())["sources"]
        self.assertEqual(sorted(decl), ["docker", "falco", "osquery", "tailscale"])
        for name, s in decl.items():
            for ref in (s["key_sha256"], s["packages"]):
                role, _, var = ref.partition(":")
                defaults = yaml.safe_load((ROOT / f"ops/ansible/roles/{role}/defaults/main.yml").read_text())
                self.assertIn(var, defaults, f"{name}: {ref}")
            tasks = "".join(p.read_text() for p in (ROOT / f"ops/ansible/roles/{s['packages'].partition(':')[0]}/tasks").rglob("*.yml"))
            self.assertIn(s["key_sha256"].partition(":")[2], tasks, f"{name}: the role checks its key against the pin")


    def test_it_needs_only_pyyaml_and_renders_no_template(self):
        # It runs where only PyYAML is installed (the site-bundle-no-network job), and
        # decides a condition without a template engine.
        self.assertNotIn("jinja2", SCRIPT.read_text())
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            gated(root)
            for args in ([], ["--group", "pasture_hosts"], ["--group", "vpnsite_hosts", "--sources"]):
                r = subprocess.run([sys.executable, "-c", "import runpy, sys; sys.modules['jinja2'] = None; sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')",
                                    str(SCRIPT), "--repo", str(root), *args], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{args}: {r.stderr}")

    def test_a_condition_it_cannot_decide_keeps_the_list(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            gated(root)
            main = root / "ops/ansible/roles/vpn/tasks/main.yml"
            main.write_text(main.read_text().replace("when: vpn_installed | bool", "when: vpn_mode == 'client'"))
            self.assertIn("vpn-client", run(root, "--group", "pasture_hosts").stdout.split())

    def test_a_negated_flag_is_decided(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            gated(root)
            main = root / "ops/ansible/roles/vpn/tasks/main.yml"
            main.write_text(main.read_text().replace("when: vpn_installed | bool", "when: not vpn_off | bool"))
            defaults = root / "ops/ansible/roles/vpn/defaults/main.yml"
            defaults.write_text(defaults.read_text() + "vpn_off: true\n")
            self.assertNotIn("vpn-client", run(root, "--group", "pasture_hosts").stdout.split())
            defaults.write_text(defaults.read_text().replace("vpn_off: true", "vpn_off: false"))
            self.assertIn("vpn-client", run(root, "--group", "pasture_hosts").stdout.split())


    def test_a_condition_with_parentheses_around_and_is_undecided(self):
        # x and y on, z off: each of these is true, or not a plain switch, so the
        # list stays. A split on "and" that ignored the parentheses would drop it.
        for cond in ("not (y and z)", "x and not (y and z)", "not(y and z)", "(y and z) and x", "not (z) and (y"):
            with self.subTest(cond=cond), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                gated(root)
                main = root / "ops/ansible/roles/vpn/tasks/main.yml"
                main.write_text(main.read_text().replace("when: vpn_installed | bool", f'when: "{cond}"'))
                defaults = root / "ops/ansible/roles/vpn/defaults/main.yml"
                defaults.write_text(defaults.read_text() + "x: true\ny: true\nz: false\n")
                self.assertIn("vpn-client", run(root, "--group", "pasture_hosts").stdout.split())

    def test_a_balanced_switch_in_parentheses_is_still_decided(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            gated(root)
            main = root / "ops/ansible/roles/vpn/tasks/main.yml"
            main.write_text(main.read_text().replace("when: vpn_installed | bool", 'when: "(z | bool) and x"'))
            defaults = root / "ops/ansible/roles/vpn/defaults/main.yml"
            defaults.write_text(defaults.read_text() + "x: true\nz: false\n")
            self.assertNotIn("vpn-client", run(root, "--group", "pasture_hosts").stdout.split())


if __name__ == "__main__":
    unittest.main()
