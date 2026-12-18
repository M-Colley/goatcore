#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""ops/ci/island-g3-record.py: gate G3 per write class, from the inventory and the harness lists."""
import contextlib
import importlib.util
import io
import json
import os
import re
import tempfile
import unittest.mock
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


ATTESTATIONS = "ops/ansible/files/island-write-class-g3-attestations.json"
FILTER = ("      - 'ops/postgres/spock/**'\n"
          "      - 'ops/goat-zenoh-portal/internal/pgstore/**'\n"
          "      - 'docs/design/island-mode-write-inventory.md'\n"
          "      - '.github/workflows/partition-harness.yml'\n")
# The harness workflow's name and triggers: a pull request filter, and manual
# runs (on main, they attest).
WORKFLOW_TOP = ("name: partition harness\non:\n  pull_request:\n    paths:\n" + FILTER
                + "  workflow_dispatch:\n")
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false",
       "-c", "core.hooksPath=/dev/null"]
def glob_re(pattern):
    """A workflow paths-filter pattern as a regex: **/ any directories or none,
    ** any path, * one name."""
    out = ""
    for part in re.split(r"(\*\*/|\*\*|\*)", pattern):
        out += {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}.get(part, re.escape(part))
    return re.compile(out)


def covered(path, patterns, is_dir=False):
    """Whether a file matches a pattern, or a directory's whole tree, at every
    depth, falls under one pattern ending /** at it or above it."""
    if is_dir:
        return any(p.endswith("/**") and (path.rstrip("/") + "/").startswith(p[:-2]) for p in patterns)
    return any(glob_re(p).fullmatch(path) for p in patterns)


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

    def attest(self, names, **over):
        """The committed attestation of one delay run that ran `names`."""
        a = {"workflow": g3.WORKFLOW, "job": "harness", "job_id": 11, "run_id": 22,
             "head_sha": "a" * 40, "conclusion": "success", "names": sorted(names)}
        a.update(over)
        (self.root / ATTESTATIONS).parent.mkdir(parents=True, exist_ok=True)
        (self.root / ATTESTATIONS).write_text(json.dumps({"attestations": [a]}))
        return a

    def harness(self, scenarios, delay, attested=None):
        self.attest(delay if attested is None else attested)
        for f in (self.root / g3.SCENARIOS).glob("*.sh"):
            f.unlink()
        for n in scenarios:
            (self.root / g3.SCENARIOS / f"{n}.sh").write_text("#!/bin/sh\n")
        wf = self.root / g3.WORKFLOW
        wf.parent.mkdir(parents=True, exist_ok=True)
        wf.write_text(
            WORKFLOW_TOP + "jobs:\n  harness-cut:\n    steps:\n"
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
        after the steps `before` (whole step items). The scenario these tests
        run, portal-c1-a, is attested."""
        self.attest(["portal-c1-a"])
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
        wf.write_text(wf.read_text().replace(DELAY_ENV, DELAY_ENV + "          HARNESS_DELAY_SECONDS: '25'\n"))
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
                "      - run: python3 -I -m pip install pyyaml==6.0.2\n        env:\n          PIP_INDEX_URL: x\n",
            "an allowed command in another directory":
                "      - run: python3 -I -m pip install pyyaml==6.0.2\n        working-directory: x\n",
            "an allowed command under another shell":
                "      - run: python3 -I -m pip install pyyaml==6.0.2\n        shell: 'true {0}'\n",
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
            "      - name: Install PyYAML\n        run: python3 -I -m pip install pyyaml==6.0.2\n"
            "      - name: Coverage registry (no containers)\n"
            "        run: python3 ops/postgres/spock/tests/partition-harness/harness.py coverage /dev/null || true\n"
            "      - name: The postgres-spock image\n"
            "        run: ops/postgres/spock/ci-image.sh ensure postgres-spock:harness\n"))
        wf = self.root / g3.WORKFLOW
        wf.write_text(wf.read_text() + "      - run: echo after\n")
        self.assertEqual(g3.compute()["1"], [])

    REAL_PRE = (
        "      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1\n"
        "      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0\n"
        "        with:\n          python-version: '3.12'\n"
        "      - name: Install PyYAML\n        run: python3 -I -m pip install pyyaml==6.0.2\n"
        "      - name: Coverage registry (no containers)\n"
        "        run: python3 ops/postgres/spock/tests/partition-harness/harness.py coverage /dev/null || true\n"
        "      - name: The postgres-spock image\n"
        "        run: ops/postgres/spock/ci-image.sh ensure postgres-spock:harness\n")
    REAL_ENV = "          IMAGE: postgres-spock:harness\n          HARNESS_MODE: delay\n          HARNESS_DELAY_SECONDS: '25'\n"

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
            "another tag": pre.replace("ensure postgres-spock:harness", "ensure other:harness"),
            "the image step with a condition": pre.replace(
                "        run: ops/postgres/spock/ci-image.sh ensure", "        if: always()\n        run: ops/postgres/spock/ci-image.sh ensure"),
            "the image step with env": pre.replace(
                "        run: ops/postgres/spock/ci-image.sh ensure", "        env:\n          DOCKER_BUILDKIT: '0'\n        run: ops/postgres/spock/ci-image.sh ensure"),
            "another python": pre.replace("python-version: '3.12'", "python-version: '3.11'"),
            "a build the workflow pins, which may fail and go on": pre + (
                "      - uses: docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc\n"
                "        continue-on-error: true\n"
                "        with:\n          context: ops/postgres/spock\n          load: true\n"
                "          tags: postgres-spock:harness\n"),
            "another commit of an action": pre.replace("3d3c42e5aac5ba805825da76410c181273ba90b1", "0" * 40),
            "a command with a condition": pre.replace(
                "        run: python3 -I -m pip", "        if: always()\n        run: python3 -I -m pip"),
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
            "another delay": self.REAL_ENV.replace("HARNESS_DELAY_SECONDS: '25'", "HARNESS_DELAY_SECONDS: '1'"),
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

    def test_a_delay_name_no_attested_run_names_holds_its_class(self):
        self.assertEqual(g3.ATTESTATIONS, ATTESTATIONS)
        # A name on the delay step counts only once a committed attestation of a
        # delay run names it.
        self.harness(["portal-c1-a"], ["portal-c1-a"], attested=[])
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        self.assertTrue(g3.compute()["1"])
        (self.root / ATTESTATIONS).unlink()
        self.assertTrue(g3.compute()["1"])
        self.harness(["portal-c1-a"], ["portal-c1-a"])
        self.assertEqual(g3.compute()["1"], [])

    def verified(self, job=None, at=None, token="t", others=None, on_main=True, tree=True, real_git=False,
                 run=None, links=None):
        """compute(verify=True) with the Actions API answering `job` for the
        attested job id, the workflow at the attested sha as `at`, the other
        workflow files there as `others` ({path: text}), the sha on main or
        not, and the tree that decides the run equal to HEAD's or not. With
        real_git, git answers all but the API."""
        real_run = {"id": 22, "name": "partition harness", "event": "push", "path": g3.WORKFLOW,
                    "head_repository": {"full_name": "o/r"}, "head_branch": "main", "head_sha": "a" * 40,
                    "run_attempt": 1, "conclusion": "success"}
        if isinstance(run, dict):
            real_run.update(run)
        real_job = {"id": 11, "run_id": 22, "run_attempt": 1, "head_sha": "a" * 40, "name": "harness", "head_branch": "main",
                    "workflow_name": "partition harness", "status": "completed", "conclusion": "success",
                    "steps": [{"name": "Set up job", "conclusion": "success"},
                              {"name": "inside a delay", "conclusion": "success"}]}
        if isinstance(job, dict):
            real_job.update(job)
        wf = (self.root / g3.WORKFLOW).read_text()
        calls = []

        def fetch_job(job_id, tok):
            calls.append(("job", job_id))
            if job == "error":
                raise OSError("HTTP 500")
            return real_job

        def fetch_run(run_id, tok):
            calls.append(("run", run_id))
            if run == "error":
                raise OSError("HTTP 500")
            return real_run

        seams = ("fetch_job", "fetch_run", "workflow_at", "other_workflows_at", "on_main", "tree_equal", "links_at")
        old = {s: getattr(g3, s, None) for s in seams}
        g3.fetch_job, g3.fetch_run = fetch_job, fetch_run
        if not real_git:
            g3.workflow_at = lambda sha: wf if at is None else at
            g3.other_workflows_at = lambda sha: {} if others is None else others
            g3.on_main = lambda sha: on_main
            g3.tree_equal = lambda sha, paths, base="HEAD": tree
            g3.links_at = lambda rev, paths: (links or {}).get(rev, [])
        import os
        try:
            with unittest.mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r"}):
                return g3.compute(verify=True, token=token), calls
        finally:
            for s, f in old.items():
                setattr(g3, s, f)

    def test_a_verified_delay_run_opens_what_it_ran_and_nothing_else_does(self):
        self.harness(["portal-c1-a"], ["portal-c1-a"])
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        wf = self.root / g3.WORKFLOW
        c, calls = self.verified()
        self.assertEqual(c["1"], [])
        self.assertEqual(calls, [("job", 11), ("run", 22)], "two Actions API calls per attestation: the job, its run")
        other = wf.read_text().replace("          portal-c1-a\n", "          portal-c1-b\n")
        for why, kw in {
            "a run that failed": {"job": {"conclusion": "failure"}},
            "a run not finished": {"job": {"status": "in_progress", "conclusion": None}},
            "another workflow": {"job": {"workflow_name": "other"}},
            "another job": {"job": {"name": "other"}},
            "another run": {"job": {"run_id": 23}},
            "another commit": {"job": {"head_sha": "b" * 40}},
            "a name not on the delay step at that commit": {"at": other},
            "a commit that cannot be read": {"at": ""},
            "an Actions API error": {"job": "error"},
            "no token": {"token": None},
        }.items():
            c, _ = self.verified(**kw)
            self.assertTrue(c["1"], why)
        for why, over in {
            "an attestation that says the run failed": {"conclusion": "failure"},
            "an attestation of another workflow": {"workflow": "other.yml"},
            "a sha that is not a commit": {"head_sha": "main"},
        }.items():
            self.attest(["portal-c1-a"], **over)
            c, _ = self.verified()
            self.assertTrue(c["1"], why)

    def test_the_verified_job_is_the_delay_job_itself(self):
        # The API job is the delay job only when nothing else at that commit
        # carries its name or its workflow's name, and its own steps show the
        # delay step succeeded.
        self.harness(["portal-c1-a"], ["portal-c1-a"])
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        wf = self.root / g3.WORKFLOW
        self.assertEqual(self.verified()[0]["1"], [])
        text = wf.read_text()
        decoy = "  decoy:\n    name: harness\n    steps:\n      - run: 'true'\n"
        same_id_named = text.replace("  harness:\n", "  harness:\n    name: other\n", 1)
        for why, kw in {
            "another job named as the delay job": {"at": text + decoy},
            "the delay job named otherwise": {"at": same_id_named},
            "another workflow with the same name": {"others": {".github/workflows/x.yml": "name: partition harness\non: push\njobs: {}\n"}},
            "another workflow that cannot be read": {"others": {".github/workflows/x.yml": "name: [\n"}},
            "a job of another workflow named as the delay job": {"others": {".github/workflows/x.yml":
                "name: other\non: push\njobs:\n  j:\n    name: harness\n    steps: []\n"}},
            "a job whose steps do not show the delay step": {"job": {"steps": [{"name": "Set up job", "conclusion": "success"}]}},
            "a delay step that was skipped": {"job": {"steps": [{"name": "inside a delay", "conclusion": "skipped"}]}},
            "a job with no steps": {"job": {"steps": None}},
        }.items():
            c, _ = self.verified(**kw)
            self.assertTrue(c["1"], why)
        # Another workflow under its own name is no concern.
        c, _ = self.verified(others={".github/workflows/x.yml": "name: other\non: push\njobs: {}\n"})
        self.assertEqual(c["1"], [])
        # A job id or run id that is not a whole number (true reads as 1) counts nothing.
        for over in ({"job_id": True}, {"run_id": True}):
            self.attest(["portal-c1-a"], **over)
            c, _ = self.verified(job={"id": True, "run_id": 22} if "job_id" in over else {"run_id": True})
            self.assertTrue(c["1"], over)

    def test_a_run_counts_only_on_main_with_the_tree_that_decides_it_unchanged(self):
        self.harness(["portal-c1-a"], ["portal-c1-a"])
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        self.assertEqual(self.verified()[0]["1"], [])
        for why, kw in {
            "a pull request's run": {"job": {"head_branch": "fix/x"}},
            "a commit that is not on main": {"on_main": False},
            "a tree that decides the run, changed since": {"tree": False},
        }.items():
            c, _ = self.verified(**kw)
            self.assertTrue(c["1"], why)

    def test_the_tree_that_decides_a_run_is_compared_with_git(self):
        import subprocess
        self.harness(["portal-c1-a"], ["portal-c1-a"])
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        run_sh = self.root / "ops/postgres/spock/tests/partition-harness/run.sh"
        migration = self.root / "ops/goat-zenoh-portal/internal/pgstore/migrations/0001.sql"
        for f in (run_sh, migration, self.root / "README.md"):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("one\n")
        (self.root / g3.ATTESTATIONS).unlink()

        def git(*args):
            return subprocess.run(GIT + ["-C", str(self.root)] + list(args), check=True,
                                  capture_output=True, text=True).stdout.strip()

        git("init", "-q")
        git("add", "-A")
        git("commit", "-q", "-m", "attested")
        sha = git("rev-parse", "HEAD")
        git("update-ref", "refs/remotes/origin/main", sha)

        def check(why, held):
            self.attest(["portal-c1-a"], head_sha=sha)
            c, _ = self.verified(job={"head_sha": sha}, run={"head_sha": sha}, real_git=True)
            self.assertEqual(bool(c["1"]), held, why)
            git("reset", "-q", "--hard", sha)

        check("the attested commit itself", False)
        for why, path, held in (
            ("a file outside the filter", self.root / "README.md", False),
            ("run.sh", run_sh, True),
            ("a scenario", self.root / g3.SCENARIOS / "portal-c1-a.sh", True),
            ("a portal migration", migration, True),
            ("the workflow", self.root / g3.WORKFLOW, True),
        ):
            path.write_text(path.read_text() + "# changed\n")
            git("commit", "-q", "-am", why)
            git("update-ref", "refs/remotes/origin/main", "HEAD")
            check(why, held)
            git("update-ref", "refs/remotes/origin/main", sha)
        git("checkout", "-q", "-b", "side")
        git("commit", "-q", "--allow-empty", "-m", "side")
        side = git("rev-parse", "HEAD")
        self.attest(["portal-c1-a"], head_sha=side)
        c, _ = self.verified(job={"head_sha": side}, run={"head_sha": side}, real_git=True)
        self.assertTrue(c["1"], "a commit that is not on main")

    def test_the_paths_that_decide_a_run_are_the_workflows_own_filter(self):
        real = (HERE.parent.parent / g3.WORKFLOW).read_text()
        import yaml
        on = yaml.safe_load(real)[True]
        # No push run: main is attested by a manual run, which this filter decides.
        self.assertNotIn("push", on)
        self.assertIn("workflow_dispatch", on)
        self.assertEqual(g3.decisive_paths(real), on["pull_request"]["paths"] + ["ops/ci/island-g3-record.py"])
        want = [ln.strip()[3:-1] for ln in FILTER.splitlines()] + ["ops/ci/island-g3-record.py"]
        self.assertEqual(g3.decisive_paths(WORKFLOW_TOP + "jobs: {}\n"), want)
        # A push trigger, if one comes back, changes nothing: the pull_request filter decides.
        with_push = WORKFLOW_TOP.replace("  workflow_dispatch:\n",
                                         "  push:\n    branches: [main, dev]\n  workflow_dispatch:\n")
        self.assertEqual(g3.decisive_paths(with_push + "jobs: {}\n"), want)
        for why, text in {
            "no pull_request filter": "name: partition harness\non:\n  pull_request:\n  workflow_dispatch:\n",
            "an empty filter": "name: partition harness\non:\n  pull_request:\n    paths: []\n",
            "no filter": "name: partition harness\non: [push]\n",
        }.items():
            with self.assertRaises(g3.Refused, msg=why):
                g3.decisive_paths(text + "jobs: {}\n")

    def test_every_path_the_harness_reads_while_it_runs_is_in_the_filter(self):
        # Read from the harness itself: $REPO/... in its shell, REPO / and
        # ROLES / in harness.py, and the portal packages its schema helper
        # compiles, followed through their imports.
        repo = HERE.parent.parent
        filt = g3.decisive_paths((repo / g3.WORKFLOW).read_text())
        h = repo / "ops/postgres/spock/tests/partition-harness"
        read = set()
        for sh in [*h.glob("*.sh"), *(h / "scenarios").glob("*.sh"), *(h.parent / "lib").glob("*.sh")]:
            read |= set(re.findall(r'\$\{?REPO\}?/([A-Za-z0-9_./-]+)', sh.read_text()))
        py = (h / "harness.py").read_text()
        # ROLES = REPO / "ops/ansible/roles" names where role reads start, not a read.
        read |= {m for line in py.splitlines() if not line.startswith("ROLES =")
                 for m in re.findall(r'REPO / "([^"]+)"', line)}
        read |= {"ops/ansible/roles/" + m for m in re.findall(r'ROLES / "([^"]+)"', py)}
        read |= set(re.findall(r'\("(ops/[^"]+)", "', py))
        mod = "github.com/usareur-af/goatcore/ops/goat-zenoh-portal/"
        todo, seen = [h / "portal-schema/main.go"], set()
        while todo:
            for imp in re.findall(r'"' + re.escape(mod) + r'([^"]+)"', todo.pop().read_text()):
                d = "ops/goat-zenoh-portal/" + imp
                if d not in seen:
                    seen.add(d)
                    todo += [f for f in (repo / d).glob("*.go") if not f.name.endswith("_test.go")]
        self.assertIn("ops/goat-zenoh-portal/internal/acl", seen)
        read |= seen | {"ops/goat-zenoh-portal/go.mod", "ops/goat-zenoh-portal/go.sum",
                        "ops/goat-zenoh-portal/Dockerfile"}
        # The schema helper is built in a copy of the whole portal module, so
        # the module is read whole; go.work outside the module is not read.
        self.assertTrue("ops/goat-zenoh-portal" in read, "the portal module is read whole")
        self.assertTrue("-e GOWORK=off" in (h / "admin-stores.sh").read_text(),
                        "the helper's build reads no go.work")
        self.assertGreater(len(read), 20)
        # Checkout applies the .gitattributes of every directory above a file.
        read |= {"/".join(p.split("/")[:i] + [".gitattributes"]) for p in list(read)
                 for i in range(p.count("/") + 1)}
        self.assertEqual(sorted(p for p in read if not covered(p, filt, (repo / p).is_dir())), [])
        # A directory is covered only whole: one level, or parts, is not enough.
        portal = "ops/goat-zenoh-portal"
        self.assertFalse(covered(portal, [portal + "/*", portal + "/internal/**"], True))
        self.assertTrue(covered(portal, ["ops/**"], True))

    def test_an_attested_id_that_is_not_a_whole_number_counts_nothing_unverified(self):
        self.harness(["portal-c1-a"], ["portal-c1-a"])
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        self.assertEqual(g3.compute()["1"], [])
        for over in ({"job_id": True}, {"run_id": True}, {"job_id": 1.0}):
            self.attest(["portal-c1-a"], **over)
            self.assertTrue(g3.compute()["1"], over)

    def test_the_run_is_a_push_or_dispatch_of_the_harness_workflow_on_main_in_this_repository(self):
        self.harness(["portal-c1-a"], ["portal-c1-a"])
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        self.assertEqual(self.verified()[0]["1"], [])
        self.assertEqual(self.verified(run={"event": "workflow_dispatch"})[0]["1"], [])
        for why, run in {
            "a pull request from main into another branch": {"event": "pull_request"},
            "a pull request from a fork's branch named main": {"event": "pull_request",
                                                               "head_repository": {"full_name": "fork/r"}},
            "a run from another repository": {"head_repository": {"full_name": "fork/r"}},
            "a run with no head repository": {"head_repository": None},
            "another workflow path": {"path": ".github/workflows/other.yml"},
            "a run of another branch": {"head_branch": "fix/x"},
            "a run of another commit": {"head_sha": "b" * 40},
            "another attempt": {"run_attempt": 2},
            "another run": {"id": 23},
            "a run of another workflow name": {"name": "other"},
            "a run the API cannot give": "error",
        }.items():
            c, _ = self.verified(run=run)
            self.assertTrue(c["1"], why)
        for field in ("event", "path", "head_repository", "head_branch", "head_sha", "run_attempt", "id", "name"):
            c, _ = self.verified(run={field: None})
            self.assertTrue(c["1"], f"a run with no {field}")
        c, _ = self.verified(job={"run_attempt": 2}, run={"run_attempt": 2})
        self.assertEqual(c["1"], [], "a later attempt whose job is that attempt's")
        c, _ = self.verified(job={"run_attempt": None})
        self.assertTrue(c["1"], "a job with no attempt")
        for why, kw in {
            "an attempt true against 1": {"job": {"run_attempt": True}},
            "an attempt 1.0 against 1": {"run": {"run_attempt": 1.0}},
            "a run attempt that failed": {"run": {"conclusion": "failure"}},
            "a run attempt not finished": {"run": {"conclusion": None}},
        }.items():
            c, _ = self.verified(**kw)
            self.assertTrue(c["1"], why)

    def test_the_record_reads_no_pull_request_context(self):
        # In the merge queue there is no pull request: the record reads only
        # the repository, its token and API address, origin/main and HEAD.
        src = (HERE / "island-g3-record.py").read_text()
        self.assertEqual(sorted(set(re.findall(r'os\.environ(?:\.get)?\(\s*"([A-Z_]+)"', src))),
                         ["GITHUB_API_URL", "GITHUB_REPOSITORY", "GITHUB_TOKEN"])
        self.assertNotIn("GITHUB_EVENT", src)

    def test_a_queued_merge_is_checked_as_the_commit_it_would_put_on_main(self):
        # A merge_group run checks out the queue's commit (main plus the
        # entries ahead plus this one) on gh-readonly-queue/main/...; HEAD is
        # that commit and origin/main is main.
        import subprocess
        self.harness(["portal-c1-a"], ["portal-c1-a"])
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        run_sh = self.root / "ops/postgres/spock/tests/partition-harness/run.sh"
        for f in (run_sh, self.root / "README.md"):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("one\n")
        (self.root / g3.ATTESTATIONS).unlink()

        def git(*args):
            return subprocess.run(GIT + ["-C", str(self.root)] + list(args), check=True,
                                  capture_output=True, text=True).stdout.strip()

        git("init", "-q")
        git("add", "-A")
        git("commit", "-q", "-m", "attested")
        sha = git("rev-parse", "HEAD")
        git("update-ref", "refs/remotes/origin/main", sha)
        queue = {"GITHUB_EVENT_NAME": "merge_group", "GITHUB_HEAD_REF": "", "GITHUB_BASE_REF": ""}
        for n, (why, path, held) in enumerate((("an entry that changes no deciding path", self.root / "README.md", False),
                                               ("an entry that changes run.sh", run_sh, True)), 7):
            git("checkout", "-q", "-b", f"gh-readonly-queue/main/pr-{n}-{sha}", sha)
            path.write_text("two\n")
            git("commit", "-q", "-am", why)
            self.attest(["portal-c1-a"], head_sha=sha)
            import os
            with unittest.mock.patch.dict(os.environ, dict(queue, GITHUB_REF=f"refs/heads/gh-readonly-queue/main/pr-{n}-{sha}")):
                c, _ = self.verified(job={"head_sha": sha}, run={"head_sha": sha}, real_git=True)
            self.assertEqual(bool(c["1"]), held, why)
            git("checkout", "-q", "--detach", sha)

    def test_the_record_check_runs_on_every_pull_request_and_push_to_main(self):
        # Any later change to what decided a run re-checks the record, so the
        # check that runs --verify has no path filter.
        repo = HERE.parent.parent
        import yaml
        wf = yaml.safe_load((repo / ".github/workflows/island-g3-record.yml").read_text())
        self.assertEqual(wf[True], {"pull_request": None, "push": {"branches": ["main"]}, "merge_group": None})
        self.assertEqual(wf["permissions"], {"contents": "read", "actions": "read"})
        steps = [s for j in wf["jobs"].values() for s in j["steps"]]
        verify = [s for s in steps if "island-g3-record.py --verify" in s.get("run", "")]
        self.assertEqual(len(verify), 1)
        self.assertEqual(verify[0]["env"], {"GITHUB_TOKEN": "${{ github.token }}"})
        self.assertEqual([s for s in steps if "GITHUB_TOKEN" in (s.get("env") or {})], verify)
        checkout = [s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@")]
        self.assertEqual(checkout[0]["with"]["fetch-depth"], 0)
        # The check is skipped on the public repository only, whose token cannot
        # read the private repository's runs; nothing else lets it be skipped
        # or its failure pass.
        self.assertEqual(verify[0].get("if"), "vars.GOAT_PUBLISH != 'true'")
        self.assertEqual(verify[0]["run"], "python3 ops/ci/island-g3-record.py --verify")
        # Nor a shell of its own, here or in defaults.
        self.assertEqual(set(wf), {"name", True, "permissions", "concurrency", "jobs"})
        for job in wf["jobs"].values():
            self.assertEqual(set(job), {"runs-on", "timeout-minutes", "steps"})
            for s in job["steps"]:
                allowed = {"if"} if s is verify[0] else set()
                self.assertFalse(({"if", "continue-on-error", "shell"} - allowed) & set(s), s)

    def test_every_python_the_harness_and_record_workflows_run_ignores_the_working_directory(self):
        # python3 -m <module> would import <module> from the repository root,
        # which no filter holds: each call is -I, or runs a script by its path.
        repo = HERE.parent.parent
        import yaml
        calls = []
        for name in (g3.WORKFLOW, ".github/workflows/island-g3-record.yml"):
            wf = yaml.safe_load((repo / name).read_text())
            for job in wf["jobs"].values():
                for s in job["steps"]:
                    calls += [(name, m.group(1)) for m in re.finditer(r"\bpython[0-9.]*\s+(\S+)", s.get("run", ""))]
        self.assertGreater(len(calls), 4)
        self.assertTrue(re.search(r"\bpython[0-9.]*\s+(\S+)", "python3.12 -m pip"), "python3.12 is a python call")
        self.assertEqual([c for c in calls if c[1] != "-I" and not re.fullmatch(r"[\w./-]+\.py", c[1])], [])
        self.assertIn("python3 -I -m pip install pyyaml==6.0.2", g3.PRE_RUNS)
        self.assertNotIn("python3 -m pip install pyyaml==6.0.2", g3.PRE_RUNS)

    def test_python_the_harness_scripts_run_from_stdin_ignores_the_working_directory(self):
        # Python reading its program from standard input, with any other flags,
        # runs with -I, in every shell file of the harness and its library.
        tests = HERE.parent.parent / "ops/postgres/spock/tests"
        stdin = re.compile(r"\bpython[0-9.]*((?:\s+-[A-Za-z]+)*)\s+-(?:\s|$)")
        self.assertTrue(stdin.search("python3 -u -") and not stdin.search("python3 -c x"), "the pattern")
        harness_sh = sorted([*(tests / "partition-harness").rglob("*.sh"), *(tests / "lib").glob("*.sh")])
        self.assertGreater(len(harness_sh), 10)
        bare = [f"{f.relative_to(tests)}:{n}" for f in harness_sh
                for n, line in enumerate(f.read_text().splitlines(), 1)
                for m in stdin.finditer(line) if "-I" not in m.group(1).split()]
        self.assertEqual(bare, [])

    def test_a_symlink_where_the_filter_reads_passes_nothing(self):
        # git compares a symlink by its target's name, so a file or directory
        # under the filter that is a symlink could run what lies outside it.
        import os
        import subprocess
        self.harness(["portal-c1-a"], ["portal-c1-a"])
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        lib = self.root / "ops/postgres/spock/tests/lib"
        lib.mkdir(parents=True)
        (lib / "two-site.sh").write_text("one\n")
        tools = self.root / "tools/lib"
        tools.mkdir(parents=True)
        (tools / "two-site.sh").write_text("one\n")
        (self.root / "tools/x.sh").write_text("one\n")
        (self.root / g3.ATTESTATIONS).unlink()

        def git(*args):
            return subprocess.run(GIT + ["-C", str(self.root)] + list(args), check=True,
                                  capture_output=True, text=True).stdout.strip()

        def commit(why):
            git("add", "-A")
            git("commit", "-q", "-m", why)
            sha = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/origin/main", sha)
            return sha

        def verified_at(sha):
            self.attest(["portal-c1-a"], head_sha=sha)
            return self.verified(job={"head_sha": sha}, run={"head_sha": sha}, real_git=True)[0]

        def held(sha):
            try:
                return bool(verified_at(sha)["1"])
            except g3.Refused:
                return True

        filt = g3.decisive_paths((self.root / g3.WORKFLOW).read_text())

        git("init", "-q")
        base = commit("base")
        self.assertEqual(verified_at(base)["1"], [])
        self.assertEqual(g3.links_at(base, filt), [])
        scenario = self.root / g3.SCENARIOS / "portal-c1-a.sh"
        for why, make, path in (
            ("a scenario that is a symlink", lambda: (scenario.unlink(),
                                                      os.symlink("../../../../../../tools/x.sh", scenario)),
             g3.SCENARIOS + "/portal-c1-a.sh"),
            ("a directory that is a symlink", lambda: (subprocess.run(["rm", "-r", str(lib)], check=True),
                                                       os.symlink("../../../../tools/lib", lib)),
             "ops/postgres/spock/tests/lib"),
        ):
            make()
            sha = commit(why)
            self.assertEqual(g3.links_at(sha, filt), [path], why)
            self.assertTrue(held(sha), why)
            git("reset", "-q", "--hard", base)
            git("update-ref", "refs/remotes/origin/main", base)
        # A filter directory itself, or a directory above one, that is a symlink.
        for why, path, target in (
            ("a directory the filter names whole", "ops/goat-zenoh-portal/internal/pgstore", "../../../tools/lib"),
            ("a directory above a filter path", "ops/goat-zenoh-portal/internal", "../../tools"),
        ):
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            os.symlink(target, self.root / path)
            sha = commit(why)
            self.assertEqual(g3.links_at(sha, filt), [path], why)
            git("reset", "-q", "--hard", base)
            git("update-ref", "refs/remotes/origin/main", base)
        # A gitlink (a submodule's commit) there is refused the same way.
        git("update-index", "--add", "--cacheinfo", f"160000,{base},ops/postgres/spock/tests/sub")
        git("commit", "-q", "-m", "a gitlink")
        sha = git("rev-parse", "HEAD")
        self.assertEqual(g3.links_at(sha, filt), ["ops/postgres/spock/tests/sub"], "a gitlink")
        git("reset", "-q", "--hard", base)
        # The attested commit's own symlinks hold it, whatever HEAD holds.
        self.attest(["portal-c1-a"])
        self.assertEqual(self.verified(links={"HEAD": []})[0]["1"], [])
        self.assertTrue(self.verified(links={"a" * 40: ["x"]})[0]["1"], "a symlink at the attested commit")
        # A symlink at HEAD where the filter reads refuses the record outright.
        os.symlink("../../../../../../tools/x.sh", self.root / g3.SCENARIOS / "extra.sh")
        commit("a symlink after the attested commit")
        with self.assertRaises(g3.Refused):
            verified_at(base)

    def test_write_and_explain_say_unverified_too(self):
        self.harness(["portal-c1-a"], ["portal-c1-a"])
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        import contextlib
        import io
        for argv in (["--write"], ["--explain"]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(g3.main(argv), 0)
            self.assertIn("unverified: 1 attestation", out.getvalue(), argv)

    def test_without_verify_attested_names_count_and_the_check_says_unverified(self):
        self.harness(["portal-c1-a"], ["portal-c1-a"])
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        (self.root / g3.RECORD).write_text(g3.render(g3.compute()))
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(g3.main([]), 0)
        self.assertIn("unverified: 1 attestation", out.getvalue())

    def test_a_workflow_with_a_repeated_or_merged_key_is_refused(self):
        # YAML keeps the last of two equal keys, and a merge key brings in keys
        # the step does not show; the record refuses both rather than read them.
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        (self.root / g3.SCENARIOS / "portal-c1-a.sh").write_text("#!/bin/sh\n")
        run = "        run: ops/postgres/spock/tests/partition-harness/run.sh portal-c1-a\n"
        self.delay_step("        run: echo first\n" + run)
        with self.assertRaises(g3.Refused, msg="a repeated key"):
            g3.compute()
        self.delay_step(run, job="    permissions:\n      <<: *p\n", top="permissions: &p\n  contents: read\n")
        with self.assertRaises(g3.Refused, msg="a merge key"):
            g3.compute()
        self.delay_step(run, job="    permissions:\n      contents: read\n", top="permissions:\n  contents: read\n")
        self.assertEqual(g3.compute()["1"], [])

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

    def test_a_stale_record_names_the_command_ci_checks_with(self):
        # CI checks with --verify; a rewrite without it keeps attestations a
        # verified check does not count, so the record stays stale there.
        self.classes([("P1", "1")], [measured("P1", "1", "portal-c1-a")])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(g3.main([]), 1)
        self.assertIn("GITHUB_TOKEN=", err.getvalue())
        self.assertIn("GITHUB_REPOSITORY=", err.getvalue())
        self.assertIn("ops/ci/island-g3-record.py --verify --write", err.getvalue())

    def test_verify_without_a_token_or_repository_is_refused(self):
        # Without a token and a repository no attestation can be checked, so
        # --verify would answer for a record with every attestation absent,
        # which is not CI's answer. It refuses instead, and --verify --write
        # writes nothing.
        self.classes([("P1", "1")], [measured("P1", "1", "portal-c1-a")])
        (self.root / g3.RECORD).write_text(g3.render(g3.compute()))
        before = (self.root / g3.RECORD).read_text()
        bare = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GITHUB_REPOSITORY")}
        for missing, env in {
            "no token": {**bare, "GITHUB_REPOSITORY": "o/r"},
            "no repository": {**bare, "GITHUB_TOKEN": "t"},
            "neither": bare,
        }.items():
            for argv in (["--verify"], ["--verify", "--write"], ["--verify", "--explain"]):
                err = io.StringIO()
                with unittest.mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stderr(err):
                    self.assertEqual(g3.main(argv), 2, (missing, argv))
                self.assertIn("--verify needs GITHUB_TOKEN and GITHUB_REPOSITORY", err.getvalue(), (missing, argv))
                self.assertEqual((self.root / g3.RECORD).read_text(), before, (missing, argv))
        with unittest.mock.patch.dict(os.environ, bare, clear=True):
            self.assertEqual(g3.main([]), 0, "without --verify the unverified check still runs")


class MeasuredAt(unittest.TestCase):
    """The record names the commit on main its runs measured (measured_at),
    and the check computes the classes from the files there: a later change
    to a path that decides a run leaves the record true, and a record whose
    passed or measured_at is edited is refused."""
    setUp, tearDown, lists, classes = Record.setUp, Record.tearDown, Record.lists, Record.classes
    attest, harness = Record.attest, Record.harness

    def git(self, *args):
        import subprocess
        return subprocess.run(GIT + ["-C", str(self.root)] + list(args), check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, why, main=True):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", why)
        sha = self.git("rev-parse", "HEAD")
        if main:
            self.git("update-ref", "refs/remotes/origin/main", sha)
        return sha

    def main_verified(self, argv, sha):
        """g3.main(argv) with --verify, the Actions API answering for a
        successful delay job at `sha`, and git answering the rest."""
        job = {"id": 11, "run_id": 22, "run_attempt": 1, "head_sha": sha, "name": "harness",
               "head_branch": "main", "workflow_name": "partition harness", "status": "completed",
               "conclusion": "success", "steps": [{"name": "inside a delay", "conclusion": "success"}]}
        run = {"id": 22, "name": "partition harness", "event": "workflow_dispatch", "path": g3.WORKFLOW,
               "head_repository": {"full_name": "o/r"}, "head_branch": "main", "head_sha": sha,
               "run_attempt": 1, "conclusion": "success"}
        old = g3.fetch_job, g3.fetch_run
        g3.fetch_job, g3.fetch_run = (lambda i, t: job), (lambda i, t: run)
        err = io.StringIO()
        try:
            with unittest.mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t"}), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                return g3.main(["--verify", *argv]), err.getvalue()
        finally:
            g3.fetch_job, g3.fetch_run = old

    def measured_record(self):
        """A checkout on main whose delay run at M passes class 1, with the
        record written from it and committed. Returns M."""
        self.harness(["portal-c1-a"], ["portal-c1-a"])
        (self.root / g3.INVENTORY).write_text(inventory([("P1", "1")], [measured("P1", "1", "portal-c1-a")]))
        (self.root / g3.ATTESTATIONS).unlink()
        self.git("init", "-q")
        m = self.commit("measured")
        self.attest(["portal-c1-a"], head_sha=m)
        rc, err = self.main_verified(["--write"], m)
        self.assertEqual(rc, 0, err)
        record = json.loads((self.root / g3.RECORD).read_text())
        self.assertEqual(record["measured_at"], m)
        self.assertTrue(record["passed"]["1"])
        self.commit("the record")
        self.assertEqual(self.main_verified([], m)[0], 0)
        return m

    def test_a_deciding_change_after_the_measured_commit_leaves_the_check_green(self):
        m = self.measured_record()
        # The workflow drops the scenario from its delay step, and a scenario
        # of class 1 becomes pending: at HEAD class 1 would not pass.
        wf = self.root / g3.WORKFLOW
        wf.write_text(wf.read_text().replace("          portal-c1-a\n", "          portal-c1-b\n"))
        self.lists(pending=["portal-c1-z"])
        self.commit("a deciding change")
        rc, err = self.main_verified([], m)
        self.assertEqual(rc, 0, err)

    def test_a_record_whose_passed_is_edited_fails(self):
        m = self.measured_record()
        rec = self.root / g3.RECORD
        doc = json.loads(rec.read_text())
        doc["passed"]["2"] = False
        rec.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
        self.commit("passed edited")
        rc, err = self.main_verified([], m)
        self.assertEqual(rc, 1, err)
        self.assertIn("is stale", err)

    def test_a_record_whose_measured_at_is_edited_fails(self):
        m = self.measured_record()
        recorded = self.git("rev-parse", "HEAD")
        rec = self.root / g3.RECORD
        original = rec.read_text()
        # Another commit on main, after a deciding change.
        self.lists(pending=["portal-c1-z"])
        other = self.commit("a deciding change")
        rec.write_text(original.replace(m, other))
        self.commit("measured_at edited to another commit on main")
        rc, err = self.main_verified([], m)
        self.assertEqual(rc, 1, err)
        # A commit on main whose deciding files are the same as M's: the
        # attested run was at M, so the record must say M.
        self.git("reset", "-q", "--hard", recorded)
        same = self.commit("nothing deciding")
        rec.write_text(original.replace(m, same))
        self.commit("measured_at edited to an equal commit")
        rc, err = self.main_verified([], m)
        self.assertEqual(rc, 1, err)
        self.assertIn("is stale", err)
        # A commit not on main.
        self.git("reset", "-q", "--hard", recorded)
        self.git("update-ref", "refs/remotes/origin/main", recorded)
        self.git("checkout", "-q", "-b", "side")
        side = self.commit("side", main=False)
        self.git("checkout", "-q", "-")
        rec.write_text(original.replace(m, side))
        self.commit("measured_at edited to a commit off main")
        rc, err = self.main_verified([], m)
        self.assertEqual(rc, 1, err)
        self.assertIn("is not on main", err)
        # Not a commit at all.
        rec.write_text(original.replace(m, "b" * 40))
        rc, err = self.main_verified([], m)
        self.assertEqual(rc, 1, err)
        self.assertIn("not a commit in this checkout's history", err)

    def test_write_refuses_attestations_of_two_commits(self):
        m = self.measured_record()
        before = (self.root / g3.RECORD).read_text()
        later = self.commit("later")
        a = json.loads((self.root / g3.ATTESTATIONS).read_text())["attestations"][0]
        (self.root / g3.ATTESTATIONS).write_text(json.dumps({"attestations": [a, dict(a, head_sha=later, job_id=12)]}))
        for argv, verified in ((["--write"], True), (["--write"], False)):
            if verified:
                rc, err = self.main_verified(argv, m)
            else:
                e = io.StringIO()
                with contextlib.redirect_stderr(e), contextlib.redirect_stdout(io.StringIO()):
                    rc, err = g3.main(argv), e.getvalue()
            self.assertEqual(rc, 1, err)
            self.assertIn("a record states what one run measured", err)
            self.assertEqual((self.root / g3.RECORD).read_text(), before)

    def test_a_null_measured_at_is_computed_at_the_checkout(self):
        self.classes([("P1", "1")], [measured("P1", "1", "portal-c1-a")])
        self.assertEqual(g3.main(["--write"]), 0)
        self.assertIsNone(json.loads((self.root / g3.RECORD).read_text())["measured_at"])
        self.lists(pending=["portal-c1-z"])
        self.assertEqual(g3.main([]), 1)


class Committed(unittest.TestCase):
    def test_the_committed_record_is_current(self):
        # The same check as CI's 'record is current' step: an attestation
        # counts only once the Actions API confirms it, so without a token
        # there is no check to repeat here.
        if not (os.environ.get("GITHUB_TOKEN") and os.environ.get("GITHUB_REPOSITORY")):
            self.skipTest("GITHUB_TOKEN or GITHUB_REPOSITORY is not set: CI's 'record is current' step checks the record with --verify")
        self.assertEqual(g3.main(["--verify"]), 0)

    def test_each_verdict_is_measured_by_a_scenario_its_path_row_names(self):
        """A §11 row counts its path measured by the scenario in its cut cell,
        so that scenario must be one the path's own row in §3 to §7 names."""
        secs = g3.sections((g3.ROOT / g3.INVENTORY).read_text())
        named = {}
        for title, body in secs.items():
            if title.startswith(g3.PATH_SECTIONS):
                for _header, rows in g3.tables(body):
                    for r in rows:
                        named[r[0]] = set(g3.backticked(r[-1]))
        for pid, row in g3.read_verdicts(secs).items():
            m = re.match(r"`([a-z0-9-]+)`", g3.plain(row["Across a cut"]))
            if m:
                self.assertIn(m.group(1), named.get(pid, set()),
                              f"§11 {pid} is measured by {m.group(1)}, which its row in §3 to §7 does not name")

    def test_every_refusal_the_inventory_calls_built_names_the_scenarios_that_measure_it(self):
        # A one-site-only path counts only when its refusal cell names, in
        # backticks first, the scenarios that measure it; a cell that says
        # built in prose holds its classes whatever the scenario shows.
        secs = g3.sections((g3.ROOT / g3.INVENTORY).read_text())
        ctx = g3.Context(set(), set(), set(), set())
        unread = sorted(pid for pid, row in g3.read_verdicts(secs).items()
                        if g3.plain(row["Refused at the second site"]).startswith("built")
                        and "is not built" in (g3.one_site_only(pid, row["Refused at the second site"], ctx) or ""))
        self.assertEqual(unread, [])


if __name__ == "__main__":
    unittest.main()
