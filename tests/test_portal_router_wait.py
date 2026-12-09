#!/usr/bin/env python3
"""The portal role waits for the router its start recreates.

At boot the portal renders the router's slot fragment into the router's
config.json5 (ops/goat-zenoh-portal/cmd/portal/main.go, GHSA-rr3p). On the
router's host a systemd path unit on that file starts
<zenoh_stack>-slot-fragment-reload.service, which recreates the router
(roles/goat-zenoh/templates/slot-fragment-reload.*.j2); with a thousand slot
storages the new router takes most of a minute to answer. The portal role
therefore ends only once the portal has rendered, the reload has run and the
router answers /@/local/router, and refuses with GB-576 when it never does
(roles/goat-zenoh-portal/tasks/router-wait.yml).

The task file runs under a stand-in docker and systemctl on PATH and a local
HTTP server standing in for the router's REST port. The stand-in
`systemctl start` runs the real reload script (roles/goat-zenoh/files/
slot-fragment-reload.py) on a fixture config, so its batch window is the real
one: a run that defers the load exits 0, and the wait must not pass on it."""
import hashlib
import http.server
import time
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / 'ops/ansible/roles/goat-zenoh-portal'
WAIT = ROLE / 'tasks/router-wait.yml'
RELOAD = ROOT / 'ops/ansible/roles/goat-zenoh/files/slot-fragment-reload.py'

FAKE_DOCKER = r'''#!/usr/bin/env bash
printf 'docker %s\n' "$*" >> "$FAKE_LOG"
case "$*" in
  inspect*.Id*)  # the router, as the reload script reads it: a recreate gives a new id
    n=$(wc -l < "$FAKE_DIR/recreates" 2>/dev/null || echo 0); n=$((n + 0))
    echo "router$n 2026-12-05T04:38:0${n}Z true" ;;
  inspect*StartedAt*) echo 2026-12-05T04:37:47.734777007Z ;;
  logs*)
    n=$(cat "$FAKE_DIR/logs-calls" 2>/dev/null || echo 0); n=$((n + 1)); echo $n > "$FAKE_DIR/logs-calls"
    if [ "$n" -ge "${FAKE_RENDER_AT:-1}" ]; then
      echo 'time=2026-12-05T04:37:48Z level=INFO msg="slot fragment rendered" digest=abc config_changed=true'
    else
      echo 'time=2026-12-05T04:37:48Z level=INFO msg="listening"'
    fi ;;
esac
exit 0
'''

FAKE_SYSTEMCTL = r'''#!/usr/bin/env bash
printf 'systemctl %s\n' "$*" >> "$FAKE_LOG"
case "$1" in
  cat) [ "${FAKE_UNIT:-present}" = present ] && { echo "[Service]"; exit 0; } || { echo "No files found for $2." >&2; exit 1; } ;;
  start)
    [ "${FAKE_START_RC:-0}" = 0 ] || exit "$FAKE_START_RC"
    exec python3 "$RELOAD" --config "$FAKE_DIR/config.json5" --container router --settle 0 \
      --interval "${FAKE_INTERVAL:-300}" --min-gap 15 --restart "echo recreated >> '$FAKE_DIR/recreates'" ;;
esac
exit 0
'''


# A reload script from a goat-zenoh role that predates --check: the same command
# line as the real one before it gained the option (argparse refuses --check).
OLDER_RELOAD = r'''#!/usr/bin/env python3
import argparse, sys
ap = argparse.ArgumentParser()
ap.add_argument("--config", required=True)
ap.add_argument("--restart", required=True, help="shell command that recreates the router")
ap.add_argument("--container", required=True)
ap.add_argument("--interval", type=int, default=300)
ap.add_argument("--min-gap", type=int, default=15)
ap.add_argument("--settle", type=int, default=5)
ap.parse_args(sys.argv[1:])
print("in sync")
'''


class Router(http.server.BaseHTTPRequestHandler):
    """Answers 503 until `ready_after` requests have arrived, then 200;
    never 200 when ready_after is None."""
    ready_after = 0
    hits = 0

    def do_GET(self):
        type(self).hits += 1
        ok = self.ready_after is not None and self.hits > self.ready_after
        self.send_response(200 if ok and self.path == '/@/local/router' else 503)
        self.end_headers()
        self.wfile.write(b'[]')

    def log_message(self, *a):
        pass


def fragment(cns):
    """The slot-subject region as the portal renders it: a digest line over the subjects."""
    body = ''.join(f'      {{\n        id: "slot-{c[:32]}",\n        cert_common_names: ["{c}"],\n      }},\n'
                   for c in cns)
    return f'      // slot fragment sha256:{hashlib.sha256(body.encode()).hexdigest()}\n' + body


def config(region):
    return ('access_control: {\n  subjects: [\n      // BEGIN: slot subjects\n' + region
            + '      // END: slot subjects\n  ],\n}\n')


OLD = fragment(['0' * 32 + '.g1'])
NEW = fragment(['0' * 32 + '.g1', '1' * 32 + '.g1'])   # adds a CN only: a batched load


