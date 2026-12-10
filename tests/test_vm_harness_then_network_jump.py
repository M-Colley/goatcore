#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --then network-jump: a network-gear jump box joins the founder's site.

Its group is NETWORK-JUMP alone, which nothing reaches (ADR 1280), so join-node finishes
it at the LAN address its line in the type's inventory declares (GB-432). Its play, role,
connector image and console stub are goatstuff's, as the jump box's VM type pins them
(ADR 1299 decision 5): the stub writes the test SPIFFE material before phase 13 and checks
the connector's session after phase 15. Its SPIRE agent (phase 13) reads the goatnet's SPIRE
images from the group's pins.yml, which goatbuilder pins writes only for a member group
of the goatnet, so the group joins the goatnet's members first. Each piece is run here
as the harness writes it."""
import importlib.util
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
        return self.src[start:self.src.index('\n  fi\n', self.src.index("nj-host-key-mismatch-caught", start))]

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

    def test_the_jump_group_becomes_a_member_of_the_goatnet_once(self):
        # Phase 13's SPIRE agent play reads spire_server_image and spire_agent_image, which
        # goatbuilder pins writes only into a member group's pins.yml.
        spec = importlib.util.spec_from_file_location("goatlite_render", ROOT / "ops/scripts/goatlite-render.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        line = next(l for l in self.leg().splitlines() if "lite-pins.yaml" in l and "      - $NJG" in l and "sed -i" in l)
        cmd = re.search(r'on_laptop "(cd ~/goatcore && .*?)" \|\| STOPPED', line).group(1)
        cmd = (cmd.replace("$NJG", "zagros_network_jump_hosts").replace("${NET}", "zagros").replace("$NET", "zagros")
               .replace("\\$", "$").replace("cd ~/goatcore && ", ""))
        f_ = {"name": "zagros", "name_us": "zagros", "group": "zagros_hosts"}
        block = m.pins_block(f_).replace("      - zagros_hosts", "      - zagros_hosts\n      - beta_hosts")
        zagros = f"# BEGIN goatlite zagros\n{block}\n# END goatlite zagros\n"
        # Another goatnet that already lists the group: only zagros's own members count.
        other = m.pins_block({"name": "kandil", "name_us": "kandil", "group": "kandil_hosts"}).replace(
            "      - kandil_hosts", "      - kandil_hosts\n      - zagros_network_jump_hosts")
        other = f"# BEGIN goatlite kandil\n{other}\n# END goatlite kandil\n"
        for before in ("", other):
            with self.subTest(other_goatnet_lists_it=bool(before)), tempfile.TemporaryDirectory() as d:
                f = Path(d) / "ops/pins/lite-pins.yaml"
                f.parent.mkdir(parents=True)
                f.write_text(f"goatnets:\n{before}{zagros}components: {{}}\n")
                for _ in range(2):
                    p = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True, timeout=30)
                    self.assertEqual(p.returncode, 0, p.stderr)
                members = yaml.safe_load(f.read_text())["goatnets"]["zagros"]["members"]
                self.assertEqual(sorted(members), ["beta_hosts", "zagros_hosts", "zagros_network_jump_hosts"])
                self.assertEqual(f.read_text().count("zagros_network_jump_hosts"), 1 + bool(before))

    def test_the_groups_spire_pins_are_rendered_and_signed_before_the_first_join(self):
        leg = self.leg()
        self.assertLess(leg.index("      - $NJG"), leg.index("step nj-pins"))
        self.assertLess(leg.index("step nj-pins"), leg.index('step "nj-join-$n"'))
        nj_pins = next(l for l in leg.splitlines() if "step nj-pins" in l)
        for want in ("goatbuilder -v --offline pins --yes", "python3 ~/nj-sign-intent.py $NET", "pins --check",
                     "^spire_server_image: ops/ansible/group_vars/$NJG/pins.yml",
                     "^spire_agent_image: ops/ansible/group_vars/$NJG/pins.yml",
                     "^herd_connector_image: ops/ansible/group_vars/$NJG/pins.yml"):
            self.assertIn(want, nj_pins)
        self.assertNotIn("'", nj_pins[nj_pins.index('"'):], "step runs its command inside bash -lc '...'")
        self.assertIn("sign_intent_script nj-sign-intent.py", leg)
        # Both images are pinned for the goatnet, so a member group's pins.yml carries them.
        fleet = yaml.safe_load((ROOT / "ops/pins/fleet-pins.yaml").read_text())
        pinned = {c.get("var") for c in fleet["components"].values()}
        self.assertTrue({"spire_server_image", "spire_agent_image"} <= pinned)

    def test_the_vm_type_gives_the_jump_group_its_spire_trust_domain(self):
        # Phase 13 mints the jump machine's SPIRE join token for <site_id>.<site_dns_zone>,
        # and the jump group does not take the site group's values, so join-node refuses
        # the machine before any phase without both (GB-589). run.sh's site is zagros.
        for arch in ("amd64", "arm64"):
            script = f'VM_ARCH={arch}; NODE=vm-node-1; . "{TYPE}"; printf "%s" "$GROUP_VARS"'
            v = yaml.safe_load(subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                              timeout=30, check=True).stdout)
            self.assertEqual(v.get("site_id"), "zagros", arch)
            self.assertTrue(v.get("site_dns_zone"), f"{arch}: no site_dns_zone")

    def test_the_vm_type_supplies_every_input_its_target_type_declares(self):
        # join-node refuses a machine without one of its type's inputs before any phase
        # (GB-414). The VM type gives each, in its group or host vars, or as a fleet-pins
        # row rendered into its group's pins.yml at the fleet pin (PUBLIC, read from
        # fleet-pins.yaml by ops/e2e/vm/run.sh, never typed).
        target = yaml.safe_load((ROOT / "ops/goatbuilder/targets/network-jump.yaml").read_text())
        wanted = {i["var"] for i in target.get("inputs", [])}
        self.assertTrue({"herd_connector_image", "spire_server_image", "spire_agent_image"} <= wanted, wanted)
        fleet = yaml.safe_load((ROOT / "ops/pins/fleet-pins.yaml").read_text())["components"]
        for arch in ("amd64", "arm64"):
            script = f'VM_ARCH={arch}; NODE=vm-node-1; . "{TYPE}"; printf "%s\\0" "${{PUBLIC:-}}" "$GROUP_VARS" "$HOST_VARS"'
            public, group_vars, host_vars = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                                           timeout=30, check=True).stdout.split("\0")[:3]
            given = set((yaml.safe_load(group_vars) or {}).keys()) | set((yaml.safe_load(host_vars) or {}).keys())
            for name in public.split():
                self.assertIn(name, fleet, f"PUBLIC names {name}, which is no row of fleet-pins.yaml")
                given.add(fleet[name]["var"])
            self.assertEqual(wanted - given, set(), f"{arch}: inputs the VM type does not give")

    def test_the_pins_are_the_vm_types_and_the_declarations_parse(self):
        body = self.leg().splitlines()
        lines = [l.strip() for l in body if l.strip().startswith(("GS_REF=", "GS_IMAGE=", "NJ_STUB_IMAGE=", "NJ_STUB=", "case \"$GS_REF", "NJG=", "NJ_CONSOLE_ID="))]
        lines += [l.strip() for l in body if "inventory/$NET-network-jump.ini" in l and "on_laptop" in l]
        prelude = f'HERE={ROOT}/ops/e2e/vm; NET=zagros; NJ=zagros-network-jump-1; NJ_ADDR=10.88.0.6; NB_VERSION=0.75.1; NJ_USER=ubuntu; NJ_FAMILY=host-class; zone=zagros.lan'
        p = self.run_lines(prelude, lines)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("STOPPED=\n", p.stdout, p.stdout)
        ref = re.search(r"^GOATSTUFF_REF=([0-9a-f]{40})$", TYPE.read_text(), re.M).group(1)
        sent = p.stdout.split("\n")[0]
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ops/ansible/group_vars/zagros_hosts").mkdir(parents=True)
            (Path(d) / "ops/ansible/inventory").mkdir(parents=True)
            r = subprocess.run(["bash", "-c", sent.replace("cd ~/goatcore/ops/ansible", f"cd {d}/ops/ansible")], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((Path(d) / "ops/ansible/inventory/zagros-network-jump.ini").read_text(),
                             "[zagros_network_jump_hosts]\nzagros-network-jump-1 ansible_host=10.88.0.6 ansible_user=ubuntu\n")
            v = yaml.safe_load((Path(d) / "ops/ansible/group_vars/zagros_network_jump_hosts/vars.yml").read_text())
            # The group is a member of the goatnet, so `goatbuilder pins` refuses a governed
            # variable pinned in its vars.yml (it sorts after pins.yml and would shadow it).
            self.assertNotIn("herd_connector_image", v, "the connector image is a pin-table deviation, not a vars.yml pin")
            self.assertEqual(v["netbird_version"], "0.75.1")
            self.assertEqual(v["site_id"], "zagros", "mesh-enroll-host.yml finds the goatnet's root by it")
            # Phase 13's SPIRE agent derives its trust domain from site_id and site_dns_zone
            # (roles/spire/defaults/main.yml: spire_trust_domain, both mandatory); the jump
            # group is no child of the site's core group, so it carries the zone itself.
            self.assertEqual(v["site_dns_zone"], "zagros.lan")
            self.assertTrue(v["herd_connector_enabled"])
            # The connector dials the stub on its container network and accepts it by its
            # SPIFFE ID, in the trust domain phase 13 derives (<site_id>.<site_dns_zone>).
            self.assertEqual(v["herd_connector_console_ws_url"], "wss://herd-console-stub:8443/ws/gear-connector")
            self.assertEqual(v["herd_connector_console_spiffe_id"], "spiffe://zagros.zagros.lan/herd/console")
            self.assertEqual(v["herd_connector_spiffe_id"], "spiffe://zagros.zagros.lan/herd/connector/zagros")
            self.assertEqual((Path(d) / "ops/ansible/group_vars/zagros_hosts/zz-vm-founder.yml").read_text(), "has_network_jump_node: true\n")
        self.assertIn(ref, subprocess.run(["bash", "-c", f"sed -n 's/^GOATSTUFF_REF=//p' {TYPE}"], capture_output=True, text=True).stdout)

    def test_the_connector_image_is_a_member_deviation_with_what_it_overrides(self):
        """The jump group is a member of the goatnet, so its connector image is a deviation
        of herd-connector scoped to the group in lite-pins.yaml, naming what the goatnet
        resolves the component to without it (`over:`, ADR 1256; GB-358 without it). It is
        written after the group joins the members and before pins renders and signs."""
        leg = self.leg()
        line = next((l for l in leg.splitlines() if "ops/e2e/vm/lite-pins-member-deviation.py" in l), None)
        self.assertIsNotNone(line, "the leg writes the member deviation")
        self.assertIn("herd-connector $NJG", line)
        self.assertIn("'$GS_IMAGE'", line)
        self.assertLess(leg.index("      - $NJG"), leg.index("lite-pins-member-deviation.py"))
        self.assertLess(leg.index("lite-pins-member-deviation.py"), leg.index("step nj-pins"))
        image = re.search(r'^CONNECTOR_IMAGE="(.*)"$', TYPE.read_text(), re.M).group(1)
        spec = importlib.util.spec_from_file_location("goatlite_render", ROOT / "ops/scripts/goatlite-render.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        f_ = {"name": "zagros", "name_us": "zagros", "group": "zagros_hosts", "image_registry": ""}
        with tempfile.TemporaryDirectory() as d:
            pins = Path(d) / "ops/pins"
            pins.mkdir(parents=True)
            (pins / "fleet-pins.yaml").write_text((ROOT / "ops/pins/fleet-pins.yaml").read_text())
            lite = pins / "lite-pins.yaml"
            block = m.pins_block(f_).replace("      - zagros_hosts", "      - zagros_hosts\n      - zagros_network_jump_hosts")
            lite.write_text(f"goatnets:\n# BEGIN goatlite zagros\n{block}\n# END goatlite zagros\ncomponents: {{}}\n")
            m.LITE_PINS, m.REPO = lite, Path(d)
            m.lite_table_open(lite)
            m.pins_deviation_blocks(f_, m.Report(), False)
            (Path(d) / "ops/consistency").symlink_to(ROOT / "ops/consistency")
            helper = ROOT / "ops/e2e/vm/lite-pins-member-deviation.py"
            for _ in range(2):
                p = subprocess.run(["python3", str(helper), "herd-connector", "zagros_network_jump_hosts", image,
                                    "the herd-connector image goatstuff publishes"],
                                   cwd=d, capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
            table = yaml.safe_load(lite.read_text())
            devs = table["components"]["herd-connector"]["deviations"]
            self.assertEqual(devs["zagros"]["absent"], True, "the goatnet's own deviation is kept")
            self.assertEqual(devs["zagros_network_jump_hosts"]["value"], image)
            self.assertEqual(devs["zagros_network_jump_hosts"]["over"], "absent")
            self.assertEqual(lite.read_text().count("      zagros_network_jump_hosts:"), 1, "a second run changes nothing")
            import sys
            sys.path.insert(0, str(ROOT / "ops/consistency/python"))
            from goat_consistency import resolve
            fleet = yaml.safe_load((ROOT / "ops/pins/fleet-pins.yaml").read_text())["components"]
            members = {mb: "zagros" for mb in table["goatnets"]["zagros"]["members"]}
            resolve.check_member_over(table["goatnets"], {"herd-connector": dict(fleet["herd-connector"], deviations=devs)}, members)
            # Without the member in the goatnet's members, nothing is written.
            p = subprocess.run(["python3", str(helper), "herd-connector", "beta_network_jump_hosts", image, "x"],
                               cwd=d, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 1)
            self.assertIn("is a member of no goatnet", p.stderr)

    def pins_block(self):
        """The leg's lines from reading the VM type's pins to the registry check."""
        leg = self.leg()
        return leg[leg.index("    GS_REF="):leg.index("    done\n", leg.index("registry_digest")) + len("    done\n")]

    def helper(self, name):
        start = self.src.index(f"\n{name}() {{\n") + 1
        return self.src[start:self.src.index("\n}\n", start) + 3]

    def test_both_images_digests_are_the_registrys_own(self):
        """Each image is checked against the digest the registry's API gives for its tag,
        before anything is declared; ghcr.io answers only with its anonymous pull token. A
        different answer stops the leg naming both."""
        leg = self.leg()
        self.assertLess(leg.index("registry_digest"), leg.index("network-jump: {}}}"))
        pins = dict(re.findall(r'^(CONNECTOR_IMAGE|STUB_IMAGE)="(.*)"$', TYPE.read_text(), re.M))
        def curl(answers):
            cases = []
            for name in ("herd-connector", "herd-console-stub"):
                tag = pins["CONNECTOR_IMAGE" if name == "herd-connector" else "STUB_IMAGE"].split("@")[0].rsplit(":", 1)[1]
                cases.append(f'*"https://ghcr.io/token?scope=repository:usareur-af/{name}:pull"*) printf \'{{"token":"t-{name}"}}\' ;;')
                cases.append(f'*"Authorization: Bearer t-{name}"*"https://ghcr.io/v2/usareur-af/{name}/manifests/{tag}"*) '
                             f'printf "HTTP/2 200\\r\\nDocker-Content-Digest: {answers[name]}\\r\\n\\r\\n" ;;')
                cases.append(f'*"https://ghcr.io/v2/usareur-af/{name}/manifests/"*) printf "HTTP/2 401\\r\\n\\r\\n" ;;')
            return 'curl() { case "$*" in ' + " ".join(cases) + ' *) return 1 ;; esac; }'
        good = {"herd-connector": pins["CONNECTOR_IMAGE"].split("@")[1], "herd-console-stub": pins["STUB_IMAGE"].split("@")[1]}
        wrong = "sha256:" + "0" * 64
        for answers, stopped in ((good, ""), (dict(good, **{"herd-console-stub": wrong}), f"the registry answers '{wrong}' for {pins['STUB_IMAGE'].split('@')[0]}")):
            prelude = f"HERE={ROOT}/ops/e2e/vm; NET=zagros; zone=zagros.lan\n{self.helper('registry_digest')}\n{curl(answers)}"
            p = self.run_lines(prelude, [self.pins_block()])
            self.assertEqual(p.returncode, 0, p.stderr)
            got = p.stdout.rsplit("STOPPED=", 1)[1]
            if stopped:
                self.assertIn(stopped, got)
                self.assertIn(good["herd-console-stub"], got, "names the pinned digest too")
            else:
                self.assertEqual(got.strip(), "", got)
        # Another registry is asked with no token, as before.
        stub = ('curl() { case "$*" in *"Authorization"*) return 1 ;; *"https://registry.k8s.io/v2/pause/manifests/3.10"*) '
                'printf "HTTP/2 307\\r\\nlocation: x\\r\\n\\r\\nHTTP/2 200\\r\\nDocker-Content-Digest: sha256:aa\\r\\n\\r\\n" ;; *) return 1 ;; esac; }')
        p = subprocess.run(["bash", "-c", f"{stub}\n{self.helper('registry_digest')}\nregistry_digest registry.k8s.io/pause:3.10"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.stdout.strip(), "sha256:aa", p.stderr)

    def run_stub_check(self, fn, runs):
        """The leg's stub check `fn` with the jump box faked: each script sent to it is
        recorded, and each run of the stub prints the next of `runs` (text, exit)."""
        start = self.src.index("# --then network-jump's checks")
        block = self.src[start:self.src.index("# registry_digest <", start)]
        tp_expect = self.helper("tp_expect")
        with tempfile.TemporaryDirectory() as d:
            for i, (text, rc) in enumerate(runs):
                (Path(d) / f"run{i}").write_text(text)
                (Path(d) / f"rc{i}").write_text(str(rc))
            fake = f'''
on_laptop() {{
  n=$(ls {d}/sent* 2>/dev/null | wc -l | tr -d ' '); cat > {d}/sent$n
  if grep -q " run -dir /m" {d}/sent$n; then i=$(cat {d}/runs 2>/dev/null || echo 0); echo $((i + 1)) > {d}/runs
    cat {d}/run$i; return $(cat {d}/rc$i); fi
}}
'''
            script = (f"set -euo pipefail\nHERE={ROOT}/ops/e2e/vm; R={d}; NJ_USER=ubuntu; NJ_ADDR=10.88.0.6\n"
                      f"NJ_STUB_IMAGE=stub@sha256:1; NJ_STUB=herd-console-stub; NJ_CONSOLE_ID=spiffe://c; NJ_CONNECTOR_ID=spiffe://k\n"
                      f"{tp_expect}\n{block}\n{fake}\nrc=0; {fn} || rc=$?; echo RC=$rc\n")
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            sent = [(Path(d) / f"sent{i}").read_text() for i in range(len(list(Path(d).glob("sent*"))))]
            return int(p.stdout.rsplit("RC=", 1)[1]), sent

    PASS = "PASS  hello\nPASS  shell round trip\nPASS  device-closed session\nPASS  unsupported mode refused\n"
    MISMATCH = "PASS  hello\nFAIL  shell round trip: hostkey_mismatch\nPASS  device-closed session\nPASS  unsupported mode refused\n"

    def test_the_console_stub_check_passes_only_when_every_check_of_the_stub_passes(self):
        rc, sent = self.run_stub_check("nj_console_stub", [(self.PASS, 0)])
        self.assertEqual(rc, 0)
        self.assertEqual(len(sent), 1)
        self.assertIn('--name herd-console-stub --network "$net"', sent[0])
        self.assertIn("-connector-id spiffe://k -listen :8443", sent[0])
        for runs in ([(self.MISMATCH, 1)], [(self.PASS, 1)], [("PASS  hello\n", 0)]):
            with self.subTest(runs=runs):
                self.assertEqual(self.run_stub_check("nj_console_stub", runs)[0], 1)

    def test_an_undeclared_host_key_is_caught_and_the_declared_key_put_back(self):
        rc, sent = self.run_stub_check("nj_host_key_mismatch", [(self.MISMATCH, 1)])
        self.assertEqual(rc, 0)
        self.assertEqual(len(sent), 3, sent)
        self.assertIn("ssh-keygen -q -t ed25519", sent[0])
        self.assertIn(" run -dir /m", sent[1])
        self.assertIn("install -o 65532 -g 65532 -m 0644 /var/lib/herd-console-stub/known_hosts /etc/herd-connector/known_hosts", sent[2])
        # The session going through, or a refusal for another reason, is not the catch;
        # the declared key is put back either way.
        for out in ((self.PASS, 0), ("PASS  hello\nFAIL  shell round trip: timeout\nPASS  unsupported mode refused\n", 1)):
            with self.subTest(out=out):
                rc, sent = self.run_stub_check("nj_host_key_mismatch", [out])
                self.assertEqual(rc, 1)
                self.assertIn("/var/lib/herd-console-stub/known_hosts /etc/herd-connector/known_hosts", sent[-1])

    def test_the_stub_material_is_the_vm_types_and_comes_before_phase_13(self):
        rc, sent = self.run_stub_check("nj_stub_material", [])
        self.assertEqual(rc, 0)
        self.assertIn('docker run --rm -v /var/lib/herd-console-stub:/m "stub@sha256:1" gen -dir /m', sent[0])
        self.assertIn("-console-id spiffe://c -connector-id spiffe://k -target herd-console-stub:2222", sent[0])
        self.assertIn("install -o 65532 -g 65532 -m 0600 key.pem /run/spiffe/key.pem", sent[0])
        leg = self.leg()
        loop = leg[leg.index('if [ "$n" = 13 ]; then'):leg.index('step "nj-join-$n"')]
        self.assertIn("host_step nj-stub-material nj_stub_material", loop)
        self.assertNotIn("stand-in, not a certificate", leg)
        # The stub runs after phase 15's rows have read the machine's listeners.
        self.assertLess(leg.index('step "nj-join-$n"'), leg.index("host_step nj-console-stub nj_console_stub"))
        self.assertLess(leg.index("step nj-doctor-target"), leg.index("host_step nj-console-stub"))
        self.assertLess(leg.index("host_step nj-console-stub"), leg.index("host_step nj-host-key-mismatch-caught nj_host_key_mismatch"))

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
        self.assertIn("goatstuff's console stub", body)
        self.assertNotIn("pause", body)


if __name__ == "__main__":
    unittest.main()
