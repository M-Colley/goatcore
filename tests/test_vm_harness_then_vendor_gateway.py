#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --then vendor-gateway: a vendor gateway joins the founder's site (gate J19).

join-node mints its key with VENDOR-GATEWAY alone (ADR 1275 2f), and refuses before the
machine changes unless the site's taxonomy has the group and its rule intents let
PLATFORM-ADMIN reach it on SSH, one way (GB-431). A goatlite's ACL carries neither, so
the harness adds both, as a person adds a class. Phase 13 installs the picogrid-ecn
bridge only on a member group of a goatnet that lists the bridge and pins it, with the
goatnet's configuration of the bridge (GB-469). Here each declaration the harness
writes is run on a copy of the file it edits, and read as join-node and the bridge's
play read it."""
import importlib.util
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
TYPE = ROOT / "ops/goatbuilder/targets/vendor-gateway.yaml"
PINS = ROOT / "ops/pins/fleet-pins.yaml"
PLAY = ROOT / "ops/ansible/vendor-bridge-deploy.yml"


def renderer():
    spec = importlib.util.spec_from_file_location("goatlite_render", ROOT / "ops/scripts/goatlite-render.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sh(cmd, cwd, **kw):
    return subprocess.run(["bash", "-c", cmd], cwd=cwd, capture_output=True, text=True, timeout=30, **kw)


class ThenVendorGateway(unittest.TestCase):
    src = SCRIPT.read_text()

    def leg(self):
        start = self.src.index('if [ -z "$STOPPED" ] && [ "$THEN" = vendor-gateway ]; then')
        return self.src[start:self.src.index('\n  fi\n', self.src.index("step vg-track", start))]

    def heredoc(self, opener, end):
        body = self.leg()
        start = body.index("\n", body.index(opener)) + 1
        return body[start:body.index(f"\n{end}\n", start)]

    def laptop_cmd(self, *needles):
        line = next(l for l in self.leg().splitlines() if all(n in l for n in needles))
        return re.search(r'on_laptop "(cd ~/goatcore && .*?)"( <<|\s*\|\|)', line).group(1)

    def test_then_takes_vendor_gateway_with_a_joining_site(self):
        case = re.search(r'case "\$THEN" in\n.*?\nesac', self.src, re.S).group(0)
        for jsite, rc, says in (("beta", 0, "2 3 10"), ("", 2, "--then vendor-gateway needs --joiner-site")):
            script = (f'die() {{ echo "$*" >&2; exit 2; }}\nTHEN=vendor-gateway; JSITE={jsite}; '
                      f'OBS_N=4; BG_N=5; NJ_N=6; SB_N=7; FB_N=8; VG_N=10; HOSTS="2 3"\n{case}\necho "$HOSTS"\n')
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, rc, p.stderr)
            self.assertIn(says, p.stdout + p.stderr)

    def test_its_vm_has_an_address_of_its_own_and_is_made_and_booted(self):
        self.assertIn('VG_N=10; VG_ADDR="10.88.0.$VG_N"', self.src)
        numbers = re.findall(r'^([A-Z]+)_N=(\d+);', self.src, re.M)
        taken = [n for _, n in numbers]
        self.assertEqual(taken.count("10"), 1, numbers)
        self.assertIn('if [ "$THEN" = vendor-gateway ]; then qemu-img create -q -f qcow2 -F qcow2 -b "$VM_IMAGE" "$R/vg.qcow2" 30G; seed vg ubuntu "$VG_N"; fi', self.src)
        self.assertIn('[ "$THEN" != vendor-gateway ] || boot vg "$R/vg.qcow2" "$VG_N" "$VG_MEM" 2 ""', self.src)

    def test_the_class_reaches_join_nodes_acl_check_in_a_goatlites_declaration(self):
        r = renderer()
        f = {"name": "zagros", "upper": "ZAGROS"}
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for rel in ("ops/ansible/netbird_acl_taxonomy.yml", "ops/warrant/rule-intents/netbird-acl.yaml",
                        "ops/warrant/port-sets.yaml", "ops/warrant/generate.py", "ops/ansible/netbird_acl_matrix.yml"):
                (d / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / rel, d / rel)
            tax = d / "ops/ansible/netbird_acl_taxonomy.yml"
            intents = d / "ops/warrant/rule-intents/netbird-acl.yaml"
            t = tax.read_text().split("\n")
            at = next(i for i, l in enumerate(t) if l.startswith("netbird_exercise_template:"))
            t[at:at] = ["  # BEGIN goatlite zagros"] + r.acl_taxonomy_block(f).split("\n") + ["  # END goatlite zagros"]
            tax.write_text("\n".join(t))
            n = intents.read_text().rstrip("\n").split("\n")
            if not any(re.match(r"^netbird_acl_tests:\s*$", l) for l in n):
                n += ["", "netbird_acl_tests:"]
            at = next(i for i, l in enumerate(n) if re.match(r"^netbird_acl_tests:\s*$", l))
            n[at + 1:at + 1] = ["  # BEGIN acl-tests"] + r.acl_tests_block(f).split("\n") + ["  # END acl-tests"]
            n.append("")
            at = next(i for i, l in enumerate(n) if re.match(r"^(netbird_exercise_rules_template|netbird_acl_tests):", l))
            n[at:at] = ["  # BEGIN goatlite zagros"] + r.acl_intents_block(f).split("\n") + ["  # END goatlite zagros"]
            intents.write_text("\n".join(n))
            fn = self.src[self.src.index("class_acl() {"):]
            edit = fn[fn.index("\n", fn.index("<<'PY'")) + 1:fn.index("\nPY\n")]
            call = next(l.strip() for l in self.leg().splitlines() if "class_acl VENDOR-GATEWAY" in l)
            what = re.search(r'class_acl VENDOR-GATEWAY "([^"]*)"', call).group(1)
            self.assertNotIn("'", what, "it goes to the laptop inside single quotes")
            for _ in range(2):  # a second run changes nothing
                p = subprocess.run(["python3", "-", "ops/ansible/netbird_acl_taxonomy.yml", "ops/warrant/rule-intents/netbird-acl.yaml", "zagros", "VENDOR-GATEWAY", what],
                                   input=edit, cwd=d, capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
                g = subprocess.run(["python3", "ops/warrant/generate.py"], cwd=d, capture_output=True, text=True, timeout=60)
                self.assertEqual(g.returncode, 0, g.stdout + g.stderr)
            # Read as join-node reads them: the goatnet's key, the last one winning.
            groups = yaml.safe_load(tax.read_text())["netbird_acl_taxonomy"]["zagros"]["groups"]
            self.assertEqual([x["suffix"] for x in groups].count("VENDOR-GATEWAY"), 1)
            rules = yaml.safe_load((d / "ops/ansible/netbird_acl_matrix.yml").read_text())["netbird_acl_matrix"]["zagros"]["rules"]
            into = [x for x in rules if "VENDOR-GATEWAY" in (x.get("destinations") or []) + (x.get("sources") or [])]
            self.assertEqual(len(into), 1, into)
            rule = into[0]
            # GB-431's test: accept, tcp with the port string "22", one way, PLATFORM-ADMIN to the group.
            self.assertEqual((rule["action"], rule["protocol"], rule["bidirectional"]), ("accept", "tcp", False))
            self.assertEqual(rule["ports"], ["22"])
            self.assertEqual((rule["sources"], rule["destinations"]), (["PLATFORM-ADMIN"], ["VENDOR-GATEWAY"]))
        # The group the harness adds is the one the type declares.
        self.assertEqual(yaml.safe_load(TYPE.read_text())["mesh_groups"], ["VENDOR-GATEWAY"])

    def test_the_class_is_declared_at_the_founders_site_once(self):
        cmd = self.laptop_cmd("goatbuilder.yaml", "vendor-gateway: {}")
        cmd = cmd.replace("$NET", "zagros").replace("\\$", "$").replace("cd ~/goatcore && ", "")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/goatbuilder/goatbuilder.yaml"
            f.parent.mkdir(parents=True)
            f.write_text("goatnets:\n  zagros:\n    sites:\n      - {name: zagros, role: founder, classes: {core: {}}}\n"
                         "      - {name: beta, role: joiner, joins: zagros, classes: {core: {}}}\n")
            p = sh(cmd, d)
            self.assertEqual(p.returncode, 0, p.stderr)
            sites = yaml.safe_load(f.read_text())["goatnets"]["zagros"]["sites"]
            self.assertEqual(sites[0]["classes"], {"core": {}, "vendor-gateway": {}})
            self.assertEqual(sites[1]["classes"], {"core": {}}, "the joining site is not changed")

    def declared(self):
        """The inventory line and group_vars the leg writes, in a temporary checkout."""
        line = next(l.strip() for l in self.leg().splitlines() if "inventory/mgmt-hosts.ini" in l and "cat >" in l)
        decl = self.heredoc("cat > ops/ansible/group_vars/$VGG/vars.yml", "EOF")
        script = ('on_laptop() { printf "%s\\n" "$1"; cat; }\nSTOPPED=""\nNET=zagros; UPN=ZAGROS; VG=zagros-vendor-gateway-1; '
                  'VG_ADDR=10.88.0.10; NB_VERSION=0.75.1\nVGG=zagros_vendor_gateway_hosts\n' + line + "\n" + decl + "\nEOF\n")
        p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        sent, vars_yml = p.stdout.split("\n", 1)
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        (d / "ops/ansible/inventory").mkdir(parents=True)
        (d / "ops/ansible/inventory/mgmt-hosts.ini").write_text("[zagros_hosts]\nmgmt-zagros-01 ansible_host=10.88.0.2\n")
        r = sh(sent.replace("cd ~/goatcore", f"cd {d}"), d, input=vars_yml)
        self.assertEqual(r.returncode, 0, r.stderr)
        return d

    def test_the_machine_is_declared_in_its_types_group(self):
        d = self.declared()
        self.assertTrue((d / "ops/ansible/inventory/mgmt-hosts.ini").read_text().endswith(
            "\n[zagros_vendor_gateway_hosts]\nzagros-vendor-gateway-1 ansible_host=10.88.0.10 ansible_user=ubuntu\n"))
        v = yaml.safe_load((d / "ops/ansible/group_vars/zagros_vendor_gateway_hosts/vars.yml").read_text())
        self.assertEqual(v["site_id"], "zagros", "mesh-enroll-host.yml finds the goatnet's root by it")
        self.assertEqual(v["netbird_version"], "0.75.1", "the host baseline installs the client only where it is declared")
        self.assertIn(v["platform_family"], yaml.safe_load(TYPE.read_text())["families"])

    def test_the_bridge_configuration_is_one_the_bridges_play_accepts(self):
        # What vendor-bridge-deploy.yml asserts before it installs anything (GB-469).
        v = yaml.safe_load((self.declared() / "ops/ansible/group_vars/zagros_vendor_gateway_hosts/vars.yml").read_text())
        self.assertIn("GB-469", PLAY.read_text())
        c = v["vendor_bridges"]["picogrid-ecn"]
        self.assertTrue(isinstance(c["gateway"], dict) and c["gateway"])
        self.assertTrue(isinstance(c["fabric"], str) and c["fabric"])
        self.assertTrue(isinstance(c["keys"], list) and c["keys"])
        for k in c["keys"]:
            self.assertRegex(k, r"^[A-Za-z0-9_/*$@.:=-]+$")
        self.assertNotIn("env", c)
        # The fabric is the router stand-in on the goatlite's box, the one the leg starts.
        self.assertIn('"tcp/10.88.0.2:17447"', c["fabric"])
        self.assertIn("-p 10.88.0.2:17447:7447", self.leg())
        # Its CoT destination is the listener the track check binds on the machine.
        cot = [x for x in c["gateway"]["destinations"] if x["adapter"] == "cot"]
        self.assertEqual(cot, [{"name": "cot-local", "adapter": "cot", "transport": "udp", "address": "127.0.0.1:6969"}])

    def test_the_bridge_is_listed_for_the_goatnet_once(self):
        cmd = self.laptop_cmd("lite-pins.yaml", "opt_in")
        cmd = cmd.replace("$NET", "zagros").replace("\\$", "$").replace("cd ~/goatcore && ", "")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/pins/lite-pins.yaml"
            f.parent.mkdir(parents=True)
            f.write_text("goatnets:\n  zagros:\n    members:\n      - zagros_hosts\ncomponents: {}\n")
            for _ in range(2):
                p = sh(cmd, d)
                self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(yaml.safe_load(f.read_text())["goatnets"]["zagros"]["opt_in"], ["vendor-bridge-picogrid-ecn"])
            self.assertEqual(f.read_text().count("opt_in"), 1)
        comp = yaml.safe_load(PINS.read_text())["components"]["vendor-bridge-picogrid-ecn"]
        self.assertTrue(comp["opt_in"], "phase 13 installs it only for a goatnet that lists it")

    def test_the_machines_group_becomes_a_member_of_the_goatnet_once(self):
        m = renderer()
        cmd = self.laptop_cmd("lite-pins.yaml", "      - $VGG", "sed -i")
        cmd = (cmd.replace("$VGG", "zagros_vendor_gateway_hosts").replace("${NET}", "zagros").replace("$NET", "zagros")
               .replace("\\$", "$").replace("cd ~/goatcore && ", ""))
        f_ = {"name": "zagros", "name_us": "zagros", "group": "zagros_hosts"}
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/pins/lite-pins.yaml"
            f.parent.mkdir(parents=True)
            block = m.pins_block(f_)
            f.write_text(f"goatnets:\n# BEGIN goatlite zagros\n{block}\n# END goatlite zagros\ncomponents: {{}}\n")
            for _ in range(2):
                p = sh(cmd, d)
                self.assertEqual(p.returncode, 0, p.stderr)
            members = yaml.safe_load(f.read_text())["goatnets"]["zagros"]["members"]
            self.assertEqual(sorted(members), ["zagros_hosts", "zagros_vendor_gateway_hosts"])

    def test_the_pins_and_the_intent_are_rendered_and_signed_before_the_first_join(self):
        b = self.leg()
        self.assertLess(b.index("step vg-pins"), b.index('step "vg-join-$n"'))
        pins = next(l for l in b.splitlines() if "step vg-pins" in l)
        var = yaml.safe_load(PINS.read_text())["components"]["vendor-bridge-picogrid-ecn"]["var"]
        for want in ("goatbuilder -v --offline pins --yes", "python3 ~/vg-sign-intent.py $NET",
                     "pins --check", f"^{var}:", "group_vars/$VGG/pins.yml"):
            self.assertIn(want, pins)
        self.assertNotIn("'", pins[pins.index('"'):], "step runs its command inside bash -lc '...'")
        script = self.heredoc('on_laptop "cat > ~/vg-sign-intent.py"', "PY")
        compile(script, "vg-sign-intent.py", "exec")
        m = renderer()
        for name in ("load_config", "facts", "sign_intent", "Report", "REPO"):
            self.assertTrue(hasattr(m, name), name)
            self.assertIn(f"m.{name}", script)

    def test_join_node_runs_every_phase_then_doctor_then_the_bridge_is_read(self):
        b = self.leg()
        self.assertIn('for n in $(seq 1 15); do', b)
        join = next(l for l in b.splitlines() if 'step "vg-join-$n"' in l)
        for want in ("join-node $NET$MODEARG", "--site $NET", "--node $VG", "--class vendor-gateway",
                     "--address $VG_ADDR", "--from $n --to $n"):
            self.assertIn(want, join)
        order = [b.index(s) for s in ("step vg-acl", "step vg-router", "step vg-pins", 'step "vg-join-$n"',
                                      "step vg-doctor-target", "host_step vg-running", "host_step vg-track")]
        self.assertEqual(order, sorted(order))
        self.assertIn("doctor --target vendor-gateway --site $NET --node $VG --all", b)

    def test_the_router_stand_in_is_pinned_by_digest(self):
        self.assertRegex(self.leg(), r"eclipse/zenoh@sha256:[0-9a-f]{64}")

    def test_the_track_check_publishes_a_record_and_reads_its_cot_event(self):
        b = self.leg()
        start = b.index("vg_track() {")
        fn = b[start:b.index("\n    }\n", start)]
        body = fn[fn.index("\n", fn.index("<<'PY'")) + 1:fn.index("\nPY")]
        compile(body, "vg-track", "exec")
        self.assertIn('session.put(sys.argv[4] + "/tracks/wx/WS-7"', body)
        v = yaml.safe_load((self.declared() / "ops/ansible/group_vars/zagros_vendor_gateway_hosts/vars.yml").read_text())
        # The goatnet's own name: the leg ran here with NET=zagros.
        self.assertEqual(v["vendor_bridges"]["picogrid-ecn"]["keys"], ["zagros/tracks/wx/**"])
        self.assertIn("keys: [$NET/tracks/wx/**]", b)
        self.assertIn("tcp/10.88.0.2:17447 6969 $NET'", fn)
        line = next(l for l in b.splitlines() if "host_step vg-track" in l)
        self.assertIn('uid=\\"WS-7\\"', b[b.index("vg_track_seen() {"):])
        self.assertIn("vg_track_seen", line)


if __name__ == "__main__":
    unittest.main()
