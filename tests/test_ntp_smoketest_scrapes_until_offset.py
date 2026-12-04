"""The ntp-hygiene smoke test reads the exporter until it reports the offset.

chrony_exporter leaves `chrony_tracking_last_offset_seconds` out of some
scrapes; a host's exporter has been seen to alternate (present, absent,
present, absent). One scrape that happens to miss the line must not fail the
smoke test, and an exporter that never reports it must fail it within a bounded
number of scrapes, with an error that names the metric.

Each case runs the role's smoketest tasks on localhost against a stand-in
exporter served from the test's own HTTP server. Nothing touches chronyd.
"""
import http.server
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / 'ops/ansible/roles/ntp-hygiene'
HEALTHY = (ROOT / 'ops/ansible/tests/fixtures/chrony_exporter_healthy.txt').read_text()
OFFSET = 'chrony_tracking_last_offset_seconds'
WITHOUT_OFFSET = ''.join(line for line in HEALTHY.splitlines(keepends=True) if OFFSET not in line)


def require_ansible_playbook(case):
    if shutil.which('ansible-playbook'):
        return
    if os.environ.get('GOAT_TEST_REQUIRE_ANSIBLE') == '1':
        case.fail('GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH')
    case.skipTest('ansible-playbook is required')


class Exporter(http.server.ThreadingHTTPServer):
    """Serves /metrics; scrape n (from 0) carries the offset when has_offset(n)."""

    def __init__(self, has_offset):
        self.has_offset = has_offset
        self.scrapes = 0
        super().__init__(('127.0.0.1', 0), Handler)


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        n = self.server.scrapes
        self.server.scrapes += 1
        body = (HEALTHY if self.server.has_offset(n) else WITHOUT_OFFSET).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain; version=0.0.4')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class SmoketestScrapesUntilOffset(unittest.TestCase):

    def run_smoketest(self, has_offset, attempts=None):
        require_ansible_playbook(self)
        exporter = Exporter(has_offset)
        threading.Thread(target=exporter.serve_forever, daemon=True).start()
        self.addCleanup(exporter.server_close)
        self.addCleanup(exporter.shutdown)
        port = exporter.server_address[1]
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            extra = {'chrony_exporter_listen_addr': f'127.0.0.1:{port}',
                     # The sources come from the exporter, not chronyc.
                     'chrony_exporter_collectors': ['tracking', 'sources'],
                     'chrony_smoketest_scrape_delay_s': 0}
            if attempts is not None:
                extra['chrony_smoketest_scrape_attempts'] = attempts
            play = [{'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
                     'vars': extra,
                     'tasks': [{'ansible.builtin.include_role': {
                         'name': str(ROLE), 'tasks_from': 'smoketest'}}]}]
            (d / 'play.yml').write_text(yaml.safe_dump(play))
            env = dict(os.environ, ANSIBLE_BECOME='False', ANSIBLE_NOCOLOR='1',
                       ANSIBLE_RETRY_FILES_ENABLED='False', ANSIBLE_LOCALHOST_WARNING='False',
                       ANSIBLE_INVENTORY_UNPARSED_WARNING='False')
            env.pop('ANSIBLE_CONFIG', None)
            r = subprocess.run(['ansible-playbook', '-i', 'localhost,', 'play.yml'], cwd=d,
                               env=env, capture_output=True, text=True, timeout=300)
        return r, exporter.scrapes

    def test_a_scrape_without_the_offset_is_read_again(self):
        # The pattern seen on a host: absent, present, absent, present.
        r, scrapes = self.run_smoketest(lambda n: n % 2 == 1)
        self.assertEqual(r.returncode, 0, r.stdout[-4000:])
        self.assertIn('NTP smoke-test OK', r.stdout)
        self.assertEqual(scrapes, 2)

    def test_an_exporter_that_reports_the_offset_is_read_once(self):
        r, scrapes = self.run_smoketest(lambda n: True)
        self.assertEqual(r.returncode, 0, r.stdout[-4000:])
        self.assertEqual(scrapes, 1)

    def test_an_exporter_that_never_reports_the_offset_fails_after_the_last_attempt(self):
        r, scrapes = self.run_smoketest(lambda n: False, attempts=4)
        self.assertNotEqual(r.returncode, 0, r.stdout[-4000:])
        self.assertEqual(scrapes, 4)
        self.assertIn(OFFSET, r.stdout)
        self.assertIn('4 scrapes', r.stdout)

    def test_the_bound_is_a_default_the_deployment_overrides(self):
        defaults = yaml.safe_load((ROLE / 'defaults/main.yml').read_text())
        self.assertIsInstance(defaults['chrony_smoketest_scrape_attempts'], int)
        self.assertGreater(defaults['chrony_smoketest_scrape_attempts'], 1)
        self.assertIsInstance(defaults['chrony_smoketest_scrape_delay_s'], int)


if __name__ == '__main__':
    unittest.main()
