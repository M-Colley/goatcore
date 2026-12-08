#!/usr/bin/env python3
"""The network-jump VM type runs goatstuff's published connector (ops/e2e/vm/types/network-jump.sh).

ADR 1299 decision 5: the type's VM runs the connector image, pinned by its index
digest, against goatstuff's console stub, which stands in for the herd console and
an SSH device. These tests read the type file as run.sh sources it, with run.sh's
step and vm_ssh replaced by recorders, and hold it to that: the images and the play
come from one goatstuff commit, the role's inputs point the connector at the stub,
the stub serves on the connector's container network after the listener rows have
run, and a device that presents an undeclared host key is caught. The vm-types
workflow runs the type on a VM."""
import re
import subprocess
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TYPE = ROOT / "ops/e2e/vm/types/network-jump.sh"
US = "\x1f"


def source(body: str, arch: str = "amd64") -> str:
    """Run `body` after sourcing the type file with run.sh's helpers as recorders."""
    script = f"""
set -eu
VM_ARCH={arch}; NODE=vm-node-1; SITE=zagros; GROUP=zagros_network_jump_hosts
JOIN=(goatbuilder join-node); DOCTOR=(goatbuilder doctor)
step() {{ local IFS=$'{US}'; echo "STEP{US}$*"; }}
not_run() {{ echo "NOT_RUN{US}$1"; }}
vm_ssh() {{ echo "VM_SSH{US}$1"; cat; echo "END_VM_SSH"; }}
acceptance() {{ :; }}
source "{TYPE}"
{body}
"""
    p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    return p.stdout


def var(name: str) -> str:
    return source(f'printf %s "${name}"')


def steps() -> list[list[str]]:
    return [l.split(US)[1:] for l in source("type_cases").splitlines() if l.startswith("STEP" + US)]


def remote(fn: str) -> str:
    """The script a type function sends to the machine through vm_ssh."""
    out = source(fn)
    m = re.search(r"VM_SSH\x1fsudo sh -eu\n(.*?)END_VM_SSH", out, re.S)
    assert m, out
    return m.group(1)


class Images(unittest.TestCase):
    def test_the_connector_and_the_stub_are_goatstuffs_published_images_by_index_digest(self):
        ref = var("GOATSTUFF_REF")
        self.assertRegex(ref, r"^[0-9a-f]{40}$")
        for name, image in (("herd-connector", var("CONNECTOR_IMAGE")), ("herd-console-stub", var("STUB_IMAGE"))):
            # Built from the commit whose play and role the run brings into the tree.
            self.assertRegex(image, rf"^ghcr\.io/usareur-af/{name}:sha-{ref[:7]}@sha256:[0-9a-f]{{64}}$")

    def test_the_machine_runs_the_connector_not_the_stand_in(self):
        v = yaml.safe_load(var("GROUP_VARS"))
        self.assertEqual(v["herd_connector_image"], var("CONNECTOR_IMAGE"))
        self.assertNotIn("pause", v["herd_connector_image"])
        self.assertTrue(v["herd_connector_enabled"])

    def test_the_founder_legs_stand_in_keeps_its_own_goatstuff_commit(self):
        # The founder leg reads these two by sed; it has no console stub.
        self.assertRegex(var("STAND_IN_GOATSTUFF_REF"), r"^[0-9a-f]{40}$")
        self.assertNotEqual(var("STAND_IN_GOATSTUFF_REF"), var("GOATSTUFF_REF"))
        self.assertRegex(var("STAND_IN_IMAGE"), r"^registry\.k8s\.io/pause:[^@]+@sha256:[0-9a-f]{64}$")


