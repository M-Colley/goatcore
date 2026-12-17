#!/usr/bin/env python3
"""Each role that carries a container service profile, its own compose template
rendered by ansible-playbook through the profile filters
(ops/ansible/filter_plugins/container_service_profile.py), with the role's defaults.

With the role's switch off the file is byte-identical to the template rendered with
its profile blocks removed; with it on, every service carries every setting of
docs/design/container-service-profiles.md and its process limit. Skips without
ansible-playbook, unless GOAT_TEST_REQUIRE_ANSIBLE=1.

    python3 -m pytest -q tests/test_service_profile_roles.py
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "ops" / "ansible" / "roles"
FILTERS = ROOT / "ops" / "ansible" / "filter_plugins"

# role -> (compose template, vars the template needs beyond the role's defaults)
CONVERTED = {
    "time-health": ("docker-compose.yml.j2", {
        "site_id": "test",
        "time_health_image": "registry.example/time-health@sha256:" + "1" * 64,
    }),
    "presence-health": ("docker-compose.yml.j2", {
        "site_id": "test",
        "presence_health_image": "registry.example/presence-health@sha256:" + "1" * 64,
    }),
    "mesh-health": ("docker-compose.yml.j2", {
        "site_id": "test",
        "mesh_health_image": "registry.example/mesh-health@sha256:" + "1" * 64,
    }),
    # spire identity, so the spiffe-helper service renders too
    "fabric-health": ("docker-compose.yml.j2", {
        "site_id": "test",
        "fabric_health_image": "registry.example/fabric-health@sha256:" + "1" * 64,
        "fabric_health_identity_source": "spire",
        "fabric_health_spiffe_helper_image": "registry.example/spiffe-helper@sha256:" + "2" * 64,
    }),
    "audit-subscriber": ("docker-compose.yml.j2", {
        "site_id": "test",
        "audit_subscriber_image": "registry.example/audit-subscriber@sha256:" + "1" * 64,
    }),
}

PLAY = """\
- hosts: localhost
  gather_facts: false
  vars_files: ["{defaults}"]
  tasks:
    - ansible.builtin.template: {{src: "{template}", dest: "{out}/off.yml", mode: "0644"}}
      vars: {{{switch}: false}}
    - ansible.builtin.template: {{src: "{baseline}", dest: "{out}/baseline.yml", mode: "0644"}}
      vars: {{{switch}: false}}
    - ansible.builtin.template: {{src: "{template}", dest: "{out}/on.yml", mode: "0644"}}
      vars: {{{switch}: true}}
"""


def require_ansible(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


def profile_blocks(switch):
    """The switch's if-blocks; group 1 is an else body, the setting the switch replaces."""
    return re.compile(r"\{% if " + re.escape(switch) + r" \| bool %\}\n.*?"
                      r"(?:\{% else %\}\n(.*?))?\{% endif %\}\n", re.S)


class ServiceProfileRoles(unittest.TestCase):
    def setUp(self):
        require_ansible(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def render(self, role, template, extra):
        switch = role.replace("-", "_") + "_service_profile"
        out = self.tmp / role
        out.mkdir()
        src = ROLES / role / "templates" / template
        baseline = out / "baseline.yml.j2"
        baseline.write_text(profile_blocks(switch).sub(lambda m: m.group(1) or "", src.read_text()))
        play = out / "render.yml"
        play.write_text(PLAY.format(defaults=ROLES / role / "defaults" / "main.yml",
                                    template=src, baseline=baseline, out=out, switch=switch))
        (out / "extra.json").write_text(json.dumps({"ansible_managed": "managed", **extra}))
        env = dict(os.environ, ANSIBLE_FILTER_PLUGINS=str(FILTERS), ANSIBLE_NOCOLOR="1",
                   ANSIBLE_LOCAL_TEMP=str(self.tmp / "ansible-tmp"))
        env.pop("ANSIBLE_CONFIG", None)
        run = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(play),
                              "-e", f"@{out / 'extra.json'}"],
                             env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(run.returncode, 0, run.stdout[-3000:] + run.stderr[-3000:])
        return switch, out

    def test_each_converted_role(self):
        for role, (template, extra) in CONVERTED.items():
            with self.subTest(role=role):
                switch, out = self.render(role, template, extra)
                defaults = yaml.safe_load((ROLES / role / "defaults" / "main.yml").read_text())
                self.assertIs(defaults[switch], False, f"{switch} must default to false")
                pids = defaults[f"{switch}_pids_limit"]

                self.assertEqual((out / "off.yml").read_text(), (out / "baseline.yml").read_text())

                on = yaml.safe_load((out / "on.yml").read_text())
                self.assertEqual(sorted(on["services"]), sorted(pids), "one pids entry per service")
                for name, service in on["services"].items():
                    self.assertEqual(service["cap_drop"], ["ALL"], name)
                    self.assertEqual(service["security_opt"], ["no-new-privileges:true"], name)
                    self.assertIs(service["read_only"], True, name)
                    self.assertEqual(service["tmpfs"][0], "/tmp", name)
                    self.assertNotIn("pids_limit", service, name)
                    self.assertEqual(service["deploy"]["resources"]["limits"]["pids"], pids[name], name)


if __name__ == "__main__":
    unittest.main()
