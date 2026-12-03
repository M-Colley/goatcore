#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --then first-bite: a first-bite machine joins the founder's site (gate J20).

join-node mints its key with FIRST-BITE alone (ADR 1284) and refuses before the machine
changes unless the site's rule intents let PLATFORM-ADMIN reach FIRST-BITE on SSH
(GB-431), so the harness adds the class as for a simple boundary (class_acl, tested
there). Here: the leg's order, each declaration edit run against the line the harness
writes, the release row it adds to the run's own pins, the machine's capture link in
the seed, the doctor step run as step wraps it, and the groups check with the database
stood in for."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
TYPE = ROOT / "ops/e2e/vm/types/first-bite.sh"


def sh(script, cwd=None, stdin=None, env=None):
    return subprocess.run(["bash", "-c", script], cwd=cwd, input=stdin, env=env, capture_output=True, text=True, timeout=60)


class ThenFirstBite(unittest.TestCase):
    src = SCRIPT.read_text()

    def leg(self):
        start = self.src.index('if [ -z "$STOPPED" ] && [ "$THEN" = first-bite ]; then')
        return self.src[start:self.src.index('\n  fi\n', self.src.index("host_step bt-groups", start))]

    def heredoc_after(self, b, marker):
        start = b.index("\n", b.index(marker)) + 1
        return b[start:b.index("\nEOF", start)] + "\n"

    def pins(self):
        out = sh(f'for v in FB_PIN FB_amd64 FB_arm64; do sed -n "s/^$v=\\"\\(.*\\)\\"$/\\1/p" {TYPE}; done').stdout.split()
        self.assertEqual(len(out), 3, out)
        return out

    def test_then_takes_first_bite_with_a_joining_site(self):
        case = re.search(r'case "\$THEN" in\n.*?\nesac', self.src, re.S).group(0)
        for jsite, rc, says in (("beta", 0, "2 3 11"), ("", 2, "--then first-bite needs --joiner-site")):
            p = sh(f'die() {{ echo "$*" >&2; exit 2; }}\nTHEN=first-bite; JSITE={jsite}; OBS_N=4; BG_N=5; NJ_N=6; SB_N=7; FB_N=8; TP_N=9; VG_N=10; BT_N=11; HOSTS="2 3"\n{case}\necho "$HOSTS"\n')
            self.assertEqual(p.returncode, rc, p.stderr)
            self.assertIn(says, p.stdout + p.stderr)
        self.assertIn('BT_N=11; BT_ADDR="10.88.0.$BT_N"', self.src)
        self.assertIn('BT="$NET-first-bite-1"', self.src)
        self.assertIn("network-tap|first-bite]]", self.src)

    def test_the_acl_pins_and_class_come_before_the_first_join_and_every_phase_runs(self):
        b = self.leg()
        join = b.index('step "bt-join-$n"')
        for s in ("first-bite: {}}}", "class_acl FIRST-BITE ", "step bt-acl", "host_vars/$BT.yml", "  first-bite:\n    opt_in: true",
                  "opt_in: \\[first-bite\\]", "      - $BTG", "sign_intent_script bt-sign-intent.py", "step bt-pins"):
            self.assertLess(b.index(s), join, s)
        self.assertIn("for n in $(seq 1 15)", b)
        self.assertIn("--class first-bite --address $BT_ADDR --from $n --to $n", b)
        self.assertIn("grep -q ^first_bite_release: ops/ansible/group_vars/$BTG/pins.yml", b)
        self.assertLess(b.index('step "bt-join-$n"'), b.index("step bt-doctor-target"))
        self.assertLess(b.index("step bt-doctor-target"), b.index("host_step bt-groups bt_groups"))

    def test_the_class_is_declared_at_the_founders_site(self):
        line = next(l for l in self.leg().splitlines() if "sed -i 's/^" in l and "first-bite: {}}}" in l)
        cmd = re.search(r'on_laptop "(cd ~/goatcore && sed .*?goatbuilder\.yaml)"', line).group(1)
        cmd = cmd.replace("$NET", "zagros").replace("\\$", "$").replace("cd ~/goatcore && ", "")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/goatbuilder/goatbuilder.yaml"
            f.parent.mkdir(parents=True)
            f.write_text("    sites:\n      - {name: zagros, role: founder, classes: {core: {}}}\n")
            p = sh(cmd, d)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(f.read_text(), "    sites:\n      - {name: zagros, role: founder, classes: {core: {}, first-bite: {}}}\n")

    def test_the_type_files_pin_is_what_the_leg_reads(self):
        pin, amd64, arm64 = self.pins()
        self.assertRegex(pin, r"^USAREUR-AF/first-bite@v[0-9.]+@sha256:[0-9a-f]{64}$")
        self.assertRegex(amd64, r"^first-bite-.*x86_64.*\.tar\.gz$")
        self.assertRegex(arm64, r"^first-bite-.*aarch64.*\.tar\.gz$")
        case = re.search(r'    case "\$BT_PIN \$BT_AMD64 \$BT_ARM64" in .*? esac', self.leg()).group(0)
        for args, stopped in (((pin, amd64, arm64), ""), (("", amd64, arm64), "the pin of types/first-bite.sh")):
            p = sh(f'STOPPED=""; BT_PIN="{args[0]}"; BT_AMD64="{args[1]}"; BT_ARM64="{args[2]}"\n{case}\necho "$STOPPED"\n')
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn(stopped, p.stdout)
            self.assertEqual(bool(p.stdout.strip()), bool(stopped))

    def test_the_release_row_is_appended_to_the_runs_pins_once(self):
        b = self.leg()
        line = next(l for l in b.splitlines() if "cat >> ops/pins/fleet-pins.yaml" in l)
        cmd = re.search(r'on_laptop "(cd ~/goatcore && .*?fleet-pins\.yaml)"', line).group(1).replace("cd ~/goatcore && ", "")
        pin, amd64, arm64 = self.pins()
        body = self.heredoc_after(b, "cat >> ops/pins/fleet-pins.yaml").replace("$BT_PIN", pin).replace("$BT_AMD64", amd64).replace("$BT_ARM64", arm64)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/pins/fleet-pins.yaml"
            f.parent.mkdir(parents=True)
            f.write_text((ROOT / "ops/pins/fleet-pins.yaml").read_text())
            for _ in range(2):
                p = sh(cmd, d, stdin=body)
                self.assertEqual(p.returncode, 0, p.stderr)
            table = yaml.safe_load(f.read_text())
            row = table["components"]["first-bite"]
            self.assertEqual(f.read_text().count("\n  first-bite:\n"), 1)
            self.assertTrue(row["opt_in"])
            self.assertEqual(row["var"], "first_bite_release")
            self.assertEqual(row["artifact_type"], "release")
            self.assertEqual(row["fleet"], pin)
            self.assertEqual(row["release"]["files"], {"amd64": amd64, "arm64": arm64})
            self.assertEqual(row["release"]["bundle"], "attestation")
            # Every row the public pins carry is kept as it is.
            public = yaml.safe_load((ROOT / "ops/pins/fleet-pins.yaml").read_text())["components"]
            self.assertEqual({k: v for k, v in table["components"].items() if k != "first-bite"}, public)
        # The row is the one the first-bite VM type renders for its own pins.
        t = TYPE.read_text()
        for key in ("var: first_bite_release", "artifact_type: release", "rollback: pin-revert", "checksums: SHA256SUMS",
                    "bundle: attestation", "signer: https://github.com/USAREUR-AF/first-bite/.github/workflows/release.yml"):
            self.assertIn(key, t)
            self.assertIn(key, body)

    def test_first_bite_is_listed_and_the_machines_group_is_a_member_once(self):
        lines = [l for l in self.leg().splitlines() if "lite-pins.yaml" in l and "sed -i" in l]
        cmds = [re.search(r'on_laptop "(cd ~/goatcore && .*?lite-pins\.yaml)"', l).group(1) for l in lines]
        self.assertEqual(len(cmds), 2, lines)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/pins/lite-pins.yaml"
            f.parent.mkdir(parents=True)
            f.write_text("goatnets:\n# BEGIN goatlite zagros\n  zagros:\n    members:\n      - zagros_hosts\n# END goatlite zagros\ncomponents: {}\n")
            for _ in range(2):
                for c in cmds:
                    c = (c.replace("$BTG", "zagros_first_bite_hosts").replace("${NET}", "zagros").replace("$NET", "zagros")
                         .replace("\\$", "$").replace("cd ~/goatcore && ", ""))
                    p = sh(c, d)
                    self.assertEqual(p.returncode, 0, p.stderr)
            net = yaml.safe_load(f.read_text())["goatnets"]["zagros"]
            self.assertEqual(net["opt_in"], ["first-bite"])
            self.assertEqual(sorted(net["members"]), ["zagros_first_bite_hosts", "zagros_hosts"])
            self.assertEqual(f.read_text().count("zagros_first_bite_hosts"), 1)

    def test_the_machine_is_declared_on_a_checkout_without_host_vars(self):
        b = self.leg()
        marker = "cat > host_vars/$BT.yml"
        line = b[b.rindex("\n", 0, b.index(marker)) + 1:b.index("\n", b.index(marker))]
        cmd = re.search(r'on_laptop "(.*)" <<EOF', line).group(1)
        # The harness expands its variables where it calls on_laptop, in double quotes.
        for k, v in (("$BTG", "zagros_first_bite_hosts"), ("$BT_ADDR", "10.88.0.11"), ("$BT", "zagros-first-bite-1"),
                     ("$NET", "zagros"), ("$NB_VERSION", "0.0.0"), ('\\"', '"')):
            cmd = cmd.replace(k, v)
        body = self.heredoc_after(b, marker)
        with tempfile.TemporaryDirectory() as home:
            ans = Path(home, "goatcore/ops/ansible")
            (ans / "inventory").mkdir(parents=True)
            (ans / "inventory/mgmt-hosts.ini").write_text("[zagros_hosts]\n")
            env = {"HOME": home, "PATH": "/usr/bin:/bin"}
            p = sh(cmd, stdin=body, env=env)
            self.assertEqual(p.returncode, 0, p.stderr)
            hv = yaml.safe_load((ans / "host_vars/zagros-first-bite-1.yml").read_text())
            self.assertEqual(hv, {"first_bite_interface": "tap0", "first_bite_dictionary": "weather-station"})
            gv = yaml.safe_load((ans / "group_vars/zagros_first_bite_hosts/vars.yml").read_text())
            self.assertEqual(gv, {"site_id": "zagros", "platform_family": "host-class", "netbird_version": "0.0.0"})
            self.assertIn("[zagros_first_bite_hosts]\nzagros-first-bite-1 ansible_host=10.88.0.11 ansible_user=ubuntu\n",
                          (ans / "inventory/mgmt-hosts.ini").read_text())
        # A host-class amd64 VM: the first-bite type accepts the family; the VM type declares the same.
        types = yaml.safe_load((ROOT / "ops/goatbuilder/targets/first-bite.yaml").read_text())
        self.assertIn("host-class", types["families"])
        self.assertEqual(types["mesh_groups"], ["FIRST-BITE"])
        self.assertIn("first_bite_interface: tap0\nfirst_bite_dictionary: weather-station", TYPE.read_text())

    def test_the_seed_names_the_capture_link_and_qemu_gives_it_no_far_end(self):
        start = self.src.index("BT_NET=()")
        block = self.src[start:self.src.index("\nfi\n", start)]
        with tempfile.TemporaryDirectory() as d:
            script = (f'set -eu\n. {ROOT}/ops/e2e/vm/vm.sh\nR={d}; THEN=first-bite; VM_IMAGE=img; BT_N=11; BT=zagros-first-bite-1\n'
                      f'mkdir -p $R/seed-$BT; printf "version: 2\\nethernets:\\n  lan:\\n    set-name: lan0\\n" > $R/seed-$BT/network-config\n'
                      'qemu-img() { :; }; seed() { :; }; xorriso() { :; }\n' + block + '\nfi\nprintf "%s\\n" "${BT_NET[@]}"\n')
            p = sh(script)
            self.assertEqual(p.returncode, 0, p.stderr)
            net = yaml.safe_load((Path(d) / "seed-zagros-first-bite-1/network-config").read_text())["ethernets"]
            self.assertEqual({k: v.get("set-name") for k, v in net.items()}, {"lan": "lan0", "tap0": "tap0"})
            self.assertEqual(net["tap0"]["match"]["macaddress"], "52:54:00:00:00:01")  # opsec-allow: QEMU's own prefix
            self.assertTrue(net["tap0"]["optional"])
            args = p.stdout.rstrip("\n").split("\n")
            self.assertIn("hubport,id=t1,hubid=1", args)
            self.assertFalse(any("dgram" in a for a in args), args)
        self.assertIn('[ "$THEN" != first-bite ] || boot "$BT" "$R/bt.qcow2" "$BT_N" "$BT_MEM" 2 "" "${BT_NET[@]}"', self.src)

    def test_the_doctor_step_runs_as_step_wraps_it(self):
        line = next(l for l in self.leg().splitlines() if "step bt-doctor-target" in l)
        arg = re.search(r'step bt-doctor-target "(.*?)" \|\| STOPPED', line).group(1)
        self.assertNotIn("'", arg)
        amd64 = self.pins()[1]
        rows = (f"PASS  first-bite zagros-first-bite-1  installed and capturing: {amd64} is in place\n"
                "PASS  mesh zagros-first-bite-1  connected\n")
        for text, rc, want in ((rows, 0, 0), (rows + "FAIL  first-bite zagros-first-bite-1  not capturing\n", 0, 1),
                               (rows, 1, 1), (rows.replace(amd64, "other.tar.gz"), 0, 1)):
            with tempfile.TemporaryDirectory() as d:
                Path(d, "goatcore").mkdir()
                Path(d, "bin").mkdir()
                Path(d, "rows").write_text(text)
                gb = Path(d, "bin/goatbuilder")
                gb.write_text(f"#!/bin/sh\ncat {d}/rows\nexit {rc}\n")
                gb.chmod(0o755)
                a = (arg.replace("$NET", "zagros").replace("$BT_AMD64", amd64).replace("$BT", "zagros-first-bite-1")
                     .replace("/tmp/bt-doctor.txt", f"{d}/bt-doctor.txt"))
                script = (f'on_laptop() {{ HOME={d} PATH={d}/bin:/usr/bin:/bin bash -c "$*"; }}\n'
                          f'run() {{ on_laptop "bash -lc \'cd ~/goatcore && timeout 60 $1\'"; }}\n'
                          f'run "{a}"\n')
                p = sh(script)
                self.assertEqual(p.returncode != 0, bool(want), (text, rc, p.stdout + p.stderr))

    def run_groups(self, db_out, rc=0):
        start = self.src.index("bt_groups() {")
        fn = self.src[start:self.src.index("\n}\n", start) + 3]
        with tempfile.TemporaryDirectory() as d:
            script = (f'R={d}; BT=zagros-first-bite-1; UPN=ZAGROS\n'
                      f'on_laptop() {{ cat > {d}/sql; printf "%b" {db_out!r}; return {rc}; }}\n' + fn + 'bt_groups; rc=$?\n'
                      f'cat {d}/sql >&2; exit $rc\n')
            return sh(script)

    def test_the_machines_peer_is_in_first_bite_alone(self):
        p = self.run_groups("zagros-first-bite-1: ZAGROS-FIRST-BITE\n")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("WHERE p.meta_hostname = 'zagros-first-bite-1'", p.stderr)
        self.assertIn("FILTER (WHERE g.name <> 'All')", p.stderr)
        for out in ("zagros-first-bite-1: ZAGROS-FIRST-BITE,ZAGROS-INFRA\n", "zagros-first-bite-1: \n", "",
                    "zagros-first-bite-1: ZAGROS-FIRST-BITE\nzagros-first-bite-1: ZAGROS-FIRST-BITE\n"):
            self.assertEqual(self.run_groups(out).returncode, 1, out)
        self.assertEqual(self.run_groups("zagros-first-bite-1: ZAGROS-FIRST-BITE\n", rc=1).returncode, 1)


if __name__ == "__main__":
    unittest.main()
