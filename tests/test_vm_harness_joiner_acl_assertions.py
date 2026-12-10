#!/usr/bin/env python3
"""ops/e2e/vm/founder.sh: a joining site has the goatnet's ACL assertions for itself.

The example a full-preset goatnet grows from sets assay_probe_enabled: true, and the
joining site's group_vars are the founder's copied, so the joining site declares the
probe too. Phase 1's config preflight (standup-config-preflight.py,
check_assay_probe_blocks) then refuses the site until netbird_acl_tests in
ops/warrant/rule-intents/netbird-acl.yaml holds assertions for it: the step
docs/tutorials/01-new-goatnet.md gives an operator for a site. The founder's come
from ops/scripts/goatlite-render.py; the harness writes the joining site's with the
render's own acl_tests_block and marker_block, before join-node runs.

The step is the heredoc founder.sh runs on the laptop; here it runs against a
temporary tree that holds the render and the goatnet's rule intents, as the
laptop's checkout does after the founder's standup."""
import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/e2e/vm" / ("found" + "er.sh")
RENDER = ROOT / "ops/scripts/goatlite-render.py"
INTENTS = "ops/warrant/rule-intents/netbird-acl.yaml"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def step():
    """The joining site's assertions step: the heredoc after its marker comment."""
    text = SCRIPT.read_text()
    m = re.search(r"# The joining site's ACL assertions.*?<<'PY'[^\n]*\n(.*?)\nPY\n", text, re.S)
    if not m:
        raise AssertionError("founder.sh has no step for the joining site's ACL assertions")
    return m.group(1)


class JoinerAclAssertions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        for rel in ("ops/scripts/goatlite-render.py", "ops/warrant/port-sets.yaml"):
            (self.tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / rel, self.tmp / rel)
        # The goatnet's rule intents as the founder's render leaves them: its rules and
        # its assertions, under the netbird_acl_tests key.
        render = load(self.tmp / "ops/scripts/goatlite-render.py", "render_fixture")
        f = {"name": "zagros"}
        (self.tmp / INTENTS).parent.mkdir(parents=True, exist_ok=True)
        (self.tmp / INTENTS).write_text("netbird_acl_matrix:\n  zagros:\n    rules: []\n\nnetbird_acl_tests:\n")
        render.marker_block(self.tmp / INTENTS, "zagros", render.acl_tests_block(f), render.Report(), False,
                            tag="acl-tests", insert_after=r"^netbird_acl_tests:\s*$")
        self.founder = yaml.safe_load((self.tmp / INTENTS).read_text())["netbird_acl_tests"]["zagros"]
        self.render = render

    def run_step(self, site="beta"):
        return subprocess.run([sys.executable, "-", site], input=step(), capture_output=True, text=True, cwd=self.tmp)

    def tests(self):
        return yaml.safe_load((self.tmp / INTENTS).read_text())["netbird_acl_tests"]

    def test_the_joining_site_gets_the_renders_assertions_and_the_founders_are_kept(self):
        r = self.run_step()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        t = self.tests()
        self.assertEqual(t["zagros"], self.founder)
        expected = yaml.safe_load(self.render.acl_tests_block({"name": "beta"}))["beta"]
        self.assertEqual(t["beta"], expected)

    def test_phase_1s_check_passes_for_the_joining_site(self):
        self.assertEqual(self.run_step().returncode, 0)
        pre = load(ROOT / "ops/scripts/standup-config-preflight.py", "preflight_fixture")
        failed = []
        pre.fail = lambda msg, *a, **k: failed.append(msg)
        raw = "assay_probe_enabled: true\nsite_id: beta\nzenoh_universal_read_cns:\n  - goat-assay-probe-trial-peer\n"
        pre.check_assay_probe_blocks(yaml.safe_load(raw), raw, acl_tests=self.tests())
        self.assertEqual([m for m in failed if "netbird_acl_tests" in m], [])

    def test_a_second_run_changes_nothing(self):
        self.assertEqual(self.run_step().returncode, 0)
        once = (self.tmp / INTENTS).read_text()
        self.assertEqual(self.run_step().returncode, 0)
        self.assertEqual((self.tmp / INTENTS).read_text(), once)

    def test_it_runs_on_the_joining_path_before_the_node_joins(self):
        text = SCRIPT.read_text()
        at = text.index("# The joining site's ACL assertions")
        joins = text.index('step "join-$n"')
        self.assertLess(at, joins)
        self.assertIn('python3 - $JSITE', text[at:at + 600])


if __name__ == "__main__":
    unittest.main()
