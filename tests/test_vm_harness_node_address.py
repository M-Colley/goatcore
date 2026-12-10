#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --node-address USER@ADDRESS: the --then machine of network-tap or
network-jump is a real machine, not a VM (gate rows J22 and J16 on hardware).

Here: the option's checks, run as the harness runs them; no VM made or booted for the
real machine; its link to the lab's segment (node-link.py) set up and taken down again
with the machine stood in for; the laptop reaching it as its own user; the tap's
declaration for a VM and for a real tap, read as YAML; and the real tap's checks."""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
LAB_MAC = "52:54:00:00:09:02"  # opsec-allow: QEMU's own prefix


def sh(script, cwd=None, env=None):
    return subprocess.run(["bash", "-c", script], cwd=cwd, capture_output=True, text=True, timeout=60,
                          env={**os.environ, **(env or {})})


def function(src, name):
    start = src.index(f"\n{name}() {{") + 1
    return src[start:src.index("\n}\n", start) + 3]


class NodeAddress(unittest.TestCase):
    src = SCRIPT.read_text()

    def checks(self):
        start = self.src.index("# --node-address: the --then machine is the real machine named")
        return self.src[start:self.src.index("\nfi\n", start) + 4]

    def run_checks(self, then, real, env=None):
        p = sh('die() { echo "$*" >&2; exit 2; }\nTHEN=%s; REAL=%s; SEG=23310; TP_N=9; NJ_N=6; BG_N=5; FB_N=8\n%s\n'
               'echo "n=$REAL_N tp=$TP_USER nj=$NJ_USER mode=$TAP_MODE ports=$TAP_PORTS port=$LINK_PORT mgmt=$TAP_MGMT"\n'
               'echo "bg=$BG_USER oob=$BG_OOB fb=$FB_USER"\n'
               % (then, real, self.checks()), env=env)
        return p.returncode, p.stdout + p.stderr

    def test_without_the_option_every_machine_is_a_vm_reached_as_ubuntu(self):
        rc, out = self.run_checks("network-tap", '""')
        self.assertEqual(rc, 0, out)
        self.assertIn("n= tp=ubuntu nj=ubuntu", out)

    def test_a_real_tap_takes_its_address_and_ports(self):
        rc, out = self.run_checks("network-tap", "ubuntu@192.0.2.10", {"FOUNDER_TAP_PORTS": "enx001122334455 eth1"})
        self.assertEqual(rc, 0, out)
        self.assertIn("n=9 tp=ubuntu nj=ubuntu mode=listen ports=enx001122334455 eth1 port=23510", out)
        rc, out = self.run_checks("network-jump", "ubuntu@192.0.2.10")
        self.assertEqual(rc, 0, out)
        self.assertIn("n=6 tp=ubuntu nj=ubuntu", out)

    def test_a_real_tap_takes_its_management_port(self):
        rc, out = self.run_checks("network-tap", "ubuntu@192.0.2.10", {"FOUNDER_TAP_PORTS": "eth1"})
        self.assertEqual(rc, 0, out)
        self.assertIn("mgmt=lan0", out)
        rc, out = self.run_checks("network-tap", "ubuntu@192.0.2.10",
                                  {"FOUNDER_TAP_PORTS": "eth1", "FOUNDER_TAP_MANAGEMENT": "ens5"})
        self.assertEqual(rc, 0, out)
        self.assertIn("mgmt=ens5", out)
        for bad, want in (("eth 0", "FOUNDER_TAP_MANAGEMENT is one interface name"),
                          ("eth1", "FOUNDER_TAP_MANAGEMENT is not one of FOUNDER_TAP_PORTS")):
            rc, out = self.run_checks("network-tap", "ubuntu@192.0.2.10",
                                      {"FOUNDER_TAP_PORTS": "eth1", "FOUNDER_TAP_MANAGEMENT": bad})
            self.assertEqual(rc, 2, out)
            self.assertIn(want, out)

    def test_a_real_break_glass_machine_takes_its_address_and_out_of_band_interface(self):
        # Gate row J14 on hardware: the real machine joins in place of the bg VM, and
        # its second interface, named by the person, is the out-of-band one.
        rc, out = self.run_checks("breakglass", '""')
        self.assertEqual(rc, 0, out)
        self.assertIn("bg=ubuntu oob=oob0", out)
        rc, out = self.run_checks("breakglass", "ubuntu@192.0.2.10", {"FOUNDER_OOB_INTERFACE": "ens6"})
        self.assertEqual(rc, 0, out)
        self.assertIn("n=5 ", out)
        self.assertIn("bg=ubuntu oob=ens6", out)
        for oob in ("", "ens 6", "e" * 16):
            rc, out = self.run_checks("breakglass", "ubuntu@192.0.2.10", {"FOUNDER_OOB_INTERFACE": oob})
            self.assertEqual(rc, 2, (oob, out))
            self.assertIn("needs FOUNDER_OOB_INTERFACE", out)

    def test_a_real_federation_boundary_takes_its_address(self):
        # Gate row J9 on hardware: the real machine joins in place of the fb VM.
        rc, out = self.run_checks("federation-boundary", '""')
        self.assertEqual(rc, 0, out)
        self.assertIn("fb=ubuntu", out)
        rc, out = self.run_checks("federation-boundary", "ubuntu@192.0.2.10")
        self.assertEqual(rc, 0, out)
        self.assertIn("n=8 ", out)
        self.assertIn("fb=ubuntu", out)

    def test_the_real_federation_boundary_is_declared_as_reached(self):
        self.assertIn('if [ "$THEN" = federation-boundary ] && [ -z "$REAL" ]; then', self.src)
        self.assertIn('[ "$THEN" != federation-boundary ] || [ -n "$REAL" ] || boot "$FB"', self.src)
        self.assertIn("BG_FAMILY=$REAL_FAMILY; FB_FAMILY=$REAL_FAMILY", self.src)
        for s in ("$FB ansible_host=$FB_ADDR ansible_user=$FB_USER", "platform_family: $FB_FAMILY"):
            self.assertIn(s, self.src)
        self.assertIn('if [ -n "$REAL" ]; then real_disk "$FBG"; else lab_disk_unencrypted "$FBG"; fi', self.src)

    def test_the_real_break_glass_machine_is_declared_as_reached(self):
        self.assertIn('if [ "$THEN" = breakglass ] && [ -z "$REAL" ]; then', self.src)
        self.assertIn('[ "$THEN" != breakglass ] || [ -n "$REAL" ] || boot bg', self.src)
        self.assertIn("TP_FAMILY=$REAL_FAMILY; NJ_FAMILY=$REAL_FAMILY; BG_FAMILY=$REAL_FAMILY", self.src)
        for s in ("ansible_host=$BG_ADDR ansible_user=$BG_USER", "platform_family: $BG_FAMILY", "breakglass_oob_interface: $BG_OOB"):
            self.assertIn(s, self.src)
        self.assertIn('[ -n "$STOPPED" ] || if [ -n "$REAL" ]; then real_disk "$BGG"; else lab_disk_unencrypted "$BGG"; fi', self.src)
        # The record says why the encryption check reads UNKNOWN for the machine it ran on.
        self.assertIn('[ -z "$REAL" ] || BG_ROOT_SAYS="the real machine\'s disk is left as it is and not measured (GB-481)"', self.src)
        self.assertIn("encryption check: $BG_ROOT_SAYS, so it reads UNKNOWN", self.src)

    def test_the_user_is_the_lab_projects_first_reach_account(self):
        # join-node reaches every new machine as the project's deploy.ssh_user, the
        # lab's ubuntu: a real machine reached as another account fails its phase 2.
        self.assertIn("deploy: {ssh_user: ubuntu}", self.src)
        for then in ("network-jump", "network-tap"):
            rc, out = self.run_checks(then, "goatnet@192.0.2.10", {"FOUNDER_TAP_PORTS": "eth1 eth2"})
            self.assertEqual(rc, 2, out)
            self.assertIn("the lab's first-reach account, ubuntu", out)
            self.assertIn("NOPASSWD sudo", out)

    def test_what_the_option_refuses(self):
        tap = {"FOUNDER_TAP_PORTS": "eth1 eth2"}
        for then, real, env, says in (
                ("obs", "ubuntu@192.0.2.10", {}, "takes the machine of --then network-tap, network-jump, breakglass or federation-boundary"),
                ("network-tap", "192.0.2.10", tap, "is <user>@<IPv4 address>"),
                ("network-tap", "ubuntu@pi.example.org", tap, "is <user>@<IPv4 address>"),
                ("network-tap", "ubuntu@192.0.2.10", {}, "needs FOUNDER_TAP_PORTS"),
                ("network-tap", "ubuntu@192.0.2.10", {"FOUNDER_TAP_PORTS": "eth1", "FOUNDER_TAP_MODE": "inline"},
                 "inline needs two ports"),
                ("network-tap", "ubuntu@192.0.2.10", {**tap, "FOUNDER_TAP_MODE": "mirror"}, "is listen or inline"),
                ("network-tap", "ubuntu@192.0.2.10", {**tap, "FOUNDER_NODE_LINK_PORT": "x"}, "is a UDP port")):
            rc, out = self.run_checks(then, real, env)
            self.assertEqual(rc, 2, (then, real, env, out))
            self.assertIn(says, out)

    def test_no_vm_is_made_or_booted_for_the_real_machine(self):
        self.assertIn('if [ "$THEN" = network-jump ] && [ -z "$REAL" ]; then qemu-img create', self.src)
        self.assertIn('if [ "$THEN" = network-tap ] && [ -z "$REAL" ]; then', self.src)
        self.assertIn('[ "$THEN" != network-jump ] || [ -n "$REAL" ] || boot nj', self.src)
        self.assertIn('[ "$THEN" != network-tap ] || [ -n "$REAL" ] || boot tp', self.src)

    def test_the_laptop_reaches_each_machine_as_its_user(self):
        f = function(self.src, "host_user")
        p = sh(f + 'REAL=goatnet@192.0.2.10; REAL_N=9; REAL_USER=goatnet\nfor h in 2 3 9; do host_user $h; done\n'
                   'REAL=""; host_user 9\n')
        self.assertEqual(p.stdout.split(), ["ubuntu", "ubuntu", "goatnet", "ubuntu"])
        self.assertIn('$(host_user "$h")@10.88.0.$h', self.src)
        for s in ("ansible_host=$TP_ADDR ansible_user=$TP_USER", "ansible_host=$NJ_ADDR ansible_user=$NJ_USER",
                  "ssh -o BatchMode=yes -o ConnectTimeout=10 $TP_USER@$TP_ADDR", "ssh -o BatchMode=yes -o ConnectTimeout=10 $NJ_USER@$NJ_ADDR",
                  "platform_family: $TP_FAMILY", "platform_family: $NJ_FAMILY"):
            self.assertIn(s, self.src)
        self.assertNotIn("ubuntu@$TP_ADDR", self.src)
        self.assertNotIn("ubuntu@$NJ_ADDR", self.src)

    def test_the_link_is_set_up_and_taken_down_on_the_machine(self):
        link, unlink = function(self.src, "real_node_link"), function(self.src, "real_node_unlink")
        with tempfile.TemporaryDirectory() as d:
            Path(d, "laptop-admin.pub").write_text("ssh-ed25519 AAAAlaptop lab\n")
            stub = (f'HERE={ROOT}/ops/e2e/vm; RECORD={d}; WORK={d}; REAL=goatnet@127.0.0.1; REAL_ADDR=127.0.0.1; REAL_N=9\n'
                    'SEG=23310; LINK_PORT=$(python3 -c "import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind((\'127.0.0.1\', 0)); print(s.getsockname()[1])"); PIDS=()\n'
                    "mac() { printf '52:54:00:00:%02x:%02x' \"$1\" \"$2\"; }\n"
                    f'on_real() {{ n=$(ls {d}/call-* 2>/dev/null | wc -l); printf "%s\\n" "$*" > {d}/call-$n; cat > {d}/stdin-$n; '
                    f'case "$*" in *device-tree*) printf "board: Raspberry Pi 5 Model B Rev 1.1\\narch: aarch64\\nroot: /dev/mapper/rootfs\\n";; esac; }}\n')
            # The segment process is killed only once it has printed its line: killed
            # before Python has started, it would leave the log empty.
            ready = (f'for _ in $(seq 400); do grep -q "^node-link segment:" {d}/node-link-segment.log 2>/dev/null && break; '
                     'sleep 0.05; done\n')
            p = sh(stub + link + unlink + 'real_node_link; rc=$?; echo "rc=$rc family=$REAL_FAMILY"\n' + ready
                   + 'kill "${PIDS[@]}"; wait 2>/dev/null\nreal_node_unlink\n')
            self.assertIn("rc=0 family=small-computer", p.stdout, p.stderr)
            calls = [Path(d, f"call-{i}").read_text() for i in range(6)]
            stdin = [Path(d, f"stdin-{i}").read_text() for i in range(6)]
            self.assertIn("tee /usr/local/lib/goat-lab-link/node-link.py", calls[0])
            self.assertEqual(stdin[0], (ROOT / "ops/e2e/vm/node-link.py").read_text())
            self.assertIn("tee /etc/systemd/system/goat-lab-link.service", calls[1])
            self.assertRegex(stdin[1], rf"tap --dev lan0 --mac {LAB_MAC} --address 10\.88\.0\.9/24 "
                                       r"--peer 127\.0\.0\.1:\d+ --listen 0\.0\.0\.0:\d+\n")
            self.assertIn("authorized_keys", calls[2])
            self.assertEqual(stdin[2], "ssh-ed25519 AAAAlaptop lab\n")
            self.assertIn("systemctl enable -q goat-lab-link", calls[3])
            self.assertIn("board: Raspberry Pi 5", Path(d, "real-node.txt").read_text())
            self.assertIn("disable -q --now goat-lab-link", calls[5])
            self.assertIn('grep -vxF "$k" ~/.ssh/authorized_keys', calls[5])
            self.assertEqual(stdin[5], "ssh-ed25519 AAAAlaptop lab\n")
            self.assertIn("node-link segment: 230.0.0.1:23310 <-> 127.0.0.1:", Path(d, "node-link-segment.log").read_text())

    def test_the_real_machine_keeps_its_link_only_on_a_kept_run(self):
        f = function(self.src, "finish")
        self.assertIn('[ -z "$REAL" ] || echo "kept: $REAL keeps goat-lab-link', f)
        self.assertIn('[ -z "$REAL" ] || real_node_unlink', f)
        self.assertLess(f.index("real_node_unlink"), f.index('rm -f "$R"/*.qcow2'))

    def test_the_host_key_is_never_accepted_unseen(self):
        f = function(self.src, "on_real")
        self.assertIn("StrictHostKeyChecking=yes", f)
        self.assertIn("BatchMode=yes", f)
        self.assertNotIn("accept-new", f)
        self.assertNotIn("UserKnownHostsFile=/dev/null", f)


