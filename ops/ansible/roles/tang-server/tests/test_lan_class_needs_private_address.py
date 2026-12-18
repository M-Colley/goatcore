"""tang-server's listen-address pre-flight: class `lan` accepts a private
address only.

The pre-flight accepts a wg-cp0 address (198.18.0.0/24, legacy 10.99.0.0/24)
in any class. With `tang_listen_address_class: lan` it also accepts a private
LAN address: 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 or 100.64.0.0/10.
Everything else fails in every class, `lan` included: a public address,
0.0.0.0 and a host name. A failure names the address.

The test takes the pre-flight task from the role's tasks/main.yml as it is,
runs it once per case inside a block on localhost (connection local, no
privilege, nothing installed), and records whether the task failed.

Skipped, saying so, when ansible-playbook is not on PATH, unless
GOAT_TEST_REQUIRE_ANSIBLE=1, as in CI, where that is a failure.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

TASKS = Path(__file__).resolve().parent.parent / "tasks" / "main.yml"
PREFLIGHT = "Pre-flight — assert listen address is wg-cp0-internal"

# (class, address, expected): "pass" or "fail"
CASES = [
    ("lan", "0.0.0.0", "fail"),
    ("lan", "203.0.113.10", "fail"),
    ("lan", "8.8.8.8", "fail"),
    ("lan", "tang.example.org", "fail"),
    ("lan", "172.32.0.1", "fail"),
    ("lan", "100.128.0.1", "fail"),
    ("lan", "192.168.1.300", "fail"),
    ("lan", "192.168.1.5", "pass"),
    ("lan", "10.20.30.40", "pass"),
    ("lan", "172.16.0.1", "pass"),
    ("lan", "172.31.255.254", "pass"),
    ("lan", "100.64.0.1", "pass"),
    ("lan", "100.127.255.254", "pass"),
    ("lan", "198.18.0.5", "pass"),
    ("wg-cp0", "198.18.0.5", "pass"),
    ("wg-cp0", "10.99.0.7", "pass"),
    ("wg-cp0", "192.168.1.5", "fail"),
    ("wg-cp0", "0.0.0.0", "fail"),
]


def preflight_task():
    tasks = yaml.safe_load(TASKS.read_text())
    found = [t for t in tasks if str(t.get("name", "")).startswith(PREFLIGHT)]
    if len(found) != 1:
        raise AssertionError(f"expected one task named {PREFLIGHT!r}... in {TASKS}, found {len(found)}")
    return found[0]


def run_cases():
    task = preflight_task()
    tasks = [{"ansible.builtin.set_fact": {"results": {}}}]
    for i, (cls, addr, _) in enumerate(CASES):
        tasks.append({
            "name": f"case {i}",
            "vars": {"tang_listen_address": addr, "tang_listen_address_class": cls},
            "block": [
                task,
                {"ansible.builtin.set_fact": {"results": "{{ results | combine({'%d': {'r': 'pass'}}) }}" % i}},
            ],
            "rescue": [
                {"ansible.builtin.set_fact": {
                    "results": "{{ results | combine({'%d': {'r': 'fail', 'msg': ansible_failed_result.msg | default('')}}) }}" % i,
                }},
            ],
        })
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "results.json"
        tasks.append({"ansible.builtin.copy": {"content": "{{ results | to_json }}", "dest": str(out)}})
        play = [{"hosts": "localhost", "connection": "local", "gather_facts": False, "tasks": tasks}]
        pb = Path(tmp) / "play.yml"
        pb.write_text(yaml.safe_dump(play, sort_keys=False, allow_unicode=True))
        env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(Path(tmp) / "a"), ANSIBLE_NOCOLOR="1",
                   ANSIBLE_RETRY_FILES_ENABLED="0")
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(pb)],
                           capture_output=True, text=True, env=env, timeout=600)
        if p.returncode != 0 or not out.exists():
            raise AssertionError(f"ansible-playbook rc={p.returncode}\n{p.stdout[-4000:]}\n{p.stderr[-2000:]}")
        return json.loads(out.read_text())


@unittest.skipIf(shutil.which("ansible-playbook") is None and os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") != "1",
                 "ansible-playbook is not on PATH")
class LanClassNeedsPrivateAddress(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = run_cases()

    def test_each_case(self):
        for i, (klass, addr, want) in enumerate(CASES):
            with self.subTest(klass=klass, address=addr):
                got = self.results[str(i)]
                self.assertEqual(got["r"], want, f"class {klass}, address {addr}: {got}")

    def test_a_failure_names_the_address(self):
        for i, (_, addr, want) in enumerate(CASES):
            if want == "fail":
                with self.subTest(address=addr):
                    self.assertIn(addr, self.results[str(i)]["msg"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
