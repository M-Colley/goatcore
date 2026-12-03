#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""ops/ci/island-g3-record.py: gate G3 per write class, from the inventory and the harness lists."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("island_g3_record", HERE / "island-g3-record.py")
g3 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g3)

V11 = "| # | Class | Verdict (designed) | Across a cut | Inside the delay | Refused at the second site |\n|---|---|---|---|---|---|\n"
DELAY = "`{s}` with `HARNESS_MODE=delay`: built, run in the partition harness job"


def measured(pid, cls, scen, verdict="every site", refused="n/a"):
    return f"| {pid} | {cls} | {verdict} | `{scen}`: built | {DELAY.format(s=scen)} | {refused} |\n"


def inventory(paths, verdicts, total=None):
    """paths: [(id, class)]; verdicts: §11 rows as text."""
    rows = "".join(f"| {p} | `POST /x` | **{c}** | `s` |\n" for p, c in paths)
    return (
        "# Inventory\n\n## 1. How to read the tables\n\n| Store | Total |\n|---|---|\n"
        f"| **All** | **{len(paths) if total is None else total}** |\n\n"
        "## 3. Portal\n\n| # | Route | Class | Scenario |\n|---|---|---|---|\n" + rows +
        "\n## 11. Verdicts\n\n" + V11 + "".join(verdicts) + "\n## Related\n"
    )


DELAY_ENV = "          IMAGE: postgres-spock:harness\n          HARNESS_MODE: delay\n"


