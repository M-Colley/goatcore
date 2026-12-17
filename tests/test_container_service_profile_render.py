#!/usr/bin/env python3
"""A role's compose template rendered by ansible-playbook through the container
service profile filters (ops/ansible/filter_plugins/container_service_profile.py).

The fixture role is built in a temporary directory and its play runs from there,
not from ops/ansible/, as a role's own tests/ plays do. With the role's switch
off the rendered file is byte-identical to the same template without the
profile; with it on, every service carries every setting of
docs/design/container-service-profiles.md; a service with no measured pids
limit fails the render. Skips without ansible-playbook, unless
GOAT_TEST_REQUIRE_ANSIBLE=1.

    python3 -m pytest -q tests/test_container_service_profile_render.py
"""

import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FILTERS = ROOT / "ops" / "ansible" / "filter_plugins"

TEMPLATE = textwrap.dedent("""\
    services:
      web:
        image: "{{ example_web_image }}"
        container_name: example-web
    {% if example_service_profile | bool %}
    {{ 'web' | container_service_profile }}
    {% endif %}
        deploy:
          resources:
            limits:
              memory: "{{ example_web_memory_limit }}"
    {% if example_service_profile | bool %}
    {{ 'web' | container_service_profile_pids(example_service_profile_pids_limit) }}
    {% endif %}
        restart: unless-stopped
      probe:
        image: "{{ example_probe_image }}"
        container_name: example-probe
    {% if example_service_profile | bool %}
        # NET_RAW: the probe sends ICMP echo requests.
    {{ 'probe' | container_service_profile(cap_add=['NET_RAW']) }}
    {% endif %}
        deploy:
          resources:
            limits:
              memory: "{{ example_probe_memory_limit }}"
    {% if example_service_profile | bool %}
    {{ 'probe' | container_service_profile_pids(example_service_profile_pids_limit) }}
    {% endif %}
        restart: unless-stopped
""")

PROFILE_BLOCK = re.compile(r"\{% if example_service_profile \| bool %\}\n.*?\{% endif %\}\n", re.S)

DEFAULTS = textwrap.dedent("""\
    example_web_image: "registry.example.org/web:1.0"
    example_probe_image: "registry.example.org/probe:1.0"
    example_web_memory_limit: "256M"
    example_probe_memory_limit: "128M"
    example_service_profile: false
    # 4x the measured peak process count, never below 128.
    example_service_profile_pids_limit:
      web: 128
      probe: 128
""")

PLAY = textwrap.dedent("""\
    - hosts: localhost
      gather_facts: false
      roles: [example]
""")

TASKS = textwrap.dedent("""\
    - ansible.builtin.template:
        src: docker-compose.yml.j2
        dest: "{{ out }}/{{ name }}.yml"
        mode: "0644"
    - ansible.builtin.template:
        src: baseline.yml.j2
        dest: "{{ out }}/{{ name }}-baseline.yml"
        mode: "0644"
""")


def require_ansible(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class ServiceProfileRender(unittest.TestCase):
    def setUp(self):
        require_ansible(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        role = self.tmp / "roles" / "example"
        for d in ("templates", "defaults", "tasks", "tests"):
            (role / d).mkdir(parents=True)
        (role / "templates" / "docker-compose.yml.j2").write_text(TEMPLATE)
        (role / "templates" / "baseline.yml.j2").write_text(PROFILE_BLOCK.sub("", TEMPLATE))
        (role / "defaults" / "main.yml").write_text(DEFAULTS)
        (role / "tasks" / "main.yml").write_text(TASKS)
        (role / "tests" / "render.yml").write_text(PLAY)
        self.role = role
        self.out = self.tmp / "out"
        self.out.mkdir()

    def render(self, name, *extra):
        env = dict(
            os.environ,
            ANSIBLE_FILTER_PLUGINS=str(FILTERS),
            ANSIBLE_ROLES_PATH=str(self.tmp / "roles"),
            ANSIBLE_LOCAL_TEMP=str(self.tmp / "ansible-tmp"),
            ANSIBLE_NOCOLOR="1",
        )
        env.pop("ANSIBLE_CONFIG", None)
        return subprocess.run(
            ["ansible-playbook", "-i", "localhost,", "-c", "local", "render.yml",
             "-e", f"out={self.out}", "-e", f"name={name}", *extra],
            cwd=self.role / "tests", env=env, capture_output=True, text=True, timeout=180,
        )

    def test_switch_off_is_byte_identical_to_the_template_without_a_profile(self):
        r = self.render("off")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.out / "off.yml").read_bytes(), (self.out / "off-baseline.yml").read_bytes())

    def test_switch_on_gives_every_service_every_setting(self):
        r = self.render("on", "-e", "example_service_profile=true")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        services = yaml.safe_load((self.out / "on.yml").read_text())["services"]
        for name, svc in services.items():
            with self.subTest(service=name):
                self.assertEqual(svc["cap_drop"], ["ALL"])
                self.assertEqual(svc["security_opt"], ["no-new-privileges:true"])
                self.assertIs(svc["read_only"], True)
                self.assertEqual(svc["tmpfs"], ["/tmp"])
                self.assertEqual(svc["deploy"]["resources"]["limits"]["pids"], 128)
                self.assertNotIn("pids_limit", svc)
                self.assertIn("memory", svc["deploy"]["resources"]["limits"])
        self.assertNotIn("cap_add", services["web"])
        self.assertEqual(services["probe"]["cap_add"], ["NET_RAW"])

    def test_switch_on_is_the_baseline_plus_the_profile_lines_only(self):
        r = self.render("on", "-e", "example_service_profile=true")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        on = (self.out / "on.yml").read_text().splitlines()
        base = (self.out / "on-baseline.yml").read_text().splitlines()
        added = list(on)
        for line in base:
            added.remove(line)
        keys = sorted({l.strip().split(":")[0] for l in added if not l.strip().startswith("#")})
        self.assertEqual(keys, ["cap_add", "cap_drop", "pids", "read_only", "security_opt", "tmpfs"])

    def test_a_service_without_a_measured_pids_limit_fails_the_render(self):
        r = self.render("missing", "-e", "example_service_profile=true",
                        "-e", '{"example_service_profile_pids_limit": {"web": 128}}')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("probe: no entry", r.stdout + r.stderr)
        self.assertFalse((self.out / "missing.yml").exists())

    def test_docker_compose_accepts_the_rendered_file(self):
        if not shutil.which("docker") or subprocess.run(["docker", "compose", "version"], capture_output=True).returncode:
            self.skipTest("docker compose is required")
        r = self.render("compose", "-e", "example_service_profile=true")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = subprocess.run(["docker", "compose", "-f", str(self.out / "compose.yml"), "config", "--quiet"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(c.returncode, 0, c.stderr)


if __name__ == "__main__":
    unittest.main()
