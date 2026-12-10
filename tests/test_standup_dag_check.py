#!/usr/bin/env python3
"""ops/goatbuilder/standup-dag.py --check holds the stand-up's graph to its shape
(docs/design/goatbuilder-run-graph.md): the repository's graph passes, and each
kind of defect in a copy of it is refused, named."""
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "ops/goatbuilder/standup-dag.py"
GRAPH = ROOT / "ops/goatbuilder/standup-dag.yaml"


def check(steps=None):
    with tempfile.TemporaryDirectory() as d:
        args = ["python3", str(TOOL), "--check"]
        if steps is not None:
            f = Path(d) / "graph.yaml"
            f.write_text(yaml.safe_dump({"steps": steps}))
            args.append(str(f))
        return subprocess.run(args, capture_output=True, text=True)


def graph():
    return yaml.safe_load(GRAPH.read_text())["steps"]


def changed(fn):
    steps = graph()
    fn({s["id"]: s for s in steps}, steps)
    return check(steps)


class Check(unittest.TestCase):
    def refused(self, r, words):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(words, r.stderr)

    def test_the_repository_graph_passes(self):
        r = check()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ok (", r.stdout)

    def test_join_nodes_graph_is_a_chain_of_phase_0_then_its_15_phases(self):
        # Phase 0, the read-only goatnet readiness check, heads the chain.
        f = ROOT / "ops/goatbuilder/join-node-dag.yaml"
        r = subprocess.run(["python3", str(TOOL), "--check", str(f)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        steps = yaml.safe_load(f.read_text())["steps"]
        self.assertEqual([s["phase"] for s in steps], list(range(0, 16)))
        self.assertEqual([s["needs"] for s in steps], [[]] + [[f"phase-{n}"] for n in range(0, 15)])

    def test_standups_graph_has_no_phase_0(self):
        def f(by, steps):
            steps[0]["phase"] = 0
        self.refused(changed(f), "has no phase from 1 to 15")

    def test_every_phase_has_nodes(self):
        self.assertEqual({s["phase"] for s in graph()}, set(range(1, 15)))

    def test_a_cycle(self):
        def f(by, _):
            by["acl"]["needs"] = ["portal"]
        self.refused(changed(f), "cycle among")

    def test_an_unknown_need(self):
        def f(by, _):
            by["portal"]["needs"] = ["no-such-step"]
        self.refused(changed(f), "portal needs unknown step no-such-step")

    def test_no_why(self):
        def f(by, _):
            by["secrets"]["why"] = ""
        self.refused(changed(f), "secrets has no why")

    def test_no_phase(self):
        def f(by, _):
            by["secrets"]["phase"] = 16
        self.refused(changed(f), "secrets has no phase from 1 to 15")

    def test_a_leg_with_no_join_after_its_phase(self):
        def f(by, _):
            by["image-pull"]["joins_before"] = 2
        self.refused(changed(f), "image-pull is a leg with no joins_before after its phase")

    def test_an_unknown_leg(self):
        def f(by, _):
            by["image-pull"]["leg"] = "elsewhere"
        self.refused(changed(f), "image-pull names leg 'elsewhere'")

    def test_a_serial_pin_with_no_reason(self):
        def f(by, _):
            by["pubsub-bot"]["serial"] = " "
        self.refused(changed(f), "pubsub-bot is pinned serial with no reason")

    def test_a_writes_token_of_no_declared_kind(self):
        def f(by, _):
            by["portal"]["writes"] = ["netbird:zagros", "the-database"]
        self.refused(changed(f), "portal writes 'the-database'")

    def test_a_wave_step_that_needs_a_step_outside_the_waves(self):
        def f(by, _):
            by["portal"]["needs"] = ["acl-gate", "si-gate", "inputs-after"]
        self.refused(changed(f), "portal is a phase-12 wave step and needs inputs-after")

    def test_two_writers_of_one_thing_that_could_share_a_wave(self):
        def f(by, _):
            by["account-baseline"]["needs"] = ["acl"]
        self.refused(changed(f), "si-mint and account-baseline both write netbird:site and could run in one wave")

    def test_the_netbird_account_writers_run_one_wave_after_another(self):
        steps = [s for s in graph() if s.get("phase") == 12 and not s.get("leg") and not s.get("serial")]
        needs = {s["id"]: s.get("needs") or [] for s in steps}
        wave = {}

        def w(i):
            if i not in wave:
                wave[i] = 1 + max((w(n) for n in needs[i] if n in needs), default=0)
            return wave[i]

        writers = [s["id"] for s in steps if "netbird:site" in (s.get("writes") or [])]
        self.assertEqual(writers, ["acl", "founder-enrol", "infra-peers", "si-mint", "account-baseline"])
        self.assertEqual([w(i) for i in writers], sorted(set(w(i) for i in writers)), {i: w(i) for i in writers})

    def test_a_step_beside_a_restart_is_refused(self):
        def f(by, _):
            by["account-baseline"]["needs"] = ["acl", "si-mint"]
        self.refused(changed(f), "account-baseline restarts netbird-management and shares wave 5 with si-gate: it must run alone")

    def test_the_management_restart_runs_alone_between_the_gate_and_the_portal(self):
        steps = [s for s in graph() if s.get("phase") == 12 and not s.get("leg") and not s.get("serial")]
        needs = {s["id"]: s.get("needs") or [] for s in steps}
        wave = {}

        def w(i):
            if i not in wave:
                wave[i] = 1 + max((w(n) for n in needs[i] if n in needs), default=0)
            return wave[i]

        for i in needs:
            w(i)
        b = wave["account-baseline"]
        self.assertEqual([i for i in needs if wave[i] == b], ["account-baseline"])
        self.assertLess(wave["si-gate"], b)
        self.assertLess(b, wave["portal"])

    def test_the_shell_reads_only_phase_12s_wave_steps(self):
        out = subprocess.run(["python3", str(TOOL), "--shell"], capture_output=True, text=True, check=True).stdout
        self.assertIn("DAG_N=18\n", out)
        self.assertNotIn("pubsub-bot", out)
        self.assertNotIn("image-pull", out)


if __name__ == "__main__":
    unittest.main()
