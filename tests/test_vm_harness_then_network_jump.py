#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --then network-jump: a network-gear jump box joins the founder's site.

Its group is NETWORK-JUMP alone, which nothing reaches (ADR 1280), so join-node finishes
it at the LAN address its line in the type's inventory declares (GB-432). Its play and
role are goatstuff's at the commit the jump box's VM type pins, and the pause image
stands in for the connector's. Each piece is run here as the harness writes it."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
TYPE = ROOT / "ops/e2e/vm/types/network-jump.sh"


class ThenNetworkJump(unittest.TestCase):
    src = SCRIPT.read_text()

    def leg(self):
        start = self.src.index('if [ -z "$STOPPED" ] && [ "$THEN" = network-jump ]; then')
        return self.src[start:self.src.index('\n  fi\n', self.src.index("nj-doctor-target", start))]

    def run_lines(self, prelude, lines):
        """The leg's lines, with on_laptop printing what it would send."""
        script = 'on_laptop() { printf "%s\\n" "$1"; }\nSTOPPED=""\n' + prelude + "\n" + "\n".join(lines) + '\necho "STOPPED=$STOPPED"\n'
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)

    def test_then_takes_network_jump_with_a_joining_site(self):
        case = re.search(r'case "\$THEN" in\n.*?\nesac', self.src, re.S).group(0)
        for jsite, rc, says in (("beta", 0, "2 3 6"), ("", 2, "--then network-jump needs --joiner-site")):
            script = f'die() {{ echo "$*" >&2; exit 2; }}\nTHEN=network-jump; JSITE={jsite}; OBS_N=4; BG_N=5; NJ_N=6; HOSTS="2 3"\n{case}\necho "$HOSTS"\n'
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, rc, p.stderr)
            self.assertIn(says, p.stdout + p.stderr)

    def test_the_founders_spire_server_is_bound_on_its_lan_address_before_the_standup(self):
        """GB-490: the jump box's agent attests to the founder's server over the LAN they
        share. The founder's own host_vars declare it, before the standup builds the
        server; a joining site, which takes the founder's group_vars, keeps loopback."""
        block = re.search(r'\nif \[ "\$THEN" = network-jump \]; then\n(.*?)\nfi\n', self.src, re.S)
        self.assertIsNotNone(block, "the network-jump SPIRE bind declaration")
        self.assertLess(block.start(), self.src.index("step founder-to-10 "), "declared before the standup")
        for then, want in (("network-jump", True), ("obs", False)):
            with tempfile.TemporaryDirectory() as home:
                script = f'on_laptop() {{ bash -c "$1"; }}\nDECLS=()\nNET=zagros; THEN={then}\n' + block.group(0) + '\necho "${#DECLS[@]}"\n'
                p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, env={"HOME": home, "PATH": "/usr/bin:/bin"})
                self.assertEqual(p.returncode, 0, p.stderr)
                hv = Path(home) / "goatcore/ops/ansible/host_vars/mgmt-zagros-01.yml"
                self.assertEqual(hv.exists(), want, then)
                if want:
                    self.assertEqual(yaml.safe_load(hv.read_text()), {"spire_server_bind_address": "10.88.0.2"})
                    self.assertEqual(p.stdout.strip(), "1")
        self.assertNotIn("spire_server_bind_address", self.src[:block.start()].split("zz-vm-founder.yml", 1)[-1].split("\nEOF\n", 1)[0], "not in the founder's group_vars")

    def test_the_pins_are_the_vm_types_and_the_declarations_parse(self):
        body = self.leg().splitlines()
        lines = [l.strip() for l in body if l.strip().startswith(("GS_REF=", "GS_IMAGE=", "case \"$GS_REF", "NJG="))]
        lines += [l.strip() for l in body if "inventory/$NET-network-jump.ini" in l and "on_laptop" in l]
        prelude = f'HERE={ROOT}/ops/e2e/vm; NET=zagros; NJ=zagros-network-jump-1; NJ_ADDR=10.88.0.6; NB_VERSION=0.75.1; NJ_USER=ubuntu; NJ_FAMILY=host-class'
        p = self.run_lines(prelude, lines)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("STOPPED=\n", p.stdout, p.stdout)
        ref = re.search(r"^GOATSTUFF_REF=([0-9a-f]{40})$", TYPE.read_text(), re.M).group(1)
        image = re.search(r'^STAND_IN_IMAGE="(.*)"$', TYPE.read_text(), re.M).group(1)
        sent = p.stdout.split("\n")[0]
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ops/ansible/group_vars/zagros_hosts").mkdir(parents=True)
            (Path(d) / "ops/ansible/inventory").mkdir(parents=True)
            r = subprocess.run(["bash", "-c", sent.replace("cd ~/goatcore/ops/ansible", f"cd {d}/ops/ansible")], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((Path(d) / "ops/ansible/inventory/zagros-network-jump.ini").read_text(),
                             "[zagros_network_jump_hosts]\nzagros-network-jump-1 ansible_host=10.88.0.6 ansible_user=ubuntu\n")
            v = yaml.safe_load((Path(d) / "ops/ansible/group_vars/zagros_network_jump_hosts/vars.yml").read_text())
            self.assertEqual(v["herd_connector_image"], image)
            self.assertEqual(v["netbird_version"], "0.75.1")
            self.assertEqual(v["site_id"], "zagros", "mesh-enroll-host.yml finds the goatnet's root by it")
            self.assertTrue(v["herd_connector_enabled"])
            self.assertEqual((Path(d) / "ops/ansible/group_vars/zagros_hosts/zz-vm-founder.yml").read_text(), "has_network_jump_node: true\n")
        self.assertIn(ref, subprocess.run(["bash", "-c", f"sed -n 's/^GOATSTUFF_REF=//p' {TYPE}"], capture_output=True, text=True).stdout)

    def test_the_goatstuff_fetch_is_valid_shell_and_holds_the_pinned_commit(self):
        line = next(l.strip() for l in self.leg().splitlines() if "git init -q" in l)
        p = self.run_lines("GS_REF=f878cab5cb20d541d1c13baf462ee632980fb1e4", [line])
        self.assertEqual(p.returncode, 0, p.stderr)
        sent = p.stdout.split("\n")[0]
        self.assertEqual(subprocess.run(["bash", "-n", "-c", sent], capture_output=True, text=True).returncode, 0, sent)
        self.assertIn('[ "$(git -C $d rev-parse HEAD)" = f878cab5cb20d541d1c13baf462ee632980fb1e4 ]', sent)

    def test_the_class_is_declared_at_the_founder_and_the_join_is_finished_at_the_declared_address(self):
        body = self.leg()
        self.assertLess(body.index("network-jump: {}}}"), body.index('step "nj-join-$n"'))
        self.assertIn("--class network-jump --address $NJ_ADDR --from $n --to $n", body)
        self.assertIn("join-node $NET$MODEARG --site $NET --node $NJ --class network-jump", body, "--mode reaches this leg too")
        self.assertLess(body.index('if [ "$n" = 13 ]; then'), body.index('step "nj-join-$n"'))
        self.assertIn("for n in $(seq 1 15)", body, "through phase 15's rows, the mesh row among them")
        self.assertIn("the pause image", body)


if __name__ == "__main__":
    unittest.main()
