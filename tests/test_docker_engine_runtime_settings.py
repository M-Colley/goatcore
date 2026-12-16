#!/usr/bin/env python3
"""The docker-engine role's container runtime settings (docker_engine_runtime_hardening).

Off, daemon.json is what the role wrote before the switch existed, and the
"restart docker" handler restarts dockerd on a change, as before. On, the file
gains live-restore, no-new-privileges, icc and userland-proxy, no handler
restarts dockerd, and tasks/runtime-settings.yml reloads before it restarts, so
live-restore is in force when dockerd stops. The report of affected containers
classifies each running container by what the settings change for it."""
from pathlib import Path
import json
import os
import re
import stat
import subprocess
import tempfile
import unittest

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/docker-engine"
MAIN = ROLE / "tasks/main.yml"
APPLY = ROLE / "tasks/runtime-settings.yml"
REPORT = ROLE / "tasks/runtime-settings-report.yml"
DEFAULTS = ROLE / "defaults/main.yml"

OFF_TASK = "Render /etc/docker/daemon.json (data-root + log bounds)"
ON_TASK = "Render /etc/docker/daemon.json (data-root + log bounds + runtime settings)"
HARDENING_BLOCK = re.compile(
    r"\n\s*\{%- if docker_engine_runtime_hardening \| bool %\}.*?\{%- endif %\}", re.S
)


def tasks(path):
    return yaml.safe_load(path.read_text())


def names(path):
    return [t.get("name") for t in tasks(path)]


def task(path, name):
    for t in tasks(path):
        if t.get("name") == name:
            return t
    raise AssertionError(f"{path.name} has a task named {name!r}")


def ansible_bool(v):
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("yes", "on", "1", "true", "y", "t")


def render(template, **overrides):
    env = jinja2.Environment(trim_blocks=True, undefined=jinja2.StrictUndefined)
    env.filters["to_json"] = json.dumps
    env.filters["bool"] = ansible_bool
    # The role's defaults, less those that are themselves templates (facts the
    # test has no host for); the mirrors default is one, and is empty without
    # a site cache host.
    values = {
        k: v
        for k, v in yaml.safe_load(DEFAULTS.read_text()).items()
        if k.startswith("docker_engine_") and not (isinstance(v, str) and "{{" in v)
    }
    values["docker_engine_registry_mirrors"] = []
    values.update(overrides)
    return env.from_string(template).render(**values)


def content():
    return task(MAIN, OFF_TASK)["ansible.builtin.copy"]["content"]


class DaemonJson(unittest.TestCase):
    def test_both_render_tasks_write_the_same_template(self):
        self.assertEqual(content(), task(MAIN, ON_TASK)["ansible.builtin.copy"]["content"])

    def test_off_is_the_file_written_before_the_switch(self):
        before = HARDENING_BLOCK.sub("", content())
        self.assertNotEqual(before, content(), "the template holds the runtime-settings block")
        for extra in ({}, {"docker_engine_data_root": "/opt/docker-data/docker",
                           "docker_engine_registry_mirrors": ["http://192.0.2.10:5000"],
                           "docker_engine_insecure_registries": ["192.0.2.10:5001"]}):
            off = render(content(), docker_engine_runtime_hardening=False, **extra)
            self.assertEqual(off, render(before, **extra))
            self.assertNotIn("live-restore", json.loads(off))

    def test_on_writes_every_setting_as_json(self):
        for extra in ({}, {"docker_engine_data_root": "/opt/docker-data/docker",
                           "docker_engine_registry_mirrors": ["http://192.0.2.10:5000"],
                           "docker_engine_insecure_registries": ["192.0.2.10:5001"]}):
            d = json.loads(render(content(), docker_engine_runtime_hardening=True, **extra))
            self.assertEqual(
                {k: d[k] for k in ("live-restore", "no-new-privileges", "icc", "userland-proxy")},
                {"live-restore": True, "no-new-privileges": True, "icc": False, "userland-proxy": False},
            )
            self.assertEqual(d["log-driver"], "json-file")

    def test_each_setting_follows_its_own_variable(self):
        d = json.loads(render(content(), docker_engine_runtime_hardening="true",
                              docker_engine_live_restore="false",
                              docker_engine_no_new_privileges=False,
                              docker_engine_icc="yes", docker_engine_userland_proxy=True))
        self.assertEqual((d["live-restore"], d["no-new-privileges"], d["icc"], d["userland-proxy"]),
                         (False, False, True, True))

    def test_default_is_off(self):
        self.assertIs(yaml.safe_load(DEFAULTS.read_text())["docker_engine_runtime_hardening"], False)

    def test_only_the_off_render_notifies_the_restart_handler(self):
        off, on = task(MAIN, OFF_TASK), task(MAIN, ON_TASK)
        self.assertEqual(off.get("notify"), "restart docker")
        self.assertNotIn("notify", on)
        self.assertEqual(off["when"], "not (docker_engine_runtime_hardening | bool)")
        self.assertEqual(on["when"], "docker_engine_runtime_hardening | bool")
        self.assertEqual(on["register"], "docker_engine_daemon_json_written")


