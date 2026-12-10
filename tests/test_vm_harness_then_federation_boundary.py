#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --then federation-boundary: a federation boundary joins the founder's site.

Its key carries no group: the site's membership declaration places its peer in
PEERING-EDGE alone, and join-node phase 10 waits for that (GB-456; ADR 1219, ADR 1275
Decision 4). The harness adds the PEERING-EDGE class to the goatlite's ACL (GB-431),
writes the declaration, and runs its converger (goat warrant apply) on the laptop while
phase 10 runs. Here the goatlite's own ACL blocks are rendered into copies of the
declaration files, the harness's edits are run on them, and the declaration is checked
with the validator CI runs (ops/warrant/membership.py --check)."""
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


def renderer():
    spec = importlib.util.spec_from_file_location("goatlite_render", ROOT / "ops/scripts/goatlite-render.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def goatlite_tree(d):
    """Copies of the ACL declaration with the goatlite zagros's own blocks, as its render writes them."""
    r = renderer()
    f = {"name": "zagros", "upper": "ZAGROS"}
    for rel in ("ops/ansible/netbird_acl_taxonomy.yml", "ops/warrant/rule-intents/netbird-acl.yaml",
                "ops/warrant/port-sets.yaml", "ops/warrant/generate.py", "ops/ansible/netbird_acl_matrix.yml"):
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, d / rel)
    tax = d / "ops/ansible/netbird_acl_taxonomy.yml"
    t = tax.read_text().split("\n")
    at = next(i for i, l in enumerate(t) if l.startswith("netbird_exercise_template:"))
    t[at:at] = ["  # BEGIN goatlite zagros"] + r.acl_taxonomy_block(f).split("\n") + ["  # END goatlite zagros"]
    tax.write_text("\n".join(t))
    intents = d / "ops/warrant/rule-intents/netbird-acl.yaml"
    n = intents.read_text().rstrip("\n").split("\n")
    if not any(re.match(r"^netbird_acl_tests:\s*$", l) for l in n):
        n += ["", "netbird_acl_tests:"]
    at = next(i for i, l in enumerate(n) if re.match(r"^netbird_acl_tests:\s*$", l))
    n[at + 1:at + 1] = ["  # BEGIN acl-tests"] + r.acl_tests_block(f).split("\n") + ["  # END acl-tests"]
    n.append("")
    at = next(i for i, l in enumerate(n) if re.match(r"^(netbird_exercise_rules_template|netbird_acl_tests):", l))
    n[at:at] = ["  # BEGIN goatlite zagros"] + r.acl_intents_block(f).split("\n") + ["  # END goatlite zagros"]
    intents.write_text("\n".join(n))


