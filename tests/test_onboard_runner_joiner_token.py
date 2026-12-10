#!/usr/bin/env python3
"""A joining site's onboard runner uses its founder's NetBird API token and group prefix.

A joining site (join_founder_site in its group_vars) replicates the founder's
NetBird: it has no API token of its own and uses the founder's
(docs/design/goatbuilder-build-targets.md). The onboard runner reads the token
from the deploy environment, names it in the runner's goat profile
(NETBIRD_TOKEN_ENV) and writes it into the runner's env file under that name.
So at a joining site all three use <FOUNDER>_NB_API_TOKEN, and at the founder
its own. The secrets scan that join-node and goatbuilder doctor require by
name (ops/scripts/deploy-secrets-needed.py) names the same variable."""
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / "ops/ansible/roles/onboard-runner/defaults/main.yml"
TEMPLATE = ROOT / "ops/ansible/roles/onboard-runner/templates/onboard-runner.env.j2"
SCAN = ROOT / "ops/scripts/deploy-secrets-needed.py"

PLAY = """- hosts: localhost
  gather_facts: false
  vars_files: [{defaults}]
  tasks:
    - ansible.builtin.copy:
        dest: "{{{{ out }}}}"
        content: "{{{{ {{'env': onboard_runner_netbird_token_env, 'token': onboard_runner_nb_api_token, 'prefix': onboard_runner_netbird_site_prefix}} | to_json }}}}"
"""


def rendered(env, **extra):
    with tempfile.TemporaryDirectory() as d:
        play = Path(d) / "play.yml"
        out = Path(d) / "out.json"
        play.write_text(PLAY.format(defaults=DEFAULTS))
        args = ["ansible-playbook", "-i", "localhost,", "-c", "local", str(play), "-e", f"out={out}",
                "-e", "public_mgmt_fqdn=netbird.zagros.example.org"]
        for k, v in extra.items():
            args += ["-e", f"{k}={v}"]
        r = subprocess.run(args, capture_output=True, text=True, timeout=120, env={**os.environ, **env})
        if r.returncode != 0:
            raise AssertionError(r.stdout[-2000:] + r.stderr[-2000:])
        return json.loads(out.read_text())


TOKENS = {"ZAGROS_NB_API_TOKEN": "founder-token", "BETA_NB_API_TOKEN": "joiner-token"}


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-core (CI installs it)")
class RoleDefaults(unittest.TestCase):
    def test_the_founder_uses_its_own_token(self):
        self.assertEqual(rendered(TOKENS, site_id="zagros"),
                         {"env": "ZAGROS_NB_API_TOKEN", "token": "founder-token", "prefix": "ZAGROS"})

    def test_a_joining_site_uses_its_founders_token(self):
        self.assertEqual(rendered(TOKENS, site_id="beta", join_founder_site="zagros"),
                         {"env": "ZAGROS_NB_API_TOKEN", "token": "founder-token", "prefix": "ZAGROS"})

    def test_a_joining_site_mints_into_the_goatnets_groups(self):
        # The taxonomy's groups are goatnet-wide and only the hub makes one (class 5):
        # a joining site's people go into its founder's groups, which replicate to it,
        # so it can mint while cut off (the setup key is class 1).
        self.assertEqual(rendered(TOKENS, site_id="beta", join_founder_site="zagros")["prefix"], "ZAGROS")
        self.assertEqual(rendered(TOKENS, site_id="zagros-b", join_founder_site="")["prefix"], "ZAGROS-B")

    def test_an_empty_founder_name_is_the_sites_own(self):
        self.assertEqual(rendered(TOKENS, site_id="zagros-b", join_founder_site="")["env"], "ZAGROS_B_NB_API_TOKEN")


GATE = ROOT / "ops/ansible/tasks/require-netbird-service-identity.yml"
REGISTRY = ROOT / "ops/netbird/service-identities.yaml"
GATE_ROLE = """- ansible.builtin.include_tasks: {gate}
  vars:
    nsi_identity: netbird-infra
    nsi_token: "{{{{ lookup('env', token_from) }}}}"
"""


