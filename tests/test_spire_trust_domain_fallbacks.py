"""The onboard-runner and id console name their SPIFFE ids under the site's own trust
domain when a goatnet sets no spire_trust_domain, never under a fixed one.

Their identities live under the site's SPIRE trust domain (ADR 1164). Where a
goatnet sets no spire_trust_domain, the spire role derives it as
<site_id>.<site_dns_zone>. The console's mTLS allow-list fell back instead to a
fixed name carried in group_vars/all.yml, the runner's expected console id fell
back to an empty domain (spiffe:///goat-id-console), and the two spiffe-helper
configs named a fixed domain in their comments. On a site whose SPIRE runs under
the derived name, the console would then refuse the runner. Each now falls back
to the spire role's own derivation.

The test evaluates the four values with ansible-playbook on localhost: the two
roles' defaults and group_vars/all.yml loaded in Ansible's order (the group var
over the role default), the allow-list expression read from the console's env
template, and the two spiffe-helper configs through the template lookup.

Checked:
  - no spire_trust_domain: every id is under <site_id>.<site_dns_zone>;
  - spire_trust_domain set: every id is under it.

Run: python3 -m pytest tests/test_spire_trust_domain_fallbacks.py
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
ANSIBLE = ROOT / "ops/ansible"
ENV_TPL = ANSIBLE / "roles/id-admin-console/templates/id-admin-console.env.j2"
RUNNER_HELPER = ANSIBLE / "roles/onboard-runner/templates/spiffe-helper.conf.j2"
CONSOLE_HELPER = ANSIBLE / "roles/id-admin-console/templates/id-admin-console-spiffe-helper.conf.j2"


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


def allow_list_expression():
    line = next(l for l in ENV_TPL.read_text().splitlines() if l.startswith("MTLS_ONBOARD_ALLOWED_CLIENT_IDS="))
    return line.split("=", 1)[1]


def as_id(text, workload):
    m = re.search(r"AS (spiffe://\S+/" + re.escape(workload) + r")\b", text)
    return m.group(1) if m else text


class TrustDomainFallbacks(unittest.TestCase):
    def setUp(self):
        require_ansible_playbook(self)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def evaluate(self, extra_vars):
        out = self.tmp / "out.json"
        play = self.tmp / "play.yml"
        values = (
            "{{ {'allowed': " + allow_list_expression()[2:-2].strip() + ","
            " 'runner_expects': onboard_runner_console_spiffe_id,"
            " 'runner_helper': lookup('template', '" + str(RUNNER_HELPER) + "'),"
            " 'console_helper': lookup('template', '" + str(CONSOLE_HELPER) + "')} | to_json }}"
        )
        play.write_text(textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars_files:
                - {ANSIBLE}/roles/id-admin-console/defaults/main.yml
                - {ANSIBLE}/roles/onboard-runner/defaults/main.yml
                - {ANSIBLE}/group_vars/all.yml
              vars:
                site_id: zagros-b
                site_dns_zone: zagros.example.org
              tasks:
                - ansible.builtin.copy:
                    dest: {out}
                    content: {json.dumps(values)}
            """))
        args = ["ansible-playbook", "-i", "localhost,", str(play)]
        if extra_vars:
            args += ["-e", json.dumps(extra_vars)]
        r = subprocess.run(args, env=dict(os.environ, ANSIBLE_NOCOLOR="1"), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        v = json.loads(out.read_text())
        return {
            "allowed": v["allowed"],
            "runner_expects": v["runner_expects"],
            "runner_helper": as_id(v["runner_helper"], "onboard-runner"),
            "console_helper": as_id(v["console_helper"], "goat-id-console"),
        }

    def expect(self, td):
        return {
            "allowed": f"spiffe://{td}/onboard-runner",
            "runner_expects": f"spiffe://{td}/goat-id-console",
            "runner_helper": f"spiffe://{td}/onboard-runner",
            "console_helper": f"spiffe://{td}/goat-id-console",
        }

    def test_no_trust_domain_set_falls_back_to_the_sites_own(self):
        self.assertEqual(self.evaluate({}), self.expect("zagros-b.zagros.example.org"))

    def test_a_set_trust_domain_is_used_everywhere(self):
        self.assertEqual(self.evaluate({"spire_trust_domain": "zagros-b.zagros.lan"}), self.expect("zagros-b.zagros.lan"))


if __name__ == "__main__":
    unittest.main()
