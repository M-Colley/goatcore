#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh --preset: a lite founder (the default) or a full one.

A full founder takes the path a person takes to the full preset: the four facts are
rendered (ops/scripts/goatlite-render.py), `goatbuilder grow --yes` hands the goatlite
over to ops/goatbuilder/goatbuilder.yaml (docs/design/goatlite-growth.md section 6),
`goatbuilder secrets init` generates the goatnet's secrets, and every standup the harness
runs names its site, as a full run must. The harness keeps a copy of the four facts for
its own intent signing, because grow removes goatlite.yaml."""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")


def run(*args):
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, timeout=30)


class Preset(unittest.TestCase):
    def setUp(self):
        self.text = SCRIPT.read_text()
        self.code = [l for l in self.text.splitlines() if not l.lstrip().startswith("#")]

    def test_a_preset_other_than_lite_or_full_is_refused(self):
        p = run("--preset", "medium")
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("--preset is lite or full", p.stderr)

    def test_a_full_founder_runs_the_cli_avenue(self):
        p = run("--preset", "full", "--avenue", "scripts")
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("a full founder runs the cli avenue", p.stderr)

    def test_every_standup_the_harness_runs_names_its_site_under_full(self):
        calls = [l for l in self.code if re.search(r"goatbuilder -v --offline standup \$NET", l)]
        self.assertGreater(len(calls), 5, "the harness's standup calls")
        missing = [l.strip()[:120] for l in calls if "standup $NET$SITEARG" not in l]
        self.assertEqual(missing, [], "each carries $SITEARG")
        self.assertIn('full) SITEARG=" --site $NET"', self.text)
        self.assertIn('lite) SITEARG=""', self.text)

    def test_a_full_founder_is_rendered_grown_and_given_secrets_before_its_first_standup(self):
        render = self.text.index("python3 ops/scripts/goatlite-render.py --site $NET --config goatlite.yaml")
        grow = self.text.index("&& goatbuilder grow --yes &&")
        secrets = self.text.index("&& goatbuilder secrets init --env $NET &&")
        store = self.text.index("echo export GOAT_SECRET_STORE=env-file >> ~/.profile")
        first = self.text.index('step founder-to-10 "$TO10"')
        self.assertTrue(render < grow < secrets < store < first)

    def test_a_full_founders_goatlite_yaml_carries_the_checkouts_repo_and_components(self):
        block = self.text[self.text.index('on_laptop "cat >> ~/goatcore/goatlite.yaml" <<EOF'):]
        block = block[:block.index("\nEOF\n")]
        self.assertIn("repo: {source: example-org/example-repo", block)
        self.assertIn("netbird-mgmt: {declared_in: ops/pins/fleet-pins.yaml}", block)

    def test_the_intent_is_signed_from_the_kept_facts_not_goatlite_yaml(self):
        self.assertNotIn('m.REPO / "goatlite.yaml"', self.text)
        self.assertEqual(self.text.count("m.load_config(FACTS, net)"), 2)
        self.assertIn("cp goatlite.yaml ~/vm-founder-facts.yaml", self.text)

    def test_a_full_founder_declares_its_disk_unencrypted(self):
        self.assertIn("echo 'luks_volumes_mgmt_host: []' >> group_vars/${NET}_hosts/zz-vm-founder.yml", self.text)


    def test_the_record_names_what_declares_the_founders_values_under_either_preset(self):
        # The break-glass, network-jump and lab-disk declarations say where the founder's
        # value comes from: the goatlite's render, or under full the render grow handed over.
        self.assertIn('lite) SITEARG=""; ORIGIN="the goatlite"', self.text)
        self.assertIn('full) SITEARG=" --site $NET"; ORIGIN="the founder\'s render, handed over by goatbuilder grow"', self.text)
        decls = [l for l in self.code if "DECLS+=(" in l]
        fixed = [l.strip()[:100] for l in decls if "the goatlite declares" in l]
        self.assertEqual(fixed, [], "no declaration names the goatlite where the preset decides")
        self.assertGreaterEqual(sum("$ORIGIN declares" in l for l in decls), 3)

if __name__ == "__main__":
    unittest.main()