def gate(token_from, **extra):
    """The service-identity gate (require-netbird-service-identity.yml), included from a
    role as every consumer includes it, with the token read from `token_from`."""
    with tempfile.TemporaryDirectory() as d:
        role = Path(d) / "ops/ansible/roles/consumer/tasks"
        role.mkdir(parents=True)
        (role / "main.yml").write_text(GATE_ROLE.format(gate=GATE))
        (Path(d) / "ops/netbird").mkdir(parents=True)
        shutil.copy(REGISTRY, Path(d) / "ops/netbird/service-identities.yaml")
        play = Path(d) / "ops/ansible/play.yml"
        play.write_text("- hosts: localhost\n  gather_facts: false\n  roles: [consumer]\n")
        args = ["ansible-playbook", "-i", "localhost,", "-c", "local", str(play), "-e", f"token_from={token_from}"]
        for k, v in extra.items():
            args += ["-e", f"{k}={v}"]
        return subprocess.run(args, capture_output=True, text=True, timeout=120, env={**os.environ, **TOKENS})


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-core (CI installs it)")
class ServiceIdentityGate(unittest.TestCase):
    """The gate checks the token comes from the goatnet's variable. A joining site's
    goatnet is its founder's, so there the variable is the founder's."""

    def test_a_joining_site_passes_with_its_founders_token(self):
        r = gate("ZAGROS_NB_API_TOKEN", site_id="beta", join_founder_site="zagros")
        self.assertEqual(r.returncode, 0, r.stdout[-1500:])

    def test_a_joining_site_reading_a_token_of_its_own_is_refused(self):
        r = gate("BETA_NB_API_TOKEN", site_id="beta", join_founder_site="zagros")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ZAGROS_NB_API_TOKEN", r.stdout)

    def test_a_founder_passes_with_its_own_token(self):
        self.assertEqual(gate("ZAGROS_NB_API_TOKEN", site_id="zagros").returncode, 0)


def default_of(role, var, **extra):
    """A role default rendered by ansible-playbook as the role gives it."""
    with tempfile.TemporaryDirectory() as d:
        play = Path(d) / "play.yml"
        out = Path(d) / "out.json"
        play.write_text(f"""- hosts: localhost
  gather_facts: false
  vars_files: [{ROOT / "ops/ansible/roles" / role / "defaults/main.yml"}]
  tasks:
    - ansible.builtin.copy:
        dest: "{{{{{{{{ out }}}}}}}}"
        content: "{{{{{{{{ {var} | to_json }}}}}}}}"
""".replace("{{{{", "{{").replace("}}}}", "}}"))
        args = ["ansible-playbook", "-i", "localhost,", "-c", "local", str(play), "-e", f"out={out}"]
        for k, v in extra.items():
            args += ["-e", f"{k}={v}"]
        r = subprocess.run(args, capture_output=True, text=True, timeout=120, env={**os.environ, **TOKENS})
        if r.returncode != 0:
            raise AssertionError(r.stdout[-2000:] + r.stderr[-2000:])
        return json.loads(out.read_text())


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-core (CI installs it)")
class OtherReaders(unittest.TestCase):
    """The other roles whose NetBird API token is named after the site."""

    def test_the_portals_token_variable_is_the_founders_at_a_joining_site(self):
        self.assertEqual(default_of("goat-zenoh-portal", "portal_netbird_api_token_envvar", site_id="beta",
                                    join_founder_site="zagros", goat_controller_state_dir="/state"), "ZAGROS_NB_API_TOKEN")
        self.assertEqual(default_of("goat-zenoh-portal", "portal_netbird_api_token_envvar", site_id="zagros",
                                    goat_controller_state_dir="/state"), "ZAGROS_NB_API_TOKEN")

    def test_mesh_health_reads_the_founders_token_at_a_joining_site(self):
        self.assertEqual(default_of("mesh-health", "mesh_health_registry_token", site_id="beta", join_founder_site="zagros"),
                         "founder-token")
        self.assertEqual(default_of("mesh-health", "mesh_health_registry_token", site_id="beta"), "joiner-token")


