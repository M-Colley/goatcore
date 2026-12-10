"""Image pulls skip an image the host already holds by digest.

`ops/ansible/files/pull-needed.py` asks the registry only about the images a
host does not hold by digest: a digest-pinned image that is present is used as
it is, a tag or an absent digest is pulled as before. The stand-in `docker` on
PATH serves a compose project's config, answers `image inspect` from a list of
present images, and records every pull.

The deploy steps that pull run it, each through `ansible.builtin.script` from
the play's or role's own path; the last cases check every one of them does,
and run one such task under Ansible.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'ops/ansible/files/pull-needed.py'
D1 = 'sha256:' + '1' * 64
D2 = 'sha256:' + '2' * 64
PINNED_A = f'ghcr.io/usareur-af/a@{D1}'
PINNED_B = f'ghcr.io/usareur-af/b:1.0@{D2}'
TAGGED = 'ghcr.io/spiffe/spiffe-helper:0.10.1'
# How a role names the helper: one argument (ops/ci/check-ansible-paths-one-argument.py).
ROLE_HELPER = "{{ (role_path ~ '/../../files/pull-needed.py') | quote }}"

STANDIN = r'''#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE_LOG"
if [ "$1" = compose ]; then
  shift
  files=""
  while [ "$1" = -f ]; do files="$files -f $2"; shift 2; done
  case "$1" in
    config) cat "$FAKE_CONFIG"; exit 0 ;;
    pull) echo "compose pulled"; exit "${FAKE_PULL_RC:-0}" ;;
  esac
  exit 9
fi
case "$1 $2" in
  "image inspect") grep -qxF -- "${!#}" "$FAKE_PRESENT"; exit $? ;;
esac
if [ "$1" = pull ]; then echo "Downloaded newer image for $2"; exit "${FAKE_PULL_RC:-0}"; fi
exit 9
'''

# Each deploy step that pulls, by file and task name. Every one runs the helper.
SITES = [
    ('ops/ansible/mgmt-host.yml', 'Pull images', 'compose'),
    ('ops/ansible/site-bootstrap.yml', 'pull postgres-spock image', 'compose'),
    ('ops/ansible/roles/consistency-console/tasks/aggregate.yml', 'consistency-aggregator | pull image', 'compose'),
    ('ops/ansible/roles/consistency-console/tasks/main.yml', 'consistency-console | pull image', 'compose'),
    ('ops/ansible/roles/grant-keyd/tasks/deploy.yml', 'grant-keyd | pull images', 'compose'),
    ('ops/ansible/roles/netbird-dashboard/tasks/main.yml', 'dashboard | pull image', 'compose'),
    ('ops/ansible/roles/admit-audit/tasks/deploy.yml', 'Pull admit-audit (the digest pin, or the OCI substrate of Block 75E)', 'image'),
    ('ops/ansible/roles/minio/tasks/deploy.yml', 'Pull MinIO + mc images', 'compose'),
    ('ops/ansible/roles/ory/tasks/main.yml', 'docker compose pull (Ory overlay images)', 'compose'),
    ('ops/ansible/roles/goat-zenoh-portal/tasks/main.yml', 'Pull portal image', 'compose'),
    ('ops/ansible/roles/goat-zenoh/tasks/main.yml', 'Pull zenoh image', 'image'),
    ('ops/ansible/roles/observability/tasks/main.yml', 'docker compose pull (overlay)', 'compose'),
]


def walk_tasks(tasks):
    for t in tasks or []:
        if not isinstance(t, dict):
            continue
        yield t
        for key in ('block', 'rescue', 'always', 'tasks'):
            yield from walk_tasks(t.get(key))


class Helper(unittest.TestCase):

    def run_helper(self, args, services=None, present=(), pull_rc=0):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        bindir = d / 'bin'
        bindir.mkdir()
        (bindir / 'docker').write_text(STANDIN)
        (bindir / 'docker').chmod(0o755)
        (d / 'config.json').write_text(json.dumps({'services': services or {}}))
        (d / 'present').write_text(''.join(p + '\n' for p in present))
        env = dict(os.environ, PATH=f'{bindir}:{os.environ["PATH"]}', FAKE_LOG=str(d / 'log'),
                   FAKE_CONFIG=str(d / 'config.json'), FAKE_PRESENT=str(d / 'present'),
                   FAKE_PULL_RC=str(pull_rc))
        r = subprocess.run(['python3', str(HELPER), *args], env=env, cwd=d,
                           capture_output=True, text=True, timeout=60)
        log = (d / 'log').read_text().splitlines() if (d / 'log').exists() else []
        return r, log

    def test_a_project_whose_digest_images_are_present_pulls_nothing(self):
        r, log = self.run_helper(['compose'], {'a': {'image': PINNED_A}, 'b': {'image': PINNED_B}},
                                 present=[PINNED_A, PINNED_B])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse([line for line in log if 'pull' in line.split()], log)
        self.assertIn('pulled: 0', r.stdout)

    def test_an_absent_digest_image_is_pulled_alone(self):
        r, log = self.run_helper(['compose'], {'a': {'image': PINNED_A}, 'b': {'image': PINNED_B}},
                                 present=[PINNED_A])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('compose pull b', log)
        self.assertIn('pulled: 1', r.stdout)

    def test_a_tag_is_pulled_even_when_present(self):
        r, log = self.run_helper(['compose'], {'a': {'image': PINNED_A}, 'helper': {'image': TAGGED}},
                                 present=[PINNED_A, TAGGED])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('compose pull helper', log)

    def test_files_service_names_and_ignore_failures_are_kept(self):
        r, log = self.run_helper(
            ['compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.dashboard.yml',
             '--ignore-pull-failures', 'dashboard'],
            {'dashboard': {'image': PINNED_B}, 'other': {'image': TAGGED}}, present=[])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('compose -f docker-compose.yml -f docker-compose.dashboard.yml config --format json', log)
        self.assertIn('compose -f docker-compose.yml -f docker-compose.dashboard.yml pull --ignore-pull-failures dashboard', log)
        self.assertNotIn('other', ' '.join(log))

    def test_a_service_with_no_image_is_left_out(self):
        r, log = self.run_helper(['compose'], {'built': {'build': '.'}, 'a': {'image': PINNED_A}},
                                 present=[PINNED_A])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse([line for line in log if 'pull' in line.split()], log)

    def test_an_unknown_service_is_refused(self):
        r, log = self.run_helper(['compose', 'nope'], {'a': {'image': PINNED_A}})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('nope', r.stderr)

    def test_the_pull_exit_status_is_the_helpers(self):
        r, log = self.run_helper(['compose'], {'a': {'image': TAGGED}}, pull_rc=18)
        self.assertEqual(r.returncode, 18)

    def test_image_mode_skips_a_present_digest_and_pulls_anything_else(self):
        r, log = self.run_helper(['image', PINNED_A], present=[PINNED_A])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse([line for line in log if line.startswith('pull ')], log)
        r, log = self.run_helper(['image', PINNED_A], present=[])
        self.assertIn(f'pull {PINNED_A}', log)
        self.assertIn('Downloaded newer image', r.stdout)
        r, log = self.run_helper(['image', TAGGED], present=[TAGGED])
        self.assertIn(f'pull {TAGGED}', log)

    def test_a_digest_must_be_a_whole_sha256(self):
        short = 'ghcr.io/usareur-af/a@sha256:1234'
        r, log = self.run_helper(['image', short], present=[short])
        self.assertIn(f'pull {short}', log)


class Sites(unittest.TestCase):

    def find(self, path, name):
        tasks = yaml.safe_load((ROOT / path).read_text())
        if tasks and isinstance(tasks[0], dict) and 'hosts' in tasks[0]:
            plays, tasks = tasks, []
            for play in plays:
                for key in ('pre_tasks', 'tasks', 'post_tasks'):
                    tasks += play.get(key) or []
        found = [t for t in walk_tasks(tasks) if t.get('name') == name]
        self.assertEqual(len(found), 1, f'{path}: task {name!r}')
        return found[0]

    def test_every_pull_step_runs_the_helper(self):
        for path, name, mode in SITES:
            with self.subTest(path=path):
                task = self.find(path, name)
                self.assertNotIn('ansible.builtin.command', task)
                self.assertNotIn('community.docker.docker_compose_v2_pull', task)
                script = task.get('ansible.builtin.script')
                self.assertIsInstance(script, dict, task)
                cmd = script['cmd']
                self.assertRegex(cmd, rf"pull-needed\.py('\) \| quote }}}})? {mode}( |$)")
                base = ROOT / path
                if '/roles/' in path:
                    role_path = ROOT / path.split('/tasks/')[0]
                    # The path is one argument whatever the checkout's folder is named.
                    self.assertTrue(cmd.startswith(ROLE_HELPER + ' '), cmd)
                    resolved = str(role_path) + '/../../files/pull-needed.py'
                else:
                    # A play's task finds a bare name in the play's own files/.
                    resolved = str(base.parent / 'files' / cmd.split()[0])
                self.assertEqual(Path(resolved).resolve(), HELPER, cmd)
                self.assertEqual(script.get('executable'), 'python3', task)

    def test_a_play_and_a_role_find_the_helper_and_run_it_in_the_project_directory(self):
        if not shutil.which('ansible-playbook'):
            if os.environ.get('GOAT_TEST_REQUIRE_ANSIBLE') == '1':
                self.fail('GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH')
            self.skipTest('ansible-playbook is required')
        # A folder with a space: the role's path to the helper must stay one argument.
        d = Path(tempfile.mkdtemp(prefix='pull needed '))
        self.addCleanup(shutil.rmtree, d)
        bindir = d / 'bin'
        bindir.mkdir()
        # The compose project's directory is the deployment's; it has no space.
        project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, project)
        (bindir / 'docker').write_text(STANDIN)
        (bindir / 'docker').chmod(0o755)
        (d / 'config.json').write_text(json.dumps({'services': {'a': {'image': PINNED_A}}}))
        (d / 'present').write_text(PINNED_A + '\n')
        # The repository's layout: plays beside files/, roles two levels below.
        (d / 'files').mkdir()
        shutil.copy(HELPER, d / 'files' / 'pull-needed.py')
        role_tasks = d / 'roles' / 'r' / 'tasks'
        role_tasks.mkdir(parents=True)
        (role_tasks / 'main.yml').write_text(yaml.safe_dump([
            {'name': 'pull from a role', 'ansible.builtin.script': {
                'cmd': ROLE_HELPER + ' compose', 'chdir': str(project),
                'executable': 'python3'},
             'register': 'rr', 'changed_when': "'pulled: 0' not in rr.stdout"},
            {'ansible.builtin.assert': {'that': ['rr is not changed']}}]))
        play = [{'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
                 'tasks': [{'name': 'pull from a play', 'ansible.builtin.script': {
                     'cmd': 'pull-needed.py compose', 'chdir': str(project), 'executable': 'python3'},
                     'register': 'r', 'changed_when': "'pulled: 0' not in r.stdout"},
                     {'ansible.builtin.assert': {'that': ['r is not changed']}},
                     {'ansible.builtin.include_role': {'name': 'r'}}]}]
        (d / 'play.yml').write_text(yaml.safe_dump(play))
        env = dict(os.environ, PATH=f'{bindir}:{os.environ["PATH"]}', FAKE_LOG=str(d / 'log'),
                   FAKE_CONFIG=str(d / 'config.json'), FAKE_PRESENT=str(d / 'present'),
                   ANSIBLE_NOCOLOR='1', ANSIBLE_LOCALHOST_WARNING='False',
                   ANSIBLE_INVENTORY_UNPARSED_WARNING='False', ANSIBLE_RETRY_FILES_ENABLED='False',
                   ANSIBLE_ROLES_PATH=str(d / 'roles'))
        env.pop('ANSIBLE_CONFIG', None)
        r = subprocess.run(['ansible-playbook', '-i', 'localhost,', 'play.yml'], cwd=d, env=env,
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout[-4000:])
        log = (d / 'log').read_text().splitlines()
        self.assertEqual(log.count('compose config --format json'), 2, log)
        self.assertFalse([line for line in log if 'pull' in line.split()], log)


if __name__ == '__main__':
    unittest.main()
