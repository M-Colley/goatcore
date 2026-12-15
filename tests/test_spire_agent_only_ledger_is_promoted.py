"""An agent-only SPIRE node's rollback-ledger row is promoted, not left pending.

The spire role depends on rollback-ledger (roles/spire/meta/main.yml), which appends
the deploy's row as `pending` before the role runs. On the handler path the
`rollback-ledger promote` handler promotes it at the end of the play. On an
agent-only node (a network-jump machine) tasks/main.yml runs tasks/agent-only.yml
and then ends the host with `meta: end_host`, and Ansible runs no handler a host
notified before end_host, so the row stayed `pending` and goatbuilder diff read
the node's spire ledger as pending (acceptance row deploy-ledgers-match-main).

The spire role therefore promotes explicitly (rollback_promote_mode: explicit,
docs/design/universal-deploy-rollback.md): each deploy path ends with
`include_role: rollback-ledger, tasks_from: promote` for component spire and
ref spire_server_image, after its last check, so a path that fails earlier
leaves the row `pending`.

Checked:
  - Ansible: a handler notified before `meta: end_host` does not run (local
    ansible-playbook), which is why the handler path cannot serve this node;
  - tasks/main.yml ends an agent-only host right after including
    tasks/agent-only.yml;
  - the meta stanza declares explicit mode with the same component and ref;
  - the last tasks of tasks/agent-only.yml, and the last tasks of tasks/main.yml
    before its summary, are the promote includes for that component and ref and for
    the agent's own ledger, spire-agent with spire_agent_image
    (tests/test_spire_agent_ledger_is_the_one_goatbuilder_reads.py), each agent
    promotion right after the running agent's health check (tasks/agent-health.yml).

Run: python3 -m pytest tests/test_spire_agent_only_ledger_is_promoted.py
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/spire/tasks"


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class EndHostSkipsHandlers(unittest.TestCase):
    def run_play(self, flush):
        require_ansible_playbook(self)
        tasks = [{"name": "notify", "ansible.builtin.command": "true", "changed_when": True, "notify": "promote"}]
        if flush:
            tasks.append({"name": "flush", "ansible.builtin.meta": "flush_handlers"})
        tasks.append({"name": "end", "ansible.builtin.meta": "end_host"})
        play = [{"hosts": "localhost", "gather_facts": False, "tasks": tasks,
                 "handlers": [{"name": "promote", "ansible.builtin.debug": {"msg": "PROMOTED"}}]}]
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "p.yml").write_text(yaml.safe_dump(play))
            (d / "a.cfg").write_text("[defaults]\n")
            env = {k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_")}
            env.update({"ANSIBLE_CONFIG": str(d / "a.cfg"), "ANSIBLE_LOCAL_TEMP": str(d / "tmp"),
                        "ANSIBLE_HOME": str(d / "home"), "ANSIBLE_NOCOLOR": "1"})
            r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(d / "p.yml")],
                               capture_output=True, text=True, env=env, timeout=120, cwd=d)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return "PROMOTED" in r.stdout

    def test_a_handler_notified_before_end_host_runs_only_when_flushed(self):
        self.assertFalse(self.run_play(flush=False))
        self.assertTrue(self.run_play(flush=True))


def is_promote(task, component="spire", ref="{{ spire_server_image }}"):
    inc = task.get("ansible.builtin.include_role") or {}
    v = task.get("vars") or {}
    return (inc.get("name") == "rollback-ledger" and inc.get("tasks_from") == "promote"
            and v.get("rollback_component") == component and v.get("rollback_ref") == ref)


def is_agent_promote(task):
    return is_promote(task, "spire-agent", "{{ spire_agent_image }}")


class SpirePromotesExplicitly(unittest.TestCase):
    def test_main_ends_an_agent_only_host_right_after_the_agent_only_path(self):
        main = yaml.safe_load((TASKS / "main.yml").read_text())
        i = next(n for n, t in enumerate(main) if t.get("ansible.builtin.include_tasks") == "agent-only.yml")
        self.assertEqual(main[i + 1].get("ansible.builtin.meta"), "end_host", main[i + 1])

    def test_the_ledger_dependency_declares_explicit_promotion(self):
        meta = yaml.safe_load((ROOT / "ops/ansible/roles/spire/meta/main.yml").read_text())
        dep = next(d for d in meta["dependencies"] if isinstance(d, dict) and d.get("role") == "rollback-ledger")
        self.assertEqual(dep["vars"].get("rollback_promote_mode"), "explicit", dep)
        self.assertEqual(dep["vars"].get("rollback_component"), "spire", dep)
        self.assertEqual(dep["vars"].get("rollback_ref"), "{{ spire_server_image }}", dep)

    def test_the_agent_only_path_ends_by_promoting_its_row(self):
        tasks = yaml.safe_load((TASKS / "agent-only.yml").read_text())
        self.assertEqual(tasks[-3].get("ansible.builtin.import_tasks"), "agent-health.yml", tasks[-3])
        self.assertTrue(is_promote(tasks[-2]), tasks[-2])
        self.assertTrue(is_agent_promote(tasks[-1]), tasks[-1])

    def test_the_co_located_path_promotes_its_row_after_its_last_step(self):
        main = yaml.safe_load((TASKS / "main.yml").read_text())
        self.assertTrue(main[-1].get("name", "").endswith("| summary"), main[-1])
        self.assertTrue(is_promote(main[-4]), main[-4])
        self.assertEqual(main[-3].get("ansible.builtin.import_tasks"), "agent-health.yml", main[-3])
        self.assertTrue(is_agent_promote(main[-2]), main[-2])
        self.assertEqual(sum(is_promote(t) for t in main), 1)
        self.assertEqual(sum(is_agent_promote(t) for t in main), 1)


if __name__ == "__main__":
    unittest.main()