TOKEN_LINE_PLAY = """- hosts: localhost
  gather_facts: false
  vars_files: [{defaults}]
  tasks:
    - ansible.builtin.copy:
        dest: "{{{{ out }}}}"
        content: "{{{{ lookup('template', '{line}') }}}}"
"""


def token_line(env, **extra):
    """The env file's token line, rendered from the template with the role's defaults."""
    line = [l for l in TEMPLATE.read_text().splitlines() if l.endswith("={{ onboard_runner_nb_api_token }}")]
    assert len(line) == 1, line
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "line.j2").write_text(line[0] + "\n")
        play = Path(d) / "play.yml"
        out = Path(d) / "out.txt"
        play.write_text(TOKEN_LINE_PLAY.format(defaults=DEFAULTS, line=Path(d) / "line.j2"))
        args = ["ansible-playbook", "-i", "localhost,", "-c", "local", str(play), "-e", f"out={out}",
                "-e", "public_mgmt_fqdn=netbird.zagros.example.org"]
        for k, v in extra.items():
            args += ["-e", f"{k}={v}"]
        r = subprocess.run(args, capture_output=True, text=True, timeout=120, env={**os.environ, **env})
        if r.returncode != 0:
            raise AssertionError(r.stdout[-2000:] + r.stderr[-2000:])
        return out.read_text().strip()


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-core (CI installs it)")
class EnvFile(unittest.TestCase):
    def test_the_env_file_writes_the_token_under_the_name_the_profile_reads(self):
        self.assertEqual(token_line(TOKENS, site_id="beta", join_founder_site="zagros"), "ZAGROS_NB_API_TOKEN=founder-token")

    def test_an_empty_name_variable_still_names_the_founders_token(self):
        # Empty leaves the profile's NETBIRD_TOKEN_ENV to goat's table; the token line keeps a name.
        self.assertEqual(token_line(TOKENS, site_id="beta", join_founder_site="zagros", onboard_runner_netbird_token_env=""),
                         "ZAGROS_NB_API_TOKEN=founder-token")
        self.assertEqual(token_line(TOKENS, site_id="zagros-b", onboard_runner_netbird_token_env=""),
                         "ZAGROS_B_NB_API_TOKEN=")


def load_scan():
    spec = importlib.util.spec_from_file_location("deploy_secrets_needed", SCAN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SecretsScan(unittest.TestCase):
    def needed(self, group_vars):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)

        def write(rel, text):
            p = Path(root) / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(textwrap.dedent(text))
        write("ops/ansible/runner-deploy.yml", '- hosts: "{{ target }}"\n  roles: [runner]\n')
        write("ops/ansible/group_vars/beta_hosts/vars.yml", group_vars)
        write("ops/ansible/roles/runner/defaults/main.yml", """\
            runner_nb: "{{ lookup('env', ((join_founder_site | default(site_id, true)) | upper | replace('-', '_')) + '_NB_API_TOKEN') }}"
            runner_nb_env: "{{ (join_founder_site | default(site_id, true)) | upper | replace('-', '_') }}_NB_API_TOKEN"
            runner_by_name: "{{ lookup('env', runner_nb_env) }}"
            """)
        write("ops/ansible/roles/runner/tasks/main.yml", '- debug: msg="{{ runner_nb }} {{ runner_by_name }}"\n')
        return load_scan().needed_for(root, os.path.join(root, "ops/ansible/runner-deploy.yml"), ["runner"], ["beta_hosts"])

    def test_a_joining_site_needs_its_founders_token(self):
        got = self.needed("site_id: beta\njoin_founder_site: zagros\n")
        self.assertEqual(got["runner_nb"], ["ZAGROS_NB_API_TOKEN"])
        self.assertEqual(got["runner_by_name"], ["ZAGROS_NB_API_TOKEN"], "a variable holding the name, as the portal reads it")

    def test_a_founder_needs_its_own_token(self):
        got = self.needed("site_id: zagros-b\n")
        self.assertEqual(got["runner_nb"], ["ZAGROS_B_NB_API_TOKEN"])
        self.assertEqual(got["runner_by_name"], ["ZAGROS_B_NB_API_TOKEN"])


if __name__ == "__main__":
    unittest.main()
