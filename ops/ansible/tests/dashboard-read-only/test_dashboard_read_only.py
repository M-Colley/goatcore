"""The read-only NetBird dashboard at a site that is not the hub
(netbird_dashboard_read_only; docs/design/island-mode-multi-writer.md §9.2).

Renders both Traefik file-provider templates, the internet one
(templates/traefik-acme/mgmt-dynamic.yml.j2) and the LAN one
(templates/lan-traefik/lan-mgmt-dynamic.yml.j2), locally with Ansible, and
checks that with the flag on mgmt-read.<site> forwards only GET, HEAD and
OPTIONS under /api/ to management and answers everything else 403, and that
with the flag off neither route exists.

Skipped, and saying so, when ansible-playbook is not on PATH.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ANSIBLE = Path(__file__).resolve().parents[2]
TEMPLATES = {
    "acme": "templates/traefik-acme/mgmt-dynamic.yml.j2",
    "lan": "templates/lan-traefik/lan-mgmt-dynamic.yml.j2",
}
SITE_VARS = {
    "site_id": "zagros-b",
    "site_dns_zone": "zagros.example.org",
    "public_mgmt_fqdn": "mgmt.zagros.example.org",
    "lan_allowlist_cidr": "192.0.2.0/24",
    "tls_root": "/etc/traefik/tls",
}


def render(kind, extra):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out.yml"
        play = Path(tmp) / "render.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False, "connection": "local",
            "vars": dict(SITE_VARS, **extra),
            "tasks": [{"ansible.builtin.copy": {
                "content": "{{ lookup('ansible.builtin.template', '%s') }}" % (ANSIBLE / TEMPLATES[kind]),
                "dest": str(out), "mode": "0644"}}],
        }]))
        env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_LOCALHOST_WARNING="False",
                   ANSIBLE_INVENTORY_UNPARSED_WARNING="False")
        p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)],
                           capture_output=True, text=True, env=env, cwd=ANSIBLE)
        if p.returncode != 0:
            raise AssertionError(p.stdout + p.stderr)
        return yaml.safe_load(out.read_text())


@unittest.skipUnless(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
class ReadOnlyDashboardRoutes(unittest.TestCase):
    def routers(self, kind, read_only):
        doc = render(kind, {"netbird_dashboard_read_only": read_only})
        return doc["http"]["routers"], doc["http"]["middlewares"]

    def test_the_read_route_forwards_reads_only(self):
        for kind in TEMPLATES:
            with self.subTest(kind=kind):
                routers, middlewares = self.routers(kind, True)
                read = [r for r in routers.values() if "mgmt-read.zagros-b." in r["rule"] and "Method(" in r["rule"]]
                self.assertEqual(len(read), 1, json.dumps(routers, indent=1))
                rule = read[0]["rule"]
                self.assertIn("PathPrefix(`/api/`)", rule)
                methods = sorted(m.split("`")[1] for m in rule.split("Method(")[1:])
                self.assertEqual(methods, ["GET", "HEAD", "OPTIONS"])
                self.assertNotEqual(read[0]["service"], "noop@internal")

    def test_everything_else_on_the_read_name_is_refused(self):
        for kind in TEMPLATES:
            with self.subTest(kind=kind):
                routers, middlewares = self.routers(kind, True)
                refuse = [r for r in routers.values() if "mgmt-read.zagros-b." in r["rule"] and "Method(" not in r["rule"]]
                self.assertEqual(len(refuse), 1, json.dumps(routers, indent=1))
                self.assertEqual(refuse[0]["service"], "noop@internal")
                (mw,) = refuse[0]["middlewares"]
                self.assertEqual(middlewares[mw]["ipAllowList"]["sourceRange"], ["255.255.255.255/32"])

    def test_no_read_route_without_the_flag(self):
        for kind in TEMPLATES:
            with self.subTest(kind=kind):
                routers, _ = self.routers(kind, False)
                self.assertFalse([n for n, r in routers.items() if "mgmt-read." in r["rule"]], list(routers))



class ReadOnlyDashboardDeploy(unittest.TestCase):
    def test_no_first_admin_promotion_at_a_read_only_site(self):
        play = yaml.safe_load((ANSIBLE / "dashboard-deploy.yml").read_text())[0]
        (promote,) = [t for t in play["post_tasks"] if "UPDATE users" in json.dumps(t)]
        self.assertIn("not (netbird_dashboard_read_only | default(false) | bool)", promote["when"])

    def test_the_role_refuses_read_only_with_the_split(self):
        tasks = yaml.safe_load((ANSIBLE / "roles/netbird-dashboard/tasks/main.yml").read_text())
        (guard,) = [t for t in tasks if "a read-only dashboard runs no admin container" in t.get("name", "")]
        self.assertEqual(guard["ansible.builtin.assert"]["that"],
                         ["not ((netbird_dashboard_read_only | bool) and (netbird_dashboard_split_enabled | bool))"])

    def test_a_read_only_dashboard_talks_to_the_read_address(self):
        defaults = (ANSIBLE / "roles/netbird-dashboard/defaults/main.yml").read_text()
        self.assertIn("netbird_dashboard_mgmt_read_url if ((netbird_dashboard_split_enabled | bool) or "
                      "(netbird_dashboard_read_only | bool))", defaults)


if __name__ == "__main__":
    unittest.main()
