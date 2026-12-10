#!/usr/bin/env python3
"""A copy or template task that writes or reads a secret never prints its content
in diff mode (ops/ci/check-secret-tasks-no-diff.py).

`ansible-playbook --diff` prints the before and after of every copy and template
task that changes a file. On a private key, a token or an .env file that is the
secret itself; `diff: false` on the task keeps the change reported and the
content out. The router leaf key's delivery is the case named here; the check
holds every other task to the same rule."""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "ops/ci/check-secret-tasks-no-diff.py"
spec = importlib.util.spec_from_file_location("check_secret_tasks_no_diff", CHECK)
chk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chk)


def tree(tasks):
    d = Path(tempfile.mkdtemp())
    (d / "ops/ansible/roles/r/tasks").mkdir(parents=True)
    (d / "ops/ansible/roles/r/tasks/main.yml").write_text(yaml.safe_dump(tasks))
    return d


class SecretTasksNoDiff(unittest.TestCase):
    def test_the_repository_passes(self):
        r = subprocess.run([sys.executable, str(CHECK), "--repo", str(ROOT)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_the_router_leaf_key_delivery_does_not_diff(self):
        tasks = yaml.load((ROOT / "ops/ansible/roles/goat-zenoh/tasks/main.yml").read_text(), Loader=chk.Loader)
        task = next(t for t in tasks if isinstance(t, dict) and t.get("name") == "Deliver the goatnet's router leaf key to host")
        self.assertIs(task.get("diff"), False)

    def test_a_key_without_diff_false_is_refused(self):
        d = tree([{"name": "k", "ansible.builtin.copy": {"src": "a", "dest": "/etc/x/router-key.pem"}}])
        r = subprocess.run([sys.executable, str(CHECK), "--repo", str(d)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("router-key.pem", r.stdout)

    def test_an_env_render_and_an_inline_secret_are_held_too(self):
        self.assertTrue(chk.findings(tree([{"name": "e", "ansible.builtin.template": {"src": "x.env.j2", "dest": "/opt/x/.env"}}])))
        self.assertTrue(chk.findings(tree([{"name": "i", "copy": {"dest": "/opt/x/y", "content": "{{ lookup('env', 'X_TOKEN') }}"}}])))

    def test_a_line_edit_of_an_env_file_is_held_too(self):
        # lineinfile, blockinfile and replace print the whole file before and after in diff mode.
        for mod in ("ansible.builtin.lineinfile", "ansible.builtin.blockinfile", "ansible.builtin.replace"):
            self.assertTrue(chk.findings(tree([{"name": "l", mod: {"path": "/opt/x/.env", "regexp": "^A="}}])), mod)

    def test_an_env_file_named_by_a_variable_is_held_too(self):
        self.assertTrue(chk.findings(tree([{"name": "v", "ansible.builtin.copy": {"src": "{{ app_env_file }}", "dest": "{{ app_env_file }}.bak", "remote_src": True}}])))
        self.assertTrue(chk.findings(tree([{"name": "w", "ansible.builtin.lineinfile": {"path": "{{ app_env_file }}", "line": "A=b"}}])))

    def test_the_postgres_spock_env_file_tasks_do_not_diff(self):
        tasks = yaml.load((ROOT / "ops/ansible/roles/postgres-spock-image/tasks/main.yml").read_text(), Loader=chk.Loader)
        move = next(t for t in tasks if isinstance(t, dict) and t.get("name") == "postgres-spock-image | move to the pin")
        named = {t["name"]: t for t in move["block"] + move["rescue"]}
        for name in ("postgres-spock-image | back up the env file",
                     "postgres-spock-image | set POSTGRES_SPOCK_IMAGE only",
                     "postgres-spock-image | restore the env file"):
            self.assertIs(named[name].get("diff"), False, name)

    def test_a_task_inside_a_block_is_found(self):
        self.assertTrue(chk.findings(tree([{"block": [{"name": "b", "ansible.builtin.copy": {"src": "a", "dest": "/x/svc.key"}}]}])))

    def test_certificates_and_public_keys_are_not_secrets(self):
        for dest in ("/etc/x/leaf.crt", "/etc/x/ca.pem", "/root/.ssh/authorized_keys", "/etc/x/id.pub"):
            self.assertFalse(chk.findings(tree([{"name": "c", "ansible.builtin.copy": {"src": "a", "dest": dest}}])), dest)

    def test_the_self_test_passes(self):
        r = subprocess.run([sys.executable, str(CHECK), "--self-test"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)


if __name__ == "__main__":
    unittest.main()
