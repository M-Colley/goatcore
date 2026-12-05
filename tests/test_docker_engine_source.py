"""Where the docker-engine role takes Docker's packages from (GB-591).

The role skips Docker's internet source (its key download, its source line and
the apt refresh) only when the site bundle's apt source on the node lists the
bundle's mirror of Docker's source, as standup-bundle-sources.yml writes it
(docs/design/site-bundle.md section 5). Offline with no bundle (the VM harness
runs join-node --offline with none), the role adds Docker's internet source as
it does online. Where neither can supply docker-ce, it refuses with GB-591
before the install, naming both.

The role's source tasks (roles/docker-engine/tasks/source.yml) run on localhost
with their key and source paths in a temporary directory. Every https request
goes through a stand-in proxy that records it and refuses it, and a stand-in
apt-cache answers the candidate check, so nothing leaves the machine.
"""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROLE = ROOT / "ops" / "ansible" / "roles" / "docker-engine"

BUNDLE_WITH_DOCKER = """# The site bundle's package mirror, for this run only.
Types: deb
URIs: file:/var/cache/goat-site-bundle/apt
Suites: noble
Components: main
Signed-By: /etc/apt/keyrings/goat-site-bundle.gpg

Types: deb
URIs: file:/var/cache/goat-site-bundle/apt/sources/docker
Suites: noble
Components: stable
Signed-By: /var/cache/goat-site-bundle/apt/sources/docker/key.asc
"""
BUNDLE_WITHOUT_DOCKER = BUNDLE_WITH_DOCKER.split("\n\nTypes: deb\nURIs: file:/var/cache/goat-site-bundle/apt/sources/docker")[0] + "\n"

FAKE_APT_CACHE = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_APT_CACHE_LOG"
echo "docker-ce:"
echo "  Installed: (none)"
echo "  Candidate: $FAKE_CANDIDATE"
"""

PLAY = """- hosts: localhost
  connection: local
  gather_facts: false
  vars_files:
    - {defaults}
  vars:
    ansible_distribution: Ubuntu
    ansible_distribution_release: noble
    ansible_architecture: x86_64
  tasks:
    - ansible.builtin.include_tasks: {source}
"""


class Proxy:
    """Records each CONNECT it is asked for and refuses it: no request leaves."""

    def __init__(self):
        self.asked = []
        proxy = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_CONNECT(self):
                proxy.asked.append(self.path)
                self.send_response(502)
                self.end_headers()

            do_GET = do_CONNECT

        self.server = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@unittest.skipIf(shutil.which("ansible-playbook") is None, "ansible-playbook not installed")
class DockerSource(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.proxy = Proxy()
        self.addCleanup(self.proxy.close)
        bindir = self.tmp / "bin"
        bindir.mkdir()
        (bindir / "apt-cache").write_text(FAKE_APT_CACHE)
        (bindir / "apt-cache").chmod(0o755)
        self.keyring = self.tmp / "docker.asc"
        self.listing = self.tmp / "docker.list"
        self.bundle = self.tmp / "00-goat-site-bundle.sources"
        (self.tmp / "play.yml").write_text(PLAY.format(defaults=ROLE / "defaults" / "main.yml",
                                                       source=ROLE / "tasks" / "source.yml"))
        self.bindir = bindir

    def run_role(self, *, bundle, candidate, offline=True):
        if bundle is not None:
            self.bundle.write_text(bundle)
        env = dict(os.environ, PATH=f"{self.bindir}:{os.environ['PATH']}", ANSIBLE_NOCOLOR="1",
                   ANSIBLE_LOCAL_TEMP=str(self.tmp / "ansible"), FAKE_CANDIDATE=candidate,
                   FAKE_APT_CACHE_LOG=str(self.tmp / "apt-cache.log"),
                   https_proxy=self.proxy.url, HTTPS_PROXY=self.proxy.url, no_proxy="", NO_PROXY="")
        env.pop("GOAT_DEPLOY_OFFLINE", None)
        if offline:
            env["GOAT_DEPLOY_OFFLINE"] = "1"
        extra = {"docker_engine_apt_keyring": str(self.keyring), "docker_engine_apt_sources_list": str(self.listing),
                 "docker_engine_bundle_apt_source": str(self.bundle),
                 "ansible_python_interpreter": sys.executable,
                 # ops/ansible/ansible.cfg sets become; the test runs as its own user.
                 "ansible_become": False}
        out = subprocess.run(["ansible-playbook", "-i", "localhost,", str(self.tmp / "play.yml"), "-e", json.dumps(extra)],
                             cwd=ROOT / "ops" / "ansible", env=env, capture_output=True, text=True, timeout=300)
        return out.returncode, out.stdout + out.stderr

    def docker_asked(self):
        return [a for a in self.proxy.asked if "download.docker.com" in a]

    def test_the_bundle_lists_docker_s_mirror_so_nothing_reaches_docker(self):
        rc, text = self.run_role(bundle=BUNDLE_WITH_DOCKER, candidate="5:27.3.1-1~ubuntu.24.04~noble")
        self.assertEqual(rc, 0, text)
        self.assertEqual(self.docker_asked(), [], "no request to download.docker.com")
        self.assertFalse(self.listing.exists(), "no internet source listed")

    def test_offline_with_no_bundle_the_role_adds_docker_s_internet_source(self):
        # The VM harness: join-node --offline, no site bundle on the node.
        rc, text = self.run_role(bundle=None, candidate="5:27.3.1-1~ubuntu.24.04~noble")
        self.assertEqual(rc, 0, text)
        self.assertNotEqual(self.docker_asked(), [], "Docker's key is fetched from its internet source")

    def test_a_bundle_without_docker_s_mirror_leaves_docker_s_internet_source(self):
        rc, text = self.run_role(bundle=BUNDLE_WITHOUT_DOCKER, candidate="5:27.3.1-1~ubuntu.24.04~noble")
        self.assertEqual(rc, 0, text)
        self.assertNotEqual(self.docker_asked(), [], "Docker's key is fetched from its internet source")

    def test_online_with_no_bundle_the_role_adds_docker_s_internet_source(self):
        rc, text = self.run_role(bundle=None, candidate="5:27.3.1-1~ubuntu.24.04~noble", offline=False)
        self.assertEqual(rc, 0, text)
        self.assertNotEqual(self.docker_asked(), [])

    def test_no_source_supplies_docker_ce_so_it_refuses_naming_both(self):
        rc, text = self.run_role(bundle=None, candidate="(none)")
        self.assertNotEqual(rc, 0, text)
        self.assertIn("GB-591", text)
        self.assertIn(str(self.bundle), text, "names the bundle source it read")
        self.assertIn("download.docker.com", text, "names Docker's internet source")

    def test_the_bundle_listed_but_holding_no_docker_ce_refuses(self):
        rc, text = self.run_role(bundle=BUNDLE_WITH_DOCKER, candidate="(none)")
        self.assertNotEqual(rc, 0, text)
        self.assertIn("GB-591", text)
        self.assertEqual(self.docker_asked(), [])


if __name__ == "__main__":
    unittest.main()
