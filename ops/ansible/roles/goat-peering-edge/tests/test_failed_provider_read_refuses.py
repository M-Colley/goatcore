"""goat-peering-edge's FIPS provider check refuses when the provider read fails.

With peering_edge_fips_required true and no waiver recorded, the play must
confirm that AES_GCM_16 comes from [openssl] in `swanctl --list-algs`. A read
that exits nonzero confirms nothing, so it refuses, and the message says the
read failed. A read that reports [openssl] passes; one that reports another
plugin, or nothing, refuses as before. A waiver, or fips_required false, lets
every case pass. Where the refusal applies, the role starts strongSwan before
the read, which asks the running daemon, so a stopped one does not refuse
every run.

The test takes the two tasks from the role's tasks/main.yml as they are (the
read and the refusal) and runs them on localhost (connection local, no
privilege) once per case, with a stand-in swanctl first on PATH that prints
the case's output and exits with its code.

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
READ = "peering-edge | read which plugin actually provides the suite"
START = "peering-edge | start strongSwan so the provider read has a daemon to ask"
REFUSE = "peering-edge | refuse a FIPS claim the crypto does not support"

OPENSSL = "encryption:\n  AES_GCM_16[openssl]\n  AES_CBC[openssl]\n"
AESNI = "encryption:\n  AES_GCM_16[aesni]\n  AES_CBC[aesni]\n"

# name: (list-algs stdout, exit code, fips_required, waiver, expected)
CASES = {
    "read fails": ("", 1, True, "", "fail"),
    "read fails after printing openssl": (OPENSSL, 1, True, "", "fail"),
    "openssl": (OPENSSL, 0, True, "", "pass"),
    "aesni": (AESNI, 0, True, "", "fail"),
    "empty read": ("", 0, True, "", "fail"),
    "read fails, waived": ("", 1, True, "lab link, recorded", "pass"),
    "read fails, not required": ("", 1, False, "", "pass"),
}


def task(name):
    found = [t for t in yaml.safe_load(TASKS.read_text()) if t.get("name") == name]
    if len(found) != 1:
        raise AssertionError(f"expected one task named {name!r} in {TASKS}, found {len(found)}")
    return found[0]


def run_cases():
    read, refuse = task(READ), task(REFUSE)
    with tempfile.TemporaryDirectory() as tmp:
        tasks = [{"ansible.builtin.set_fact": {"results": {}}}]
        for i, (name, (out, rc, required, waiver, _)) in enumerate(CASES.items()):
            b = Path(tmp) / f"bin{i}"
            b.mkdir()
            (b / "out").write_text(out)
            sw = b / "swanctl"
            sw.write_text(f'#!/bin/sh\n[ "$1" = --list-algs ] || exit 64\ncat "{b}/out"\n'
                          f'[ {rc} -eq 0 ] || echo "stand-in list-algs failure" >&2\nexit {rc}\n')
            sw.chmod(0o755)
            tasks.append({
                "name": f"case {i}: {name}",
                "vars": {"peering_edge_fips_required": required, "peering_edge_fips_waived_reason": waiver},
                "environment": {"PATH": f"{b}:{os.environ.get('PATH', '/usr/bin:/bin')}"},
                "block": [
                    read,
                    refuse,
                    {"ansible.builtin.set_fact": {"results": "{{ results | combine({'%d': {'r': 'pass'}}) }}" % i}},
                ],
                "rescue": [
                    {"ansible.builtin.set_fact": {
                        "results": "{{ results | combine({'%d': {'r': 'fail', 'msg': ansible_failed_result.msg | default(''), 'task': ansible_failed_task.name | default('')}}) }}" % i,
                    }},
                ],
            })
        res = Path(tmp) / "results.json"
        tasks.append({"ansible.builtin.copy": {"content": "{{ results | to_json }}", "dest": str(res)}})
        pb = Path(tmp) / "play.yml"
        pb.write_text(yaml.safe_dump([{"hosts": "localhost", "connection": "local", "gather_facts": False,
                                       "tasks": tasks}], sort_keys=False))
        env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(Path(tmp) / "a"), ANSIBLE_NOCOLOR="1",
                   ANSIBLE_RETRY_FILES_ENABLED="0")
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(pb)],
                           capture_output=True, text=True, env=env, timeout=600)
        if p.returncode != 0 or not res.exists():
            raise AssertionError(f"ansible-playbook rc={p.returncode}\n{p.stdout[-4000:]}\n{p.stderr[-2000:]}")
        return json.loads(res.read_text())


class DaemonStartsBeforeTheRead(unittest.TestCase):
    def test_order(self):
        start = task(START)
        self.assertEqual(start["ansible.builtin.systemd"]["state"], "started")
        self.assertEqual(start["ansible.builtin.systemd"]["name"], "{{ peering_edge_service }}")
        # Started exactly where the refusal applies: its first two conditions.
        self.assertEqual(start["when"], task(REFUSE)["when"][:2])
        names = [t.get("name") for t in yaml.safe_load(TASKS.read_text())]
        self.assertLess(names.index(START), names.index(READ))


@unittest.skipIf(shutil.which("ansible-playbook") is None and os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") != "1",
                 "ansible-playbook is not on PATH")
class FailedProviderReadRefuses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = run_cases()

    def test_each_case(self):
        for i, (name, (*_, want)) in enumerate(CASES.items()):
            with self.subTest(case=name):
                got = self.results[str(i)]
                self.assertEqual(got["r"], want, f"{name}: {got}")
                if want == "fail":
                    self.assertEqual(got["task"], REFUSE, f"{name}: refused by the wrong task: {got}")

    def test_a_failed_read_says_so(self):
        for i, name in enumerate(CASES):
            if name.startswith("read fails") and CASES[name][-1] == "fail":
                with self.subTest(case=name):
                    msg = self.results[str(i)]["msg"]
                    self.assertIn("provider read failed", msg)
                    self.assertIn("stand-in list-algs failure", msg)


if __name__ == "__main__":
    unittest.main(verbosity=2)
