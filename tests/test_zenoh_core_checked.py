"""Phase 12's core checks, run once by the controller on two drivers.

goat-zenoh-edge's tasks/core-checks.yml holds the edge play's two read-only checks
against our core router (key storage, ingress storage). Run by the controller with
goat_zenoh_edge_core_checks_out, it writes the digest of the grant it checked and
the sha256 of the core configuration it read. Run on the edge with
goat_zenoh_edge_core_checked, it skips the checks for that grant only and refuses
any other (GB-550). docs/design/federation-two-drivers.md, "Phase 12".
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / 'ops/ansible/roles/goat-zenoh-edge'
PLUGINS = ROOT / 'ops/ansible/filter_plugins'
INGRESS = ['from/xaa/**']


def require_ansible_playbook(case):
    if shutil.which('ansible-playbook'):
        return
    if os.environ.get('GOAT_TEST_REQUIRE_ANSIBLE') == '1':
        case.fail('GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH')
    case.skipTest('ansible-playbook is required')


def grant_digest(key_bundle=(), ingress=(), ingress_check=True, key_check=True):
    """The digest the role computes over the grant its core checks read."""
    grant = {'goat_zenoh_edge_ingress_key_exprs': list(ingress),
             'goat_zenoh_edge_ingress_scope_check': ingress_check,
             'goat_zenoh_edge_key_bundle_key_exprs': list(key_bundle),
             'goat_zenoh_edge_key_scope_check': key_check}
    text = json.dumps(grant, sort_keys=True, separators=(',', ':'))
    return 'sha256:' + hashlib.sha256(text.encode()).hexdigest()


def config(*scopes):
    return json.dumps({'plugins': {'storage_manager': {'storages': {
        'store_' + str(i): {'key_expr': scope} for i, scope in enumerate(scopes)
    }}}})


class CoreChecks(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        bindir = self.root / 'bin'
        bindir.mkdir()
        docker = bindir / 'docker'
        # `docker ps` finds the core router; `inspect` gives its arguments; any
        # other call is the configuration read, and is traced.
        docker.write_text('#!/bin/sh\n'
                          'if [ "$1" = ps ]; then printf "coreid\\tsample-zenoh-router\\t\\n"; exit 0; fi\n'
                          'if [ "$1" = inspect ]; then printf "[]\\n"; exit 0; fi\n'
                          'printf "invoked %s\\n" "$*" >> "$CORE_TRACE"\n'
                          'cat "$CORE_CONFIG"\n')
        docker.chmod(0o755)
        self.trace = self.root / 'trace'
        self.config = self.root / 'config.json5'
        self.config.write_text(config(*INGRESS))
        self.env = {**os.environ, 'PATH': str(bindir) + ':' + os.environ['PATH'],
                    'CORE_TRACE': str(self.trace), 'CORE_CONFIG': str(self.config),
                    'ANSIBLE_FILTER_PLUGINS': str(PLUGINS),
                    'ANSIBLE_LOCAL_TEMP': str(self.root / 'ansible-local'),
                    'ANSIBLE_REMOTE_TEMP': str(self.root / 'ansible-remote'),
                    'ANSIBLE_NOCOLOR': '1', 'ANSIBLE_STDOUT_CALLBACK': 'default',
                    'OBJC_DISABLE_INITIALIZE_FORK_SAFETY': 'YES'}

    def run_play(self, **extra):
        task = ROLE / 'tasks/core-checks.yml'
        play = [{'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
                 'become': False, 'vars': {
                     'ansible_python_interpreter': sys.executable,
                     'goat_zenoh_edge_ingress_key_exprs': INGRESS,
                     **extra},
                 'tasks': [{'ansible.builtin.include_tasks': str(task)}]}]
        path = self.root / 'play.yml'
        path.write_text(yaml.safe_dump(play, sort_keys=False))
        return subprocess.run(['ansible-playbook', '-i', 'localhost,', str(path)],
                              env=self.env, capture_output=True, text=True, timeout=60)

    def test_without_a_controller_check_the_edge_runs_the_checks_itself(self):
        result = self.run_play()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('PASS: a matching receive store', result.stdout)
        self.assertTrue(self.trace.exists(), 'the core configuration was not read')

    def test_the_controllers_digest_skips_the_checks_and_reads_no_core(self):
        digest = grant_digest(ingress=INGRESS)
        result = self.run_play(goat_zenoh_edge_core_checked=digest)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('checked by the controller before this stop', result.stdout)
        self.assertIn(digest, result.stdout)
        self.assertFalse(self.trace.exists(), 'the edge read the core configuration')
        self.assertNotIn('PASS: a matching receive store', result.stdout)

    def test_another_grant_than_the_controller_checked_is_refused(self):
        for why, extra in (
                ('another digest', {'goat_zenoh_edge_core_checked': grant_digest(ingress=['from/xab/**'])}),
                ('a changed grant', {'goat_zenoh_edge_core_checked': grant_digest(ingress=INGRESS),
                                     'goat_zenoh_edge_ingress_key_exprs': ['from/xaa/**', 'from/xac/**']}),
                ('a check turned off', {'goat_zenoh_edge_core_checked': grant_digest(ingress=INGRESS),
                                        'goat_zenoh_edge_ingress_scope_check': False}),
                ('not a digest', {'goat_zenoh_edge_core_checked': 'yes'})):
            with self.subTest(why=why):
                if self.trace.exists():
                    self.trace.unlink()
                result = self.run_play(**extra)
                self.assertNotEqual(result.returncode, 0, why + ': ' + result.stdout)
                self.assertIn('GB-550: ', result.stdout)
                self.assertFalse(self.trace.exists(), why + ': the edge read the core configuration')

    def test_the_controller_records_the_grant_and_the_configuration_it_checked(self):
        out = self.root / 'work/handoff/12/core-checks.json'
        result = self.run_play(goat_zenoh_edge_core_checks_out=str(out))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('PASS: a matching receive store', result.stdout)
        record = json.loads(out.read_text())
        self.assertEqual(record['schema'], 'goatbuilder.phase12-core-checks/v1')
        self.assertEqual(record['grant'], grant_digest(ingress=INGRESS))
        self.assertEqual(record['core_config'],
                         'sha256:' + hashlib.sha256(self.config.read_text().strip().encode()).hexdigest())

    def test_a_controller_run_that_skipped_the_checks_records_nothing(self):
        # The record says the core was checked for this grant; a run that read no
        # core must not write one.
        out = self.root / 'work/handoff/12/core-checks.json'
        result = self.run_play(goat_zenoh_edge_core_checks_out=str(out),
                               goat_zenoh_edge_core_checked=grant_digest(ingress=INGRESS))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(out.exists())
        self.assertFalse(self.trace.exists())

    def test_the_controllers_play_runs_the_checks_and_nothing_of_the_role(self):
        # The play the controller runs on <with>_core, as goatbuilder runs it: the edge
        # group's rendered values from fed_work, the record written, and none of the
        # role's own dependencies (rollback-ledger writes on the host it runs on).
        work = self.root / 'work'
        rendered = work / 'applied/ops/ansible/group_vars/xab_edge'
        rendered.mkdir(parents=True)
        (rendered / 'peering.yml').write_text(yaml.safe_dump({'goat_zenoh_edge_ingress_key_exprs': INGRESS}))
        inventory = self.root / 'inventory.ini'
        # A value the deployment's inventory sets wins over the role's default, as on the edge.
        inventory.write_text('[peering_cores]\nlocalhost ansible_connection=local ansible_python_interpreter='
                             + sys.executable
                             + ' goat_zenoh_edge_core_config_path=/etc/core-from-inventory.json5\n')
        out = work / 'handoff/12/core-checks.json'
        result = subprocess.run(
            ['ansible-playbook', '-i', str(inventory), 'peering-zenoh-core-checks.yml',
             '-e', 'ansible_become=false', '-e', 'fed_work=' + str(work), '-e', 'fed_edge_group=xab_edge',
             '-e', 'goat_zenoh_edge_core_checks_out=' + str(out)],
            cwd=ROOT / 'ops/ansible', env=self.env, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('rollback-ledger', result.stdout)
        self.assertIn('PASS: a matching receive store', result.stdout)
        self.assertEqual(json.loads(out.read_text())['grant'], grant_digest(ingress=INGRESS))
        self.assertIn('/etc/core-from-inventory.json5', self.trace.read_text(),
                      "the inventory's goat_zenoh_edge_core_config_path did not reach the check")

    def test_the_controllers_play_needs_the_rendered_values_and_one_core(self):
        play = yaml.safe_load((ROOT / 'ops/ansible/peering-zenoh-core-checks.yml').read_text())
        text = json.dumps(play)
        for needed in ('fed_work', 'fed_edge_group', 'ansible_play_hosts_all | length == 1'):
            self.assertIn(needed, text, needed + ' is not asserted by the controller play')

    def test_a_failing_check_records_nothing(self):
        self.config.write_text(config('from/xab/**'))
        out = self.root / 'work/handoff/12/core-checks.json'
        result = self.run_play(goat_zenoh_edge_core_checks_out=str(out))
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(out.exists())

    def test_the_edge_play_reaches_the_core_only_through_core_checks(self):
        main = yaml.safe_load((ROLE / 'tasks/main.yml').read_text())
        included = [t.get('ansible.builtin.include_tasks') for t in main if isinstance(t, dict)]
        self.assertIn('core-checks.yml', included)
        for direct in ('find-core.yml', 'key-storage-check.yml', 'ingress-storage-check.yml'):
            self.assertNotIn(direct, included, direct + ' is still included from main.yml')


if __name__ == '__main__':
    unittest.main()