class Record(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / g3.SCENARIOS).mkdir(parents=True)
        (self.root / "ops/ansible/files").mkdir(parents=True)
        (self.root / "docs/design").mkdir(parents=True)
        self.lists()
        self.old_root, g3.ROOT = g3.ROOT, self.root

    def tearDown(self):
        g3.ROOT = self.old_root
        self.tmp.cleanup()

    def lists(self, pending=(), failing=()):
        for name, names in (("pending.tsv", pending), ("expected-failing.tsv", failing)):
            text = "# header\n" + "".join(f"{n}\tbecause\n" for n in names)
            (self.root / g3.SCENARIOS / name).write_text(text)

    def classes(self, paths, verdicts, scenarios=None, delay=None, **kw):
        """scenarios: the scenario files that exist; delay: the names the
        harness workflow's delay step runs. Both default to every name the
        verdict rows put in backticks."""
        named = sorted({n for v in verdicts for n in g3.backticked(v)})
        self.harness(named if scenarios is None else scenarios, named if delay is None else delay)
        (self.root / g3.INVENTORY).write_text(inventory(paths, verdicts, **kw))
        return g3.compute()

    def harness(self, scenarios, delay):
        for f in (self.root / g3.SCENARIOS).glob("*.sh"):
            f.unlink()
        for n in scenarios:
            (self.root / g3.SCENARIOS / f"{n}.sh").write_text("#!/bin/sh\n")
        wf = self.root / g3.WORKFLOW
        wf.parent.mkdir(parents=True, exist_ok=True)
        wf.write_text(
            "jobs:\n  harness-cut:\n    steps:\n"
            "      - name: across a cut\n        run: >-\n          run.sh\n          cut-only-x\n"
            "  harness:\n    steps:\n"
            "      - name: inside a delay\n        env:\n          IMAGE: postgres-spock:harness\n          HARNESS_MODE: delay\n"
            "        run: >-\n          ops/postgres/spock/tests/partition-harness/run.sh\n"
            + "".join(f"          {n}\n" for n in delay)
            + "      - name: after\n        run: echo done\n")

    def test_a_class_whose_every_path_is_measured_safe_passes(self):
        c = self.classes([("P1", "1")], [measured("P1", "1", "portal-c1-a")])
        self.assertEqual(c["1"], [])
        self.assertEqual(c["2"], [])

    def test_a_path_with_no_verdict_holds_its_class(self):
        c = self.classes([("P1", "1"), ("P2", "1")], [measured("P1", "1", "portal-c1-a")])
        self.assertEqual(c["1"], ["P2: no verdict in inventory §11"])

    def test_a_pending_or_failing_scenario_holds_its_class(self):
        self.lists(pending=["portal-c3-p"], failing=["portal-c1-a"])
        c = self.classes([("P1", "1")], [measured("P1", "1", "portal-c1-a")])
        self.assertIn("P1: its scenario across a cut does not pass (portal-c1-a)", c["1"])
        self.assertIn("scenario portal-c1-a: expected-failing", c["1"])
        self.assertEqual(c["3"], ["scenario portal-c3-p: pending"])

    def test_a_scenario_designed_only_or_not_run_in_the_delay_holds_its_class(self):
        c = self.classes([("P1", "1"), ("P2", "1")], [
            "| P1 | 1 | every site | `portal-c1-a`: designed (pending) | not measured | n/a |\n",
            "| P2 | 1 | every site | `portal-c1-b`: built | not measured | n/a |\n",
        ])
        self.assertEqual(c["1"], ["P1: its scenario across a cut is not built",
                                  "P2: not measured inside the replication delay"])

    def test_one_site_only_passes_only_with_its_refusal_built(self):
        c = self.classes([("P1", "5"), ("P2", "5")], [
            measured("P1", "5", "portal-c5-a", "one site only: the hub", "built: `portal-c5-refuse-at-b`"),
            measured("P2", "5", "portal-c5-b", "one site only: the hub", "not built"),
        ])
        self.assertEqual(c["5"], ["P2: its refusal at the second site is not built: `<scenario>`"])

    def test_a_refusal_that_is_not_built_named_scenarios_that_pass_holds_its_class(self):
        # Review B1: the refusal is measured only by a named scenario that
        # exists and is neither pending nor expected-failing.
        self.lists(failing=["portal-c5-refuse-at-b"])
        rows = [
            measured("P1", "5", "portal-c5-a", "one site only: the hub", "built: `portal-c5-refuse-at-b`"),
            measured("P2", "5", "portal-c5-b", "one site only: the hub", "built: B refuses it"),
            measured("P3", "5", "portal-c5-c", "one site only: the hub", "built: `portal-c5-gone`"),
            # Re-check D and E: the cell is matched exactly, as the delay cell is.
            measured("P4", "5", "portal-c5-d", "one site only: the hub", "built? no: designed, see `portal-c5-r`"),
            measured("P5", "5", "portal-c5-e", "one site only: the hub", "built: `portal-c5-r`, `Refuse_B`"),
            measured("P6", "5", "portal-c5-f", "one site only: the hub", "built: `portal-c5-r`, `portal-c5-s` (B's store refuses it)"),
        ]
        named = ["portal-c5-a", "portal-c5-b", "portal-c5-c", "portal-c5-d", "portal-c5-e", "portal-c5-f",
                 "portal-c5-refuse-at-b", "portal-c5-r", "portal-c5-s"]
        paths = [(f"P{i}", "5") for i in range(1, 7)]
        c = self.classes(paths, rows, scenarios=named, delay=named)
        self.assertEqual(c["5"], [
            "P1: its refusal at the second site does not pass (portal-c5-refuse-at-b)",
            "P2: its refusal at the second site is not built: `<scenario>`",
            "P3: scenario portal-c5-gone is not in scenarios/",
            "P4: its refusal at the second site is not built: `<scenario>`",
            "P5: its refusal at the second site is not built: `<scenario>`",
            "scenario portal-c5-refuse-at-b: expected-failing",
        ])

    def test_the_delay_cell_is_the_exact_sentence_for_the_cut_scenario_and_ci_runs_it(self):
        # Review B2: the delay cell is matched exactly, names the cut cell's
        # scenario, and that scenario is on the harness workflow's delay step.
        c = self.classes([("P1", "1"), ("P2", "1"), ("P3", "1")], [
            "| P1 | 1 | every site | `portal-c1-a`: built | `HARNESS_MODE=delay`: not built yet; once built, run in the partition harness job | n/a |\n",
            "| P2 | 1 | every site | `portal-c1-b`: built | " + DELAY.format(s="portal-c1-zzz") + " | n/a |\n",
            measured("P3", "1", "portal-c1-c"),
        ], delay=["portal-c1-a", "portal-c1-b", "portal-c1-zzz"])
        self.assertEqual(c["1"], [
            "P1: not measured inside the replication delay",
            "P2: not measured inside the replication delay",
            "P3: portal-c1-c is not on the delay step of .github/workflows/partition-harness.yml",
        ])

    def delay_step(self, step, job="", top="", before=""):
        """A workflow whose one delay step is `step` (YAML lines at step indent),
        after the steps `before` (whole step items)."""
        wf = self.root / g3.WORKFLOW
        wf.parent.mkdir(parents=True, exist_ok=True)
        wf.write_text(top + "jobs:\n  harness-delay:\n" + job + "    steps:\n" + before
                      + "      - name: inside a delay\n        env:\n" + DELAY_ENV + step)

    def test_the_delay_step_counts_only_names_the_shell_passes_to_run_sh(self):
        # Re-check A: each of these runs portal-c1-a outside the delay, or not
        # at all, or lets its failure pass; each is refused, never counted.
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        (self.root / g3.SCENARIOS / "portal-c1-a.sh").write_text("#!/bin/sh\n")
        run = "ops/postgres/spock/tests/partition-harness/run.sh"
        cases = {
            "a name commented out in a folded block": f"        run: >-\n          {run}\n          other\n          # portal-c1-a\n",
            "a second command": f"        run: {run} other; echo portal-c1-a\n",
            "a literal block": f"        run: |\n          {run} other\n          echo portal-c1-a\n",
            "the mode set back on the command": f"        run: HARNESS_MODE=cut {run} portal-c1-a\n",
            "another script": "        run: ops/other.sh portal-c1-a\n",
            "a step with if": f"        if: false\n        run: {run} portal-c1-a\n",
            "a step whose failure is ignored": f"        continue-on-error: true\n        run: {run} portal-c1-a\n",
        }
        for why, step in cases.items():
            self.delay_step(step)
            with self.assertRaises(g3.Refused, msg=why):
                g3.compute()
        for why, job in {"a job with if": "    if: false\n",
                         "a job whose failure is ignored": "    continue-on-error: true\n"}.items():
            self.delay_step(f"        run: {run} portal-c1-a\n", job)
            with self.assertRaises(g3.Refused, msg=why):
                g3.compute()
        self.delay_step(f"        run: >-\n          {run}\n          portal-c1-a\n")
        self.assertEqual(g3.compute()["1"], [])

    def test_the_delay_step_and_its_job_hold_only_what_the_harness_needs(self):
        # Re-check A2: allow-lists, not deny-lists. Each edit below lets the
        # step pass without run.sh running inside the delay.
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        (self.root / g3.SCENARIOS / "portal-c1-a.sh").write_text("#!/bin/sh\n")
        run = "        run: ops/postgres/spock/tests/partition-harness/run.sh portal-c1-a\n"
        cases = {
            "a step shell": ("        shell: 'true {0}'\n" + run, "", ""),
            "a step working directory": ("        working-directory: elsewhere\n" + run, "", ""),
            "a step uses": ("        uses: ./elsewhere\n" + run, "", ""),
            "a job's default shell": (run, "    defaults:\n      run:\n        shell: 'true {0}'\n", ""),
            "a workflow's default shell": (run, "", "defaults:\n  run:\n    shell: 'true {0}'\n"),
            "a job that needs another": (run, "    needs: gate\n", ""),
            "a job matrix": (run, "    strategy:\n      matrix:\n        x: []\n", ""),
            "a job container": (run, "    container: alpine\n", ""),
            "a job env": (run, "    env:\n      BASH_ENV: f\n", ""),
            "a workflow env": (run, "", "env:\n  BASH_ENV: f\n"),
        }
        for why, (step, job, top) in cases.items():
            self.delay_step(step, job, top)
            with self.assertRaises(g3.Refused, msg=why):
                g3.compute()
        # The step's env holds only the harness's own variables.
        wf = self.root / g3.WORKFLOW
        self.delay_step(run)
        wf.write_text(wf.read_text().replace(DELAY_ENV, DELAY_ENV + "          BASH_ENV: f\n"))
        with self.assertRaises(g3.Refused, msg="a step BASH_ENV"):
            g3.compute()
        # The shape partition-harness.yml has passes.
        self.delay_step("        run: ops/postgres/spock/tests/partition-harness/run.sh portal-c1-a\n",
                        "    runs-on: ubuntu-24.04\n    timeout-minutes: 40\n    permissions:\n      contents: read\n",
                        "name: h\non: push\nconcurrency: x\npermissions:\n  contents: read\n")
        wf.write_text(wf.read_text().replace(DELAY_ENV, DELAY_ENV + "          HARNESS_DELAY_SECONDS: '15'\n"))
        self.assertEqual(g3.compute()["1"], [])

    def test_a_step_before_the_delay_step_only_prepares_the_harness(self):
        # A step earlier in the delay step's job can change what it runs: rewrite
        # run.sh, write $GITHUB_ENV, or check out other code. Each is refused.
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        (self.root / g3.SCENARIOS / "portal-c1-a.sh").write_text("#!/bin/sh\n")
        run = "        run: ops/postgres/spock/tests/partition-harness/run.sh portal-c1-a\n"
        checkout = "      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1\n"
        cases = {
            "a step that rewrites run.sh": "      - run: echo exit 0 > ops/postgres/spock/tests/partition-harness/run.sh\n",
            "a step that writes the job's env": "      - run: echo BASH_ENV=f >> \"$GITHUB_ENV\"\n",
            "an allowed command with env of its own":
                "      - run: python3 -m pip install pyyaml==6.0.2\n        env:\n          PIP_INDEX_URL: x\n",
            "an allowed command in another directory":
                "      - run: python3 -m pip install pyyaml==6.0.2\n        working-directory: x\n",
            "an allowed command under another shell":
                "      - run: python3 -m pip install pyyaml==6.0.2\n        shell: 'true {0}'\n",
            "a checkout of another ref": checkout + "        with:\n          ref: other\n",
            "a local action": "      - uses: ./elsewhere\n",
            "an action of another owner": "      - uses: someone/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1\n",
            "an action not pinned to a commit": "      - uses: actions/checkout@v4\n",
            "an action with env": checkout + "        env:\n          X: y\n",
        }
        for why, before in cases.items():
            self.delay_step(run, before=before)
            with self.assertRaises(g3.Refused, msg=why):
                g3.compute()
        # The steps partition-harness.yml runs before its delay step pass, and a
        # step after it changes nothing it runs.
        self.delay_step(run, before=(
            checkout
            + "      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0\n"
              "        with:\n          python-version: '3.12'\n"
            "      - name: Install PyYAML\n        run: python3 -m pip install pyyaml==6.0.2\n"
            "      - name: Coverage registry (no containers)\n"
            "        run: python3 ops/postgres/spock/tests/partition-harness/harness.py coverage /dev/null || true\n"
            "      - name: Published image, when its inputs are unchanged\n        id: img\n"
            "        run: ops/postgres/spock/ci-image.sh load postgres-spock:harness\n"
            "      - uses: docker/setup-buildx-action@f87e5991a6d7451dcb8d9637bfbc97413f497069\n"
            "        if: steps.img.outputs.pulled != 'true'\n"
            "      - name: Build postgres-spock (native arch only)\n"
            "        if: steps.img.outputs.pulled != 'true'\n"
            "        uses: docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc\n"
            "        with:\n          context: ops/postgres/spock\n          load: true\n"
            "          tags: postgres-spock:harness\n"))
        wf = self.root / g3.WORKFLOW
        wf.write_text(wf.read_text() + "      - run: echo after\n")
        self.assertEqual(g3.compute()["1"], [])

    REAL_PRE = (
        "      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1\n"
        "      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0\n"
        "        with:\n          python-version: '3.12'\n"
        "      - name: Install PyYAML\n        run: python3 -m pip install pyyaml==6.0.2\n"
        "      - name: Coverage registry (no containers)\n"
        "        run: python3 ops/postgres/spock/tests/partition-harness/harness.py coverage /dev/null || true\n"
        "      - name: Published image, when its inputs are unchanged\n        id: img\n"
        "        run: ops/postgres/spock/ci-image.sh load postgres-spock:harness\n"
        "      - uses: docker/setup-buildx-action@f87e5991a6d7451dcb8d9637bfbc97413f497069\n"
        "        if: steps.img.outputs.pulled != 'true'\n"
        "      - name: Build postgres-spock (native arch only)\n"
        "        if: steps.img.outputs.pulled != 'true'\n"
        "        uses: docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc\n"
        "        with:\n          context: ops/postgres/spock\n          load: true\n"
        "          tags: postgres-spock:harness\n")
    REAL_ENV = "          IMAGE: postgres-spock:harness\n          HARNESS_MODE: delay\n          HARNESS_DELAY_SECONDS: '15'\n"

    def real_shape(self, pre=None, env=None):
        run = "        run: ops/postgres/spock/tests/partition-harness/run.sh portal-c1-a\n"
        self.delay_step(run, before=self.REAL_PRE if pre is None else pre)
        wf = self.root / g3.WORKFLOW
        wf.write_text(wf.read_text().replace(DELAY_ENV, self.REAL_ENV if env is None else env))

    def test_a_step_before_the_delay_step_is_the_workflows_own_step_exactly(self):
        # Each action is the one the workflow pins, with exactly its inputs and
        # condition; each change below is refused.
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        (self.root / g3.SCENARIOS / "portal-c1-a.sh").write_text("#!/bin/sh\n")
        self.real_shape()
        self.assertEqual(g3.compute()["1"], [])
        pre = self.REAL_PRE
        cases = {
            "another build context": pre.replace("context: ops/postgres/spock", "context: elsewhere"),
            "a build cache read": pre.replace("tags: postgres-spock:harness\n",
                                              "tags: postgres-spock:harness\n          cache-from: type=gha,scope=postgres-spock\n"),
            "a build cache write": pre.replace("tags: postgres-spock:harness\n",
                                               "tags: postgres-spock:harness\n          cache-to: type=gha,scope=postgres-spock\n"),
            "another tag": pre.replace("tags: postgres-spock:harness", "tags: other:harness"),
            "load off": pre.replace("load: true", "load: false"),
            "an input it does not have": pre.replace("load: true\n", "load: true\n          platforms: linux/arm64\n"),
            "another python": pre.replace("python-version: '3.12'", "python-version: '3.11'"),
            "the build without its condition": pre.replace(
                "        if: steps.img.outputs.pulled != 'true'\n        uses: docker/build", "        uses: docker/build"),
            "the build with another condition": pre.replace(
                "        if: steps.img.outputs.pulled != 'true'\n        uses: docker/build",
                "        if: always()\n        uses: docker/build"),
            "another commit of an action": pre.replace("3d3c42e5aac5ba805825da76410c181273ba90b1", "0" * 40),
            "a command with a condition": pre.replace(
                "        run: python3 -m pip", "        if: always()\n        run: python3 -m pip"),
        }
        for why, before in cases.items():
            self.real_shape(pre=before)
            with self.assertRaises(g3.Refused, msg=why):
                g3.compute()

    def test_the_delay_step_runs_the_built_image_with_the_workflows_delay(self):
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        (self.root / g3.SCENARIOS / "portal-c1-a.sh").write_text("#!/bin/sh\n")
        for why, env in {
            "another image": self.REAL_ENV.replace("IMAGE: postgres-spock:harness", "IMAGE: other:latest"),
            "another delay": self.REAL_ENV.replace("HARNESS_DELAY_SECONDS: '15'", "HARNESS_DELAY_SECONDS: '1'"),
        }.items():
            self.real_shape(env=env)
            with self.assertRaises(g3.Refused, msg=why):
                g3.compute()

    def test_a_step_or_job_that_is_not_a_mapping_is_refused(self):
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        wf = self.root / g3.WORKFLOW
        wf.parent.mkdir(parents=True, exist_ok=True)
        for why, text in {
            "a step": "jobs:\n  other:\n    steps:\n      - just text\n",
            "a job": "jobs:\n  other: just text\n",
        }.items():
            wf.write_text(text)
            with self.assertRaises(g3.Refused, msg=why):
                g3.compute()

    def test_a_workflow_with_no_delay_step_is_refused(self):
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        wf = self.root / g3.WORKFLOW
        wf.parent.mkdir(parents=True, exist_ok=True)
        wf.write_text("jobs:\n  h:\n    steps:\n      - run: run.sh portal-c1-a\n")
        with self.assertRaisesRegex(g3.Refused, "no HARNESS_MODE: delay step"):
            g3.compute()

    def test_a_path_with_two_verdict_rows_is_refused(self):
        # Review B3: the first row is not silently replaced by the second.
        with self.assertRaisesRegex(g3.Refused, "P1 has two rows"):
            self.classes([("P1", "1")], [
                "| P1 | 1 | every site | `portal-c1-a`: designed (pending) | not measured | n/a |\n",
                measured("P1", "1", "portal-c1-a"),
            ])

    def test_a_verdict_class_that_differs_from_the_path_tables_is_refused(self):
        # Review S5 (7): §11's Class column agrees with §3 to §7.
        with self.assertRaisesRegex(g3.Refused, "§11 gives P1 class 3, §3 to §7 give 1"):
            self.classes([("P1", "1")], [measured("P1", "3", "portal-c1-a")])

    def test_an_unpassed_scenario_whose_name_says_no_class_holds_every_class(self):
        # Review S5 (5): fail closed, as an X path with no placed rule does.
        self.lists(failing=["goat-id-c1-thing"])
        c = self.classes([], [])
        for k in g3.CLASSES:
            self.assertEqual(c[k], ["scenario goat-id-c1-thing: expected-failing"], k)

    def test_every_name_in_the_cut_cell_is_built_exists_and_passes(self):
        # Review S5 (6): a second name in the cut cell is checked too.
        c = self.classes([("P1", "1"), ("P2", "1")], [
            "| P1 | 1 | every site | `portal-c1-a`: built; `portal-c1-b`: designed | " + DELAY.format(s="portal-c1-a") + " | n/a |\n",
            measured("P2", "1", "portal-c1-c"),
        ], scenarios=["portal-c1-a", "portal-c1-b"])
        self.assertEqual(c["1"], [
            "P1: its scenario across a cut is not built",
            "P2: scenario portal-c1-c is not in scenarios/",
        ])

    def test_a_cut_cell_with_a_note_in_brackets_is_built(self):
        c = self.classes([("P1", "1")], [
            "| P1 | 1 | every site | `portal-c1-a`: built (role caps) | " + DELAY.format(s="portal-c1-a") + " | n/a |\n"])
        self.assertEqual(c["1"], [])

    def test_a_verdict_is_matched_exactly(self):
        # Review N10: no prefix match.
        c = self.classes([("P1", "1"), ("P2", "1")], [
            measured("P1", "1", "portal-c1-a", "every site? not yet: owner only"),
            measured("P2", "1", "portal-c1-b", "every site, by the X6 rule"),
        ])
        self.assertEqual(c["1"], ["P1: verdict 'every site? not yet: owner only' is neither every site nor one site only"])

    def test_a_rule_path_counts_for_the_classes_design_9_2_gates_it_under(self):
        c = self.classes([("P1", "X6"), ("P2", "X13"), ("P3", "X2")], [])
        self.assertEqual(c["1"], ["P3: no verdict in inventory §11"])
        self.assertEqual(c["2"], ["P1: no verdict in inventory §11", "P3: no verdict in inventory §11"])
        self.assertEqual(c["3"], ["P1: no verdict in inventory §11", "P3: no verdict in inventory §11"])
        self.assertNotIn("P2: no verdict in inventory §11", sum(c.values(), []))
        self.lists(pending=["console-x9-a", "console-x2-b"])
        c = self.classes([], [])
        self.assertEqual(c["2"], ["scenario console-x2-b: pending", "scenario console-x9-a: pending"])
        self.assertEqual(c["4"], ["scenario console-x2-b: pending"])

    def test_a_site_local_path_holds_no_class(self):
        c = self.classes([("P1", "L")], [])
        self.assertTrue(all(b == [] for b in c.values()))

    def test_a_count_that_disagrees_with_the_tables_is_refused(self):
        with self.assertRaisesRegex(g3.Refused, "list 1 paths, §1 counts 2"):
            self.classes([("P1", "1")], [], total=2)

    def test_a_table_it_cannot_read_is_refused_not_passed(self):
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], []).replace("| Class |", "| Kind |", 1))
        with self.assertRaisesRegex(g3.Refused, "no Class column"):
            g3.compute()
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], []).replace("Inside the delay", "In the delay"))
        with self.assertRaisesRegex(g3.Refused, "§11's table"):
            g3.compute()
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "seven")], []))
        with self.assertRaisesRegex(g3.Refused, r"P1 has class '\*\*seven\*\*'"):
            g3.compute()

    def test_an_escaped_pipe_stays_in_its_cell(self):
        self.assertEqual(g3.cells("| N6 | `grant\\|revoke` | **X6** |"), ["N6", "`grant|revoke`", "**X6**"])

    def test_check_refuses_a_stale_record_and_write_makes_it_current(self):
        self.classes([("P1", "1")], [measured("P1", "1", "portal-c1-a")])
        self.assertEqual(g3.main([]), 1)
        self.assertEqual(g3.main(["--write"]), 0)
        self.assertEqual(g3.main([]), 0)
        record = json.loads((self.root / g3.RECORD).read_text())
        self.assertEqual(record["passed"], {"1": True, "2": True, "3": True, "4": True, "5": True})
        self.lists(pending=["portal-c1-z"])
        self.assertEqual(g3.main([]), 1)


class Committed(unittest.TestCase):
    def test_the_committed_record_is_current(self):
        self.assertEqual(g3.main([]), 0)


if __name__ == "__main__":
    unittest.main()
