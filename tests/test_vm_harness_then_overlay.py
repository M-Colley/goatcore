#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --then overlay: a machine of a private overlay's type joins
the joining site (gate J26), with ops/e2e/vm/laptop-overlay.sh on the operator machine.

The leg's site edits are run here against the line the harness writes, and each
refusal the helper expects is tied to the words goatbuilder prints, so a change to
either breaks this test rather than a VM run."""
import importlib.util
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
HELPER = ROOT / "ops/e2e/vm/laptop-overlay.sh"
SITE_LINE = "    sites:\n      - {name: beta, role: joiner, joins: zagros, classes: {core: {}}}\n"


def render():
    spec = importlib.util.spec_from_file_location("goatlite_render", ROOT / "ops/scripts/goatlite-render.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def run(cmd, cwd):
    return subprocess.run(["bash", "-c", cmd], cwd=cwd, capture_output=True, text=True, timeout=30)


class ThenOverlay(unittest.TestCase):
    src = SCRIPT.read_text()
    helper = HELPER.read_text()

    def block(self):
        b = self.src[self.src.index('if [ -z "$STOPPED" ] && [ "$THEN" = overlay ]; then'):]
        return b[:b.index("\nfi\n")]

    def test_the_leg_needs_a_joining_site(self):
        case = self.src[self.src.index('case "$THEN" in'):]
        case = case[:case.index("esac")]
        self.assertRegex(case, r'overlay\)\n\s+\[ -n "\$JSITE" \] \|\| die "--then overlay needs --joiner-site')
        self.assertIn("federation-boundary, overlay, network-tap or first-bite", case)

    def test_the_class_is_declared_at_the_joining_site_before_the_first_join(self):
        b = self.block()
        self.assertLess(b.index("example-overlay: {}}}"), b.index('step "overlay-join-$n"'))
        line = next(l for l in b.splitlines() if "sed -i 's/^" in l and "example-overlay: {}}}" in l)
        cmd = re.search(r'on_laptop "(cd ~/goatcore && sed .*?goatbuilder\.yaml)"', line).group(1)
        cmd = (cmd.replace("$JSITE", "beta").replace("$NET", "zagros").replace("$CLASS", "core")
               .replace("\\$", "$").replace("cd ~/goatcore && ", ""))
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/goatbuilder/goatbuilder.yaml"
            f.parent.mkdir(parents=True)
            f.write_text(SITE_LINE)
            p = run(cmd, d)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(f.read_text(), SITE_LINE.replace("{core: {}}", "{core: {}, example-overlay: {}}"))

    def test_the_known_types_probe_declares_its_class_on_that_line_and_puts_it_back(self):
        # join-node refuses a class its site does not declare (GB-247) before it looks
        # the type up, so the probe class is declared at the site for that one plan.
        b = self.helper[self.helper.index("CFG=ops/goatbuilder/goatbuilder.yaml"):]
        sed = next(l.strip() for l in b.splitlines() if l.strip().startswith('sed -i "s/^'))
        grep = next(l.strip() for l in b.splitlines() if l.strip().startswith('grep -q "^'))
        grep = grep[:grep.index(" || ")]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/goatbuilder/goatbuilder.yaml"
            f.parent.mkdir(parents=True)
            grown = SITE_LINE.replace("{core: {}}", "{core: {}, example-overlay: {}}")
            f.write_text(grown)
            p = run(f'CFG=ops/goatbuilder/goatbuilder.yaml; SITE=beta\n{sed}\n{grep}', d)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(f.read_text(), grown.replace("classes: {", "classes: {no-such-type: {}, "))
        self.assertIn('cp "$HOME/overlay-staged/goatbuilder.yaml" "$CFG"', b[:b.index("GB-247")])

    def test_each_refusal_the_helper_expects_is_what_goatbuilder_prints(self):
        src = {p: (ROOT / "crates/goatbuilder/src" / p).read_text() for p in ["source.rs", "joinnode.rs"]}
        expected = {
            # case: (code, words as the helper expects them, the source that prints them)
            "unreachable": ("GB-420", "(check: fetch)", "source.rs"),
            "missing": ("GB-420", "no tag rel/v9 fetched", "source.rs"),
            "unpinned": ("GB-374", "is pinned only by its signer", "source.rs"),
            "wrong-signer": ("GB-420", "is not signed by the ssh-ed25519 key", "source.rs"),
        }
        for case, (code, words, file) in expected.items():
            line = next(l for l in self.helper.splitlines() if l.strip().startswith(f"{case})"))
            self.assertIn(f"code={code}", line, case)
            self.assertIn(f'words="{words}"', line, case)
        s = src["source.rs"]
        self.assertIn('pub(crate) const TYPE_CODE: &str = "GB-420";', s)
        self.assertIn('(check: {check})', s)
        self.assertIn('no tag {tag} fetched with', s)
        self.assertIn('is pinned only by its signer', s)
        self.assertIn('is not signed by {}', s)
        self.assertRegex(s, r'format!\(\s*"the \{kind\} key')
        self.assertIn("is not the commit's content", s)
        self.assertIn('expect GB-420 "is not the commit\'s content"', self.helper)

    def growth(self):
        b = self.block()
        start = b.index("<<'PY'")
        return b[b.index("\n", start) + 1:b.index("\nPY\n", start)]

    def test_the_type_declares_a_group_of_the_sites_own_taxonomy(self):
        # ADR 1275 row 2e: an overlay's type declares a group of its site's own
        # taxonomy, never one of goatcore's reserved tiers or a tier of people.
        line = next(l for l in self.helper.splitlines() if "type: example-overlay" in l and "printf" in l)
        self.assertIn("mesh_groups: [EXAMPLE-OVERLAY]", line)
        j = (ROOT / "crates/goatbuilder/src/joinnode.rs").read_text()
        for const in ("RESERVED_GROUPS", "PERSON_TIERS"):
            listed = re.search(r"const %s: &\[&str\] = &\[([^\]]*)\];" % const, j).group(1)
            self.assertNotIn('"EXAMPLE-OVERLAY"', listed, const)

    def test_the_acl_growth_adds_the_group_reached_by_the_administrator_on_ssh(self):
        m = render()
        facts = {"name": "zagros", "upper": "ZAGROS"}
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "rule-intents").mkdir()
            (Path(d) / "port-sets.yaml").write_text((ROOT / "ops/warrant/port-sets.yaml").read_text())
            tax, intents = Path(d) / "taxonomy.yml", Path(d) / "rule-intents/netbird-acl.yaml"
            tax.write_text("netbird_acl_taxonomy:\n" + m.acl_taxonomy_block(facts) + "\n")
            intents.write_text("netbird_acl_matrix:\n" + m.acl_intents_block(facts) + "\n")
            script = Path(d) / "growth.py"
            script.write_text(self.growth())
            for _ in range(2):
                p = subprocess.run(["python3", str(script), str(tax), str(intents), "zagros"], capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
            groups = yaml.safe_load(tax.read_text())["netbird_acl_taxonomy"]["zagros"]["groups"]
            self.assertEqual([g["suffix"] for g in groups].count("EXAMPLE-OVERLAY"), 1, "added once, on a second run too")
            rules = yaml.safe_load(intents.read_text())["netbird_acl_matrix"]["zagros"]["rules"]
            mine = [r for r in rules if "EXAMPLE-OVERLAY" in r.get("destinations", [])]
            self.assertEqual(len(mine), 1, rules)
            r = mine[0]
            self.assertEqual((r["sources"], r["protocol"], r["port_set"], r["action"], r["bidirectional"]),
                             (["PLATFORM-ADMIN"], "tcp", "shell", "accept", False))
            g = subprocess.run(["python3", str(ROOT / "ops/warrant/generate.py"), "--policy-dir", d, "--stdout"],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(g.returncode, 0, g.stderr)
            out = yaml.safe_load(g.stdout)["netbird_acl_matrix"]["zagros"]["rules"]
            gen = [x for x in out if "EXAMPLE-OVERLAY" in x.get("destinations", [])]
            self.assertEqual([(x["protocol"], x["ports"]) for x in gen], [("tcp", ["22"])])

    def test_the_acl_is_applied_before_the_first_join_and_every_phase_runs(self):
        b = self.block()
        self.assertLess(b.index("step founder-acl-overlay"), b.index('step "overlay-refused-$c"'))
        self.assertLess(b.index("step founder-acl-overlay"), b.index('step "overlay-join-$n"'))
        self.assertIn("for n in $(seq 1 15); do", b)
        self.assertLess(b.index('step "overlay-join-$n"'), b.index("step overlay-doctor-target"))
        self.assertLess(b.index("step overlay-doctor-target"), b.index("step overlay-read-back"))
        self.assertLess(b.index("step overlay-read-back"), b.index("step overlay-changed-copy-refused"))
        for gone in ("enrol-refused", "stand-in mesh", "NOT_RUN+=", "mgmt-hosts-mesh.ini"):
            self.assertNotIn(gone, b, gone)
        self.assertNotIn("enrol-refused", self.helper)


if __name__ == "__main__":
    unittest.main()
