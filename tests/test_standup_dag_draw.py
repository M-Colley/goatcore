#!/usr/bin/env python3
"""ops/goatbuilder/standup-dag.py --draw prints the scripts avenue's drawing of a
stand-up from goat-standup.sh's plan text (docs/design/goatbuilder-run-graph.md,
"Both avenues"). The plan below is the one crates/goatbuilder/src/standup.rs's
test the_drawing_in_each_mode_and_view draws, and each expected drawing is that
test's, byte for byte: both avenues draw the same graph the same way."""
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "ops/goatbuilder/standup-dag.py"

PLAN = """goat-standup: site=z  group=z_hosts  profile=lan  (PLAN — nothing executes)

=== Phase 1 [GATE] config preflight (fail-closed) ===
    true

=== Phase 2 [A] host baseline + LUKS (this site's nodes only) ===
    true

=== Observability leg "host" [A ∥] observability host: baseline + LUKS, then utility (Forgejo) ===
    true
    (log: /s/h.log)

=== Image pull [A ∥] every pinned image for z_hosts ===
    true
    (log: /s/p.log)

=== Phase 3 [T] generate per-instance secrets ===
    true

=== join the image pull before phase 5 ===

=== Phase 5 [A] mgmt-stack (site-bootstrap up to the account seed) ===
    true

=== Phase 12 [A] declared NetBird ACL: groups, then policies, then enforce (one play run) ===
    true
    needs: nothing

=== Phase 12 [GATE] the live NetBird account holds only the declared ACL for z, and no All-group rule ===
    true
    needs: acl

=== Phase 12 [T] mint the NetBird service identities this goatnet needs (creates only what is missing) ===
    true
    needs: acl infra-peers

=== join observability leg "host" before phase 12 ===

=== Phase 13 [GATE] acceptance suite (values derived from config) ===
    true

=== Phase 14 [A] break-glass node (ADR 1114) ===
    SKIPPED — has_breakglass_node is not true in group_vars/z_hosts/vars.yml

PLAN complete (lan profile). Remove --plan to execute.
"""

MAIN_SEQ = [
    "graph: standup z, mode sequential, main stages",
    " 1 > 2 > obs-host > pull > 3 > 5 > 12 > 13",
]
MAIN_MAX = [
    "graph: standup z, mode max-speed, main stages",
    "  1  config preflight (fail-closed)",
    "  2  host baseline + LUKS (this site's nodes only)",
    "     || obs-host: observability host: bas... (joins before 12)",
    "     || pull: every pinned image for z_hosts (joins before 5)",
    "  3  generate per-instance secrets",
    "  5  mgmt-stack (site-bootstrap up to the account ...  <- pull",
    " 12  declared NetBird AC... (3 steps, 3 in waves)  <- obs-host",
    " 13  acceptance suite (values derived from config)",
]
DETAIL_MAX = [
    "graph: standup z, mode max-speed, detailed",
    "  1  config preflight (fail-closed)",
    "  2  host baseline + LUKS (this site's nodes only)",
    "     || obs-host: observability host: bas... (joins before 12)",
    "     || pull: every pinned image for z_hosts (joins before 5)",
    "  3  generate per-instance secrets",
    "     <- pull joins",
    "  5  mgmt-stack (site-bootstrap up to the account seed)",
    " 12  wave 1: acl",
    " 12  wave 2: acl-gate | si-mint",
    "     <- obs-host joins",
    " 13  acceptance suite (values derived from config)",
]
DETAIL_SEQ = [
    "graph: standup z, mode sequential, detailed",
    "  1  config preflight (fail-closed)",
    "  2  host baseline + LUKS (this site's nodes only)",
    "     obs-host: observability host: baseline + LUKS, then ut...",
    "     pull: every pinned image for z_hosts",
    "  3  generate per-instance secrets",
    "  5  mgmt-stack (site-bootstrap up to the account seed)",
    " 12  declared NetBird ACL: groups, then policies, then enfo...",
    " 12  the live NetBird account holds only the declared ACL f...",
    " 12  mint the NetBird service identities this goatnet needs...",
    " 13  acceptance suite (values derived from config)",
]


def draw(mode, view, plan=PLAN):
    r = subprocess.run(
        ["python3", str(TOOL), "--draw", "--site", "z", "--mode", mode, "--graph", view],
        input=plan, capture_output=True, text=True,
    )
    return r


class Draw(unittest.TestCase):
    def drawn(self, mode, view, want):
        r = draw(mode, view)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.splitlines(), want)

    def test_main_stages_sequential(self):
        self.drawn("sequential", "main", MAIN_SEQ)

    def test_main_stages_max_speed(self):
        self.drawn("max-speed", "main", MAIN_MAX)

    def test_detailed_max_speed(self):
        self.drawn("max-speed", "detailed", DETAIL_MAX)

    def test_detailed_sequential(self):
        self.drawn("sequential", "detailed", DETAIL_SEQ)

    def test_a_step_pinned_alone_says_why(self):
        plan = PLAN.replace(
            "=== Phase 13 [GATE]",
            "=== Phase 12 [GATE] every input the phases after the manual step will reach is set ===\n    true\n\n=== Phase 13 [GATE]",
        )
        lines = draw("max-speed", "detailed", plan).stdout.splitlines()
        i = lines.index(" 12  every input the phases after the manual step will reac...")
        self.assertTrue(lines[i + 1].startswith("      alone: a gate before phase 12's"), lines[i + 1])

    def test_an_unknown_mode_is_refused(self):
        r = draw("fast", "main")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("--mode", r.stderr)


if __name__ == "__main__":
    unittest.main()
