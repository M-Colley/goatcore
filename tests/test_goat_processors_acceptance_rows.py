#!/usr/bin/env python3
"""The goat-processors machine's acceptance row (ADR 1275 2d; gate J11): INFRA
reaches the machine on tcp 22. The row's command is run as written against a
listener on this machine that answers as an SSH server, one that answers as
something else, and none; and generate-values, which turns the row on for a site
whose inventory holds a goat-processors machine and takes its mesh address from
the mesh inventory. Standard library + PyYAML."""
import importlib.util
import os
import runpy
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROW = "goat-processors-reached-by-infra-on-ssh"


def load_runner():
    spec = importlib.util.spec_from_file_location("run_acceptance", os.path.join(REPO, "ops/validation/run-acceptance.py"))
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.join(REPO, "ops/validation"))
    spec.loader.exec_module(m)
    return m


RUNNER = load_runner()
with open(os.path.join(REPO, "ops/validation/acceptance-tests.yaml"), encoding="utf-8") as fh:
    ROWS = {r["id"]: r for r in yaml.safe_load(fh)["tests"]}


def listener(banner):
    """A TCP listener on 127.0.0.1 that writes `banner` to each connection; its port."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(4)

    def serve():
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            with c:
                c.sendall(banner)

    threading.Thread(target=serve, daemon=True).start()
    return s


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def ask(port):
    """The row's command's stdout, with the machine at 127.0.0.1 and its SSH port
    moved to `port` (the row names 22, which a test cannot listen on)."""
    params = RUNNER.resolve(ROWS[ROW]["params"], {"orin_a": "h", "goat_processors_mesh_ip": "127.0.0.1"})
    cmd = params["cmd"]
    assert "/dev/tcp/127.0.0.1/22 " in cmd, cmd
    cmd = cmd.replace("/dev/tcp/127.0.0.1/22 ", "/dev/tcp/127.0.0.1/%d " % port)
    out = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, check=False, timeout=30)
    return out.stdout.strip(), str(params["expect"])


class Reached(unittest.TestCase):
    def test_an_ssh_server_on_the_mesh_address_is_the_reach(self):
        s = listener(b"SSH-2.0-OpenSSH_9.6\r\n")
        try:
            got, want = ask(s.getsockname()[1])
        finally:
            s.close()
        self.assertEqual(got, want)

    def test_another_service_on_the_port_is_not(self):
        s = listener(b"HTTP/1.1 400 Bad Request\r\n")
        try:
            got, want = ask(s.getsockname()[1])
        finally:
            s.close()
        self.assertNotEqual(got, want)

    def test_nothing_answering_is_not(self):
        got, want = ask(free_port())
        self.assertNotEqual(got, want)

    def test_the_row_asks_from_an_infra_peer_only_where_the_machine_is(self):
        row = ROWS[ROW]
        self.assertEqual(row["applies_when"], "has_goat_processors")
        self.assertEqual(row["params"]["host"], "{{ orin_a }}")
        self.assertIn("{{ goat_processors_mesh_ip }}", row["params"]["cmd"])


class Values(unittest.TestCase):
    """generate-values finds the machine in its type's group and its mesh address."""

    def values(self, inventory, mesh=None):
        gen = runpy.run_path(os.path.join(REPO, "ops/validation/generate-values.py"))
        with tempfile.TemporaryDirectory() as d:
            ansible = Path(d, "ops/ansible")
            files = {"group_vars/zagros_hosts/vars.yml": "site_id: zagros\n", "inventory/mgmt-hosts.ini": inventory}
            if mesh is not None:
                files["inventory/mgmt-hosts-mesh.ini"] = mesh
            for rel, text in files.items():
                p = ansible / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text)
            inv = ansible / "inventory/mgmt-hosts.ini"
            gen["generate"].__globals__["INV"] = inv
            gen["generate"].__globals__["MESH_INV"] = ansible / "inventory/mgmt-hosts-mesh.ini"
            return gen["generate"]("zagros", gv_dir=ansible / "group_vars/zagros_hosts", inv_path=inv)

    INV = "[zagros_hosts]\nmgmt-zagros-01-a ansible_host=192.0.2.10\n[zagros_goat_processors_hosts]\ngp-1 ansible_host=192.0.2.40\n"

    def test_a_site_with_a_goat_processors_machine_on_the_mesh(self):
        v = self.values(self.INV, "[zagros_goat_processors_hosts]\ngp-1 ansible_host=100.127.0.40\n")
        self.assertEqual(v["has_goat_processors"], "true")
        self.assertEqual(v["goat_processors_mesh_ip"], "100.127.0.40")
        self.assertTrue(RUNNER.truthy_applies("has_goat_processors", v))

    def test_a_machine_with_no_mesh_line_leaves_the_address_unresolved(self):
        v = self.values(self.INV)
        self.assertEqual(v["has_goat_processors"], "true")
        self.assertNotIn("goat_processors_mesh_ip", v)

    def test_a_mesh_address_that_is_not_an_address_is_not_taken(self):
        v = self.values(self.INV, "[zagros_goat_processors_hosts]\ngp-1 ansible_host=100.127.0.40;reboot\n")
        self.assertNotIn("goat_processors_mesh_ip", v)

    def test_a_site_with_none_reads_not_applicable(self):
        v = self.values("[zagros_hosts]\nmgmt-zagros-01-a ansible_host=192.0.2.10\n")
        self.assertEqual(v["has_goat_processors"], "false")
        self.assertNotIn("goat_processors_mesh_ip", v)
        self.assertFalse(RUNNER.truthy_applies("has_goat_processors", v))


if __name__ == "__main__":
    unittest.main()
