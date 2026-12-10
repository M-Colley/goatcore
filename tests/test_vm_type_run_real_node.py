#!/usr/bin/env python3
"""ops/e2e/vm/run.sh small-computer with RUN_HOST=<user>@<address>: the type's cases run on
a real machine (gate row J12 on hardware) in place of the VM.

Here: the type's initramfs reach aimed at the real machine on port 22, with RUN_HOST_KEY
and held to the dropbear host key read on it; its Tang server at an address the machine
reaches; and a real machine with no Tang address refused before anything is encrypted.
No VM is made and no machine is reached: ssh is a stand-in that prints its arguments."""
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SC = ROOT / "ops/e2e/vm/types/small-computer.sh"


def function(src, name):
    start = src.index(f"\n{name}() {{") + 1
    return src[start:src.index("\n}\n", start) + 3]


def bash(script):
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)


class RealNode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        self.src = SC.read_text()

    def tearDown(self):
        self.tmp.cleanup()

    def initramfs(self, env):
        return bash('ssh() { printf "%%s\\n" "$@"; }\n%s\nVM_WORK=%s VM_PORT=2222 %s sc_initramfs true'
                    % (function(self.src, "sc_initramfs"), self.work, env))

    def test_the_initramfs_of_a_real_machine_is_reached_at_its_address_and_held_to_its_key(self):
        (self.work / "initramfs_known_hosts").write_text("192.0.2.10 ssh-ed25519 AAAAexamplehost\n")
        p = self.initramfs("RUN_HOST=ubuntu@192.0.2.10 RUN_HOST_KEY=/lab/key")
        args = p.stdout.split("\n")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("root@192.0.2.10", args)
        self.assertEqual(args[args.index("-p") + 1], "22")
        self.assertEqual(args[args.index("-i") + 1], "/lab/key")
        self.assertIn("StrictHostKeyChecking=yes", args)
        self.assertIn("UserKnownHostsFile=%s/initramfs_known_hosts" % self.work, args)

    def test_a_real_machine_whose_dropbear_key_was_not_read_is_not_reached(self):
        p = self.initramfs("RUN_HOST=ubuntu@192.0.2.10 RUN_HOST_KEY=/lab/key")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("no dropbear host key read on 192.0.2.10", p.stdout)
        self.assertNotIn("root@192.0.2.10", p.stdout)

    def test_the_vm_initramfs_is_reached_as_before(self):
        args = self.initramfs("").stdout.split("\n")
        self.assertIn("root@127.0.0.1", args)
        self.assertEqual(args[args.index("-p") + 1], "2222")
        self.assertEqual(args[args.index("-i") + 1], "%s/key" % self.work)
        self.assertIn("UserKnownHostsFile=/dev/null", args)

    def test_a_real_machine_needs_its_tang_address_before_anything_runs(self):
        # type_preflight runs before the run reaches the machine, so a real machine with no
        # TANG_HOST or TANG_BIND is refused before its root is touched.
        where = function(self.src, "sc_tang_where")
        for env in ("RUN_HOST=ubuntu@192.0.2.10", "RUN_HOST=ubuntu@192.0.2.10 TANG_HOST=198.51.100.7",
                    "RUN_HOST=ubuntu@192.0.2.10 TANG_BIND=198.51.100.7"):
            p = bash("%s\n%s sc_tang_where" % (where, env))
            self.assertNotEqual(p.returncode, 0, env)
            self.assertIn("needs TANG_HOST and TANG_BIND", p.stdout)
        for env in ("", "RUN_HOST=ubuntu@192.0.2.10 TANG_HOST=198.51.100.7 TANG_BIND=0.0.0.0"):
            self.assertEqual(bash("%s\n%s sc_tang_where" % (where, env)).returncode, 0, env)
        self.assertIn("sc_tang_where || return 1", function(self.src, "type_preflight"))
        self.assertIn("sc_tang_where || return 1", function(self.src, "sc_tang"))

    def test_tang_listens_where_the_machine_reaches_it(self):
        tang = function(self.src, "sc_tang")
        self.assertIn('TANG_PORT="${TANG_PORT:-', tang)
        self.assertIn("TCP-LISTEN:$TANG_PORT,bind=${TANG_BIND:-127.0.0.1}", tang)
        self.assertIn("${TANG_HOST:-10.0.2.2}", tang)
        self.assertIn("TANG_URL=http://${TANG_HOST:-10.0.2.2}:$TANG_PORT", function(self.src, "sc_bind_tang"))

    def test_the_initramfs_admits_the_key_the_run_reaches_the_machine_with(self):
        prepare = function(self.src, "sc_prepare")
        self.assertIn("""'$(cat "$KEY_PUB")' > /etc/dropbear/initramfs/authorized_keys""", prepare)
        self.assertIn("dropbearkey -y -f /etc/dropbear/initramfs/dropbear_ed25519_host_key", prepare)


if __name__ == "__main__":
    unittest.main()