def run(case, extra, ready_after=0, env_extra=None, loaded=None, older_script=False):
    """Runs tasks/router-wait.yml with the config holding NEW and the loaded
    record holding `loaded` (None: no record; written now, so a batched load
    waits out the window). Returns (rc, output, stand-in log, router hits,
    whether the router was recreated, the loaded record afterwards).
    older_script: the installed reload script predates --check."""
    Router.ready_after, Router.hits = ready_after, 0
    srv = http.server.HTTPServer(('127.0.0.1', 0), Router)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            (tmp / 'bin').mkdir()
            (tmp / 'config.json5').write_text(config(NEW))
            if loaded is not None:
                (tmp / 'slot-fragment.loaded.json5').write_text(loaded)
                (tmp / 'slot-fragment.reloads').write_text(f'{time.time()}\n')
            for name, text in (('docker', FAKE_DOCKER), ('systemctl', FAKE_SYSTEMCTL)):
                (tmp / 'bin' / name).write_text(text)
                (tmp / 'bin' / name).chmod(0o755)
            reload = RELOAD
            if older_script:
                reload = tmp / 'older-slot-fragment-reload'
                reload.write_text(OLDER_RELOAD)
            v = {'portal_identity_model': 'per-uuid-slot-pool', 'zenoh_stack': 'zagros-zenoh',
                 'portal_router_rest_url': f'http://127.0.0.1:{srv.server_port}',
                 'portal_slot_reload_script': str(reload), 'portal_acl_config_path': str(tmp / 'config.json5'),
                 'portal_router_wait_delay': 0, 'portal_router_render_delay': 0, 'portal_router_load_delay': 0}
            v.update(extra)
            play = [{'name': case, 'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
                     'vars_files': [str(ROLE / 'defaults/main.yml')],
                     'tasks': [{'name': 'the wait, as the role runs it',
                                'ansible.builtin.include_tasks': str(WAIT)}]}]
            (tmp / 'play.yml').write_text(yaml.safe_dump(play, sort_keys=False))
            # Extra vars: the case's values outrank the role defaults the play loads.
            (tmp / 'case.yml').write_text(yaml.safe_dump(v))
            env = dict(os.environ, PATH=f"{tmp / 'bin'}:{os.environ['PATH']}", FAKE_LOG=str(tmp / 'log'),
                       FAKE_DIR=str(tmp), RELOAD=str(reload), ANSIBLE_NOCOLOR='1', ANSIBLE_BECOME='False',
                       ANSIBLE_RETRY_FILES_ENABLED='False', ANSIBLE_LOCALHOST_WARNING='False',
                       ANSIBLE_INVENTORY_UNPARSED_WARNING='False', **(env_extra or {}))
            env.pop('ANSIBLE_CONFIG', None)
            r = subprocess.run(['ansible-playbook', '-i', 'localhost,', '-e', '@case.yml', 'play.yml'], cwd=tmp, env=env,
                               capture_output=True, text=True, timeout=600)
            log = (tmp / 'log').read_text() if (tmp / 'log').exists() else ''
            rec = tmp / 'slot-fragment.loaded.json5'
            return (r.returncode, r.stdout + r.stderr, log, Router.hits, (tmp / 'recreates').exists(),
                    rec.read_text() if rec.exists() else None)
    finally:
        srv.shutdown()


class TheRoleIncludesTheWait(unittest.TestCase):

    def test_the_wait_follows_the_portal_start(self):
        tasks = yaml.safe_load((ROLE / 'tasks/main.yml').read_text())
        names = [t.get('name', '') for t in tasks]
        start = names.index('Bring up portal')
        waits = [i for i, t in enumerate(tasks)
                 if str(t.get('ansible.builtin.include_tasks', t.get('include_tasks', ''))) == 'router-wait.yml']
        self.assertEqual(len(waits), 1, 'tasks/main.yml includes tasks/router-wait.yml once')
        self.assertGreater(waits[0], start, "the wait comes after 'Bring up portal'")
        settle = names.index('Fail if container restarted during the settle window')
        self.assertGreater(waits[0], settle, 'and after the settle window, so a crash-looping portal fails first')


@unittest.skipUnless(shutil.which('ansible-playbook') or os.environ.get('GOAT_TEST_REQUIRE_ANSIBLE') == '1',
                     'ansible-playbook is required')
