#!/usr/bin/env python3
"""The acceptance suite judges the site being stood up, in the same words as its plan.

A break-glass node a site declares (has_breakglass_node: true) with no machine
yet in its inventory group is declared and not yet built: standup's phase 14
plans it as SKIPPED, and the acceptance row that asks whether it is on the mesh
reads SKIPPED with the same reason, never FAIL. With a machine in the group the
row runs as before.

The deploy-ledger row compares this site's member group (`goatbuilder diff
--group`), so another site's drift, or a site whose machines are off the mesh,
does not fail a site's stand-up; the goatnet-wide comparison is its own row,
which warns and does not fail the gate. Standard library + PyYAML."""
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
RUNNER = REPO / "ops/validation/run-acceptance.py"
with open(REPO / "ops/validation/acceptance-tests.yaml", encoding="utf-8") as fh:
    ROWS = {r["id"]: r for r in yaml.safe_load(fh)["tests"]}
BG = "breakglass-node-is-on-the-mesh"
SITE_LEDGERS = "deploy-ledgers-match-main"
NET_LEDGERS = "deploy-ledgers-match-main-goatnet"


def values(vars_yml, inventory, extra=None):
    """generate-values for a site `zagros_b` of goatnet `zagros`, from these files
    (and `extra`, more files under ops/ansible)."""
    gen = runpy.run_path(str(REPO / "ops/validation/generate-values.py"))
    with tempfile.TemporaryDirectory() as d:
        ansible = Path(d) / "ops/ansible"
        for rel, text in {"group_vars/zagros_b_hosts/vars.yml": vars_yml,
                          "inventory/mgmt-hosts.ini": inventory, **(extra or {})}.items():
            (ansible / rel).parent.mkdir(parents=True, exist_ok=True)
            (ansible / rel).write_text(text)
        pins = Path(d) / "ops/pins/fleet-pins.yaml"
        pins.parent.mkdir(parents=True)
        pins.write_text("goatnets:\n  zagros:\n    members: [zagros_hosts, zagros_b_hosts]\n")
        inv = ansible / "inventory/mgmt-hosts.ini"
        gen["generate"].__globals__["INV"] = inv
        gen["generate"].__globals__["MESH_INV"] = ansible / "inventory/mgmt-hosts-mesh.ini"
        return gen["generate"]("zagros-b", gv_dir=ansible / "group_vars/zagros_b_hosts",
                               inv_path=inv, pins_path=pins)


def run_rows(vals, only, path_dir=None):
    """Run the named rows with these values; {row id: (status, evidence)}."""
    with tempfile.TemporaryDirectory() as d:
        vf, out = Path(d) / "values.yaml", Path(d) / "out.jsonl"
        vf.write_text(yaml.safe_dump(vals))
        env = dict(os.environ)
        if path_dir:
            env["PATH"] = f"{path_dir}:{env['PATH']}"
        subprocess.run([sys.executable, str(RUNNER), "--env", "zagros-b", "--vantage", "here", "--values", str(vf), "--only", ",".join(only),
                        "--json", str(out)], capture_output=True, text=True, env=env, cwd=REPO, timeout=120)
        return {r["id"]: (r["status"], r["evidence"]) for r in map(json.loads, out.read_text().splitlines())}


INVENTORY = "[zagros_b_hosts]\nmgmt-zagros-b-01 ansible_host=192.0.2.10 ansible_user=goat\n"


class BreakGlassDeclaredNotBuilt(unittest.TestCase):
    def test_declared_with_no_machine_reads_skipped_with_the_plans_reason(self):
        v = values("site_id: zagros-b\nhas_breakglass_node: true\n", INVENTORY)
        status, evidence = run_rows(v, [BG])[BG]
        self.assertEqual(status, "SKIPPED", evidence)
        self.assertIn("declared and not yet built", evidence)
        self.assertIn("zagros_b_breakglass_hosts", evidence)

    def test_with_a_machine_in_its_group_the_row_is_asked(self):
        v = values("site_id: zagros-b\nhas_breakglass_node: true\n",
                   INVENTORY + "[zagros_b_breakglass_hosts]\nbg-zagros-b-01 ansible_host=192.0.2.20\n")
        self.assertNotIn("breakglass_node_unbuilt", v)
        self.assertEqual(ROWS[BG].get("declared_off_by"), "breakglass_node_unbuilt")

    def test_an_out_of_band_interface_declared_before_the_machine_is_not_asked(self):
        # The out-of-band rows probe the node itself; with no machine in its
        # group there is nothing to probe, so they read N/A, not UNKNOWN or FAIL.
        oob = {"group_vars/zagros_b_breakglass_hosts.yml": "breakglass_oob_interface: eth1\n"}
        v = values("site_id: zagros-b\nhas_breakglass_node: true\n", INVENTORY, oob)
        self.assertFalse(v["breakglass_has_oob"])
        with_machine = values("site_id: zagros-b\nhas_breakglass_node: true\n",
                              INVENTORY + "[zagros_b_breakglass_hosts]\nbg-zagros-b-01 ansible_host=192.0.2.20\n", oob)
        self.assertTrue(with_machine["breakglass_has_oob"])
        self.assertEqual(with_machine["breakglass_oob_interface"], "eth1")

    def test_not_declared_stays_not_applicable(self):
        v = values("site_id: zagros-b\nhas_breakglass_node: false\nbreakglass_absent_reason: none here\n", INVENTORY)
        self.assertNotIn("breakglass_node_unbuilt", v)
        self.assertEqual(run_rows(v, [BG])[BG][0], "N/A")


class LedgersOfTheSite(unittest.TestCase):
    def test_values_name_the_sites_member_group(self):
        v = values("site_id: zagros-b\n", INVENTORY)
        self.assertEqual(v["goatbuilder_env"], "zagros")
        self.assertEqual(v["goatbuilder_group"], "zagros_b_hosts")

    def test_the_site_row_reads_its_group_and_the_goatnet_row_only_warns(self):
        # A goatbuilder that reports the founder's drift for the goatnet and
        # nothing amiss for zagros_b_hosts alone.
        with tempfile.TemporaryDirectory() as bindir:
            gb = Path(bindir) / "goatbuilder"
            gb.write_text('#!/bin/sh\ncase " $* " in *" --group zagros_b_hosts "*) echo "1 same"; exit 0;; esac\n'
                          'echo "DRIFT on the founder"; exit 3\n')
            gb.chmod(0o755)
            v = values("site_id: zagros-b\n", INVENTORY)
            got = run_rows(v, [SITE_LEDGERS, NET_LEDGERS], path_dir=bindir)
        self.assertEqual(got[SITE_LEDGERS][0], "PASS", got)
        self.assertEqual(got[NET_LEDGERS][0], "WARN", got)
        self.assertEqual(ROWS[NET_LEDGERS].get("severity"), "warn")


if __name__ == "__main__":
    unittest.main()
