#!/usr/bin/env python3
"""obs.yml restarts only the services the site runs.

A site declares which obs services run (prometheus_enabled, alertmanager_enabled,
grafana_enabled, obs_exporters_enabled; obs.yml's _obs_services). obs.yml stages
each service's config whether or not the service runs, and a changed config
notifies that service's restart handler. A LAN site from goatlite-render.py runs
no Prometheus: "docker restart <site>-obs-prometheus" then found no container and
failed the play. Each handler now restarts its service only when the site runs it;
a service the site runs whose restart fails still fails the play.

The handlers run as obs.yml declares them, against a docker stand-in on PATH that
knows which containers exist and logs each call.

Run: python3 -m pytest tests/test_obs_restart_handlers_follow_declared_services.py -v
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
OBS = ROOT / "ops/ansible/obs.yml"

DOCKER = """#!/bin/sh
echo "$*" >> "$DOCKER_LOG"
[ "$1" = restart ] || exit 0
case " $DOCKER_EXISTS " in *" $2 "*) echo "$2"; exit 0 ;; esac
echo "Error response from daemon: No such container: $2" >&2
exit 1
"""


def obs_play():
    return [p for p in yaml.safe_load(OBS.read_text()) if p.get("handlers")][0]


def services_fact():
    for t in obs_play()["tasks"]:
        if t.get("name") == "Declared end state | the obs services this site runs":
            return t
    raise AssertionError("obs.yml has no 'Declared end state | the obs services this site runs' task")


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-playbook")
class RestartHandlersFollowTheDeclaredServices(unittest.TestCase):
    def run_handlers(self, exists, **flags):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "bin").mkdir()
            docker = d / "bin/docker"
            docker.write_text(DOCKER)
            docker.chmod(0o755)
            handlers = obs_play()["handlers"]
            play = [{
                "hosts": "localhost", "gather_facts": False,
                "vars": {"obs_prefix": "site-obs", **flags},
                "tasks": [
                    services_fact(),
                    {"name": "every config changed", "ansible.builtin.command": "true", "changed_when": True,
                     "notify": [h["name"] for h in handlers]},
                ],
                "handlers": handlers,
            }]
            (d / "p.yml").write_text(yaml.safe_dump(play, sort_keys=False))
            log = d / "docker.log"
            env = dict(os.environ, PATH=f"{d / 'bin'}:{os.environ['PATH']}", DOCKER_LOG=str(log),
                       DOCKER_EXISTS=" ".join(f"site-obs-{c}" for c in exists),
                       ANSIBLE_LOCALHOST_WARNING="false", ANSIBLE_INVENTORY_UNPARSED_WARNING="false")
            r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(d / "p.yml"),
                                "-e", f"ansible_python_interpreter={shutil.which('python3')}"],
                               capture_output=True, text=True, env=env)
            calls = log.read_text().splitlines() if log.exists() else []
            return r, calls

    def test_a_site_without_prometheus_or_alertmanager_restarts_only_what_runs(self):
        # goatlite-render.py's LAN site: prometheus and alertmanager off, grafana on, exporters on.
        r, calls = self.run_handlers(["grafana", "blackbox"], prometheus_enabled=False, alertmanager_enabled=False)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:])
        self.assertEqual(sorted(calls), ["restart site-obs-blackbox", "restart site-obs-grafana"])

    def test_a_site_without_exporters_or_grafana_restarts_neither(self):
        r, calls = self.run_handlers(["prometheus", "alertmanager"], obs_exporters_enabled=False, grafana_enabled=False)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:])
        self.assertEqual(sorted(calls), ["restart site-obs-alertmanager", "restart site-obs-prometheus"])

    def test_every_service_on_restarts_all_four(self):
        r, calls = self.run_handlers(["prometheus", "alertmanager", "grafana", "blackbox"])
        self.assertEqual(r.returncode, 0, r.stdout[-3000:])
        self.assertEqual(len(calls), 4, calls)

    def test_a_running_service_whose_restart_fails_fails_the_play(self):
        r, calls = self.run_handlers(["alertmanager", "grafana", "blackbox"])
        self.assertNotEqual(r.returncode, 0, "prometheus is declared on and its restart failed")
        self.assertIn("No such container: site-obs-prometheus", r.stdout)


if __name__ == "__main__":
    unittest.main()