class Order(unittest.TestCase):
    def test_report_before_write_and_apply_after_the_root_guards(self):
        n = names(MAIN)
        report = n.index("Report the running containers the runtime settings affect")
        apply_ = n.index("Apply and verify the container runtime settings")
        self.assertLess(report, n.index(OFF_TASK))
        for guard in ("Assert running daemon's data-root matches configured (or fail with migration runbook pointer)",
                      "Assert the running containerd uses the configured root",
                      "Enable + start docker.service"):
            self.assertLess(n.index(guard), apply_, guard)

    def test_the_switch_refuses_to_run_without_live_restore(self):
        n = names(MAIN)
        guard = "Refuse the runtime settings without live-restore"
        self.assertLess(n.index(guard), n.index("Report the running containers the runtime settings affect"))
        t = task(MAIN, guard)
        self.assertEqual(t["ansible.builtin.assert"]["that"], ["docker_engine_live_restore | bool"])
        self.assertEqual(t["when"], "docker_engine_runtime_hardening | bool")

    def test_reload_and_its_check_come_before_the_restart(self):
        n = names(APPLY)
        reload_ = n.index("Runtime settings | reload dockerd so live-restore is in force before the restart")
        check = n.index("Runtime settings | refuse to restart dockerd until live-restore is in force")
        restart = n.index("Runtime settings | restart dockerd to apply the settings")
        verify = n.index("Runtime settings | assert the running daemon reports every setting")
        self.assertLess(reload_, check)
        self.assertLess(check, restart)
        self.assertLess(restart, verify)
        self.assertEqual(task(APPLY, n[reload_])["ansible.builtin.systemd"]["state"], "reloaded")

    def test_icc_never_makes_a_restart_due(self):
        # Under live-restore a restart keeps the default bridge as it was, so the
        # bridge keeps reporting the old icc until a reboot: a restart for it would
        # come on every run.
        due = task(APPLY, "Runtime settings | decide whether dockerd must restart")
        self.assertNotIn("icc", due["ansible.builtin.set_fact"]["docker_engine_rt_restart_due"])
        verify = task(APPLY, "Runtime settings | assert the running daemon reports every setting")
        self.assertFalse(any("icc" in c for c in verify["ansible.builtin.assert"]["that"]))


    def test_a_check_run_without_a_running_dockerd_does_not_fail(self):
        read = task(APPLY, "Runtime settings | read the running daemon")
        self.assertIs(read["check_mode"], False)
        self.assertEqual(read["failed_when"],
                         "docker_engine_rt_info_before.rc != 0 and not ansible_check_mode")
        due = task(APPLY, "Runtime settings | decide whether dockerd must restart")
        self.assertIn("rc == 0 else {}", due["vars"]["_info"])
        self.assertIn("docker_engine_rt_info_before.rc != 0",
                      due["ansible.builtin.set_fact"]["docker_engine_rt_restart_due"])
        for t in tasks(APPLY):
            if "docker_engine_rt_info_after" in str(t) or "docker_engine_rt_live_restore" in str(t):
                self.assertIn("ansible_check_mode", str(t.get("when", "")), t["name"])

FAKE_DOCKER = """#!/bin/sh
case "$1" in
  ps) [ -n "$FAKE_PS" ] && printf '%s\\n' $FAKE_PS; exit ${FAKE_PS_RC:-0} ;;
  inspect) cat "$FAKE_INSPECT" ;;
esac
"""


class Report(unittest.TestCase):
    def run_report(self, ps, inspect_lines, ps_rc=0):
        cmd = task(REPORT, "Runtime settings | list the running containers they affect")[
            "ansible.builtin.shell"]["cmd"]
        cmd = cmd.replace("{% raw %}", "").replace("{% endraw %}", "")
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "docker"
            fake.write_text(FAKE_DOCKER)
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            insp = Path(d) / "inspect.txt"
            insp.write_text("".join(line + "\n" for line in inspect_lines))
            env = dict(os.environ, PATH=f"{d}:{os.environ['PATH']}", FAKE_PS=ps,
                       FAKE_INSPECT=str(insp), FAKE_PS_RC=str(ps_rc))
            r = subprocess.run(["/bin/bash", "-c", cmd], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def test_classifies_each_container(self):
        out = self.run_report("a b c d", [
            "/web|bridge|nobody|{\"80/tcp\":[{\"HostIp\":\"\",\"HostPort\":\"8080\"}]}|false|null",
            "/db|zagros_default|0:0|{}|false|null",
            "/agent|host|root|null|true|[\"apparmor=unconfined\"]",
            "/plain|default||null|false|null",
        ])
        self.assertEqual(out, [
            "web: default bridge",
            "web: non-root user nobody",
            "web: published ports",
            "agent: privileged",
            "agent: unconfined [\"apparmor=unconfined\"]",
            "plain: default bridge",
            "4 running container(s) read",
        ])

    def test_no_container_and_no_daemon(self):
        self.assertEqual(self.run_report("", []), ["no running container"])
        self.assertEqual(self.run_report("", [], ps_rc=1),
                         ["dockerd is not running: no container to report"])


if __name__ == "__main__":
    unittest.main()