class ThenFederationBoundary(unittest.TestCase):
    src = SCRIPT.read_text()

    def leg(self):
        start = self.src.index('if [ -z "$STOPPED" ] && [ "$THEN" = federation-boundary ]; then')
        return self.src[start:self.src.index('\n  fi\n', self.src.index("fb-doctor-target", start))]

    def test_then_takes_federation_boundary_with_a_joining_site(self):
        case = re.search(r'case "\$THEN" in\n.*?\nesac', self.src, re.S).group(0)
        for jsite, rc, says in (("beta", 0, "2 3 8"), ("", 2, "--then federation-boundary needs --joiner-site")):
            script = f'die() {{ echo "$*" >&2; exit 2; }}\nTHEN=federation-boundary; JSITE={jsite}; OBS_N=4; BG_N=5; NJ_N=6; SB_N=7; FB_N=8; HOSTS="2 3"\n{case}\necho "$HOSTS"\n'
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, rc, p.stderr)
            self.assertIn(says, p.stdout + p.stderr)

    def test_the_class_and_the_declaration_pass_the_checks_join_node_and_ci_make(self):
        fn = self.src[self.src.index("class_acl() {"):]
        edit = fn[fn.index("\n", fn.index("<<'PY'")) + 1:fn.index("\nPY\n")]
        what = re.search(r'class_acl PEERING-EDGE "([^"]*)"', self.leg()).group(1)
        self.assertNotIn("'", what)
        decl = next(l.strip() for l in self.leg().splitlines() if "_scope.yaml" in l and "on_laptop" in l)
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            goatlite_tree(d)
            p = subprocess.run(["python3", "-", "ops/ansible/netbird_acl_taxonomy.yml", "ops/warrant/rule-intents/netbird-acl.yaml", "zagros", "PEERING-EDGE", what],
                               input=edit, cwd=d, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            g = subprocess.run(["python3", "ops/warrant/generate.py"], cwd=d, capture_output=True, text=True, timeout=60)
            self.assertEqual(g.returncode, 0, g.stdout + g.stderr)
            rules = yaml.safe_load((d / "ops/ansible/netbird_acl_matrix.yml").read_text())["netbird_acl_matrix"]["zagros"]["rules"]
            into = [x for x in rules if "PEERING-EDGE" in (x.get("destinations") or []) + (x.get("sources") or [])]
            self.assertEqual(len(into), 1, into)
            self.assertEqual((into[0]["sources"], into[0]["destinations"], into[0]["protocol"], into[0]["ports"], into[0]["bidirectional"]),
                             (["PLATFORM-ADMIN"], ["PEERING-EDGE"], "tcp", ["22"], False))
            # The machine's declarations and the membership declaration, as the laptop writes them.
            (d / "ops/ansible/inventory").mkdir(parents=True)
            (d / "ops/ansible/inventory/mgmt-hosts.ini").write_text("[zagros_hosts]\nmgmt-zagros-01 ansible_host=10.88.0.2\n")
            script = ('on_laptop() { printf "%s\\n" "$1"; }\nSTOPPED=""\nNET=zagros; UPN=ZAGROS; FB=zagros-federation-boundary-1; FB_ADDR=10.88.0.8; FB_USER=labop; FB_FAMILY=small-computer; NB_VERSION=0.75.1\n'
                      'FBG=zagros_federation_boundary_hosts; MEMB=ops/warrant/membership/zagros\n' + decl + "\n")
            sent = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30).stdout.split("\n")[0]
            r = subprocess.run(["bash", "-c", sent.replace("cd ~/goatcore", f"cd {d}")], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            v = yaml.safe_load((d / "ops/ansible/group_vars/zagros_federation_boundary_hosts/vars.yml").read_text())
            self.assertEqual((v["site_id"], v["netbird_version"], v["platform_family"]), ("zagros", "0.75.1", "small-computer"))
            self.assertIn("zagros-federation-boundary-1 ansible_host=10.88.0.8 ansible_user=labop",
                          (d / "ops/ansible/inventory/mgmt-hosts.ini").read_text())
            entries = yaml.safe_load((d / "ops/warrant/membership/zagros/substrate.yaml").read_text())["entries"]
            self.assertEqual([(e["peer"], e["exact"]) for e in entries], [("zagros-federation-boundary-1", ["ZAGROS-PEERING-EDGE"])])
            ops = d / "operators"
            ops.mkdir()
            c = subprocess.run(["python3", str(ROOT / "ops/warrant/membership.py"), "--check", "--scope", "zagros",
                                "--dir", str(d / "ops/warrant/membership"), "--network-dir", str(d / "ops/warrant/network"),
                                "--taxonomy", str(d / "ops/ansible/netbird_acl_taxonomy.yml"), "--operators-dir", str(ops)],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(c.returncode, 0, c.stdout + c.stderr)

    def test_the_converger_runs_bounded_through_phase_10_only_and_its_log_is_kept_masked(self):
        body = self.leg()
        start = body.index('if [ "$n" = 10 ]; then')
        self.assertLess(start, body.index('step "fb-join-$n"'), "started before phase 10")
        self.assertLess(body.index('step "fb-join-$n"'), body.index("touch /tmp/fb-converger.stop"), "stopped after it")
        run = next(l for l in body.splitlines() if "goat warrant apply" in l and "on_laptop" in l)
        for want in ("--membership --scope $NET", "--mode enforce", "--max-changes 1", "--acl-declaration ops/ansible",
                     "GOAT_CONTEXT=$NET", "cp ops/enrollment/ca/$NET/root-cert.pem ~/.goat/contexts/$NET/ca-roots.pem", "python3 ops/secrets/posture.py exec --"):
            self.assertIn(want, run)
        self.assertIn('mask "$RECORD/fb-converger.log"', body)
        # The phase 10 failure is recorded after the converger is stopped and its log kept.
        self.assertLess(body.index('mask "$RECORD/fb-converger.log"'), body.index('STOPPED="join-node --class federation-boundary phase $n"'))
        sent = subprocess.run(["bash", "-c", 'NET=zagros; zone=zagros.lan; MEMB=ops/warrant/membership/zagros\n'
                               'on_laptop() { printf "%s\\n" "$1"; }\n' + run.strip().split(" || ")[0]], capture_output=True, text=True).stdout.strip()
        self.assertEqual(subprocess.run(["bash", "-n", "-c", sent], capture_output=True).returncode, 0, sent)
        # ssh runs it in a shell that is not a login shell, whose PATH lacks ~/.local/bin,
        # where the laptop's provisioning installs goat: the loop puts it there first.
        loop = sent[sent.index("sh -c '"):]
        self.assertLess(loop.index("export PATH=$HOME/.local/bin:$PATH;"), loop.index("goat warrant apply"), loop)
        prov = (ROOT / "ops/vm-image/zero-saas/laptop-provision.sh").read_text()
        self.assertIn('crates/target/release/goat "$HOME/.local/bin/"', prov)

    def test_the_machine_is_declared_before_its_first_phase_and_named_as_its_peer(self):
        body = self.leg()
        for first in ("federation-boundary: {}}}", "step fb-acl", "_scope.yaml"):
            self.assertLess(body.index(first), body.index('step "fb-join-$n"'), first)
        self.assertIn("--class federation-boundary --address $FB_ADDR --from $n --to $n", body)
        self.assertIn("for n in $(seq 1 15)", body)
        # The VM's host name is the node name, which the declaration names the peer by.
        self.assertIn('seed "$FB" ubuntu "$FB_N"', self.src)
        self.assertIn('boot "$FB" "$R/fb.qcow2"', self.src)


if __name__ == "__main__":
    unittest.main()
