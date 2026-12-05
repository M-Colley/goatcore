#!/usr/bin/env python3
"""ops/e2e/vm/run.sh RUN_HOST=<user>@<address>: the machine is a real host, not a VM.

The harness runs here with stand-ins for ssh, ansible-playbook and goatbuilder (each
records how it was called and succeeds), so what is held is the harness's own part: no
VM is started and no QEMU tool is needed; every ssh reaches the named host as its user,
with the given key, checking its host key against the given file; the synthetic
goatnet reaches the machine as that user and seeds that key's public half; and the
record says the machine was a host. A RUN_HOST that is not <user>@<IPv4 address>, or
one without its key or known-hosts file, is refused before anything runs."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "ops/e2e/vm/run.sh"
HOST = "ubuntu@192.0.2.40"

STUB = """#!/bin/sh
printf '%s\\n' "$0 $*" >> "{log}"
exit 0
"""
# The host's ssh: it answers what the harness asks of the machine (its architecture and
# Ubuntu release) as an amd64 Ubuntu 24.04 host does, and succeeds at everything else.
SSH = """#!/bin/sh
printf '%s\\n' "$0 $*" >> "{log}"
case "$*" in *os-release*) printf 'machine: x86_64\\nubuntu: 24.04\\n' ;; esac
exit 0
"""


class RunHost(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "calls.log"
        self.log.touch()
        # Every tool the harness needs, except QEMU's, which host mode must not ask for.
        for t in ("ssh", "ansible-playbook", "goatbuilder"):
            p = self.bin / t
            p.write_text((SSH if t == "ssh" else STUB).format(log=self.log))
            p.chmod(0o755)
        for t in ("git", "python3", "curl", "ssh-keygen", "sha256sum", "bash", "sh", "env", "cat",
                  "mkdir", "dirname", "basename", "date", "seq", "grep", "sed", "printf", "chmod",
                  "cp", "rm", "mktemp", "tr", "wc", "find", "sort", "tail", "head", "cut"):
            w = shutil.which(t)
            if w and not (self.bin / t).exists():
                (self.bin / t).symlink_to(w)
        self.key = self.tmp / "lab-key"
        self.key.write_text("not a key\n")
        Path(str(self.key) + ".pub").write_text("ssh-ed25519 AAAAexample lab@example.org\n")
        self.known = self.tmp / "known_hosts"
        self.known.write_text("192.0.2.40 ssh-ed25519 AAAAexamplehost\n")
        self.work = self.tmp / "work"

    def run_harness(self, *args, **env):
        e = {"PATH": str(self.bin), "HOME": str(self.tmp / "home"), "RUN_HOST": HOST,
             "RUN_HOST_KEY": str(self.key), "RUN_HOST_KNOWN_HOSTS": str(self.known)}
        e.update(env)
        (self.tmp / "home").mkdir(exist_ok=True)
        return subprocess.run(["bash", str(RUN), "breakglass", "--goatbuilder", str(self.bin / "goatbuilder"),
                               "--work", str(self.work), *args], capture_output=True, text=True, env=e, timeout=300)

    def test_the_machine_is_the_host(self):
        out = self.run_harness()
        said = out.stdout + out.stderr
        self.assertNotIn("is needed", said)
        calls = self.log.read_text()
        self.assertNotIn("qemu", calls)
        cfg = (self.work / "home/.ssh/config").read_text()
        self.assertIn("HostName 192.0.2.40", cfg)
        self.assertIn("User ubuntu", cfg)
        self.assertIn("IdentityFile %s" % self.key, cfg)
        self.assertIn("StrictHostKeyChecking yes", cfg)
        self.assertIn("UserKnownHostsFile %s" % self.known, cfg)
        self.assertNotIn("127.0.0.1", cfg)
        clone = self.work / "goat"
        self.assertIn("ssh_user: ubuntu", (clone / "ops/goatbuilder/goatbuilder.yaml").read_text())
        inv = (clone / "ops/ansible/inventory/mgmt-hosts.ini").read_text()
        self.assertIn("ansible_user=ubuntu", inv)
        self.assertNotIn("goatvm", inv)
        keys = (clone / "ops/ansible/group_vars/zagros_breakglass_hosts/key.yml").read_text()
        self.assertIn("ssh-ed25519 AAAAexample lab@example.org", keys)
        result = json.loads((self.work / "record/result.json").read_text())
        self.assertEqual(result["accel"], "host")
        self.assertEqual(result["host"], HOST)
        self.assertEqual((result["arch"], result["ubuntu"]), ("amd64", "24.04"))

    def test_a_host_that_is_not_the_platform_named_is_refused(self):
        for args, says in ((("--arch", "arm64"), "x86_64 (amd64), not arm64"),
                           (("--ubuntu", "26.04"), "Ubuntu 24.04, not 26.04")):
            out = self.run_harness(*args)
            self.assertEqual(out.returncode, 2, args)
            self.assertIn(says, out.stderr)
            self.assertFalse((self.work / "goat").exists())

    def test_a_host_that_is_not_user_at_address_is_refused(self):
        for bad in ("192.0.2.40", "ubuntu@host.example.org", "Ubuntu@192.0.2.40"):
            out = self.run_harness(RUN_HOST=bad)
            self.assertEqual(out.returncode, 2, bad)
            self.assertIn("RUN_HOST is <user>@<IPv4 address>", out.stderr)
            self.assertFalse((self.work / "goat").exists())

    def test_a_host_without_its_key_or_known_hosts_is_refused(self):
        for var, msg in (("RUN_HOST_KEY", "RUN_HOST_KEY names"), ("RUN_HOST_KNOWN_HOSTS", "RUN_HOST_KNOWN_HOSTS names")):
            out = self.run_harness(**{var: str(self.tmp / "missing")})
            self.assertEqual(out.returncode, 2, var)
            self.assertIn(msg, out.stderr)


if __name__ == "__main__":
    unittest.main()