class RoleInputs(unittest.TestCase):
    def test_the_connector_dials_the_stub_and_accepts_it_by_its_spiffe_id(self):
        v = yaml.safe_load(var("GROUP_VARS"))
        stub = var("STUB")
        self.assertEqual(v["herd_connector_console_ws_url"], f"wss://{stub}:8443/ws/gear-connector")
        self.assertEqual(v["herd_connector_console_spiffe_id"], var("CONSOLE_ID"))
        self.assertEqual(v["herd_connector_spiffe_id"], var("CONNECTOR_ID"))
        domain = lambda i: i.split("/")[2]
        self.assertEqual(domain(var("CONSOLE_ID")), domain(var("CONNECTOR_ID")))
        self.assertEqual(domain(var("CONSOLE_ID")), v["site_dns_zone"])

    def test_the_stub_material_is_where_the_role_reads_it_and_only_the_connector_reads_the_keys(self):
        s = remote("stub_material")
        subprocess.run(["sh", "-n"], input=s, text=True, check=True)
        self.assertIn(f'docker run --rm -v /var/lib/herd-console-stub:/m "{var("STUB_IMAGE")}" gen -dir /m', s)
        self.assertIn(f"-console-id {var('CONSOLE_ID')} -connector-id {var('CONNECTOR_ID')} -target {var('STUB')}:2222", s)
        # The role's defaults (goatstuff ops/ansible/roles/herd-connector/defaults/main.yml)
        # and the image's user, 65532.
        for src, dest, mode in (("cert.pem", "/run/spiffe/cert.pem", "0644"),
                                ("key.pem", "/run/spiffe/key.pem", "0600"),
                                ("bundle.pem", "/run/spiffe/spire-bundle.pem", "0644"),
                                ("ssh_key", "/etc/herd-connector/ssh_key", "0600"),
                                ("known_hosts", "/etc/herd-connector/known_hosts", "0644")):
            self.assertIn(f"install -o 65532 -g 65532 -m {mode} {src} {dest}\n", s)


class Cases(unittest.TestCase):
    def test_the_stub_runs_after_the_listener_rows_so_nothing_it_serves_is_read_as_a_listener(self):
        names = [s[0] for s in steps()]
        for row in ("ssh-only", "listener-caught", "acceptance", "connector-stopped-caught"):
            self.assertLess(names.index(row), names.index("console-stub"), names)
        self.assertLess(names.index("stub-material"), names.index("type-play"), names)

    def test_the_stub_serves_on_the_connectors_container_network_and_publishes_no_port(self):
        s = remote("console_stub")
        subprocess.run(["sh", "-n"], input=s, text=True, check=True)
        self.assertIn("docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{end}}' herd-connector", s)
        self.assertIn(f'--name {var("STUB")} --network "$net"', s)
        self.assertNotRegex(s, r"(\s-p\s|--publish|--network host)")

    def test_every_check_of_the_stub_must_pass(self):
        console = next(s for s in steps() if s[0] == "console-stub")
        self.assertEqual(console[1], "0")
        for w in ("PASS  hello", "PASS  shell round trip", "PASS  unsupported mode refused", "!FAIL"):
            self.assertIn(w, console)

    def test_an_undeclared_host_key_is_caught_and_the_declared_one_put_back(self):
        case = next(s for s in steps() if s[0] == "host-key-mismatch-caught")
        self.assertEqual(case[1], "1")
        self.assertIn("FAIL  shell round trip", case)
        self.assertIn("hostkey_mismatch", case)
        other = remote("other_host_key")
        subprocess.run(["sh", "-n"], input=other, text=True, check=True)
        self.assertIn(f"printf '[{var('STUB')}]:2222 %s\\n'", other)
        self.assertIn("> /etc/herd-connector/known_hosts", other)
        self.assertIn("docker restart herd-connector", other)
        back = remote("declared_host_key")
        self.assertIn("install -o 65532 -g 65532 -m 0644 /var/lib/herd-console-stub/known_hosts /etc/herd-connector/known_hosts", back)
        self.assertIn("docker restart herd-connector", back)

    def test_the_record_no_longer_says_the_connector_is_not_run(self):
        out = source("type_cases")
        not_run = [l for l in out.splitlines() if l.startswith("NOT_RUN" + US)]
        self.assertFalse([l for l in not_run if "no public image" in l or "pause image" in l], not_run)
        self.assertTrue([l for l in not_run if "console stub stands in" in l], not_run)


if __name__ == "__main__":
    unittest.main()
