#!/usr/bin/env python3
"""Tutorial 2's checkpoints give the commands a cold reader needs to meet them.

  * The cross-site row (goat-xsite-roundtrip in
    ops/validation/acceptance-tests.yaml) runs goat with one context per site
    and per site's operator. join-node's phase 15 runs it, and so does
    checkpoint 2's assay. Without the contexts the row is UNKNOWN: phase 15
    fails and the assay exits 3 (GB-048). A goatlite installs them with
    ops/scripts/create-founder-identity.sh <site> [--operator]; the hardware
    section gives the four commands before the run resumes at phase 13, after
    phase 10 has recorded the joiner's mesh address, and checkpoint 2 refers
    back to them.
  * identity-roundtrip.sh takes each site's Kratos admin API. The management
    host publishes it on 127.0.0.1:4434 only
    (ops/compose/mgmt-host/docker-compose.ory.yml), so the reader needs one
    ssh -L forward per site, on two local ports, and the URLs those give.
  * The label printer is site practice (ADR 1282), and nothing checks for it;
    the section does not present it as a prerequisite.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs/tutorials/02-first-federated-node.md"


def section(text, heading):
    """The body of `## <heading>`, up to the next `## ` heading."""
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return m.group(1) if m else ""


class Checkpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = PAGE.read_text()
        cls.done = section(text, "Done means proven, not deployed")
        cls.hardware = section(text, "Run it on your hardware")
        assert cls.done and cls.hardware, "tutorial 2 lacks a section this test reads"

    def test_the_site_contexts_are_made_before_phase_15_runs(self):
        resume = self.hardware.find("--yes --from 13")
        self.assertGreater(resume, 0, "the hardware section no longer resumes the run at phase 13")
        before_resume = self.hardware[:resume]
        for site in ("<founder-site>", "<joiner-site>"):
            self.assertIn(f"ops/scripts/create-founder-identity.sh {site}\n", before_resume,
                          f"the context command for {site} does not come before phase 13 resumes")
            # The cross-site row runs as each site's operator (ops/** crosses, hello/** does not).
            self.assertIn(f"ops/scripts/create-founder-identity.sh {site} --operator", before_resume,
                          f"the operator context command for {site} does not come before phase 13 resumes")
        # The joiner's router comes up at phase 13: before it, the joiner's two
        # runs install their contexts and exit 3, and the reader goes on.
        for needed in ("goat --context <joiner-site> status", "UNKNOWN", "phase 15",
                       "installed, not yet\nverified", "exit 3"):
            self.assertIn(needed, before_resume, f"the step before phase 13 resumes does not name {needed}")
        # The script's router is tls/<goatlite_host>:7447 from the site's vars.yml.
        # A joiner copy that keeps the founder's address gives a <joiner-site>
        # context on the founder's router, and the cross-site row then proves one router.
        self.assertIn("`goatlite_host`", before_resume, "the step does not say where the context's router comes from")
        for needed in ("UNKNOWN", "GB-048", "before resuming the run at phase 13"):
            self.assertIn(needed, self.done, f"checkpoint 2 does not name {needed}")
        before = section(PAGE.read_text(), "Before the real run")
        self.assertIn("`goatlite_host: <joiner host address>`", before,
                      "the joiner's copy of vars.yml is not told to take the joiner's goatlite_host")

    def test_the_round_trip_gives_both_forwards_and_urls(self):
        self.assertRegex(self.done, r"ssh -N -L 14434:127\.0\.0\.1:4434 <user>@<founder host>")
        self.assertRegex(self.done, r"ssh -N -L 24434:127\.0\.0\.1:4434 <user>@<joiner host>")
        self.assertRegex(self.done, r"--founder http://127\.0\.0\.1:14434 --joiner http://127\.0\.0\.1:24434")

    def test_the_label_printer_is_practice_not_a_prerequisite(self):
        para = next((p for p in self.hardware.split("\n\n") if "label printer" in p), "")
        self.assertTrue(para, "the label printer paragraph is gone; this test reads it")
        self.assertNotIn("you also need a label printer", para)
        self.assertIn("nothing in this tutorial checks", para)


if __name__ == "__main__":
    unittest.main()
