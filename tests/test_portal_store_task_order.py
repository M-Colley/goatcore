#!/usr/bin/env python3
"""The store role's Postgres steps run in their order, by portal_store_install_sql.

With portal_store_install_sql false (the default), roles/goat-zenoh-portal-store/
tasks/postgres-db.yml runs the steps it ran before the installer path: the
database is created or handed to the portal login, the spock-extension assert
and the NetBird ledger grant follow, and the hub is recorded after them. With it
true the database goes to the schema's owner role and the hub record is
skipped (tasks/schema-install.yml installs the schema later in the role).

Runs the task file under the stand-in docker of tests/test_ansible_secret_tasks.py
and reads the TASK lines ansible-playbook prints for the tasks that ran."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / 'ops/ansible/roles/goat-zenoh-portal-store/tasks/postgres-db.yml'

import sys
sys.path.insert(0, str(ROOT / 'tests'))
import test_ansible_secret_tasks as secret  # noqa: E402

P = 'goat-zenoh-portal-store | postgres — '
OWNER = P + 'read the current owner of the database'
HAND = P + 'create the database, or hand it to the portal role'
FOR_OWNER = P + "create the database for the schema's owner role"
SPOCK = P + 'the database does not carry the spock extension'
SPOCK_REFUSE = P + 'refuse the spock extension where nothing replicates the database (GB-538)'
LEDGER = P + "the portal role may record machines in NetBird's ledger"
HUB = P + 'record the hub in the registry database'
SITE = 'goat-zenoh-portal-store | this site\'s name, as the portal is given it'
REMOVE = P + 'remove the postgres env file'

# The variable-off sequence from the owner read to the env file's removal: the
# order the role ran before the installer path. HUB appears twice, once for the
# include and once for the task inside tasks/hub-record.yml.
OFF = [OWNER, HAND, SPOCK, SPOCK_REFUSE, LEDGER, HUB, SITE,
       'goat-zenoh-portal-store | the hub this record holds (none until this site is named)', HUB,
       "goat-zenoh-portal-store | a registry the portal's login owns does not replicate", REMOVE]


def sequence(install_sql):
    secret.require_ansible_playbook(unittest.TestCase('run'))
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        (tmp / 'log').mkdir()
        (tmp / 'bin').mkdir()
        (tmp / 'bin/docker').write_text(secret.FAKE_DOCKER)
        (tmp / 'bin/docker').chmod(0o755)
        v = dict(secret.SECRETS,
                 portal_db_container='postgres-a', portal_db_user='goat_portal',
                 portal_db_name='goat_portal', portal_db_host='postgres-a',
                 portal_db_password_env='ZAGROS_PORTAL_DB_PASS', portal_traefik_network='mgmt',
                 portal_db_owner='portal_registry_owner', portal_store_install_sql=install_sql,
                 admin_stores_database='goat_admin', admin_stores_replicated=False,
                 portal_netbird_ledger_enabled=True, portal_netbird_db_name='netbird',
                 portal_hub_installer_sql=str(ROOT / 'ops/goat-zenoh-portal/installer/hub.sql'))
        play = [{'name': 'order', 'hosts': 'localhost', 'connection': 'local',
                 'gather_facts': False, 'vars': v,
                 'tasks': [{'name': 'run', 'ansible.builtin.include_tasks': str(TASKS)}]}]
        (tmp / 'play.yml').write_text(yaml.safe_dump(play, allow_unicode=True))
        env = dict(os.environ, PATH=f"{tmp / 'bin'}:{os.environ['PATH']}", FAKE_LOG=str(tmp / 'log'),
                   ANSIBLE_NOCOLOR='1', ANSIBLE_DISPLAY_SKIPPED_HOSTS='False', ANSIBLE_BECOME='False', ANSIBLE_RETRY_FILES_ENABLED='False',
                   ANSIBLE_LOCALHOST_WARNING='False', ANSIBLE_INVENTORY_UNPARSED_WARNING='False')
        env.pop('ANSIBLE_CONFIG', None)
        r = subprocess.run(['ansible-playbook', '-i', 'localhost,', 'play.yml'],
                           cwd=tmp, env=env, capture_output=True, text=True, timeout=600)
        if r.returncode:
            raise AssertionError(f'ansible-playbook failed\n{r.stdout[-3000:]}')
        names = re.findall(r'^TASK \[(.*?)\]', r.stdout, re.M)
        return names[names.index(OWNER):names.index(REMOVE) + 1]


@unittest.skipUnless(shutil.which('ansible-playbook') or os.environ.get('GOAT_TEST_REQUIRE_ANSIBLE') == '1',
                     'ansible-playbook is required')
class PortalStoreTaskOrder(unittest.TestCase):

    def test_off_runs_the_steps_in_their_order(self):
        self.assertEqual(sequence(False), OFF)

    def test_on_gives_the_database_to_the_owner_role_and_records_no_hub(self):
        got = sequence(True)
        self.assertIn(FOR_OWNER, got)
        self.assertNotIn(HAND, got)
        self.assertNotIn(HUB, got)
        self.assertLess(got.index(FOR_OWNER), got.index(SPOCK))


if __name__ == '__main__':
    unittest.main()
