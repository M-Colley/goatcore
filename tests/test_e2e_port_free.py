"""ops/e2e/port-free.sh: the hermetic tier's check that nothing listens on the registry's port.

docker run -p 443:443 binds every address, so a listener on any address (all IPv4,
loopback only, IPv6) must count as taken; the old probe connected to 127.0.0.1 only.
Each case binds a real listening socket on a free high port and runs the script on it.
"""
import shutil
import socket
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/port-free.sh"
PREREQS = ROOT / "ops/e2e/prereqs.sh"


def run(*args, env=None):
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, timeout=30, env=env)


def listener(family, address):
    s = socket.socket(family, socket.SOCK_STREAM)
    if family == socket.AF_INET6:
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
    s.bind((address, 0))
    s.listen(1)
    return s


def ipv6():
    if not socket.has_ipv6:
        return False
    try:
        listener(socket.AF_INET6, "::1").close()
        return True
    except OSError:
        return False


@unittest.skipUnless(shutil.which("ss"), "needs ss (iproute2), as the hermetic tier does")
class PortFree(unittest.TestCase):
    def assert_taken(self, family, address):
        s = listener(family, address)
        try:
            port = s.getsockname()[1]
            p = run(str(port))
        finally:
            s.close()
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn(f"port {port} is in use:", p.stdout)
        self.assertIn(f":{port}", p.stdout.splitlines()[1])

    def test_a_listener_on_every_ipv4_address_is_in_use(self):
        self.assert_taken(socket.AF_INET, "0.0.0.0")

    def test_a_listener_on_loopback_only_is_in_use(self):
        self.assert_taken(socket.AF_INET, "127.0.0.1")

    @unittest.skipUnless(ipv6(), "no IPv6 on this machine")
    def test_an_ipv6_only_listener_is_in_use(self):
        # docker's -p 443:443 binds [::]:443 too, so an IPv6-only holder stops it as well.
        self.assert_taken(socket.AF_INET6, "::")

    def test_a_port_nothing_listens_on_is_free(self):
        s = listener(socket.AF_INET, "127.0.0.1")
        port = s.getsockname()[1]
        s.close()
        p = run(str(port))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(p.stdout, "")

    def test_bad_usage(self):
        for args in ([], ["443x"], [""]):
            self.assertEqual(run(*args).returncode, 2, args)

    def test_without_ss_it_refuses_rather_than_calling_the_port_free(self):
        p = subprocess.run(["/bin/bash", str(SCRIPT), "443"], capture_output=True, text=True, timeout=30,
                           env={"PATH": "/nonexistent"})
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("ss is missing", p.stderr)


class PrereqsUseIt(unittest.TestCase):
    def test_prereqs_checks_443_with_port_free_and_not_a_loopback_connect(self):
        text = PREREQS.read_text()
        self.assertIn("port-free.sh' 443", text)
        self.assertNotIn("/dev/tcp/127.0.0.1/443", text)


if __name__ == "__main__":
    unittest.main()
