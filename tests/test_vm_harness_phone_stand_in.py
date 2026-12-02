#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --class phone --node-image debian-13: gate row J2's CI tier.

A Debian 13 cloud VM, held to the SHA-512 Debian published for its build, stands in
for a phone's Linux VM, and an adb on the laptop stands in for the phone's USB debug
bridge, so join-node runs --class phone --via usb. Phase 2 is the phone's own and is
not run. Each piece is run here as the harness writes it."""
import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")


class PhoneStandIn(unittest.TestCase):
    src = SCRIPT.read_text()

    def test_class_phone_needs_the_debian_image_and_a_joining_site(self):
        case = re.search(r'case "\$CLASS:\$NODE_IMAGE" in\n.*?\nesac', self.src, re.S).group(0)
        for cls, image, jsite, rc, says in (
            ("core", "", "", 0, ""), ("phone", "debian-13", "beta", 0, ""),
            ("phone", "debian-13", "", 2, "--class phone needs --joiner-site"),
            ("phone", "", "beta", 2, "--class takes core, or phone with --node-image debian-13"),
            ("core", "debian-13", "beta", 2, "--class takes core, or phone"),
            ("obs", "", "beta", 2, "--class takes core, or phone"),
        ):
            script = f'die() {{ echo "$*" >&2; exit 2; }}\nCLASS={cls}; NODE_IMAGE={image}; JSITE={jsite}\n{case}\n'
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, rc, f"{cls}:{image}:{jsite} {p.stderr}")
            self.assertIn(says, p.stderr)

    def test_the_debian_image_is_pinned_by_its_sha512(self):
        self.assertRegex(self.src, r'DEB_SHA512=[0-9a-f]{128}\n')
        self.assertRegex(self.src, r'DEB_BUILD=\d{8}-\d+;')
        self.assertIn('qemu-img create -q -f qcow2 -F qcow2 -b "$NODE_BASE" "$R/node.qcow2"', self.src)
        self.assertIn('NODE_BASE_DIGEST="sha512:$DEB_SHA512"', self.src)

    def adb(self, d):
        """The stand-in, written as the harness writes it, for a node at 10.88.0.3."""
        body = re.search(r'sudo tee /usr/local/bin/adb[^\n]*<<EOF[^\n]*\n(.*?)\nEOF\n', self.src, re.S).group(1)
        script = ('mac() { printf "52:54:00:00:%02x:%02x" "$1" "$2"; }\nNODE_ADDR=10.88.0.3; NODE_N=3\n'
                  'cat <<EOF\n' + body + '\nEOF\n')
        text = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=True).stdout
        path = Path(d) / "adb"
        path.write_text(text)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path

    def test_the_debug_bridge_stand_in_answers_what_phone_node_ssh_asks(self):
        with tempfile.TemporaryDirectory() as d:
            self.adb(d)
            env = dict(os.environ, PATH=f"{d}:{os.environ['PATH']}")
            p = subprocess.run(["bash", str(ROOT / "ops/scripts/phone-node-ssh.sh"), "--vm-address"],
                               capture_output=True, text=True, timeout=30, env=env)
            self.assertEqual((p.returncode, p.stdout), (0, "10.88.0.3\n"), p.stderr)
            p = subprocess.run([f"{d}/adb", "shell", "-n", "settings", "get", "global", "adb_enabled"],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 1, "anything else is refused, not answered")
            self.assertIn("adb stand-in: not answered", p.stderr)

    def test_the_join_runs_via_usb_without_phase_2_and_the_record_says_why(self):
        self.assertIn('REACH="--via usb"', self.src)
        self.assertIn('[ "$CLASS:$n" != phone:2 ] || continue', self.src)
        self.assertIn("--class $CLASS $REACH --from $n --to $n", self.src)
        self.assertIn('NOT_RUN+=("join-node phase 2: preparing the phone', self.src)
        self.assertIn("gate rows H7 and H8", self.src)

    def test_a_phone_is_declared_under_class_phone_and_a_core_is_not(self):
        # The config preflight gives a phone node its class's values only under
        # [class_phone] (GB-301 otherwise; measured in the tier's first run).
        line = next(l.strip() for l in self.src.splitlines() if "printf '\\n[$JG]\\n$NODE " in l)
        sets = "\n".join(l for l in self.src.splitlines() if l.startswith(("NODE_AT=", "[ \"$CLASS\" != phone ] || { NODE_AT")))
        for cls, want in (("phone", "\n[beta_hosts]\nbeta-phone-1 ansible_user=ubuntu site_name=beta-a router_role=A signal_uri=netbird.zagros.lan:443\n\n[class_phone]\nbeta-phone-1\n"),
                          ("core", "\n[beta_hosts]\nbeta-core-1 ansible_host=10.88.0.3 ansible_user=ubuntu site_name=beta-a router_role=A signal_uri=netbird.zagros.lan:443\n")):
            with tempfile.TemporaryDirectory() as d:
                inv = Path(d) / "goatcore/ops/ansible/inventory/mgmt-hosts.ini"
                inv.parent.mkdir(parents=True)
                inv.write_text("[mgmt_hosts:children]\n")
                script = (f'on_laptop() {{ HOME={d} bash -c "$1"; }}\nCLASS={cls}; NODE=beta-{cls}-1; NODE_ADDR=10.88.0.3; JG=beta_hosts; JSITE=beta; zone=zagros.lan\n'
                          + sets + "\n" + line + "\n")
                p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(inv.read_text(), "[mgmt_hosts:children]\nbeta_hosts\n" + want)

    def test_a_phones_inventory_line_carries_no_lan_address(self):
        line = next(l for l in self.src.splitlines() if "printf '\\n[$JG]\\n$NODE " in l)
        self.assertIn("$NODE ${NODE_AT}ansible_user=ubuntu", line)
        for cls, want in (("core", "ansible_host=10.88.0.3 "), ("phone", "")):
            script = f'NODE_ADDR=10.88.0.3; NODE=n; CLASS={cls}\n' + "\n".join(
                l for l in self.src.splitlines() if l.startswith(("NODE_AT=", '[ "$CLASS" != phone ] || { NODE_AT'))) + '\nprintf %s "$NODE_AT"'
            self.assertEqual(subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True).stdout, want)


if __name__ == "__main__":
    unittest.main()
