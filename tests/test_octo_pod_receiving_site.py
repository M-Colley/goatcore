"""octo-pod-deploy.yml gives the pod its receiving site, or stops before it installs.

The play (gate J18) is run here for real on localhost, with become off, against the
test's own directories:

  - a group that supplies no site, or a value that is not a site's name, is refused at
    the first task with GB-653, and the release-file role never runs;
  - the play's own tasks from `octo-pod init` to `octo-pod apply` run against a stand-in
    for octo-pod's command line: one with `set-site`, whose apply refuses a pod with no
    site as octo-pod's does, and one without it, as in octo-pod 0.6.1.

The package, bootstrap and verify steps need a machine: ops/e2e/vm/types/octo-pod.sh.

Run: python3 -m pytest tests/test_octo_pod_receiving_site.py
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
PLAY = ROOT / "ops/ansible/octo-pod-deploy.yml"
GROUP = "zagros_octo_pod_hosts"
FIRST, LAST = "octo-pod | an identity for a pod that has none", "octo-pod | apply (converge the pod)"

CLI = r"""#!/bin/sh
echo "$*" >> "{d}/calls"
site="{d}/etc/host_vars/pod-1/00-site.yml"
case "$1" in
  help) echo "     octo-pod apply" >&2; [ -z "{new}" ] || echo "     octo-pod set-site <name>" >&2; exit 1 ;;
  init) mkdir -p "${{site%/*}}"; echo 'lan_iface: ""' > "$site"; [ -z "{new}" ] || echo 'audit_receiving_site: ""' >> "$site" ;;
  set-site) [ -n "{new}" ] || exit 2
    sed -i '/^audit_receiving_site:/d' "$site"; echo "audit_receiving_site: \"$2\"" >> "$site" ;;
  apply) [ -z "{new}" ] || grep -q '^audit_receiving_site: "[^"]' "$site" || {{ echo "no receiving site" >&2; exit 2; }}
    echo "changed=0" ;;
esac
"""


def require_ansible_playbook(case):
    if shutil.which("ansible-playbook"):
        return
    if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
        case.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
    case.skipTest("ansible-playbook is required")


class ReceivingSite(unittest.TestCase):

    def setUp(self):
        require_ansible_playbook(self)
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)

    def ansible(self, play, group_vars, extra):
        inv = self.d / "inventory"
        (inv / "group_vars" / GROUP).mkdir(parents=True, exist_ok=True)
        (inv / "hosts.ini").write_text(f"[{GROUP}]\nlocalhost ansible_connection=local\n")
        (inv / "group_vars" / GROUP / "vars.yml").write_text(yaml.safe_dump(group_vars))
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False",
                   ANSIBLE_BECOME="False", ANSIBLE_RETRY_FILES_ENABLED="False", ANSIBLE_CACHE_PLUGIN="memory")
        env.pop("ANSIBLE_CONFIG", None)
        extra = {"target": GROUP, "ansible_become": False,
                 "ansible_python_interpreter": "{{ ansible_playbook_python }}", **extra}
        return subprocess.run(["ansible-playbook", "-i", str(inv / "hosts.ini"), str(play), "-e", json.dumps(extra)],
                              cwd=self.d, env=env, capture_output=True, text=True, timeout=300)

    def test_no_site_is_refused_before_anything_is_installed(self):
        for gv in ({}, {"octo_pod_receiving_site": "", "site_id": ""}, {"octo_pod_receiving_site": "a site"},
                   {"octo_pod_receiving_site": "-zagros"}, {"octo_pod_receiving_site": "zagros\n"},
                   {"octo_pod_receiving_site": 'zagros"'}):
            with self.subTest(gv):
                r = self.ansible(PLAY, gv, {"release_file_component": "octo-pod",
                                            "release_file_root": str(self.d / "root"),
                                            "rollback_ledger_dir": str(self.d / "ledger")})
                self.assertEqual(r.returncode, 2, r.stdout[-3000:] + r.stderr[-2000:])
                self.assertIn("GB-653 the pod's receiving site is not supplied", r.stdout)
                self.assertNotIn("release-file |", r.stdout, "the role ran before the refusal")
                self.assertFalse((self.d / "root").exists() or (self.d / "ledger").exists())

    def deploy(self, group_vars, new=True, declared=None):
        """The play's own tasks from init to apply. `declared`: the pod has an identity,
        and this is its 00-site.yml. The calls made, the file after, the result."""
        etc = self.d / "etc"
        site = etc / "host_vars/pod-1/00-site.yml"
        shutil.rmtree(etc, ignore_errors=True)
        etc.mkdir()
        if declared is not None:
            site.parent.mkdir(parents=True)
            site.write_text(declared)
        cli = self.d / "octo-pod"
        cli.write_text(CLI.format(d=self.d, new="1" if new else ""))
        cli.chmod(0o755)
        (self.d / "calls").unlink(missing_ok=True)
        source = yaml.safe_load(PLAY.read_text())[0]
        tasks = source["tasks"][0]["block"]
        names = [t["name"] for t in tasks]
        play = [{"hosts": GROUP, "gather_facts": False,
                 "vars": {**source["vars"], "octo_pod_cli": str(cli), "octo_pod_etc": str(etc),
                          "_op_inventory": {"stat": {"exists": declared is not None}}},
                 "tasks": source.get("pre_tasks", []) + tasks[names.index(FIRST):names.index(LAST) + 1]}]
        (self.d / "play.yml").write_text(yaml.safe_dump(play, sort_keys=False))
        r = self.ansible(self.d / "play.yml", group_vars, {})
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-2000:])
        return (self.d / "calls").read_text().splitlines(), site.read_text()

    def test_a_new_pod_gets_the_site_before_apply(self):
        for gv, site in (({"octo_pod_receiving_site": "zagros"}, "zagros"), ({"site_id": "zagros-b"}, "zagros-b"),
                         ({"octo_pod_receiving_site": "zagros", "site_id": "zagros-b"}, "zagros")):
            with self.subTest(gv):
                calls, text = self.deploy(gv)
                self.assertEqual(calls, ["init --pod localhost", "help", f"set-site {site}", "apply"])
                self.assertIn(f'audit_receiving_site: "{site}"\n', text)

    def test_a_pod_with_an_identity_gets_the_deployments_site_once(self):
        gv = {"octo_pod_receiving_site": "zagros"}
        for declared in ('lan_iface: ""\n', 'audit_receiving_site: ""\n', 'audit_receiving_site: "zagros-b"\n'):
            with self.subTest(declared):
                calls, text = self.deploy(gv, declared=declared)
                self.assertEqual(calls, ["help", "set-site zagros", "apply"])
        calls, after = self.deploy(gv, declared=text)
        self.assertEqual(calls, ["help", "apply"], "the site is declared already")
        self.assertEqual(after, text)

    def test_a_release_without_set_site_deploys_as_before(self):
        gv = {"octo_pod_receiving_site": "zagros"}
        calls, _ = self.deploy(gv, new=False)
        self.assertEqual(calls, ["init --pod localhost", "help", "apply"])
        calls, text = self.deploy(gv, new=False, declared='lan_iface: ""\n')
        self.assertEqual(calls, ["help", "apply"])
        self.assertEqual(text, 'lan_iface: ""\n')


if __name__ == "__main__":
    unittest.main()
