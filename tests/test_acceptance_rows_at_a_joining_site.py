"""Acceptance rows read what a joining site declares, not what a founder would.

- every-declared-service-resolves and declared-service-actually-deployed check
  isitup's service list. At a site with isitup_enabled false there is no list,
  and the rows read UNKNOWN ("names_from=isitup_services resolved no list"),
  which the gate counts as unresolved. They now require isitup, and the
  end-state catalog gives isitup that acceptance token, so a site whose end
  state declares isitup absent reads them N/A (ADR 1206).
- goat-health-consistency accepted only green. A site that has produced no
  consistency events answers idle, which the fabric and presence rows accept.
- The health rows read the beat once. A first beat minutes after a router
  restart can be non-green and the next one green, so a health row reads the
  beat a second time after reread_after_s before it fails.
- goat-xsite-roundtrip runs `goat --context <site>-operator`. With no profile
  for that context goat uses its in-process sandbox, the put reaches nothing,
  and the row FAILed as if the link between the sites were broken. The script
  now exits 3 naming the missing context and the command that installs it,
  and the row reads that exit as UNKNOWN (unknown_rc).

Run: python3 -m pytest tests/test_acceptance_rows_at_a_joining_site.py
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROWS = ROOT / "ops/validation/acceptance-tests.yaml"
XSITE = ROOT / "ops/validation/goat-xsite-roundtrip.sh"


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


sys.path.insert(0, str(ROOT / "ops/validation"))
probes = load("probes", "ops/validation/probes.py")
runner = load("run_acceptance", "ops/validation/run-acceptance.py")
endstate_mod = load("endstate", "ops/goatbuilder/endstate/endstate.py")


def row(rid):
    rows = yaml.safe_load(ROWS.read_text())
    rows = rows["tests"] if isinstance(rows, dict) else rows
    return next(r for r in rows if r.get("id") == rid)


ISITUP_ROWS = ("every-declared-service-resolves", "declared-service-actually-deployed")
JOINER = "goatnet_founder: false\njoin_founder_site: zagros\nparticipates_in_spock: true\n"


def endstate(vars_text):
    d = Path(tempfile.mkdtemp())
    g = d / "ops/ansible/group_vars/zagros_b_hosts"
    g.mkdir(parents=True)
    (g / "vars.yml").write_text(vars_text)
    path = d / "endstate.json"
    path.write_text(json.dumps(endstate_mod.model("zagros-b", d)))
    return path


class IsitupRowsReadNotApplicableWhereIsitupIsOff(unittest.TestCase):
    """A joining site (not a goatlite) with isitup_enabled false, as at the site
    the report came from: the value set has no isitup_services, and the rows read
    UNKNOWN ("names_from=isitup_services resolved no list") before this change."""

    def verdicts(self, vars_text):
        d = Path(tempfile.mkdtemp())
        vals = d / "values.yaml"
        vals.write_text(yaml.safe_dump({"site_id": "zagros-b", "goatlite": False, "mesh_ip_a": "100.127.0.10",
                                        "orin_a": "ops@192.0.2.10"}))
        out = d / "out.json"
        with contextlib.redirect_stdout(io.StringIO()):
            runner.run(["--env", "zagros-b", "--values", str(vals), "--endstate", str(endstate(vars_text)),
                        "--only", ",".join(ISITUP_ROWS), "--vantage", "here", "--json", str(out)])
        return {r["id"]: r for r in map(json.loads, out.read_text().splitlines())}

    def test_isitup_off_reads_not_applicable(self):
        v = self.verdicts(JOINER + "isitup_enabled: false\n")
        for rid in ISITUP_ROWS:
            self.assertEqual(v[rid]["status"], probes.NA, v[rid])
            self.assertIn("declared absent on this site: isitup", v[rid]["evidence"])

    def test_isitup_on_still_runs_the_rows(self):
        v = self.verdicts(JOINER + "isitup_enabled: true\n")
        for rid in ISITUP_ROWS:
            self.assertNotEqual(v[rid]["status"], probes.NA, v[rid])


@unittest.skipUnless(shutil.which("jq"), "needs jq")
class ConsistencyAcceptsIdle(unittest.TestCase):
    def jq(self, rid, answer):
        return subprocess.run(["jq", "-e", row(rid)["params"]["expect_jq"]], input=answer,
                              capture_output=True, text=True).returncode == 0

    def test_idle_passes_as_on_the_fabric_and_presence_rows(self):
        idle = '{"beat": true, "age_secs": 0, "overall_color": "idle"}'
        for rid in ("goat-health-fabric", "goat-health-presence", "goat-health-consistency"):
            self.assertTrue(self.jq(rid, idle), rid)

    def test_red_and_a_stale_beat_still_fail(self):
        self.assertFalse(self.jq("goat-health-consistency", '{"beat": true, "age_secs": 0, "overall_color": "red"}'))
        self.assertFalse(self.jq("goat-health-consistency", '{"beat": true, "age_secs": 900, "overall_color": "idle"}'))


# A goat that answers the Nth call with the Nth line of $GOAT_ANSWERS.
GOAT = r"""#!/bin/bash
case "$*" in *--version*) echo "goat 99.0.0"; exit 0 ;; esac
n=$(( $(cat "$GOAT_CALLS" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$GOAT_CALLS"
sed -n "${n}p" "$GOAT_ANSWERS"
"""


@unittest.skipUnless(shutil.which("jq"), "needs jq")
class HealthRowsReadTheBeatTwice(unittest.TestCase):
    HEALTH = ("goat-health-fabric", "goat-health-mesh", "goat-health-presence",
              "goat-health-time", "goat-health-net", "goat-health-consistency")

    def probe(self, answers, reread=1):
        d = Path(tempfile.mkdtemp())
        (d / "bin").mkdir()
        (d / "bin/goat").write_text(GOAT)
        (d / "bin/goat").chmod(0o755)
        (d / "answers").write_text("\n".join(answers) + "\n")
        env = {"PATH": f"{d / 'bin'}:{os.environ['PATH']}", "GOAT_ANSWERS": str(d / "answers"),
               "GOAT_CALLS": str(d / "calls")}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            v = probes.goat_cli({"via": "localhost", "context": "zagros", "verb": "health --domain mesh --json",
                                 "expect_jq": '.beat and .overall_color == "green"', "reread_after_s": reread})
        finally:
            for k, val in old.items():
                os.environ.pop(k, None) if val is None else os.environ.__setitem__(k, val)
        calls = int((d / "calls").read_text())
        return v, calls

    def test_a_first_non_green_beat_then_green_passes(self):
        v, calls = self.probe(['{"beat": true, "overall_color": "amber"}', '{"beat": true, "overall_color": "green"}'])
        self.assertEqual(v.status, probes.PASS, v.evidence)
        self.assertEqual(calls, 2)

    def test_two_non_green_beats_fail(self):
        v, calls = self.probe(['{"beat": true, "overall_color": "amber"}', '{"beat": true, "overall_color": "red"}'])
        self.assertEqual(v.status, probes.FAIL, v.evidence)
        self.assertEqual(calls, 2)

    def test_a_green_first_beat_is_read_once(self):
        v, calls = self.probe(['{"beat": true, "overall_color": "green"}'])
        self.assertEqual(v.status, probes.PASS, v.evidence)
        self.assertEqual(calls, 1)

    def test_every_health_row_rereads(self):
        for rid in self.HEALTH:
            self.assertGreater(int(row(rid)["params"].get("reread_after_s", 0)), 0, rid)


class XsiteNeedsItsContexts(unittest.TestCase):
    def run_xsite(self, installed):
        d = Path(tempfile.mkdtemp())
        (d / "bin").mkdir()
        # A goat that would "succeed" at anything: the check must stop before it runs.
        (d / "bin/goat").write_text("#!/bin/sh\necho ran >> \"$GOAT_RAN\"\nexit 1\n")
        (d / "bin/goat").chmod(0o755)
        for ctx in installed:
            (d / f"goat/contexts/{ctx}").mkdir(parents=True)
            (d / f"goat/contexts/{ctx}/profile.toml").write_text('goatnet = "zagros"\n')
        env = dict(os.environ, PATH=f"{d / 'bin'}:{os.environ['PATH']}", GOAT_PROFILE_DIR=str(d / "goat"),
                   GOAT_RAN=str(d / "ran"), GOAT_XSITE_SETTLE="0", GOAT_XSITE_WAIT="1s")
        r = subprocess.run(["bash", str(XSITE), "beta-operator", "zagros-operator"],
                           env=env, capture_output=True, text=True, timeout=60)
        return r, (d / "ran").exists()

    def test_a_missing_context_is_unknown_and_names_its_install(self):
        r, ran = self.run_xsite(["zagros-operator"])
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        out = r.stdout + r.stderr
        self.assertIn("beta-operator", out)
        self.assertIn("ops/scripts/create-founder-identity.sh beta --operator", out)
        self.assertNotIn("xsite: FAIL", out)
        self.assertFalse(ran, "goat must not run in its sandbox")

    def test_installed_contexts_run_the_round_trip(self):
        r, ran = self.run_xsite(["beta-operator", "zagros-operator"])
        self.assertTrue(ran)
        self.assertIn("xsite: FAIL", r.stdout)

    def test_the_row_reads_exit_3_as_unknown(self):
        self.assertIn(3, [int(x) for x in probes._aslist(row("goat-xsite-roundtrip")["params"].get("unknown_rc"))])


if __name__ == "__main__":
    unittest.main()
