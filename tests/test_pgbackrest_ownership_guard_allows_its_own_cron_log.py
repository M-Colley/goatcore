"""The pgbackrest role installs scheduler entries that append to
<log dir>/cron.log as root, and then refuses a log directory holding a file
the database user does not own. Its own scheduler log is not such a file:
without the exception every run of the role after the first scheduled backup
stops."""
import pathlib
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/pgbackrest/tasks"


class Guard(unittest.TestCase):
    def argv(self, log_dir, uid):
        task = yaml.safe_load((TASKS / "repo-ownership.yml").read_text())[0]
        out = []
        for a in task["ansible.builtin.command"]["argv"]:
            a = a.replace("{{ pgbackrest_repo1_dir }}", log_dir).replace("{{ pgbackrest_spool_dir }}", log_dir)
            out.append(a.replace("{{ pgbackrest_log_dir }}", log_dir).replace("{{ pgbackrest_repo_owner_uid }}", str(uid)))
        return out

    def test_the_role_still_writes_its_scheduler_log_there(self):
        self.assertIn(">> /var/log/pgbackrest/cron.log", (TASKS / "main.yml").read_text())

    def test_only_the_scheduler_log_is_excepted(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("cron.log", "backup.info", "x-backup.log"):
                (pathlib.Path(d) / name).write_text("")
            # Every file here is ours, so ask for an owner nobody is: all are foreign.
            found = subprocess.run(self.argv(d, 4294967), capture_output=True, text=True, check=True).stdout.split()
        names = sorted(pathlib.Path(f).name for f in found if pathlib.Path(f).is_file() or True)
        self.assertNotIn("cron.log", names)
        self.assertIn("backup.info", names)
        self.assertIn("x-backup.log", names)


if __name__ == "__main__":
    unittest.main()
