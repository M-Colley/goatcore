#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --then goat-processors: a goat-processors machine joins the
joining site (gate J11).

join-node mints a goat-processors machine's key with its type's group, FUSION, only
where the goatnet's taxonomy has FUSION and its rule intents let PLATFORM-ADMIN and INFRA reach
FUSION on SSH (GB-431, ADR 1275 2d). A goatlite declares neither, so the harness grows
both. The growth is run here against the taxonomy and intents the goatlite render
writes, and each declaration edit against the line the harness writes."""
import importlib.util
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")


def render():
    spec = importlib.util.spec_from_file_location("goatlite_render", ROOT / "ops/scripts/goatlite-render.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class ThenGoatProcessors(unittest.TestCase):
    src = SCRIPT.read_text()

    def block(self):
        return self.src[self.src.index('if [ -z "$STOPPED" ] && [ "$THEN" = goat-processors ]; then'):]

    def growth(self):
        b = self.block()
        start = b.index("<<'PY'")
        return b[b.index("\n", start) + 1:b.index("\nPY\n", start)]

    def test_the_acl_growth_adds_fusion_reached_by_the_administrator_and_infra_on_ssh(self):
        m = render()
        facts = {"name": "zagros", "upper": "ZAGROS"}
        with tempfile.TemporaryDirectory() as d:
            # A policy directory as ops/warrant/generate.py reads it: the port sets and
            # the rule intents, so the grown intents are generated as the harness does.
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
            self.assertEqual([g["suffix"] for g in groups].count("FUSION"), 1, "added once, on a second run too")
            rules = yaml.safe_load(intents.read_text())["netbird_acl_matrix"]["zagros"]["rules"]
            fusion = [r for r in rules if "FUSION" in r.get("destinations", [])]
            # The administrator and the site's management hosts (INFRA) each reach it on
            # SSH, one way: join-node refuses a site that lacks either (GB-431, ADR 1275 2d).
            self.assertEqual(sorted((r["sources"][0], len(r["sources"]), r["protocol"], r["port_set"], r["action"], r["bidirectional"]) for r in fusion),
                             [("INFRA", 1, "tcp", "shell", "accept", False), ("PLATFORM-ADMIN", 1, "tcp", "shell", "accept", False)], rules)
            # The generator refuses a literal `ports:` line in the intents, and renders
            # the named set: tcp 22 alone.
            g = subprocess.run(["python3", str(ROOT / "ops/warrant/generate.py"), "--policy-dir", d, "--stdout"],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(g.returncode, 0, g.stderr)
            out = yaml.safe_load(g.stdout)["netbird_acl_matrix"]["zagros"]["rules"]
            gen = [x for x in out if "FUSION" in x.get("destinations", [])]
            self.assertEqual([(x["protocol"], x["ports"]) for x in gen], [("tcp", ["22"])] * 2)

    def test_the_class_is_declared_at_the_joining_site_before_the_first_join(self):
        b = self.block()
        self.assertLess(b.index("goat-processors: {}}}"), b.index('step "gp-join-$n"'))
        line = next(l for l in b.splitlines() if "sed -i 's/^" in l and "goat-processors: {}}}" in l)
        cmd = re.search(r'on_laptop "(cd ~/goatcore && sed .*?goatbuilder\.yaml)"', line).group(1)
        cmd = (cmd.replace("$JSITE", "beta").replace("$NET", "zagros").replace("$CLASS", "core")
               .replace("\\$", "$").replace("cd ~/goatcore && ", ""))
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/goatbuilder/goatbuilder.yaml"
            f.parent.mkdir(parents=True)
            f.write_text("    sites:\n      - {name: beta, role: joiner, joins: zagros, classes: {core: {}}}\n")
            p = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(f.read_text(), "    sites:\n      - {name: beta, role: joiner, joins: zagros, classes: {core: {}, goat-processors: {}}}\n")

    def test_the_runner_is_listed_for_the_goatnet_once(self):
        line = next(l for l in self.block().splitlines() if "lite-pins.yaml" in l and "opt_in" in l)
        cmd = re.search(r'on_laptop "(cd ~/goatcore && .*?lite-pins\.yaml)"', line).group(1)
        cmd = cmd.replace("$NET", "zagros").replace("\\$", "$").replace("cd ~/goatcore && ", "")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/pins/lite-pins.yaml"
            f.parent.mkdir(parents=True)
            f.write_text("goatnets:\n  zagros:\n    members:\n      - zagros_hosts\ncomponents: {}\n")
            for _ in range(2):
                p = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(yaml.safe_load(f.read_text())["goatnets"]["zagros"]["opt_in"], ["goat-processors-runner"])
            self.assertEqual(f.read_text().count("opt_in"), 1)

    def test_the_machines_group_becomes_a_member_of_the_goatnet_once(self):
        # Phase 13 installs a release component only on a member group that pins it:
        # without this, it skipped the runner ("not a member group of the goatnet").
        m = render()
        line = next(l for l in self.block().splitlines() if "lite-pins.yaml" in l and "      - $GPG" in l and "sed -i" in l)
        cmd = re.search(r'on_laptop "(cd ~/goatcore && .*?lite-pins\.yaml)"', line).group(1)
        cmd = (cmd.replace("$GPG", "beta_goat_processors_hosts").replace("${NET}", "zagros").replace("$NET", "zagros")
               .replace("\\$", "$").replace("cd ~/goatcore && ", ""))
        f_ = {"name": "zagros", "name_us": "zagros", "group": "zagros_hosts"}
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops/pins/lite-pins.yaml"
            f.parent.mkdir(parents=True)
            # The goatlite's block as the render writes it, with the core group the
            # leg added before, between the render's markers.
            block = m.pins_block(f_).replace("      - zagros_hosts", "      - zagros_hosts\n      - beta_hosts")
            f.write_text(f"goatnets:\n# BEGIN goatlite zagros\n{block}\n# END goatlite zagros\ncomponents: {{}}\n")
            for _ in range(2):
                p = subprocess.run(["bash", "-c", cmd], cwd=d, capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
            members = yaml.safe_load(f.read_text())["goatnets"]["zagros"]["members"]
            self.assertEqual(sorted(members), ["beta_goat_processors_hosts", "beta_hosts", "zagros_hosts"])
            self.assertEqual(f.read_text().count("beta_goat_processors_hosts"), 1)

    def test_the_pins_and_the_intent_are_rendered_and_signed_before_the_first_join(self):
        b = self.block()
        self.assertLess(b.index("step gp-pins"), b.index('step "gp-join-$n"'))
        gp_pins = next(l for l in b.splitlines() if "step gp-pins" in l)
        for want in ("goatbuilder -v --offline pins --yes", "python3 ~/gp-sign-intent.py $NET",
                     "pins --check", "goat_processors_runner_release:"):
            self.assertIn(want, gp_pins)
        self.assertNotIn("'", gp_pins[gp_pins.index('"'):], "step runs its command inside bash -lc '...'")
        start = b.index('on_laptop "cat > ~/gp-sign-intent.py"')
        script = b[b.index("\n", start) + 1:b.index("\nPY\n", start)]
        compile(script, "gp-sign-intent.py", "exec")
        # The signer calls the goatlite render's own functions, by these names.
        m = render()
        for name in ("load_config", "facts", "sign_intent", "Report", "REPO"):
            self.assertTrue(hasattr(m, name), name)
            self.assertIn(f"m.{name}", script)

    def test_the_machine_declares_its_family_and_the_site_facts_its_plays_read(self):
        b = self.block()
        vars_block = b[b.index("platform_family: host-class"):b.index("\nEOF", b.index("platform_family: host-class"))]
        for line in ("site_id: $JSITE", "join_founder_site: $NET", "site_dns_zone: $zone",
                     "site_enrollment_dns: netbird.$zone", 'mesh_enrollment_url: "https://netbird.$zone:443"',
                     'netbird_version: "$NB_VERSION"'):
            self.assertIn(line, vars_block)

    def test_the_runner_configuration_is_declared_and_reads_no_router(self):
        # GB-395: the runner's play installs nothing without it. The leg's acceptance is
        # the conformance replay, so the runner has no fabric section and no fabric
        # output: the runner's doctor fails a fabric output connected to no router, and
        # the deploy play's health step refuses any doctor fail.
        b = self.block()
        start = b.index("platform_family: host-class")
        text = b[start:b.index("\nEOF", start)]
        for var, val in (("$GP", "beta-goat-processors-1"), ("$JSITE", "beta"), ("$NET", "zagros"),
                         ("$zone", "zagros.lan"), ("$NB_VERSION", "0.75.1")):
            text = text.replace(var, val)
        c = yaml.safe_load(text)["goat_processors_runner_config"]
        self.assertEqual((c["name"], c["site"]), ("beta-goat-processors-1", "beta"))
        self.assertNotIn("fabric", c)
        self.assertNotIn("fabric", c.get("outputs") or {})
        self.assertTrue(c["inputs"] and c["pipeline"], c)

    def test_the_acceptance_follows_doctor_in_order(self):
        b = self.block()
        order = [b.index(s) for s in ('step gp-doctor-target', 'step gp-running',
                                      'host_step gp-conformance-vectors gp_vectors_same',
                                      'host_step gp-conformance-replay gp_replay')]
        self.assertEqual(order, sorted(order))
        self.assertNotIn("gp-selftest", b)

    def functions(self):
        # host_step's checks, defined before the run starts, with the laptop stood in for.
        src = self.src
        start = src.index("GP_VERSION=")
        return src[start:src.index("# node_diag <step>", start)]

    def run_check(self, d, fn, repo_vectors, host_vectors, selftest):
        tree = Path(d) / "src" / "goat-processors-x"
        for name, body in repo_vectors.items():
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            (tree / name).write_text(body)
        subprocess.run(["tar", "-czf", str(Path(d) / "src.tgz"), "-C", str(Path(d) / "src"), "goat-processors-x"], check=True)
        host = Path(d) / "host"
        for name, body in host_vectors.items():
            (host / name).parent.mkdir(parents=True, exist_ok=True)
            (host / name).write_text(body)
        (Path(d) / "selftest.json").write_text(selftest)
        script = (f'R={d}/run; mkdir -p "$R"\n' + self.functions()
                  + f'\ncurl() {{ cat {d}/src.tgz; }}\n'
                  + f'on_gp() {{ case "$1" in *selftest*) cat {d}/selftest.json ;; *) (cd {host} && bash -c "${{1#*&& }}") ;; esac; }}\n'
                  + (f'gp_vectors_same >/dev/null\n' if fn == "gp_replay" else "") + fn + "\n")
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60)

    def test_the_vectors_must_be_the_repositorys_byte_for_byte(self):
        same = {"packs/p/vectors/a.json": "{}\n", "packs/q/vectors/b.json": "[1]\n"}
        for host, rc in ((same, 0), ({**same, "packs/q/vectors/b.json": "[2]\n"}, 1),
                         ({"packs/p/vectors/a.json": "{}\n"}, 1)):
            with tempfile.TemporaryDirectory() as d:
                p = self.run_check(d, "gp_vectors_same", same, host, "{}")
                self.assertEqual(p.returncode, rc, p.stdout + p.stderr)
                if rc == 0:
                    self.assertIn("the same vectors", p.stdout)

    def test_the_replay_must_match_every_vector_the_repository_has(self):
        vectors = {"packs/p/vectors/a.json": "{}\n", "packs/q/vectors/b.json": "[1]\n"}
        for selftest, rc in (('{"vectors": 2, "passed": 2, "failed": []}', 0),
                             ('{"vectors": 2, "passed": 1, "failed": ["b"]}', 1),
                             ('{"vectors": 1, "passed": 1, "failed": []}', 1)):
            with tempfile.TemporaryDirectory() as d:
                p = self.run_check(d, "gp_replay", vectors, vectors, selftest)
                self.assertEqual(p.returncode, rc, p.stdout + p.stderr)
                self.assertIn("the repository has 2", p.stdout)

    def test_then_takes_goat_processors_with_a_joining_site(self):
        # The case statement, run alone with each value.
        case = re.search(r'case "\$THEN" in\n.*?\nesac', self.src, re.S).group(0)
        for then, jsite, rc, says in (("goat-processors", "", 2, "--then goat-processors needs --joiner-site"),
                                      ("goat-processors", "beta", 0, "2 3 4"),
                                      ("tap", "beta", 2, "--then takes obs, breakglass, network-jump, simple-boundary, goat-processors, federation-boundary or overlay")):
            script = (f'die() {{ echo "$*" >&2; exit 2; }}\nTHEN={then}; JSITE={jsite}; OBS_N=4; BG_N=5; HOSTS="2 3"\n'
                      + case + '\necho "$HOSTS"\n')
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, rc, p.stderr)
            self.assertIn(says, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
