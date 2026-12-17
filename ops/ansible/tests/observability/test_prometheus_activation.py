#!/usr/bin/env python3
"""Prometheus runs the configuration and rules the deploys staged.

Each case drives the real tasks from the playbooks on localhost with a stand-in
`docker` on PATH that records restarts and reports a container start time.
"""
import http.server
import json
import os
import re
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest

import yaml

ANSIBLE = Path(__file__).resolve().parents[2]
STALE = ANSIBLE / "files" / "prometheus-rules-stale.sh"

FAKE_DOCKER = """#!/bin/sh
# inspect: print <dir>/<name>.started, or fail as docker does for no container.
# restart: record the name and start the container now.
d="$FAKE_DOCKER_DIR"
cmd=$1; shift
case "$cmd" in
  inspect) for name; do :; done; [ -f "$d/$name.started" ] || exit 1; cat "$d/$name.started" ;;
  restart) echo "$1" >> "$d/restarts"; date -u +%Y-%m-%dT%H:%M:%S.%NZ > "$d/$1.started" ;;
  *) exit 1 ;;
esac
"""


def iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000000000Z", time.gmtime(epoch))


class Harness:
    def __init__(self, root):
        self.root = root
        self.docker = root / "docker-state"
        self.docker.mkdir()
        bin_dir = root / "bin"
        bin_dir.mkdir()
        (bin_dir / "docker").write_text(FAKE_DOCKER)
        (bin_dir / "docker").chmod(0o755)
        self.env = {**os.environ, "ANSIBLE_BECOME": "false", "FAKE_DOCKER_DIR": str(self.docker),
                    "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    def started(self, name, epoch):
        (self.docker / f"{name}.started").write_text(iso(epoch))

    def restarts(self):
        f = self.docker / "restarts"
        return f.read_text().split() if f.exists() else []

    def clear(self):
        (self.docker / "restarts").unlink(missing_ok=True)

    def play(self, plays, *args, check=True):
        path = self.root / "play.yml"
        path.write_text(yaml.safe_dump(plays))
        return subprocess.run(["ansible-playbook", "-i", "localhost,", str(path), *args],
                              check=check, cwd=self.root, env=self.env,
                              capture_output=not check, text=True)


def scripted(tasks):
    """Point the tasks' script path at the repository file."""
    for task in tasks:
        script = task.get("ansible.builtin.script")
        if script:
            script["cmd"] = re.sub(r"\{\{ \((?:role_path|playbook_dir) ~ '[^']*/prometheus-rules-stale\.sh'\) \| quote \}\}",
                                   str(STALE), script["cmd"])
            assert str(STALE) in script["cmd"], script["cmd"]
    return tasks


def between(tasks, first, last):
    names = [t.get("name", "") for t in tasks]
    return tasks[names.index(first):names.index(last)]


class StaleScript(unittest.TestCase):
    def run_script(self, h, *args):
        return subprocess.run(["bash", str(STALE), *args], env=h.env, check=True,
                              capture_output=True, text=True).stdout

    def test_running_state_against_files(self):
        with tempfile.TemporaryDirectory() as work:
            h = Harness(Path(work))
            rules = h.root / "rules"
            rules.mkdir()
            (rules / "a.yml").write_text("a")
            (rules / "notes.txt").write_text("not a rule")
            self.assertEqual(self.run_script(h, "prom", str(rules)), "", "no container: nothing to restart")
            h.started("prom", time.time() - 3600)
            self.assertIn("STALE prom", self.run_script(h, "prom", str(rules)))
            h.started("prom", time.time() + 60)
            self.assertEqual(self.run_script(h, "prom", str(rules), str(rules / "a.yml")), "")
            os.utime(rules / "notes.txt", (time.time() + 600, time.time() + 600))
            self.assertEqual(self.run_script(h, "prom", str(rules)), "", "only *.yml counts")


class GoatObsAuditRules(unittest.TestCase):
    """obs.yml: a rerun after an interrupted restart still activates the rules."""

    def test_rerun_after_interrupted_restart(self):
        play = yaml.safe_load((ANSIBLE / "obs.yml").read_text())[0]
        tasks = between(play["tasks"], "Record the installed audit rules before the tree sync",
                        "Prepare public storage trust directory for observability")
        for task in tasks:
            for field in ("owner", "group"):
                task.get("ansible.builtin.copy", {}).pop(field, None)
        tasks = scripted(tasks)
        handler = next(x for x in play["handlers"] if x["name"] == "Restart obs prometheus")
        with tempfile.TemporaryDirectory() as work:
            h = Harness(Path(work))
            src, dest = h.root / "source", h.root / "installed"
            rule = Path("prometheus/rules/audit-subscriber.yml")
            for folder in (src, dest):
                (folder / rule.parent).mkdir(parents=True)
            # The interrupted run copied the new rules; Prometheus started before that.
            (src / rule).write_text("new")
            (dest / rule).write_text("new")
            h.started("t-obs-prometheus", time.time() - 3600)
            plays = [{"hosts": "localhost", "connection": "local", "gather_facts": False,
                      "vars": {"compose_src_dir": str(src), "compose_dest_dir": str(dest),
                               "obs_prefix": "t-obs", "_obs_services": ["prometheus"]},
                      "tasks": tasks, "handlers": [handler]}]
            h.play(plays)
            self.assertEqual(h.restarts(), ["t-obs-prometheus"])
            h.clear()
            h.play(plays)
            self.assertEqual(h.restarts(), [], "a converged host is not restarted again")
            (h.docker / "t-obs-prometheus.started").unlink()
            h.play(plays)
            self.assertEqual(h.restarts(), [], "no container yet: compose up creates it")


class ManagementPrometheus(unittest.TestCase):
    """roles/observability: the same reconcile, and the declared service set."""

    def setUp(self):
        role = ANSIBLE / "roles" / "observability"
        tasks = yaml.safe_load((role / "tasks" / "main.yml").read_text())
        self.tasks = scripted(between(tasks, "Copy rule files",
                                      "Refuse a node-exporter textfile directory the shell would not read as data"))
        self.handlers = yaml.safe_load((role / "handlers" / "main.yml").read_text())
        self.work = tempfile.TemporaryDirectory()
        self.h = Harness(Path(self.work.name))
        self.src = self.h.root / "source"
        self.src.mkdir()
        for name in ("site.yml", "alertmanager-health.yml", "spock-ceiling.yml"):
            (self.src / name).write_text(name)
        for task in self.tasks:
            copy = task.get("ansible.builtin.copy")
            if copy:
                copy["src"] = str(self.src / "site.yml") if copy["src"].endswith("/") else str(self.src / Path(copy["src"]).name)
                copy["dest"] = copy["dest"] if not copy["dest"].endswith("/") else copy["dest"] + "site.yml"
        self.compose = self.h.root / "mgmt"
        (self.compose / "monitoring" / "rules").mkdir(parents=True)
        (self.compose / "monitoring" / "prometheus.yml").write_text("config")

    def tearDown(self):
        self.work.cleanup()

    def plays(self, **extra):
        return [{"hosts": "localhost", "connection": "local", "gather_facts": False,
                 "vars": {"compose_dir": str(self.compose), **extra},
                 "tasks": self.tasks, "handlers": self.handlers}]

    def test_rerun_after_interrupted_restart(self):
        self.h.play(self.plays())  # this run stages the files and restarts
        # Interrupted before the handler: the files are new, the container is not.
        self.h.clear()
        self.h.started("prometheus", time.time() - 3600)
        self.h.play(self.plays())
        self.assertEqual(self.h.restarts(), ["prometheus"])
        self.h.clear()
        self.h.play(self.plays())
        self.assertEqual(self.h.restarts(), [])

    def test_a_site_without_prometheus_restarts_none(self):
        self.h.started("prometheus", time.time() - 3600)
        self.h.play(self.plays(prometheus_enabled=False))
        self.assertEqual(self.h.restarts(), [], "a leftover Prometheus is not restarted")
        (self.src / "site.yml").write_text("changed")
        self.h.play(self.plays(prometheus_enabled=False))
        self.assertEqual(self.h.restarts(), [])


class Targets(http.server.BaseHTTPRequestHandler):
    body = b"{}"

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(type(self).body)

    def log_message(self, *args):
        pass


class SiteBootstrapSmoke(unittest.TestCase):
    """site-bootstrap: the local MinIO target is judged where MinIO is deployed."""

    def setUp(self):
        plays = yaml.safe_load((ANSIBLE / "site-bootstrap.yml").read_text())
        smoke = next(p for p in plays if p["name"] == "site-bootstrap: smoke test")
        names = [t.get("name", "") for t in smoke["tasks"]]
        first = names.index("Check whether legacy on-mgmt-host prometheus.yml is present")
        last = names.index("All Prometheus scrape targets must be healthy (legacy on-mgmt-host obs only)")
        self.tasks = smoke["tasks"][first:last + 1]
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Targets)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        port = self.server.server_address[1]
        self.work = tempfile.TemporaryDirectory()
        self.h = Harness(Path(self.work.name))
        self.prom_yml = self.h.root / "prometheus.yml"
        self.prom_yml.write_text("config")
        self.minio = self.h.root / "minio"
        self.minio.mkdir()
        for task in self.tasks:
            if "ansible.builtin.uri" in task:
                task["ansible.builtin.uri"]["url"] = f"http://127.0.0.1:{port}/api/v1/targets?state=any"
                task["retries"], task["delay"] = 1, 0
            stat = task.get("ansible.builtin.stat")
            if stat and stat["path"] == "/opt/mgmt-host/monitoring/prometheus.yml":
                stat["path"] = str(self.prom_yml)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.work.cleanup()

    def smoke(self, targets, **extra):
        Targets.body = json.dumps({"data": {"activeTargets": targets}}).encode()
        plays = [{"hosts": "localhost", "connection": "local", "gather_facts": False,
                  "vars": {"has_mgmt_api": True, "minio_compose_dir": str(self.minio), **extra},
                  "tasks": self.tasks}]
        return self.h.play(plays, check=False).returncode

    def test_minio_target_before_and_after_minio_is_deployed(self):
        up = {"scrapePool": "prometheus", "health": "up"}
        bucket_down = {"scrapePool": "minio-bucket", "health": "down"}
        self.assertEqual(self.smoke([up, bucket_down]), 0, "MinIO not deployed yet: its target waits")
        self.assertNotEqual(self.smoke([up, {"scrapePool": "alertmanager", "health": "down"}]), 0)
        self.assertNotEqual(self.smoke([up, bucket_down], minio_tls_enabled=True), 0,
                            "the storage service name is always judged")
        (self.minio / "docker-compose.yml").write_text("services: {}")
        self.assertNotEqual(self.smoke([up, bucket_down]), 0, "MinIO deployed: its target must be up")
        self.assertEqual(self.smoke([up, {"scrapePool": "minio-bucket", "health": "up"}]), 0)


if __name__ == "__main__":
    unittest.main()
