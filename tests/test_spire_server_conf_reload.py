"""spire-server restarts only when its server.conf really changed since it last loaded
it, and a deploy that changes nothing restarts nothing.

server.conf is bind-mounted, so `docker compose up` does not notice it changed; the
role keeps the checksum of the file the running server loaded beside it. With no
checksum kept yet (every server before this change), a run that leaves the file as
it was writes the checksum and does not restart; a run that changed the file
restarts. With a checksum kept, the server restarts when the file differs from it,
which also catches a run that rendered a new file and failed before restarting.
Check mode restarts and writes nothing.

Each case runs the role's tasks/server-conf-reload.yml and server-conf-loaded.yml
on localhost with ansible-playbook, with a stand-in docker that records each
restart, and `spire_server_conf` (the render's result) set as the case needs.

Checked:
  - no checksum kept, file unchanged by the run: no restart, checksum written;
  - no checksum kept, file changed by the run: restart, checksum written;
  - checksum kept and equal: no restart;
  - checksum kept and different (an earlier run's file never loaded): restart;
  - check mode: no restart, nothing written.

Run: python3 -m pytest tests/test_spire_server_conf_reload.py
"""
import getpass
import grp
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "ops/ansible/roles/spire/tasks"


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class ServerConfReload(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "bin").mkdir()
        docker = self.tmp / "bin/docker"
        docker.write_text("#!/bin/sh\necho \"$@\" >> \"$FAKE_LOG\"\n")
        docker.chmod(0o755)
        (self.tmp / "server.conf").write_text('server {\n    trust_domain = "zagros.zagros.lan"\n}\n')
        self.sha = hashlib.sha1((self.tmp / "server.conf").read_bytes()).hexdigest()

    def run_with(self, changed, marker=None, check=False):
        m = self.tmp / ".server.conf.loaded"
        if marker is None:
            m.unlink(missing_ok=True)
        else:
            m.write_text(marker + "\n")
        log = self.tmp / "docker.log"
        log.write_text("")
        play = self.tmp / "play.yml"
        play.write_text(textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars:
                spire_config_dir: {self.tmp}
                spire_overlay_owner: {getpass.getuser()}
                spire_overlay_group: {grp.getgrgid(os.getgid()).gr_name}
                spire_server_conf: {json.dumps({"changed": changed})}
              tasks:
                - ansible.builtin.import_tasks: {TASKS / 'server-conf-reload.yml'}
                - ansible.builtin.import_tasks: {TASKS / 'server-conf-loaded.yml'}
            """))
        args = ["ansible-playbook", "-i", "localhost,", str(play)] + (["--check"] if check else [])
        env = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1", FAKE_LOG=str(log))
        r = subprocess.run(args, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        restarted = "restart spire-server" in log.read_text()
        return restarted, (m.read_text().strip() if m.exists() else None)

    def test_no_checksum_kept_and_nothing_changed_writes_it_without_a_restart(self):
        self.assertEqual(self.run_with(changed=False), (False, self.sha))

    def test_no_checksum_kept_and_the_file_changed_restarts(self):
        self.assertEqual(self.run_with(changed=True), (True, self.sha))

    def test_a_kept_checksum_that_matches_restarts_nothing(self):
        self.assertEqual(self.run_with(changed=False, marker=self.sha), (False, self.sha))

    def test_a_kept_checksum_that_differs_restarts(self):
        self.assertEqual(self.run_with(changed=False, marker="0" * 40), (True, self.sha))

    def test_check_mode_restarts_and_writes_nothing(self):
        self.assertEqual(self.run_with(changed=True, check=True), (False, None))


if __name__ == "__main__":
    unittest.main()
