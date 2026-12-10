"""The VM harness (ops/e2e/vm) names the phases of every join-node it runs.

join-node's phase 0 (ops/scripts/join-readiness.py) reads the goatnet before
phase 1 when no --from is given. The harness drives join-node one phase or a
named range at a time, so phase 0 never runs inside it; phase 0 is proven by
ops/scripts/test_join_readiness.py, the plan tests in joinnode.rs and the
fixture run in crates/goatbuilder/tests/join_node_third_site.rs. This test
fails if a harness line starts running join-node with no --from (the run would
then start at phase 0, which reads every existing Spock site of the goatnet).
"""
import re
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1] / "e2e" / "vm"
RUNS_JOIN = re.compile(r"""goatbuilder\b[^#\n]*\bjoin-node\b|"\$\{JOIN\[@\]\}\"""")
DEFINES_JOIN = re.compile(r"^\s*JOIN=\(")


def join_node_calls(text: str) -> list[tuple[int, str]]:
    calls = []
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#") or DEFINES_JOIN.match(s):
            continue
        # Text the harness writes into records and declarations, not a command.
        if re.search(r"(description|NOT_RUN|STAND_INS|DECLS)\b", s) and "step " not in s:
            continue
        if RUNS_JOIN.search(s):
            calls.append((i, s))
    return calls


class HarnessNamesItsPhases(unittest.TestCase):
    def test_every_harness_join_node_call_names_its_phases(self):
        files = sorted(HARNESS.rglob("*.sh"))
        self.assertTrue(files, f"no harness scripts under {HARNESS}")
        found, bare = 0, []
        for f in files:
            for n, line in join_node_calls(f.read_text()):
                found += 1
                if "--from" not in line and "--dry-run" not in line:
                    bare.append(f"{f.relative_to(HARNESS)}:{n}: {line[:160]}")
        self.assertGreater(found, 0, "the harness runs join-node somewhere")
        self.assertEqual(bare, [], "a harness join-node run with no --from starts at phase 0")

    def test_the_detector_sees_a_bare_call(self):
        calls = join_node_calls('step x "goatbuilder --yes join-node net --site s --node n --class core"\n')
        self.assertEqual(len(calls), 1)
        self.assertNotIn("--from", calls[0][1])


if __name__ == "__main__":
    unittest.main()