class RealDisk(unittest.TestCase):
    """A real machine's disk is left as it is: its group declares the exclusion
    (GB-481), so join-node does not manage it, and the record says so."""
    src = SCRIPT.read_text()

    def test_both_legs_declare_the_real_machines_disk_unmanaged(self):
        for group, helper in (("NJG", "real_disk"), ("TPG", "real_disk_unmanaged")):
            self.assertIn(f'[ -n "$STOPPED" ] || if [ -n "$REAL" ]; then {helper} "${group}"; '
                          f'else lab_disk_unencrypted "${group}"; fi', self.src)

    def test_the_helper_declares_the_exclusion_and_records_it(self):
        body = function(self.src, "real_disk_unmanaged")
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            (home / "goatcore/ops/ansible/group_vars").mkdir(parents=True)
            p = sh('on_laptop() { HOME=%s bash -c "$1"; }\nDECLS=()\nREAL=ubuntu@192.0.2.10\n%s'
                   'real_disk_unmanaged zagros_network_jump_hosts && printf "%%s\\n" "${DECLS[@]}"\n' % (home, body))
            self.assertEqual(p.returncode, 0, p.stderr)
            f = home / "goatcore/ops/ansible/group_vars/zagros_network_jump_hosts/zz-real-disk.yml"
            self.assertEqual(yaml.safe_load(f.read_text()), {"luks_volumes_mgmt_host": []})
            self.assertIn("not managed by this run", f.read_text())
            self.assertIn("join-node is told not to manage it", p.stdout)
            self.assertIn("real-node.txt", p.stdout)


