#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --then breakglass: a break-glass machine joins the founder's site.

join-node refuses a class its site does not declare in goatbuilder.yaml (GB-247), so
before the first `join-node --class breakglass` the harness adds `breakglass` to the
founder's classes, at that step only. The machine's second interface is its
out-of-band link (ADR 1114 section 5), written into its cloud-init network
configuration. Each edit is run here against what the harness writes."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")


class ThenBreakglass(unittest.TestCase):
    src = SCRIPT.read_text()

    def leg(self):
        start = self.src.index('if [ -z "$STOPPED" ] && [ "$THEN" = breakglass ]; then')
        return self.src[start:self.src.index("\n  fi\n", start)]

    def test_then_takes_obs_or_breakglass_and_nothing_else(self):
        # The case statement, run alone with each value.
        case = re.search(r'case "\$THEN" in\n.*?\nesac', self.src, re.S).group(0)
        for then, jsite, rc, says in (("breakglass", "", 2, "--then breakglass needs --joiner-site"), ("breakglass", "beta", 0, "2 3 5"),
                                      ("obs", "beta", 0, "2 3 4"), ("tap", "beta", 2, "--then takes obs, breakglass, network-jump, simple-boundary, vendor-gateway, goat-processors, federation-boundary, overlay, network-tap or first-bite")):
            script = (f'die() {{ echo "$*" >&2; exit 2; }}\nTHEN={then}; JSITE={jsite}; OBS_N=4; BG_N=5; HOSTS="2 3"\n'
                      + case + '\necho "$HOSTS"\n')
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, rc, p.stderr)
            self.assertIn(says, p.stdout + p.stderr)

    def test_the_class_is_declared_at_the_founder_before_the_first_join(self):
        body = self.leg()
        self.assertLess(body.index("breakglass: {}}}"), body.index('step "bg-join-$n"'))
        self.assertLess(body.index("has_breakglass_node: true"), body.index('step "bg-join-$n"'))
        # In the site's vars.yml, the file the acceptance values are generated from
        # (ops/validation/generate-values.py): in another file the mesh row read N/A.
        line = next(l for l in body.splitlines() if "has_breakglass_node: false" in l)
        cmd = re.search(r"(sed -i 's/\^has_breakglass_node.*?vars\.yml)\"", line).group(1).replace("${NET}", "zagros").replace("\\$", "$")
        with tempfile.TemporaryDirectory() as d:
            v = Path(d) / "group_vars/zagros_hosts/vars.yml"
            v.parent.mkdir(parents=True)
            v.write_text("goatnet_founder: true\nhas_breakglass_node: false\nbreakglass_absent_reason: >-\n  none\n")
            p = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("\nhas_breakglass_node: true\n", v.read_text())
        self.assertIn("--class breakglass --address $BG_ADDR --from $n --to $n", body)
        self.assertIn("for n in $(seq 1 15)", body, "through phase 15's acceptance rows, the mesh row among them")

    def test_the_edit_adds_breakglass_to_the_founder_and_nothing_else(self):
        line = next(l for l in self.leg().splitlines() if "sed -i 's/^" in l and "breakglass: {}}}" in l)
        cmd = re.search(r'on_laptop "(cd ~/goatcore && sed .*?goatbuilder\.yaml)"', line).group(1)
        cmd = cmd.replace("$NET", "zagros").replace("\\$", "$").replace("cd ~/goatcore && ", "")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/goatbuilder/goatbuilder.yaml"
            f.parent.mkdir(parents=True)
            f.write_text("    sites:\n      - {name: zagros, role: founder, classes: {core: {}}}\n"
                         "      - {name: beta, role: joiner, joins: zagros, classes: {core: {}}}\n")
            p = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            want = ("    sites:\n      - {name: zagros, role: founder, classes: {core: {}, breakglass: {}}}\n"
                    "      - {name: beta, role: joiner, joins: zagros, classes: {core: {}}}\n")
            self.assertEqual(f.read_text(), want)
            p = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True, timeout=30)
            self.assertEqual((p.returncode, f.read_text()), (0, want), "a second run changes nothing and still passes")

    def test_the_out_of_band_interface_is_a_second_link_above_the_lan(self):
        # The seed's network configuration, as seed() and the leg write it, parses and
        # gives the second interface DHCP at a route metric above the LAN's.
        seed = re.search(r"printf 'version: 2\\nethernets:.*?' \"\$\(mac \"\$3\" 2\)\" \"\$3\"", self.src).group(0)
        oob = re.search(r"printf '  oob:.*?' \"\$\(mac \"\$BG_N\" 1\)\"", self.src).group(0)
        script = ('mac() { printf "52:54:00:00:%02x:%02x" "$1" "$2"; }\nset -- x x 5; BG_N=5\n'
                  + seed.replace("printf", "printf", 1) + "\n" + oob + "\n")
        text = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=True).stdout
        net = yaml.safe_load(text)["ethernets"]
        self.assertEqual(net["lan"]["set-name"], "lan0")
        self.assertEqual(net["oob"]["set-name"], "oob0")
        self.assertEqual(net["oob"]["match"]["macaddress"], "52:54:00:00:05:01")  # opsec-allow: QEMU's own prefix
        self.assertTrue(net["oob"]["dhcp4"])
        self.assertEqual(net["oob"]["dhcp4-overrides"]["route-metric"], 2000)
        self.assertIn("routes", net["lan"], "the LAN keeps the default route")
        self.assertIn('boot bg "$R/bg.qcow2" "$BG_N" "$BG_MEM" 2 "net=198.51.100.0/24"', self.src)

    def test_the_machine_names_its_out_of_band_interface_and_the_record_names_the_stand_in(self):
        body = self.leg()
        self.assertIn("breakglass_oob_interface: $BG_OOB", body)
        self.assertIn("\nBG_OOB=oob0\n", self.src)
        # The host baseline installs the NetBird client only where the machine's group
        # declares it; without it phase 9 found no client (measured).
        self.assertIn('netbird_version: \\"$NB_VERSION\\"', body)
        # mesh-enroll-host.yml finds the goatnet's root by the machine's site; without it
        # the client was given no root and netbird up timed out at phase 10 (measured).
        self.assertIn("site_id: $NET\\n", body)
        self.assertIn("inventory/$NET-breakglass-nodes.ini", body)
        self.assertIn("the breakglass class at $NET in goatbuilder.yaml", body)
        self.assertIn("the break-glass machine's out-of-band bearer", body)

    def test_the_operator_machine_trusts_the_root_before_any_leg_without_assay(self):
        # Phase 15 of the leg runs the founder's own rows, and the relay row judges the
        # certificate by the system's trust: without 00-goatlite section 6's step the
        # row failed "self-signed certificate in certificate chain" (measured).
        cond = re.search(r'if \[ -z "\$STOPPED" \] && (.*?); then\n\s*step founder-trusts-root', self.src).group(1)
        for assay, then, want in (("0", "breakglass", 0), ("0", "obs", 0), ("1", "", 0), ("0", "", 1)):
            p = subprocess.run(["bash", "-c", f"ASSAY={assay}; THEN={then}; {cond}"], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, want, (assay, then))
        self.assertLess(self.src.index("step founder-trusts-root"), self.src.index('step "bg-join-$n"'))

    def test_doctor_target_passes_only_when_the_encryption_unknown_is_its_one_refusal(self):
        line = next(l for l in self.leg().splitlines() if "step bg-doctor-target" in l)
        cmd = re.search(r'step bg-doctor-target "(.*)" \|\| STOPPED=', line).group(1)
        cmd = cmd.replace('\\"', '"').replace("\\$", "$").replace("$NET", "zagros").replace("$BG", "zagros-breakglass-1")
        enc = "FAIL  encryption                  UNKNOWN \u2014 breakglass requires an encrypted root\n"
        ok = "ok    target                      breakglass at zagros\n"
        for out, want in ((ok + enc, 0), (ok + enc + "FAIL  plays                       1 missing\n", 1),
                          (ok + "FAIL  plays                       1 missing\n", 1), (ok, 1)):
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / "out").write_text(out)
                stub = Path(d) / "goatbuilder"
                stub.write_text(f'#!/usr/bin/env bash\ncat "{d}/out"; exit 1\n')
                stub.chmod(0o755)
                script = cmd.replace("/tmp/bg-doctor.txt", f"{d}/doctor.txt")
                p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                                   env={"PATH": f"{d}:/usr/bin:/bin"})
                self.assertEqual(p.returncode, want, out)
    def test_every_standup_and_join_node_the_harness_runs_takes_the_run_mode(self):
        # --mode reaches every leg: each goatbuilder standup and join-node line
        # passes $MODEARG (empty without --mode, " --mode <mode>" with it).
        runs = re.findall(r"goatbuilder -v --offline (?:--yes )?(?:standup|join-node) \$NET\S*", self.src)
        self.assertGreater(len(runs), 5)
        for r in runs:
            # a standup also names its site under --preset full ($SITEARG, empty under lite)
            self.assertTrue(r.endswith("$NET$MODEARG") or r.endswith("$NET$SITEARG$MODEARG"), r)
        self.assertIn("join-node $NET$MODEARG --site $NET --node $BG --class breakglass", self.leg())

if __name__ == "__main__":
    unittest.main()
