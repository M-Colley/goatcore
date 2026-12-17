#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --then network-tap: a network tap joins the founder's site (gate J21).

join-node mints its key with TAP alone (ADR 1275 2b) and refuses before the machine
changes unless the site's rule intents let PLATFORM-ADMIN reach TAP on SSH (GB-431), so
the harness adds the class as for a simple boundary (class_acl, tested there). Here: the
leg's order, each declaration edit run against the line the harness writes, the tap's
declaration read as join-node and goatrope read it, its two wired links in the seed,
and each check of the row run with the tap and the laptop stood in for."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")


def sh(script, cwd=None):
    return subprocess.run(["bash", "-c", script], cwd=cwd, capture_output=True, text=True, timeout=60)


class ThenNetworkTap(unittest.TestCase):
    src = SCRIPT.read_text()

    def leg(self):
        start = self.src.index('if [ -z "$STOPPED" ] && [ "$THEN" = network-tap ]; then')
        return self.src[start:self.src.index('\n  fi\n', self.src.index("tp-feed-tap-stopped", start))]

    def functions(self):
        start = self.src.index("# The network tap's checks (gate J21)")
        return self.src[start:self.src.index("# node_diag <step>", start)]

    def test_then_takes_network_tap_with_a_joining_site(self):
        case = re.search(r'case "\$THEN" in\n.*?\nesac', self.src, re.S).group(0)
        for jsite, rc, says in (("beta", 0, "2 3 9"), ("", 2, "--then network-tap needs --joiner-site")):
            p = sh(f'die() {{ echo "$*" >&2; exit 2; }}\nTHEN=network-tap; JSITE={jsite}; OBS_N=4; BG_N=5; NJ_N=6; SB_N=7; FB_N=8; TP_N=9; HOSTS="2 3"\n{case}\necho "$HOSTS"\n')
            self.assertEqual(p.returncode, rc, p.stderr)
            self.assertIn(says, p.stdout + p.stderr)

    def test_the_acl_pins_and_class_come_before_the_first_join_and_every_phase_runs(self):
        b = self.leg()
        join = b.index('step "tp-join-$n"')
        for s in ("network-tap: {}}}", "class_acl TAP ", "step tp-acl", "opt_in: \\[goatrope\\]", "      - $TPG",
                  "step tp-pins", "host_vars/$TP.yml"):
            self.assertLess(b.index(s), join, s)
        self.assertIn("for n in $(seq 1 15)", b)
        self.assertIn("--class network-tap --address $TP_ADDR --from $n --to $n", b)
        self.assertIn("grep -q ^goatrope_release: ops/ansible/group_vars/$TPG/pins.yml", b)
        self.assertIn("sign_intent_script tp-sign-intent.py", b)

    def test_the_row_checks_follow_doctor_in_order(self):
        b = self.leg()
        order = [b.index(s) for s in ("step tp-doctor-target", "host_step tp-machine", "host_step tp-goatrope-check",
                                      "host_step tp-sends-nothing", "host_step tp-feed-1 ", "host_step tp-feed-2 ",
                                      "host_step tp-feed-not-across", "host_step tp-recorded-1", "host_step tp-recorded-2",
                                      "host_step tp-stopped", "host_step tp-feed-tap-stopped")]
        self.assertEqual(order, sorted(order))
        self.assertIn('host_step tp-feed-not-across "${TP_FEED[@]}" --from 1a --to 2a --expect 0', b)

    def test_the_class_is_declared_at_the_founders_site(self):
        line = next(l for l in self.leg().splitlines() if "sed -i 's/^" in l and "network-tap: {}}}" in l)
        cmd = re.search(r'on_laptop "(cd ~/goatcore && sed .*?goatbuilder\.yaml)"', line).group(1)
        cmd = cmd.replace("$NET", "zagros").replace("\\$", "$").replace("cd ~/goatcore && ", "")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/goatbuilder/goatbuilder.yaml"
            f.parent.mkdir(parents=True)
            f.write_text("    sites:\n      - {name: zagros, role: founder, classes: {core: {}}}\n")
            p = sh(cmd, d)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(f.read_text(), "    sites:\n      - {name: zagros, role: founder, classes: {core: {}, network-tap: {}}}\n")

    def test_goatrope_is_listed_and_the_taps_group_is_a_member_once(self):
        lines = [l for l in self.leg().splitlines() if "lite-pins.yaml" in l and "sed -i" in l]
        cmds = [re.search(r'on_laptop "(cd ~/goatcore && .*?lite-pins\.yaml)"', l).group(1) for l in lines]
        self.assertEqual(len(cmds), 2, lines)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/pins/lite-pins.yaml"
            f.parent.mkdir(parents=True)
            f.write_text("goatnets:\n# BEGIN goatlite zagros\n  zagros:\n    members:\n      - zagros_hosts\n# END goatlite zagros\ncomponents: {}\n")
            for _ in range(2):
                for c in cmds:
                    c = (c.replace("$TPG", "zagros_network_tap_hosts").replace("${NET}", "zagros").replace("$NET", "zagros")
                         .replace("\\$", "$").replace("cd ~/goatcore && ", ""))
                    p = sh(c, d)
                    self.assertEqual(p.returncode, 0, p.stderr)
            net = yaml.safe_load(f.read_text())["goatnets"]["zagros"]
            self.assertEqual(net["opt_in"], ["goatrope"])
            self.assertEqual(sorted(net["members"]), ["zagros_hosts", "zagros_network_tap_hosts"])
            self.assertEqual(f.read_text().count("zagros_network_tap_hosts"), 1)

    def test_the_declaration_step_writes_the_taps_host_vars_on_a_checkout_without_host_vars(self):
        # The tree has group_vars and no host_vars, so the step makes host_vars itself.
        self.assertFalse((ROOT / "ops/ansible/host_vars").exists())
        b = self.leg()
        line = b[b.rindex("\n", 0, b.index("cat > host_vars/$TP.yml")) + 1:b.index("\n", b.index("cat > host_vars/$TP.yml"))]
        cmd = re.search(r'on_laptop "(.*)" < <\(tap_decl\)', line).group(1)
        body = self.vm_tap_decl()
        with tempfile.TemporaryDirectory() as home:
            ans = Path(home, "goatcore/ops/ansible")
            (ans / "inventory").mkdir(parents=True)
            (ans / "inventory/mgmt-hosts.ini").write_text("[zagros_hosts]\n")
            env = {"HOME": home, "PATH": "/usr/bin:/bin", "TPG": "zagros_network_tap_hosts",
                   "TP": "zagros-network-tap-1", "TP_ADDR": "10.88.0.9", "NET": "zagros", "NB_VERSION": "0.0.0",
                   "TP_USER": "ubuntu", "TP_FAMILY": "host-class"}
            p = subprocess.run(["bash", "-c", cmd], input=body, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(yaml.safe_load((ans / "host_vars/zagros-network-tap-1.yml").read_text())["tap"]["mode"], "listen")

    def vm_tap_decl(self):
        # The VM's declaration: tap_decl with no real machine (--node-address).
        start = self.src.index("\ntap_decl() {") + 1
        p = sh("REAL=\n" + self.src[start:self.src.index("\n}\n", start) + 3] + "tap_decl\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def test_the_taps_declaration_is_listen_on_its_two_links_with_its_watchdog(self):
        b = self.leg()
        self.assertIn('cat > host_vars/$TP.yml" < <(tap_decl)', b)
        hv = yaml.safe_load(self.vm_tap_decl())
        self.assertEqual(hv["tap"], {"mode": "listen", "source": "bypass-relay", "ports": ["tap0", "tap1"], "management": "lan0"})
        self.assertEqual(hv["goatrope_record"]["ports"], ["tap0", "tap1"])
        self.assertEqual(hv["tap_watchdog_module"], "i6300esb")
        # A host-class amd64 VM: the network-tap type accepts the family.
        types = yaml.safe_load((ROOT / "ops/goatbuilder/targets/network-tap.yaml").read_text())
        self.assertIn("host-class", types["families"])
        self.assertIn("platform_family: $TP_FAMILY", b)
        self.assertIn("REAL_FAMILY=host-class; TP_FAMILY=host-class; NJ_FAMILY=host-class", self.src)
        # The seed names lan0 the LAN interface, which carries management.
        self.assertIn("set-name: lan0", self.src)

    def test_the_seed_names_the_two_links_and_qemu_carries_their_far_ends_and_the_watchdog(self):
        start = self.src.index("TP_NET=()")
        block = self.src[start:self.src.index("\nfi\n", start)]
        with tempfile.TemporaryDirectory() as d:
            script = (f'set -eu\n. {ROOT}/ops/e2e/vm/vm.sh\nR={d}; THEN=network-tap; REAL=; VM_IMAGE=img; TP_N=8; TP_FAREND=23410\n'
                      f'mkdir -p $R/seed-tp; printf "version: 2\\nethernets:\\n  lan:\\n    set-name: lan0\\n" > $R/seed-tp/network-config\n'
                      'qemu-img() { :; }; seed() { :; }; xorriso() { :; }\n' + block + '\nfi\nprintf "%s\\n" "${TP_NET[@]}"\n')
            p = sh(script)
            self.assertEqual(p.returncode, 0, p.stderr)
            net = yaml.safe_load((Path(d) / "seed-tp/network-config").read_text())["ethernets"]
            self.assertEqual({k: v.get("set-name") for k, v in net.items()}, {"lan": "lan0", "tap0": "tap0", "tap1": "tap1"})
            self.assertEqual(net["tap0"]["match"]["macaddress"], "52:54:00:00:00:01")  # opsec-allow: QEMU's own prefix
            self.assertTrue(net["tap1"]["optional"])
            args = p.stdout.rstrip("\n").split("\n")
            self.assertIn("hubport,id=t1,hubid=1", args)
            self.assertIn("e1000,netdev=t2,mac=52:54:00:00:00:02", args)  # opsec-allow: QEMU's own prefix
            # Far end a of link 1 is the base + 10, its peer the base + 11 (tap-farend.py's layout).
            self.assertTrue(any("local.port=23420," in a and "remote.port=23421" in a for a in args), args)
            self.assertEqual(args[-4:], ["-device", "i6300esb", "-action", "watchdog=none"])

    def run_fn(self, fn, tap_out, rc=0, extra=""):
        with tempfile.TemporaryDirectory() as d:
            script = (f'R={d}; RECORD={d}; HERE={ROOT}/ops/e2e/vm; TP_FAREND=23410; TP_ADDR=10.88.0.9\n' + self.functions()
                      + f'tp_on() {{ cat > /dev/null; printf "%s" {tap_out!r}; return {rc}; }}\n'
                      + f'on_laptop() {{ cat > /dev/null; printf "%s" {tap_out!r}; return {rc}; }}\n' + extra + fn + "\n")
            return sh(script)

    def test_what_phase_13_put_on_the_tap_is_read_back(self):
        good = "tcpdump install ok installed\nethtool install ok installed\nloaded at boot: i6300esb\nwatchdog device: /dev/watchdog0\n"
        self.assertEqual(self.run_fn("tp_machine", good).returncode, 0)
        p = self.run_fn("tp_machine", good.replace("loaded at boot: i6300esb", "loaded at boot: "))
        self.assertEqual(p.returncode, 1)
        self.assertIn("missing: loaded at boot: i6300esb", p.stdout)
        self.assertEqual(self.run_fn("tp_machine", good, rc=1).returncode, 1)

    def test_a_tap_that_sent_a_frame_fails(self):
        self.assertEqual(self.run_fn("tp_silent", "frames sent by tap0, tap1: before 3 4 , after 3 4 \nno frame sent\n").returncode, 0)
        self.assertEqual(self.run_fn("tp_silent", "frames sent by tap0, tap1: before 3 4 , after 3 5 \n").returncode, 1)

    def test_a_tap_counter_that_cannot_be_read_is_not_silence(self):
        # The check's own commands, run here as the tap runs them (sh -eu), on files that
        # stand for its counters.
        for ports, rc in (("tap0 tap1", 0), ("tap0", 1), ("tap1", 1), ("", 1)):
            extra = (f'for i in {ports}; do mkdir -p "$R/$i/statistics"; echo 7 > "$R/$i/statistics/tx_packets"; done\n'
                     'tp_on() { sed -e "s#/sys/class/net#$R#g" -e "s/^sleep 30$/:/" | sh -eu; }\n')
            p = self.run_fn("tp_silent", "", extra=extra)
            self.assertEqual(p.returncode, rc, (ports, p.stdout, p.stderr))
            self.assertEqual("no frame sent" in p.stdout, rc == 0, (ports, p.stdout))

    def test_the_recording_counts_each_port(self):
        log = "run 0123456789abcdef: 500 frames from end 1a, counted at end 1b\n"
        counted = "port tap0: 500 frames of run 0123456789abcdef\nport tap1: 0 frames of run 0123456789abcdef\n"
        write_log = f'printf "%s" {log!r} > "$RECORD/tp-feed-1.log"\n'
        ok = self.run_fn('tp_recorded tp-feed-1 "port tap0: 500 frames" "port tap1: 0 frames"', counted, extra=write_log)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        bad = self.run_fn('tp_recorded tp-feed-1 "port tap0: 500 frames" "port tap1: 0 frames"',
                          counted.replace("tap0: 500", "tap0: 499"), extra=write_log)
        self.assertEqual(bad.returncode, 1)
        none = self.run_fn('tp_recorded tp-feed-1 "port tap0: 500 frames"', counted)
        self.assertEqual(none.returncode, 1)
        self.assertIn("no run id", none.stdout)

    def test_the_tap_must_be_stopped_before_the_last_feed(self):
        self.assertEqual(self.run_fn("tp_stop", "tap0 down\ntap1 down\nthe tap is stopped\n").returncode, 0)
        self.assertEqual(self.run_fn("tp_stop", "tap0 down\ntap1 up\nthe tap is stopped\n").returncode, 1)
        self.assertEqual(self.run_fn("tp_stop", "tap0 down\ntap1 down\na recorder still runs\n").returncode, 1)

    def test_doctor_passes_only_when_every_refusal_is_the_unencrypted_root(self):
        line = next(l for l in self.leg().splitlines() if "step tp-doctor-target" in l)
        check = re.search(r'cat /tmp/tp-doctor\.txt; (.*?)" \|\| STOPPED', line).group(1)
        check = check.replace('\\"', '"').replace("\\$", "$").replace("$TP", "zagros-network-tap-1")
        base = ("ok    tap zagros-network-tap-1: listen from a bypass-relay, fail-open: ...\n"
                "PASS  tap zagros-network-tap-1 listen  tap0, tap1 in no bridge, and every frame they would send is dropped\n"
                "PASS  tap zagros-network-tap-1 watchdog  a hardware watchdog restarts a hung machine\n"
                "FAIL  tap zagros-network-tap-1 root  the root is not encrypted, and the type requires it\n")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "tp-doctor.txt"
            for text, rc in ((base, 0), (base + "FAIL  tap zagros-network-tap-1 silent  a frame was sent\n", 1),
                             (base.replace("FAIL  tap zagros-network-tap-1 root", "PASS  tap zagros-network-tap-1 root"), 1),
                             (base.replace("a hardware watchdog restarts a hung machine", "no watchdog"), 1)):
                out.write_text(text)
                p = sh(check.replace("/tmp/tp-doctor.txt", str(out)))
                self.assertEqual(p.returncode, rc, text)


    def test_the_doctor_step_runs_as_step_wraps_it(self):
        # step runs its command inside single quotes on the laptop (bash -lc '...'), so a
        # single quote in it ends the quoting; the doctor step runs whole against a doctor
        # that prints the rows the step reads.
        line = next(l for l in self.leg().splitlines() if "step tp-doctor-target" in l)
        arg = re.search(r'step tp-doctor-target "(.*?)" \|\| STOPPED', line).group(1)
        self.assertNotIn("'", arg)
        wrap = self.src[self.src.index("step() {"):self.src.index("\n}\n", self.src.index("step() {"))]
        self.assertIn("on_laptop \"bash -lc 'cd ~/goatcore && timeout ${FOUNDER_STEP_TIMEOUT:-3600} $2'\"", wrap)
        rows = ("ok    tap zagros-network-tap-1: listen from a bypass-relay, fail-open: ...\n"
                "PASS  tap zagros-network-tap-1 listen  tap0, tap1 in no bridge, and every frame they would send is dropped\n"
                "PASS  tap zagros-network-tap-1 watchdog  a hardware watchdog restarts a hung machine\n"
                "FAIL  tap zagros-network-tap-1 root  the root is not encrypted, and the type requires it\n")
        with tempfile.TemporaryDirectory() as d:
            Path(d, "goatcore").mkdir()
            Path(d, "bin").mkdir()
            gb = Path(d, "bin/goatbuilder")
            gb.write_text("#!/bin/sh\nprintf '%s' " + repr(rows).replace("\\n", "\n") + "\n")
            gb.chmod(0o755)
            # bash -lc reads the system profile, which may set PATH afresh; the login
            # profile in HOME puts the stand-in first again, as a laptop's profile does.
            Path(d, ".bash_profile").write_text(f"PATH={d}/bin:$PATH\n")
            script = (f'NET=zagros; TP=zagros-network-tap-1; FOUNDER_STEP_TIMEOUT=60\n'
                      f'on_laptop() {{ HOME={d} PATH={d}/bin:/usr/bin:/bin bash -c "$*"; }}\n'
                      f'run() {{ on_laptop "bash -lc \'cd ~/goatcore && timeout $FOUNDER_STEP_TIMEOUT $2\'"; }}\n'
                      f'run tp-doctor-target "{arg}"\n')
            p = sh(script.replace("/tmp/tp-doctor.txt", f"{d}/tp-doctor.txt"))
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