class JumpBoxListeners(unittest.TestCase):
    """With --then network-jump, the real machine is read before any VM is made: a TCP
    listener that phase 15's network-jump-accepts-only-ssh counts stops the run in its
    first seconds, not after the founder's standup. The verdict is the row's own command,
    read from the manifest; the machine is stood in for by stand-in sudo, ss and ip."""
    src = SCRIPT.read_text()

    def listeners(self, ss, ip="true\n"):
        with tempfile.TemporaryDirectory() as d:
            for name, body in (("sudo", '[ "$1" = -n ] && shift\nexec "$@"\n'), ("ss", ss), ("ip", ip)):
                Path(d, name).write_text("#!/bin/sh\n" + body)
                Path(d, name).chmod(0o700)
            p = sh(f"HERE={ROOT}/ops/e2e/vm\non_real() {{ PATH={d}:/usr/bin:/bin bash -c \"$1\"; }}\n"
                   + function(self.src, "real_node_listeners") + "real_node_listeners; echo rc=$?\n")
        return p.stdout + p.stderr

    @staticmethod
    def ss(*lines):
        body = "".join("LISTEN 0 128 %s 0.0.0.0:* %s\\n" % pair for pair in lines)
        return 'case "$1" in -V) exit 0 ;; esac\nprintf \'%%b\' \'%s\'\n' % body

    def test_a_machine_with_only_ssh_passes(self):
        out = self.listeners(self.ss(("0.0.0.0:22", 'users:(("sshd",pid=1,fd=3))'),
                                     ("127.0.0.53%lo:53", 'users:(("systemd-resolve",pid=2,fd=3))')))
        self.assertIn("rc=0", out)

    def test_another_tcp_listener_stops_the_run_naming_its_port_and_process(self):
        out = self.listeners(self.ss(("0.0.0.0:22", 'users:(("sshd",pid=1,fd=3))'),
                                     ("*:9123", 'users:(("chrony_exporter",pid=5,fd=3))'),
                                     ("192.0.2.10:8080", 'users:(("python3",pid=6,fd=3))')))
        self.assertIn("rc=1", out)
        self.assertIn("2 besides SSH", out)
        self.assertIn("*:9123 chrony_exporter", out)
        self.assertIn("192.0.2.10:8080 python3", out)
        self.assertNotIn(":22 sshd", out)

    def test_the_meshs_own_resolver_is_neither_counted_nor_listed(self):
        ip = "printf '9: wt0    inet 100.127.0.5/16 brd 100.127.255.255 scope global wt0\\n'\n"
        nb = 'users:(("netbird",pid=8,fd=4))'
        out = self.listeners(self.ss(("0.0.0.0:22", 'users:(("sshd",pid=1,fd=3))'), ("100.127.0.5:53", nb)), ip=ip)
        self.assertIn("rc=0", out)
        out = self.listeners(self.ss(("100.127.0.5:53", nb), ("*:9753", 'users:(("ntp-health-agen",pid=9,fd=3))')), ip=ip)
        self.assertIn("rc=1", out)
        self.assertIn("1 besides SSH", out)
        self.assertIn("*:9753 ntp-health-agen", out)
        self.assertNotIn("netbird", out)

    def test_a_machine_that_cannot_be_read_is_not_a_pass(self):
        self.assertIn("rc=2", self.listeners('echo nothing >&2; exit 1\n'))

    def test_the_verdict_is_the_rows_own_command_and_runs_before_any_vm(self):
        f = function(self.src, "real_node_listeners")
        self.assertIn("ops/validation/acceptance-tests.yaml", f.replace("$HERE/../..", "ops"))
        self.assertIn("network-jump-accepts-only-ssh", f)
        call = '[ "$THEN" != network-jump ] || [ -z "$REAL" ] || real_node_listeners'
        self.assertIn(call, self.src)
        self.assertLess(self.src.index(call), self.src.index("qemu-img create"))

