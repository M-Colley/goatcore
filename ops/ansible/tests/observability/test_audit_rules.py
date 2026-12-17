#!/usr/bin/env python3
"""A report-only run must leave the audit rule pending for normal activation."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


class AuditRules(unittest.TestCase):
    def test_report_then_normal_run(self):
        play = yaml.safe_load((Path(__file__).parents[2] / "obs.yml").read_text())[0]
        tasks = play["tasks"]
        start = next(i for i, t in enumerate(tasks) if t.get("register") == "audit_rule_before")
        end = next(i for i, t in enumerate(tasks) if t["name"] == "Let Prometheus read the audit rules")
        selected = tasks[start:end + 1]
        for task in selected:
            if "ansible.builtin.copy" in task:
                # The fixture runs as the invoking user on localhost.
                for field in ("owner", "group"):
                    task["ansible.builtin.copy"].pop(field, None)

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            src, dest = root / "source", root / "installed"
            rule = Path("prometheus/rules/audit-subscriber.yml")
            script = Path("dormancy-report/dormancy_report.py")
            for folder in (src, dest):
                (folder / rule.parent).mkdir(parents=True)
            (src / script.parent).mkdir()
            (src / script).write_text("report")
            (src / rule).write_text("new")
            (src / rule).chmod(0o600)
            (dest / rule).write_text("old")
            restart = root / "restart"
            fixture = [{
                "hosts": "localhost", "connection": "local", "gather_facts": False,
                "vars": {"compose_src_dir": str(src), "compose_dest_dir": str(dest)},
                "tasks": selected,
                "handlers": [{
                    "name": "Restart obs prometheus",
                    "ansible.builtin.copy": {"content": "restart", "dest": str(restart)},
                }],
            }]
            path = root / "play.yml"
            path.write_text(yaml.safe_dump(fixture))

            def run_play(*args):
                subprocess.run(
                    ["ansible-playbook", "-i", "localhost,", str(path), *args],
                    check=True, cwd=work, env={**os.environ, "ANSIBLE_BECOME": "false"},
                )

            for tag in ("dormancy-report", "tagged"):
                run_play("--tags", tag)
                self.assertEqual((dest / script).read_text(), "report")
                self.assertEqual((dest / rule).read_text(), "old")
                self.assertFalse(restart.exists())
                (dest / script).unlink()
            run_play()
            self.assertEqual((dest / rule).read_text(), "new")
            self.assertEqual((dest / rule).stat().st_mode & 0o777, 0o644)
            self.assertEqual((dest / rule.parent).stat().st_mode & 0o777, 0o755)
            self.assertEqual(restart.read_text(), "restart")
            restart.unlink()
            run_play()
            self.assertFalse(restart.exists())
            (src / rule).write_text("changed again")
            run_play("--tags", "all,dormancy-report")
            self.assertEqual((dest / rule).read_text(), "changed again")
            self.assertEqual(restart.read_text(), "restart")


if __name__ == "__main__":
    unittest.main()
