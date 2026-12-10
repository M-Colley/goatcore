#!/usr/bin/env python3
"""ops/goatbuilder/standup-dag.py --draw prints the scripts avenue's drawing of a
stand-up from goat-standup.sh's plan text (docs/design/goatbuilder-run-graph.md,
"Both avenues"). The plan below is the one crates/goatbuilder/src/standup.rs's
test the_drawing_in_each_mode_and_view draws, and each expected drawing is that
test's golden file (crates/goatbuilder/tests/fixtures/run-graph/small-*), byte
for byte, in both charsets: both avenues draw the same graph the same way."""
import os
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

GOLDEN = ROOT / "crates/goatbuilder/tests/fixtures/run-graph"


def golden(mode, view, charset):
    suffix = "-ascii" if charset == "ascii" else ""
    return (GOLDEN / f"small-{mode}-{view}{suffix}.txt").read_text(encoding="utf-8").splitlines()


def draw(mode, view, plan=PLAN, charset="unicode", env=None):
    args = ["python3", str(TOOL), "--draw", "--site", "z", "--mode", mode, "--graph", view]
    if charset is not None:
        args += ["--charset", charset]
    return subprocess.run(args, input=plan, capture_output=True, text=True, encoding="utf-8", env=env)


class Draw(unittest.TestCase):
    def drawn(self, mode, view):
        for charset in ("unicode", "ascii"):
            r = draw(mode, view, charset=charset)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout.splitlines(), golden(mode, view, charset), charset)

    def test_main_stages_sequential(self):
        self.drawn("sequential", "main")

    def test_main_stages_max_speed(self):
        self.drawn("max-speed", "main")

    def test_detailed_max_speed(self):
        self.drawn("max-speed", "detailed")

    def test_detailed_sequential(self):
        self.drawn("sequential", "detailed")

    def test_auto_is_ascii_off_a_utf8_locale_and_under_no_color(self):
        # As goat-standup.sh runs it: Python's own C-locale coercion (PEP 538)
        # off, so the locale the script reads is the caller's.
        base = {k: v for k, v in os.environ.items() if k not in ("LC_ALL", "LC_CTYPE", "LANG", "NO_COLOR", "TERM")}
        base["PYTHONCOERCECLOCALE"] = "0"
        self.assertEqual(draw("max-speed", "main", charset=None, env={**base, "LANG": "C.UTF-8"}).stdout.splitlines(), golden("max-speed", "main", "unicode"))
        for extra in ({"LANG": "C"}, {}, {"LANG": "C.UTF-8", "NO_COLOR": "1"}, {"LANG": "C.UTF-8", "TERM": "dumb"}):
            self.assertEqual(draw("max-speed", "main", charset=None, env={**base, **extra}).stdout.splitlines(), golden("max-speed", "main", "ascii"), extra)

    def test_a_step_pinned_alone_says_why(self):
        plan = PLAN.replace(
            "=== Phase 13 [GATE]",
            "=== Phase 12 [GATE] every input the phases after the manual step will reach is set ===\n    true\n\n=== Phase 13 [GATE]",
        )
        lines = draw("max-speed", "detailed", plan, charset="ascii").stdout.splitlines()
        i = next(i for i, l in enumerate(lines) if l.endswith("every input the phases after the manual step will reach is set"))
        self.assertTrue(lines[i + 1].lstrip("| ").startswith("alone: a gate before phase 12's"), lines[i + 1])

    def test_a_serial_step_is_drawn_before_the_waves_of_its_block(self):
        # The run runs a serial phase-12 step where it stands and the queued wave
        # steps when the block ends, so the gate comes first however the plan
        # lists it (standup.rs run_order draws the same).
        gate = "=== Phase 12 [GATE] every input the phases after the manual step will reach is set ===\n    true\n\n"
        plan = PLAN.replace("=== Phase 12 [T] mint", gate + "=== Phase 12 [T] mint")
        lines = draw("max-speed", "detailed", plan, charset="ascii").stdout.splitlines()
        at_gate = next(i for i, l in enumerate(lines) if l.endswith("every input the phases after the manual step will reach is set"))
        first_wave = next(i for i, l in enumerate(lines) if "wave 1 of" in l)
        self.assertLess(at_gate, first_wave, "\n".join(lines))
        self.assertEqual(sum(1 for l in lines if "wave 1 of" in l), 1, "\n".join(lines))

    def test_an_unknown_mode_is_refused(self):
        r = draw("fast", "main")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("--mode", r.stderr)


if __name__ == "__main__":
    unittest.main()
