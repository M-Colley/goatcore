#!/usr/bin/env python3
"""mgmt-host.yml's image pull retries a registry's network errors, and only those.

A record run failed at the management stack's `docker compose pull` when ghcr's
token endpoint timed out ("failed to fetch anonymous token ... timeout awaiting
response headers"); the same step passed in the runs before it. The pull now
tries again, a few times, on a network or registry-availability error, and
stops at the first try on any other error (an unknown manifest, a refused
login, a compose file it cannot read). The last error is docker compose's own,
which names the image.

Lifts the play's "Pull images" task into a one-task playbook beside a copy of
the play's files/pull-needed.py, and runs it with ansible-playbook against a
stand-in `docker` that answers from a script. The image is digest-pinned and not
on the host, so the helper pulls it.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAY = ROOT / "ops/ansible/mgmt-host.yml"
HELPER = ROOT / "ops/ansible/files/pull-needed.py"
IMAGE = "ghcr.io/usareur-af/signal-server@sha256:" + "0" * 64
# docker compose pull's own lines for J20's failure and for an image that does not exist.
TIMEOUT = (f'signal-server Error failed to resolve reference "{IMAGE}": failed to authorize: '
           'failed to fetch anonymous token: Get "https://ghcr.io/token?scope=repository": '
           'net/http: timeout awaiting response headers')
UNKNOWN = f'signal-server Error manifest unknown: {IMAGE}'

STUB = r'''#!/bin/sh
# The project's config names one image, which the host does not hold.
case "$*" in
  "compose config --format json") printf '{"services":{"signal-server":{"image":"%s"}}}\n' "$STUB_IMAGE"; exit 0 ;;
  "image inspect"*) exit 1 ;;
esac
# docker compose pull, answered by the next line of $STUB_PLAN: ok, or a message to fail with.
n=$(cat "$STUB_COUNT" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > "$STUB_COUNT"
line=$(sed -n "${n}p" "$STUB_PLAN"); [ -n "$line" ] || line=$(tail -n 1 "$STUB_PLAN")
[ "$line" = ok ] && { echo "signal-server Pulled"; exit 0; }
echo "$line" >&2; exit 18
'''


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


def deploy_play():
    plays = yaml.safe_load(PLAY.read_text())
    return next(p for p in plays if p.get("name") == "Deploy management-plane compose stack")


def tasks(items):
    for t in items or []:
        yield t
        for k in ("block", "rescue", "always"):
            yield from tasks(t.get(k))


def pull_task():
    return next(t for t in tasks(deploy_play()["tasks"]) if t.get("name") == "Pull images")


class ThePullTaskRetries(unittest.TestCase):
    def test_the_task_keeps_its_retry(self):
        t = pull_task()
        self.assertEqual(t["ansible.builtin.script"]["cmd"], "pull-needed.py compose")
        for k in ("register", "retries", "delay", "until", "failed_when"):
            self.assertIn(k, t)
        self.assertIn("mgmt_host_pull_network_errors", t["until"])
        self.assertIn("mgmt_host_pull_network_errors", deploy_play()["vars"])


class ThePullRuns(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "bin").mkdir()
        (self.tmp / "files").mkdir()
        shutil.copy(HELPER, self.tmp / "files" / "pull-needed.py")
        docker = self.tmp / "bin/docker"
        docker.write_text(STUB)
        docker.chmod(0o755)
        play = deploy_play()
        task = pull_task()
        retries = int(str(task["retries"]).split("default(")[1].split(")")[0])
        self.attempts = retries + 1
        pb = [{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars": {"compose_dir": str(self.tmp), "mgmt_host_pull_delay": 0,
                     "mgmt_host_pull_network_errors": play["vars"]["mgmt_host_pull_network_errors"]},
            "tasks": [task],
        }]
        (self.tmp / "pb.yml").write_text(yaml.safe_dump(pb))

    def run_with(self, *answers):
        (self.tmp / "plan").write_text("\n".join(answers) + "\n")
        count = self.tmp / "count"
        if count.exists():
            count.unlink()
        env = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}",
                   STUB_PLAN=str(self.tmp / "plan"), STUB_COUNT=str(count), STUB_IMAGE=IMAGE,
                   ANSIBLE_NOCOLOR="1", ANSIBLE_RETRY_FILES_ENABLED="0",
                   ANSIBLE_LOCALHOST_WARNING="0", ANSIBLE_INVENTORY_UNPARSED_WARNING="0")
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", str(self.tmp / "pb.yml")],
                           capture_output=True, text=True, env=env, timeout=300)
        return r, int(count.read_text())

    def test_a_token_endpoint_timeout_is_tried_again(self):
        r, calls = self.run_with(TIMEOUT, TIMEOUT, "ok")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(calls, 3)

    def test_an_unknown_manifest_is_not_tried_again(self):
        r, calls = self.run_with(UNKNOWN, "ok")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, 1)
        self.assertIn(IMAGE, r.stdout + r.stderr)

    def test_a_timeout_that_does_not_clear_ends_naming_the_image(self):
        r, calls = self.run_with(TIMEOUT)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, self.attempts)
        self.assertIn(IMAGE, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
