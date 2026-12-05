"""roles/ory/files/ory-site-is-hub.sh and roles/ory/tasks/hub-only.yml: the
hub-only gate of the class 5 Ory writes (island-mode-write-inventory.md K7,
K8, K13, K15).

- Each answer of the site's record gives the catalog's exit code and code:
  0 at the hub or at one site, 2 with GB-562, GB-563 or GB-564 otherwise.
- The record is read only from the site's own Ory Postgres, postgres-a:
  ORY_PG_CONTAINER and ory_spock_postgres_container change nothing.
- The read runs with become, even in a play that sets become: false, and
  every at-hub play reaches it.

The docker the reader calls is tests/hub-record/docker, a stand-in that
answers as the site HUB_RECORD names and logs the container asked for. The
measurement against real sites is the partition harness's
kratos-c5-tools-off-hub-refused and hydra-c5-clients-off-hub-refused.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ANSIBLE = Path(__file__).resolve().parents[2]
READER = ANSIBLE / "roles/ory/files/ory-site-is-hub.sh"
GATE = ANSIBLE / "roles/ory/tasks/hub-only.yml"
STANDIN = Path(__file__).resolve().parent
AT_HUB_PLAYS = ["grafana-oidc-client-at-hub.yml", "dashboard-oidc-client-at-hub.yml",
                "site-oidc-client-at-hub.yml", "trust-sandbox-oidc-client.yml", "external-service.yml"]


def env(mode, log, **extra):
    return dict(os.environ, PATH=f"{STANDIN}{os.pathsep}{os.environ['PATH']}",
                HUB_RECORD=mode, HUB_RECORD_LOG=str(log), **extra)


class Reader(unittest.TestCase):
    def run_reader(self, mode, **extra):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "calls"
            p = subprocess.run(["bash", str(READER), "a-tool"], capture_output=True, text=True,
                               env=env(mode, log, **extra))
            containers = set(log.read_text().split()) if log.exists() else set()
        return p.returncode, p.stderr, containers

    def test_each_answer_gives_the_catalogs_code_and_exit(self):
        for mode, rc, code in [("hub", 0, None), ("one-site", 0, None), ("other", 2, "GB-562"),
                               ("nohub", 2, "GB-563"), ("down", 2, "GB-564")]:
            with self.subTest(mode=mode):
                got, err, _ = self.run_reader(mode)
                self.assertEqual(got, rc, err)
                if code:
                    self.assertTrue(err.startswith(f"{code}: a-tool refused: "), err)

    def test_a_caller_named_container_is_not_read(self):
        _, _, plain = self.run_reader("hub")
        rc, err, named = self.run_reader("other", ORY_PG_CONTAINER="some-hub-postgres")
        self.assertEqual(plain, {"postgres-a"})
        self.assertEqual(named, {"postgres-a"})
        self.assertEqual(rc, 2, err)


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class Gate(unittest.TestCase):
    def run_gate(self, mode, extra_vars, play_become=False):
        with tempfile.TemporaryDirectory() as tmp:
            log, sudo = Path(tmp) / "calls", Path(tmp) / "sudo-calls"
            become = Path(tmp) / "fake-sudo"
            # Ansible's sudo line ends in `/bin/sh -c '<command>'`: record it, run the rest.
            become.write_text("#!/usr/bin/env bash\necho sudo >> " + str(sudo) +
                              "\nwhile [[ $# -gt 0 && $1 != /bin/sh ]]; do shift; done\nexec \"$@\"\n")
            become.chmod(0o755)
            play = Path(tmp) / "play.yml"
            play.write_text(yaml.safe_dump([{"hosts": "localhost", "gather_facts": False, "connection": "local",
                                             "become": play_become,
                                             "tasks": [{"ansible.builtin.include_tasks": str(GATE),
                                                        "vars": {"ory_hub_only_tool": "a-tool"}}]}]))
            p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play),
                                "-e", f"ansible_become_exe={become}", *extra_vars],
                               capture_output=True, text=True, env=env(mode, log, ANSIBLE_NOCOLOR="1"))
            containers = set(log.read_text().split()) if log.exists() else set()
            became = sudo.exists()
        return p.returncode, p.stdout + p.stderr, containers, became

    def test_the_hub_passes_and_another_site_is_refused(self):
        rc, out, _, _ = self.run_gate("hub", [])
        self.assertEqual(rc, 0, out)
        rc, out, _, _ = self.run_gate("other", [])
        self.assertNotEqual(rc, 0, out)
        self.assertIn("GB-562: a-tool refused", out)

    def test_ory_spock_postgres_container_changes_nothing(self):
        rc, out, containers, _ = self.run_gate("other", ["-e", "ory_spock_postgres_container=some-hub-postgres"])
        self.assertEqual(containers, {"postgres-a"}, out)
        self.assertIn("GB-562", out)

    def test_the_read_runs_with_become_in_a_play_without_it(self):
        rc, out, _, became = self.run_gate("hub", [], play_become=False)
        self.assertEqual(rc, 0, out)
        self.assertTrue(became, out)


class AtHubPlays(unittest.TestCase):
    def test_the_read_task_declares_become(self):
        read = yaml.safe_load(GATE.read_text())[0]
        self.assertIs(read.get("become"), True)

    def test_every_at_hub_play_reaches_the_gate_and_none_turns_become_off(self):
        roles = ANSIBLE / "roles"
        for name in AT_HUB_PLAYS:
            with self.subTest(play=name):
                text = (ANSIBLE / name).read_text()
                files = [text]
                for play in yaml.safe_load(text):
                    for role in play.get("roles", []) or []:
                        rname = role if isinstance(role, str) else role.get("role") or role.get("name")
                        files.append((roles / rname / "tasks/main.yml").read_text())
                    for task in play.get("tasks", []) or []:
                        inc = task.get("ansible.builtin.include_role") or task.get("ansible.builtin.import_role")
                        if inc:
                            tf = inc.get("tasks_from", "main.yml")
                            files.append((roles / inc["name"] / "tasks" / tf).read_text())
                joined = "\n".join(files)
                self.assertIn("ory/tasks/hub-only.yml", joined)
                self.assertNotIn("ansible_become: false", joined.lower())
                self.assertNotIn("ansible_become: no", joined.lower())


if __name__ == "__main__":
    unittest.main()
