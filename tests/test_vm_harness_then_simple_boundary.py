#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --then simple-boundary: a simple boundary joins the founder's site.

join-node mints its key with SIMPLE-BOUNDARY alone (ADR 1275 2a), and refuses before
the machine changes unless the site's taxonomy has the group and its rule intents let
PLATFORM-ADMIN reach it on SSH, one way (GB-431). A goatlite's ACL carries neither, so
the harness adds both, as a person adds a class. Here the goatlite's own ACL blocks are
rendered into a copy of the declaration files, the harness's edit and the matrix
generator are run on them, and the result is read as join-node reads it."""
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
TYPE = ROOT / "ops/e2e/vm/types/simple-boundary.sh"


def renderer():
    spec = importlib.util.spec_from_file_location("goatlite_render", ROOT / "ops/scripts/goatlite-render.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ThenSimpleBoundary(unittest.TestCase):
    src = SCRIPT.read_text()

    def leg(self):
        start = self.src.index('if [ -z "$STOPPED" ] && [ "$THEN" = simple-boundary ]; then')
        return self.src[start:self.src.index('\n  fi\n', self.src.index("sb-receiver", start))]

    def heredoc(self, opener, end):
        body = self.leg()
        start = body.index("\n", body.index(opener)) + 1
        return body[start:body.index(f"\n{end}\n", start)]

    def test_then_takes_simple_boundary_with_a_joining_site(self):
        case = re.search(r'case "\$THEN" in\n.*?\nesac', self.src, re.S).group(0)
        for jsite, rc, says in (("beta", 0, "2 3 7"), ("", 2, "--then simple-boundary needs --joiner-site")):
            script = f'die() {{ echo "$*" >&2; exit 2; }}\nTHEN=simple-boundary; JSITE={jsite}; OBS_N=4; BG_N=5; NJ_N=6; SB_N=7; HOSTS="2 3"\n{case}\necho "$HOSTS"\n'
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, rc, p.stderr)
            self.assertIn(says, p.stdout + p.stderr)

    def test_the_class_reaches_join_nodes_acl_check_in_a_goatlites_declaration(self):
        # The goatlite's own blocks, as its render writes them, into copies of the files.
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
            if not any(re.match(r"^netbird_acl_tests:\s*$", l) for l in n):  # as the render's ensure_acl_tests_key
                n += ["", "netbird_acl_tests:"]
            at = next(i for i, l in enumerate(n) if re.match(r"^netbird_acl_tests:\s*$", l))
            n[at + 1:at + 1] = ["  # BEGIN acl-tests"] + r.acl_tests_block(f).split("\n") + ["  # END acl-tests"]
            n.append("")
            at = next(i for i, l in enumerate(n) if re.match(r"^(netbird_exercise_rules_template|netbird_acl_tests):", l))
            n[at:at] = ["  # BEGIN goatlite zagros"] + r.acl_intents_block(f).split("\n") + ["  # END goatlite zagros"]
            intents.write_text("\n".join(n))
            fn = self.src[self.src.index("class_acl() {"):]
            edit = fn[fn.index("\n", fn.index("<<'PY'")) + 1:fn.index("\nPY\n")]
            call = next(l.strip() for l in self.leg().splitlines() if "class_acl SIMPLE-BOUNDARY" in l)
            what = re.search(r'class_acl SIMPLE-BOUNDARY "([^"]*)"', call).group(1)
            self.assertNotIn("'", what, "it goes to the laptop inside single quotes")
            for _ in range(2):  # a second run changes nothing
                p = subprocess.run(["python3", "-", "ops/ansible/netbird_acl_taxonomy.yml", "ops/warrant/rule-intents/netbird-acl.yaml", "zagros", "SIMPLE-BOUNDARY", what],
                                   input=edit, cwd=d, capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
                g = subprocess.run(["python3", "ops/warrant/generate.py"], cwd=d, capture_output=True, text=True, timeout=60)
                self.assertEqual(g.returncode, 0, g.stdout + g.stderr)
            # Read as join-node reads them: the goatnet's key, the last one winning.
            groups = yaml.safe_load(tax.read_text())["netbird_acl_taxonomy"]["zagros"]["groups"]
            self.assertEqual([x["suffix"] for x in groups].count("SIMPLE-BOUNDARY"), 1)
            self.assertIn("BREAKGLASS", [x["suffix"] for x in groups], "the goatlite's own groups are kept")
            rules = yaml.safe_load((d / "ops/ansible/netbird_acl_matrix.yml").read_text())["netbird_acl_matrix"]["zagros"]["rules"]
            into = [x for x in rules if "SIMPLE-BOUNDARY" in (x.get("destinations") or []) + (x.get("sources") or [])]
            self.assertEqual(len(into), 1, into)
            rule = into[0]
            # GB-431's test: accept, tcp with the port string "22", one way, PLATFORM-ADMIN to the group.
            self.assertEqual((rule["action"], rule["protocol"], rule["bidirectional"]), ("accept", "tcp", False))
            self.assertEqual(rule["ports"], ["22"])
            self.assertEqual((rule["sources"], rule["destinations"]), (["PLATFORM-ADMIN"], ["SIMPLE-BOUNDARY"]))
            self.assertIn("platform-admin → breakglass (any port)", [x["name"] for x in rules], "the goatlite's own rules are kept")

    def test_class_acl_sends_the_laptop_one_valid_command(self):
        fn = self.src[self.src.index("class_acl() {"):]
        fn = fn[:fn.index("\n}\n") + 3]
        script = 'on_laptop() { printf "%s\\n" "$1"; cat > /dev/null; }\nNET=zagros\n' + fn + 'class_acl SIMPLE-BOUNDARY "A simple boundary (ADR 1253): reached on SSH only."\n'
        p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        sent = p.stdout.strip()
        self.assertIn("zagros SIMPLE-BOUNDARY 'A simple boundary (ADR 1253): reached on SSH only.' && python3 ops/warrant/generate.py", sent)
        self.assertEqual(subprocess.run(["bash", "-n", "-c", sent], capture_output=True).returncode, 0, sent)

    def test_the_declarations_parse_and_carry_the_vm_types_simple_bn(self):
        body = self.leg()
        line = next(l.strip() for l in body.splitlines() if "profiles.json && printf" in l)
        decl = self.heredoc("cat > ops/ansible/group_vars/$SBG/vars.yml", "EOF")
        script = ('on_laptop() { printf "%s\\n" "$1"; cat; }\nSTOPPED=""\nNET=zagros; UPN=ZAGROS; SB=zagros-simple-boundary-1; SB_ADDR=10.88.0.7; NB_VERSION=0.75.1\n'
                  'SBG=zagros_simple_boundary_hosts\n' + line + "\n" + decl + "\nEOF\n")
        p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        sent, vars_yml = p.stdout.split("\n", 1)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ops/ansible/inventory").mkdir(parents=True)
            (Path(d) / "ops/ansible/inventory/mgmt-hosts.ini").write_text("[zagros_hosts]\nmgmt-zagros-01 ansible_host=10.88.0.2\n")
            r = subprocess.run(["bash", "-c", sent.replace("cd ~/goatcore", f"cd {d}")], input=vars_yml, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((Path(d) / "ops/ansible/inventory/mgmt-hosts.ini").read_text().endswith(
                "\n[zagros_simple_boundary_hosts]\nzagros-simple-boundary-1 ansible_host=10.88.0.7 ansible_user=ubuntu\n"))
            profiles = __import__("json").loads((Path(d) / "ops/goatbuilder/overlay/simple-bn/profiles.json").read_text())
            self.assertEqual({k: v["src_port"] for k, v in profiles.items()}, {"radar-a": 40011, "radar-b": 40012})
            v = yaml.safe_load((Path(d) / "ops/ansible/group_vars/zagros_simple_boundary_hosts/vars.yml").read_text())
        self.assertEqual(v["site_id"], "zagros", "mesh-enroll-host.yml finds the goatnet's root by it")
        self.assertEqual(v["netbird_version"], "0.75.1", "the host baseline installs the client only where it is declared")
        # The same simple_bn the VM type runs in phase 13, for this machine.
        # The type file builds its stage 0 GROUP_VARS with sbn_vars, so bash reads it.
        group_vars = subprocess.run(["bash", "-c", 'NODE=vm-node-1; . "$1"; printf "%s" "$GROUP_VARS"', "-", str(TYPE)],
                                    capture_output=True, text=True, timeout=30, check=True).stdout
        vm = yaml.safe_load(group_vars)["simple_bn"]
        vm["node"] = "zagros-simple-boundary-1"
        self.assertEqual(v["simple_bn"], vm)
        self.assertIn("ZAGROS_SBN_RECEIVER=127.0.0.1:47001", body.replace("${UPN}", "ZAGROS"))

    def test_the_receiver_check_needs_every_feed(self):
        recv = self.heredoc("<<'RECV'", "RECV")
        marker = "cat > /usr/local/bin/vm-receiver-check <<'R'\n"
        check = recv[recv.index(marker) + len(marker):]
        check = check[:check.index("\nR\n")]
        with tempfile.TemporaryDirectory() as d:
            status = Path(d) / "seen.json"
            prog = check.replace("/run/vm-receiver.json", str(status))
            for seen, rc in (({"cat034 from 40011": 3, "cat048 from 40011": 2, "cat034 from 40012": 1, "cat048 from 40012": 9}, 0),
                             ({"cat034 from 40011": 3, "cat048 from 40011": 2, "cat034 from 40012": 1}, 1)):
                status.write_text(__import__("json").dumps(seen))
                p = subprocess.run(["python3", "-c", prog], capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, rc, p.stdout + p.stderr)
        self.assertEqual(subprocess.run(["sh", "-n", "-c", recv], capture_output=True, text=True).returncode, 0)

    def test_the_acl_is_applied_before_the_first_join_and_the_join_runs_every_phase(self):
        body = self.leg()
        self.assertLess(body.index("simple-boundary: {}}}"), body.index('step "sb-join-$n"'))
        self.assertLess(body.index("step sb-acl"), body.index('step "sb-join-$n"'))
        self.assertIn("standup $NET$SITEARG$MODEARG --from 12 --to 12", body)
        self.assertIn("for n in $(seq 1 15)", body, "through phase 15's simple-boundary rows")
        self.assertIn("--class simple-boundary --address $SB_ADDR --from $n --to $n", body)
        self.assertLess(body.index('if [ "$n" = 13 ]; then'), body.index('step "sb-join-$n"'))
        self.assertLess(body.index("sb-doctor-target"), body.index("sb-receiver"))


if __name__ == "__main__":
    unittest.main()
