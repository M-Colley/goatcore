#!/usr/bin/env python3
"""The onboard runner trusts the goatnet's own root where its management API serves it.

A LAN goatnet's NetBird management API serves a certificate from the goatnet's
own CA (dashboard_cert_delivery_mode file). The runner's curl, its goat and its
own Go client trust only public roots, so without the root every mint fails at
GET /api/groups (curl rc 60), and the runner's preflight before a claim fails
x509 "unknown authority", leaving every approved proposal approved. The goatnet's CA is its founder's: a joining site uses the root of
join_founder_site. Where the API serves a publicly trusted certificate (ACME, or
netbird_api_ca: public) the runner gets no root. Renders the role's defaults and
compose template with ansible-playbook."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/onboard-runner"
DEFAULTS = ROLE / "defaults/main.yml"
COMPOSE = ROLE / "templates/docker-compose.yml.j2"
TASKS = ROLE / "tasks/main.yml"
DOCKERFILE = ROOT / "ops/onboard-runner/Dockerfile"

PLAY = """- hosts: localhost
  gather_facts: false
  vars_files: [{defaults}]
  tasks:
    - ansible.builtin.copy:
        dest: "{{{{ out }}}}/root.json"
        content: "{{{{ {{'root': onboard_runner_goatnet_root}} | to_json }}}}"
    - ansible.builtin.template:
        src: {compose}
        dest: "{{{{ out }}}}/compose.yml"
"""

BASE = {
    "public_mgmt_fqdn": "netbird.zagros.example.org",
    "onboard_runner_image": "ghcr.io/example-org/onboard-runner@sha256:" + "0" * 64,
    "onboard_runner_portal_internal_url": "http://portal:8090",
    "onboard_runner_onboard_internal_url": "http://goat-id-console:8080",
    "onboard_runner_kratos_admin_url": "http://kratos:4434",
    "onboard_runner_healthcheck_enabled": True,
}


def rendered(**extra):
    """(the root the role gives the runner, resolved; the compose file as YAML) for these
    group vars.

    The role reads playbook_dir/../<dir> (enrollment, operators, identity), so the play runs
    from <tmp>/ansible beside a link to each other directory of ops/: nothing is written in
    the checkout, which other tests copy while this one runs."""
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "ansible").mkdir()
        for sib in (ROOT / "ops").iterdir():
            if sib.is_dir() and sib.name != "ansible":
                (d / sib.name).symlink_to(sib, target_is_directory=True)
        play = d / "ansible/play.yml"
        play.write_text(PLAY.format(defaults=DEFAULTS, compose=COMPOSE))
        v = dict(BASE, **extra, out=str(d))
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(play),
                            "-e", json.dumps(v)], capture_output=True, text=True, timeout=180)
        if r.returncode != 0:
            raise AssertionError(r.stdout[-3000:] + r.stderr[-2000:])
        root = json.loads((d / "root.json").read_text())["root"]
        root = os.path.realpath(root) if root else root
        return root, (d / "compose.yml").read_text()


def ca(site):
    return str((ROOT / "ops/ansible/../enrollment/ca" / site / "root-cert.pem"))


@unittest.skipUnless(shutil.which("ansible-playbook"), "needs ansible-core (CI installs it)")
class TheRunnerTrustsTheGoatnetRoot(unittest.TestCase):
    def test_a_lan_founder_gives_its_runner_its_own_root(self):
        root, compose = rendered(site_id="zagros")
        self.assertEqual(os.path.normpath(root), os.path.normpath(ca("zagros")))
        svc = yaml.safe_load(compose)["services"]["onboard-runner"]
        self.assertIn("/opt/onboard-runner/goatnet-root.pem:/etc/goat/goatnet-root.pem:ro", svc["volumes"])
        self.assertIn('cp /etc/goat/goatnet-root.pem "$$d/ca-roots.pem"', svc["entrypoint"][2])
        self.assertIn("--cacert /etc/goat/goatnet-root.pem https://netbird.zagros.example.org/api/groups",
                      svc["healthcheck"]["test"][1])
        # The runner's own Go client verifies the API before any claim: it reads the
        # root's directory from SSL_CERT_DIR, beside the public roots.
        self.assertEqual(svc["environment"]["SSL_CERT_DIR"], "/etc/ssl/certs:/etc/goat")

    def test_a_joining_site_uses_its_founders_root(self):
        root, _ = rendered(site_id="beta", join_founder_site="zagros")
        self.assertEqual(os.path.normpath(root), os.path.normpath(ca("zagros")))

    def test_a_publicly_trusted_api_gives_no_root(self):
        for extra in ({"dashboard_cert_delivery_mode": "acme"}, {"netbird_api_ca": "public"}):
            with self.subTest(**extra):
                root, compose = rendered(site_id="zagros", **extra)
                self.assertEqual(root, "")
                svc = yaml.safe_load(compose)["services"]["onboard-runner"]
                self.assertNotIn("entrypoint", svc)
                self.assertFalse([v for v in svc["volumes"] if "goatnet-root" in v])
                self.assertNotIn("--cacert", svc["healthcheck"]["test"][1])
                self.assertNotIn("SSL_CERT_DIR", svc["environment"])

    def test_the_wrapper_hands_over_to_the_images_own_entrypoint(self):
        _, compose = rendered(site_id="zagros")
        wrapper = yaml.safe_load(compose)["services"]["onboard-runner"]["entrypoint"][2]
        image = re.search(r'^ENTRYPOINT \["([^"]+)"\]', DOCKERFILE.read_text(), re.M).group(1)
        self.assertIn(f'exec {image} "$$@"', wrapper)


class TheRoleUsesTheRoot(unittest.TestCase):
    def test_the_probe_and_the_acceptance_row_name_the_root(self):
        tasks = TASKS.read_text()
        self.assertIn("--cacert {{ onboard_runner_goatnet_root_container }}", tasks)
        self.assertIn("onboard_runner_goatnet_root is file", tasks)
        rows = yaml.safe_load((ROOT / "ops/validation/acceptance-tests.yaml").read_text())
        rows = rows["tests"]
        row = next(r for r in rows if r.get("id") == "onboard-runner-reaches-mgmt-api")
        self.assertIn("--cacert /etc/goat/goatnet-root.pem", row["params"]["cmd"])


if __name__ == "__main__":
    unittest.main()
