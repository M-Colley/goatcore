#!/usr/bin/env python3
"""ops/ansible/roles/obs-host ends only when Prometheus has scraped every active target once.

The role can recreate Prometheus near its end (a mounted config whose inode drifted,
the compose handler). A fresh Prometheus reports each target "unknown" until its first
scrape, so a check straight after the role (join-node phase 15's
prometheus-scrape-targets-up) read two targets as not up on a stack that was fine a
scrape interval later. The role's last tasks run the handlers, then wait out the
"unknown" targets; these tests run that task file with ansible-playbook against a
loopback stand-in for Prometheus's targets API."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

import yaml

ROLE = Path(__file__).resolve().parents[1] / "ops/ansible/roles/obs-host"
TASKS = ROLE / "tasks/wait-first-scrape.yml"


def target(url, health):
    return {"scrapeUrl": url, "health": health, "labels": {"job": "fixture"}}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        answers = self.server.answers
        body = answers[min(self.server.calls, len(answers) - 1)]
        self.server.calls += 1
        if body == 503:
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b"Service Unavailable")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"status": "success", "data": {"activeTargets": body}}).encode())

    def log_message(self, *args):
        pass


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is needed")
class FirstScrapeWait(unittest.TestCase):
    def run_wait(self, answers):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.answers, server.calls = answers, 0
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                play = [{"hosts": "localhost", "connection": "local", "gather_facts": False,
                         "vars": {"obs_first_scrape_url": "http://127.0.0.1:%d" % server.server_port,
                                  "obs_first_scrape_retries": 3, "obs_first_scrape_delay": 1},
                         "tasks": [{"ansible.builtin.import_tasks": str(TASKS)}]}]
                (root / "play.yml").write_text(yaml.safe_dump(play))
                env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(root / "local"),
                           ANSIBLE_REMOTE_TEMP=str(root / "remote"), ANSIBLE_NOCOLOR="1")
                p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(root / "play.yml")],
                                   env=env, text=True, capture_output=True, timeout=60)
                return p, server.calls
        finally:
            server.shutdown()
            server.server_close()
            worker.join()

    def test_it_waits_out_the_targets_a_fresh_prometheus_has_not_scraped(self):
        fresh = [target("http://alertmanager:9093/metrics", "unknown"), target("http://localhost:9090/metrics", "up")]
        scraped = [target("http://alertmanager:9093/metrics", "up"), target("http://localhost:9090/metrics", "up")]
        p, calls = self.run_wait([fresh, scraped])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertGreaterEqual(calls, 2, "it asked again after the first answer held an unscraped target")

    def test_a_prometheus_that_has_not_loaded_its_targets_yet_is_waited_for(self):
        # Seen on a VM: the role recreated Prometheus and the wait read its first
        # answer, an empty target list, as nothing left to scrape; the next check found
        # three targets unscraped. Neither an empty list nor a 503 ends the wait.
        scraped = [target("http://localhost:9090/metrics", "up")]
        p, calls = self.run_wait([503, [], scraped])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertGreaterEqual(calls, 3)

    def test_a_prometheus_that_never_lists_a_target_fails_the_run(self):
        p, _ = self.run_wait([[]])
        self.assertNotEqual(p.returncode, 0, p.stdout)
        self.assertIn("answered no target", p.stdout)

    def test_a_down_target_is_the_gates_to_judge_not_the_waits(self):
        p, calls = self.run_wait([[target("http://198.51.100.7:9100/metrics", "down")]])
        self.assertEqual((p.returncode, calls), (0, 1), p.stdout + p.stderr)

    def test_a_target_never_scraped_fails_the_run_by_name(self):
        p, _ = self.run_wait([[target("http://198.51.100.8:9100/metrics", "unknown"),
                              target("http://localhost:9090/metrics", "up")]])
        self.assertNotEqual(p.returncode, 0, p.stdout)
        self.assertIn("has not scraped http://198.51.100.8:9100/metrics", p.stdout)
        self.assertNotIn("localhost:9090/metrics after", p.stdout)


class RoleOrder(unittest.TestCase):
    def test_the_wait_is_last_after_the_handlers_and_the_late_recreate(self):
        tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        names = [t.get("name", "") for t in tasks]
        self.assertEqual(tasks[-3].get("ansible.builtin.meta"), "flush_handlers")
        self.assertEqual(tasks[-2].get("ansible.builtin.import_tasks"), "wait-first-scrape.yml")
        # The ledger row is promoted only after the wait (rollback_promote_mode: explicit).
        self.assertEqual(tasks[-1].get("ansible.builtin.include_role", {}).get("tasks_from"), "promote")
        self.assertLess(names.index("obs-host | recreate containers whose mounted config drifted"), len(tasks) - 3)
        defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
        self.assertGreater(defaults["obs_first_scrape_retries"] * defaults["obs_first_scrape_delay"], 15,
                           "the bound outlasts one 15 s scrape interval")


if __name__ == "__main__":
    unittest.main()