class TheWait(unittest.TestCase):

    def test_waits_for_the_render_the_load_and_the_router(self):
        rc, out, log, hits, recreated, rec = run('router late', {}, ready_after=3, env_extra={'FAKE_RENDER_AT': '2'})
        self.assertEqual(rc, 0, out[-3000:])
        self.assertTrue(recreated, 'the reload recreated the router')
        self.assertEqual(rec, NEW, 'the loaded record is the rendered fragment')
        self.assertGreaterEqual(hits, 4, 'polled until the router answered')
        self.assertGreaterEqual(log.count('docker logs'), 2, 'waited for the render line')
        self.assertLess(log.rindex('docker logs'), log.index('systemctl start'), 'the load follows the render')

    def test_a_load_deferred_to_its_batch_window_does_not_pass(self):
        # The last load was just now and the change only adds a CN: the real
        # script defers it to its 300 s window and exits 0. The old router
        # still answers; the wait must not end on that.
        rc, out, log, hits, recreated, rec = run('deferred', {'portal_router_load_retries': 3}, loaded=OLD)
        self.assertNotEqual(rc, 0)
        self.assertIn('GB-576: ', out)
        self.assertIn('did not load', out)
        self.assertFalse(recreated)
        self.assertEqual(rec, OLD)
        self.assertEqual(hits, 0, 'the router is not polled while the load is owed')
        self.assertGreaterEqual(log.count('systemctl start'), 3)

    def test_a_deferred_load_is_waited_out(self):
        rc, out, _, hits, recreated, rec = run(
            'deferred then loaded', {'portal_router_load_retries': 20, 'portal_router_load_delay': 1},
            loaded=OLD, env_extra={'FAKE_INTERVAL': '3'})
        self.assertEqual(rc, 0, out[-3000:])
        self.assertTrue(recreated)
        self.assertEqual(rec, NEW)
        self.assertGreaterEqual(hits, 1)

    def test_a_router_that_never_answers_is_refused_with_gb_576(self):
        rc, out, _, hits, _, _ = run('router never', {'portal_router_wait_retries': 3}, ready_after=None)
        self.assertNotEqual(rc, 0)
        self.assertIn('GB-576: ', out)
        self.assertIn('/@/local/router', out)
        self.assertGreaterEqual(hits, 3)

    def test_a_failed_reload_unit_is_refused_with_gb_576(self):
        rc, out, _, _, recreated, _ = run('reload fails', {'portal_router_load_retries': 2},
                                          env_extra={'FAKE_START_RC': '1'})
        self.assertNotEqual(rc, 0)
        self.assertIn('GB-576: ', out)
        self.assertIn('slot-fragment-reload', out)
        self.assertFalse(recreated)

    def test_no_render_in_the_portal_log_is_refused_with_gb_576(self):
        rc, out, log, _, _, _ = run('no render', {'portal_router_render_retries': 2},
                                    env_extra={'FAKE_RENDER_AT': '99'})
        self.assertNotEqual(rc, 0)
        self.assertIn('GB-576: ', out)
        self.assertIn('boot render', out)
        self.assertNotIn('systemctl start', log)

    def test_no_reload_unit_on_this_host_waits_for_nothing(self):
        rc, out, log, hits, _, _ = run('router elsewhere', {}, env_extra={'FAKE_UNIT': 'absent'})
        self.assertEqual(rc, 0, out[-3000:])
        self.assertNotIn('systemctl start', log)
        self.assertEqual(hits, 0)

    def test_a_portal_that_renders_no_fragment_waits_for_nothing(self):
        rc, out, log, hits, _, _ = run('per vendor', {'portal_identity_model': 'per-vendor'})
        self.assertEqual(rc, 0, out[-3000:])
        self.assertEqual(log, '')
        self.assertEqual(hits, 0)

    def test_a_reload_script_older_than_check_is_refused_with_gb_640(self):
        # A router role that predates --check: the role refuses before it waits
        # for anything, and names the router deploy as the fix.
        rc, out, log, hits, recreated, _ = run('older router role', {'portal_router_load_retries': 2},
                                               older_script=True)
        self.assertNotEqual(rc, 0)
        self.assertIn('GB-640: ', out)
        self.assertIn('does not offer --check', out)
        self.assertIn('--from 9 --to 9', out)
        self.assertNotIn('GB-576', out)
        self.assertNotIn('docker logs', log)
        self.assertNotIn('systemctl start', log)
        self.assertFalse(recreated)
        self.assertEqual(hits, 0)

    def test_the_current_reload_script_passes_the_version_check(self):
        rc, out, log, hits, recreated, _ = run('current router role', {})
        self.assertEqual(rc, 0, out[-3000:])
        self.assertIn('the reload script is new enough for the load wait', out)
        self.assertNotIn('GB-640', out)
        self.assertIn('systemctl start', log)
        self.assertTrue(recreated)
        self.assertGreaterEqual(hits, 1)

    def test_the_default_budget_covers_a_slow_router(self):
        d = yaml.safe_load((ROLE / 'defaults/main.yml').read_text())
        budget = int(d['portal_router_wait_retries']) * int(d['portal_router_wait_delay'])
        # A router with 1005 slot storages answered 44 s after its recreate;
        # the budget is several times that.
        self.assertGreaterEqual(budget, 240)
        # The load outlasts the reload's batch window, so a deferred load is waited out.
        z = yaml.safe_load((ROOT / 'ops/ansible/roles/goat-zenoh/defaults/main.yml').read_text())
        load = int(d['portal_router_load_retries']) * int(d['portal_router_load_delay'])
        self.assertGreater(load, int(z['zenoh_slot_reload_interval_s']))
        self.assertEqual(d['portal_slot_reload_script'].replace("zenoh_stack | default('goat-zenoh')", 'zenoh_stack'),
                         z['goat_zenoh_slot_reload_path'], 'the script path the goat-zenoh role installs')


if __name__ == '__main__':
    unittest.main()
