#!/usr/bin/env python3
"""A run with a site bundle installs packages from the bundle's apt/ (docs/design/site-bundle.md
section 5, build order steps 3 and 5, the packages).

ops/scripts/bundle-apt.sh mirrors a small package set, as `goatbuilder bundle --ubuntu 24.04`
runs it. A host container of the same Ubuntu release then runs with no network, and
ops/ansible/standup-bundle-sources.yml, the play standup and join-node run with --bundle,
lists the mirror as its first source. The host's own apt checks the copied InRelease
against the archive key the OS ships and installs the package with no network. The same
play with standup_bundle_state=absent then removes the source and the copy. With
GOAT_DEPLOY_OFFLINE=1 (goatbuilder --offline) the bundle is the host's only source for
the run, and the removal puts the host's own sources back.

A bundle that mirrors Docker's apt source too (apt/sources/docker/, with the key
docker-engine pins) has the play list that source with that key, so the host
installs Docker's packages with no network.

It needs docker, Ubuntu's archive (to build the mirror and the host image) and the
community.docker collection, so it runs where GOAT_BUNDLE_APT_TEST=1 is set, and is
skipped elsewhere."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/scripts/bundle-apt.sh"
PLAY = ROOT / "ops/ansible/standup-bundle-sources.yml"
SOURCE = "/etc/apt/sources.list.d/00-goat-site-bundle.sources"


def run(argv, **kw):
    return subprocess.run(argv, capture_output=True, text=True, **kw)


@unittest.skipUnless(os.environ.get("GOAT_BUNDLE_APT_TEST") == "1", "needs docker and Ubuntu's archive: set GOAT_BUNDLE_APT_TEST=1")
class BundleSources(unittest.TestCase):
    def test_a_host_with_no_network_installs_from_the_bundle_and_the_source_goes_after(self):
        self.assertTrue(shutil.which("docker"), "docker is not on PATH")
        self.assertTrue(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
        image = yaml.safe_load((ROOT / "ops/goatbuilder/bundle-ubuntu.yaml").read_text())["releases"]["24.04"]["image"]
        tag = f"goat-bundle-host-test:{uuid.uuid4().hex[:12]}"
        host = f"goat-bundle-host-{uuid.uuid4().hex[:12]}"
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "site-bundle"
            out.mkdir()
            out.chmod(0o755)  # apt reads a file: source as its unprivileged _apt user
            (out / "packages.txt").write_text("jq\n")
            r = run(["docker", "run", "--rm", "-v", f"{out}:/out", "-v", f"{SCRIPT}:/bundle-apt.sh:ro", image, "bash", "/bundle-apt.sh", "/out"])
            self.assertEqual(r.returncode, 0, r.stderr[-3000:])
            # The manifest every bundle carries (goatbuilder bundle writes it); this one holds no download.
            (out / "manifest.json").write_text('{"arch": "amd64", "items": [], "not_in_bundle": []}\n')
            # The host: the same release with python3 for Ansible, and without jq. Its apt
            # asks for what the goatlite image's does: command-not-found and appstream are
            # installed, and the container image's own docker-no-languages and
            # docker-gzip-indexes are gone, so it reads Translation-en, cnf/Commands-<arch>
            # and dep11 Components as well as Packages.
            build = Path(d) / "host"
            build.mkdir()
            (build / "Dockerfile").write_text(f"FROM {image}\nRUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3 command-not-found appstream && rm -rf /var/lib/apt/lists/* /etc/apt/apt.conf.d/docker-no-languages /etc/apt/apt.conf.d/docker-gzip-indexes\n")
            r = run(["docker", "build", "-q", "-t", tag, str(build)])
            self.assertEqual(r.returncode, 0, r.stderr[-3000:])
            try:
                r = run(["docker", "run", "-d", "--name", host, "--network", "none", tag, "sleep", "infinity"])
                self.assertEqual(r.returncode, 0, r.stderr)
                inv = Path(d) / "inventory.ini"
                inv.write_text(f"[zagros_hosts]\n{host} ansible_connection=community.docker.docker ansible_python_interpreter=/usr/bin/python3 ansible_become=false\n")

                def play(*extra, offline=False):
                    env = dict(os.environ, GOAT_DEPLOY_OFFLINE="1" if offline else "0")
                    return run(["ansible-playbook", "-i", str(inv), str(PLAY), "-e", "target=zagros_hosts", *extra], cwd=ROOT / "ops/ansible", env=env)

                # Without the bundle's source the host cannot install: it has no network.
                r = run(["docker", "exec", host, "bash", "-c", "apt-get update >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y jq"])
                self.assertNotEqual(r.returncode, 0, "jq installed with no network and no bundle")

                r = play("-e", f"standup_bundle={out}")
                self.assertEqual(r.returncode, 0, r.stdout[-4000:] + r.stderr[-2000:])
                src = run(["docker", "exec", host, "cat", SOURCE]).stdout
                self.assertIn("URIs: file:/var/lib/goat-site-bundle/apt", src)
                self.assertIn("Suites: noble-security", src)
                self.assertIn("Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg", src)
                r = run(["docker", "exec", host, "bash", "-c", "DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends jq && jq --version"])
                self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
                self.assertIn("jq-1.7", r.stdout)

                r = play("-e", "standup_bundle_state=absent")
                self.assertEqual(r.returncode, 0, r.stdout[-4000:] + r.stderr[-2000:])
                for path in (SOURCE, "/var/lib/goat-site-bundle"):
                    self.assertNotEqual(run(["docker", "exec", host, "test", "-e", path]).returncode, 0, f"{path} is still on the host")

                # Offline (GOAT_DEPLOY_OFFLINE=1, as goatbuilder --offline sets it): the
                # bundle is the only source; the host's own sources are set aside for the
                # run and put back by the removal.
                own = "/etc/apt/sources.list.d/ubuntu.sources"
                self.assertEqual(run(["docker", "exec", host, "test", "-f", own]).returncode, 0, f"the image has no {own}")
                r = play("-e", f"standup_bundle={out}", offline=True)
                self.assertEqual(r.returncode, 0, r.stdout[-4000:] + r.stderr[-2000:])
                listed = run(["docker", "exec", host, "bash", "-c", "cat /etc/apt/sources.list.d/*.sources /etc/apt/sources.list.d/*.list /etc/apt/sources.list 2>/dev/null"]).stdout
                self.assertIn("file:/var/lib/goat-site-bundle/apt", listed)
                self.assertNotIn("http", listed, "an internet source is still listed offline")
                # The removal in an offline run puts the sources back without reaching
                # them: apt-get update would ask the internet sources it just restored.
                r = play("-e", "standup_bundle_state=absent", offline=True)
                self.assertEqual(r.returncode, 0, r.stdout[-4000:] + r.stderr[-2000:])
                update = r.stdout.split("TASK [apt reads its own sources again]", 1)
                self.assertEqual(len(update), 2, r.stdout[-4000:])
                self.assertTrue(update[1].lstrip(" *\n").startswith("skipping"), "an offline removal ran apt-get update: " + update[1][:400])
                self.assertEqual(run(["docker", "exec", host, "test", "-f", own]).returncode, 0, f"{own} was not put back")
                self.assertEqual(run(["docker", "exec", host, "bash", "-c", "ls /etc/apt/sources.list.d/ /etc/apt/ | grep -c goat-bundle-off"]).stdout.strip(), "0")
            finally:
                run(["docker", "rm", "-fv", host])
                run(["docker", "rmi", tag])

    def test_a_host_with_no_network_installs_docker_s_packages_from_the_bundle(self):
        self.assertTrue(shutil.which("docker"), "docker is not on PATH")
        self.assertTrue(shutil.which("ansible-playbook"), "ansible-playbook is not on PATH")
        image = yaml.safe_load((ROOT / "ops/goatbuilder/bundle-ubuntu.yaml").read_text())["releases"]["24.04"]["image"]
        tag = f"goat-bundle-host-test:{uuid.uuid4().hex[:12]}"
        host = f"goat-bundle-host-{uuid.uuid4().hex[:12]}"
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "site-bundle"
            out.mkdir()
            out.chmod(0o755)
            (out / "packages.txt").write_text("docker-ce-cli\n")
            r = run(["python3", str(ROOT / "ops/scripts/bundle-packages.py"), "--group", "zagros_hosts", "--sources"])
            self.assertEqual(r.returncode, 0, r.stderr)
            docker = [s for s in json.loads(r.stdout) if s["name"] == "docker"]
            self.assertEqual(len(docker), 1, r.stdout)
            (out / "apt-sources.tsv").write_text("\t".join([docker[0][k] if k != "components" else " ".join(docker[0][k]) for k in ("name", "uri", "suite", "components", "key_url", "key_sha256")]) + "\n")
            r = run(["docker", "run", "--rm", "-v", f"{out}:/out", "-v", f"{SCRIPT}:/bundle-apt.sh:ro", image, "bash", "/bundle-apt.sh", "/out"])
            self.assertEqual(r.returncode, 0, r.stderr[-3000:])
            (out / "manifest.json").write_text('{"arch": "amd64", "items": [], "not_in_bundle": []}\n')
            build = Path(d) / "host"
            build.mkdir()
            (build / "Dockerfile").write_text(f"FROM {image}\nRUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3 command-not-found appstream && rm -rf /var/lib/apt/lists/* /etc/apt/apt.conf.d/docker-no-languages /etc/apt/apt.conf.d/docker-gzip-indexes\n")
            r = run(["docker", "build", "-q", "-t", tag, str(build)])
            self.assertEqual(r.returncode, 0, r.stderr[-3000:])
            try:
                r = run(["docker", "run", "-d", "--name", host, "--network", "none", tag, "sleep", "infinity"])
                self.assertEqual(r.returncode, 0, r.stderr)
                inv = Path(d) / "inventory.ini"
                inv.write_text(f"[zagros_hosts]\n{host} ansible_connection=community.docker.docker ansible_python_interpreter=/usr/bin/python3 ansible_become=false\n")
                env = dict(os.environ, GOAT_DEPLOY_OFFLINE="1")
                r = run(["ansible-playbook", "-i", str(inv), str(PLAY), "-e", "target=zagros_hosts", "-e", f"standup_bundle={out}"], cwd=ROOT / "ops/ansible", env=env)
                self.assertEqual(r.returncode, 0, r.stdout[-4000:] + r.stderr[-2000:])
                src = run(["docker", "exec", host, "cat", SOURCE]).stdout
                self.assertIn("URIs: file:/var/lib/goat-site-bundle/apt/sources/docker\nSuites: noble\nComponents: stable\nSigned-By: /var/lib/goat-site-bundle/apt/sources/docker/key.asc", src)
                r = run(["docker", "exec", host, "bash", "-c", "DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends docker-ce-cli && docker --version"])
                self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
                self.assertIn("Docker version", r.stdout)
            finally:
                run(["docker", "rm", "-fv", host])
                run(["docker", "rmi", tag])


if __name__ == "__main__":
    unittest.main()