class TapDeclaration(unittest.TestCase):
    src = SCRIPT.read_text()

    def decl(self, env):
        p = sh(function(self.src, "tap_decl") + "tap_decl\n", env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return yaml.safe_load(p.stdout)

    def test_the_vm_tap_is_declared_as_before(self):
        self.assertEqual(self.decl({"REAL": ""}), {
            "tap": {"mode": "listen", "source": "bypass-relay", "ports": ["tap0", "tap1"], "management": "lan0"},
            "goatrope_record": {"ports": ["tap0", "tap1"], "filter": "", "file_mb": 5, "files": 4},
            "tap_watchdog_module": "i6300esb"})

    def test_a_real_tap_is_declared_from_its_ports_and_mode(self):
        d = self.decl({"REAL": "goatnet@192.0.2.10", "TAP_MODE": "inline", "TAP_PORTS": "enx001122334455 eth1",
                       "TAP_WATCHDOG": ""})
        self.assertEqual(d["tap"], {"mode": "inline", "ports": ["enx001122334455", "eth1"], "management": "lan0"})
        self.assertEqual(d["goatrope_record"]["ports"], ["enx001122334455", "eth1"])
        self.assertNotIn("tap_watchdog_module", d)
        d = self.decl({"REAL": "goatnet@192.0.2.10", "TAP_MODE": "listen", "TAP_PORTS": "eth1", "TAP_WATCHDOG": "bcm2835_wdt"})
        self.assertEqual(d["tap"], {"mode": "listen", "source": "bypass-relay", "ports": ["eth1"], "management": "lan0"})
        self.assertEqual(d["tap_watchdog_module"], "bcm2835_wdt")

    def test_a_real_tap_is_managed_on_the_port_its_default_route_leaves_by(self):
        d = self.decl({"REAL": "ubuntu@192.0.2.10", "TAP_MODE": "listen", "TAP_PORTS": "mirror0", "TAP_WATCHDOG": "softdog",
                       "TAP_MGMT": "ens5"})
        self.assertEqual(d["tap"]["management"], "ens5")
        self.assertEqual(d["goatrope_record"]["ports"], ["mirror0"])

    def test_a_real_tap_runs_doctor_live_and_goatrope_check_and_names_the_bench_session(self):
        start = self.src.index('if [ -z "$STOPPED" ] && [ "$THEN" = network-tap ]; then')
        leg = self.src[start:self.src.index("\n  fi\n", self.src.index("tp-feed-tap-stopped", start))]
        real = leg[leg.index("    else\n      # A real tap"):]
        self.assertIn("doctor --target network-tap --site $NET --node $TP --all --live\"", real)
        self.assertIn("host_step tp-goatrope-check tp_goatrope_check", real)
        self.assertIn("ops/e2e/bench/tap-run.sh", real)
        for vm_only in ("tp_machine", "tp_silent", "TP_FEED", "tp_stop"):
            self.assertNotIn(vm_only, real)
        self.assertIn('[ -n "$STOPPED" ] || if [ -n "$REAL" ]; then real_disk_unmanaged "$TPG"; else lab_disk_unencrypted "$TPG"; fi', leg)
        self.assertIn('cat > host_vars/$TP.yml" < <(tap_decl)', leg)


if __name__ == "__main__":
    unittest.main()
