"""The SPIRE agent runs with no Linux capabilities, as uid 0, and writes only to
directories root owns.

The agent shares the host's PID namespace (`pid: host`) to attest workloads. Its
docker attestor (SPIRE 1.11) reads a caller's /proc/<pid>/mountinfo and
/proc/<pid>/cgroup, which any uid may read, and asks the Docker API over the
root-owned socket; the Workload API's peer tracker opens /proc/<pid> and reads
/proc/<pid>/stat, also readable by any uid. None of that needs a capability. With
every capability dropped, uid 0 writes only where it owns, so the role makes the
agent's data directory and the Workload API socket directory root-owned; the
server's data directory stays owned by the server image's uid.

Checked, from the files alone:
  - in both compose files that run the agent (co-located and agent-only), the
    spire-agent service drops ALL capabilities, adds none, is not privileged and
    runs as uid 0 (`user: "0:0"`, whatever user the image names);
  - the agent image goatcore builds runs as uid 0;
  - the spire role creates the agent's data directory and the socket directory
    owned by root, on the co-located and the agent-only path, and the server's
    data directory owned by spire_container_uid;
  - on both paths the role also makes everything under the agent's data directory
    root-owned (recurse), so a state file an agent run as another uid wrote, mode
    0600, stays readable.

Run: python3 -m pytest tests/test_spire_agent_no_capabilities.py
"""
from pathlib import Path
import re
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = [ROOT / "ops/compose/mgmt-host/docker-compose.spire.yml",
           ROOT / "ops/compose/mgmt-host/docker-compose.spire-agent.yml"]
TASKS = ROOT / "ops/ansible/roles/spire/tasks"


def file_tasks(path, recursive=False):
    """(path, owner) for every ansible.builtin.file task in `path`, loops expanded;
    with `recursive`, only the tasks that set `recurse: true`."""
    out = []
    for t in yaml.safe_load(path.read_text()):
        f = t.get("ansible.builtin.file") if isinstance(t, dict) else None
        if not f or (recursive and f.get("recurse") is not True):
            continue
        loop = t.get("loop") or [None]
        for item in loop:
            def sub(v):
                if isinstance(item, dict):
                    for k, iv in item.items():
                        v = v.replace("{{ item.%s }}" % k, str(iv))
                elif item is not None:
                    v = v.replace("{{ item }}", str(item))
                return v
            out.append((sub(str(f["path"])), sub(str(f.get("owner", "")))))
    return out


class AgentCapabilities(unittest.TestCase):
    def test_the_agent_service_drops_every_capability(self):
        for path in COMPOSE:
            with self.subTest(compose=path.name):
                agent = yaml.safe_load(path.read_text())["services"]["spire-agent"]
                self.assertEqual(agent.get("cap_drop"), ["ALL"])
                self.assertNotIn("cap_add", agent)
                self.assertFalse(agent.get("privileged", False))
                self.assertEqual(agent.get("user"), "0:0")

    def test_the_agent_image_runs_as_uid_0(self):
        stages = re.split(r"^FROM ", (ROOT / "ops/spire-fips/Dockerfile").read_text(), flags=re.M)
        agent = [s for s in stages if s.startswith("runtime AS spire-agent")]
        self.assertEqual(len(agent), 1)
        self.assertEqual(re.findall(r"^USER (\S+)", agent[0], flags=re.M), ["0:0"])


class AgentDirectories(unittest.TestCase):
    def owners(self, tasks_file):
        return dict(file_tasks(TASKS / tasks_file))

    def test_both_paths_make_the_agents_data_root_owned_throughout(self):
        for tasks_file in ("main.yml", "agent-only.yml"):
            with self.subTest(tasks=tasks_file):
                self.assertEqual(file_tasks(TASKS / tasks_file, recursive=True),
                                 [("{{ spire_data_dir }}/agent", "root")])

    def test_the_co_located_path_gives_the_agent_root_owned_directories(self):
        o = self.owners("main.yml")
        self.assertEqual(o["{{ spire_data_dir }}/agent"], "root")
        self.assertEqual(o["{{ spire_socket_dir }}"], "root")
        self.assertEqual(o["{{ spire_data_dir }}/server"], "{{ spire_container_uid }}")

    def test_the_agent_only_path_gives_the_agent_root_owned_directories(self):
        o = self.owners("agent-only.yml")
        self.assertEqual(o["{{ spire_data_dir }}/agent"], "root")
        self.assertEqual(o["{{ spire_socket_dir }}"], "root")


if __name__ == "__main__":
    unittest.main()
