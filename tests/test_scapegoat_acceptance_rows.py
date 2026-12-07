#!/usr/bin/env python3
"""The scapegoat machine's acceptance rows, each run as written with stand-ins for
systemctl and scapegoat, on a machine that keeps the rule and on ones that break it;
and generate-values, which turns the rows on for a site whose inventory holds a
scapegoat machine. Standard library + PyYAML."""
import importlib.util
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_runner():
    spec = importlib.util.spec_from_file_location("run_acceptance", os.path.join(REPO, "ops/validation/run-acceptance.py"))
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.join(REPO, "ops/validation"))
    spec.loader.exec_module(m)
    return m


RUNNER = load_runner()
with open(os.path.join(REPO, "ops/validation/acceptance-tests.yaml"), encoding="utf-8") as fh:
    ROWS = {r["id"]: r for r in yaml.safe_load(fh)["tests"]}
IDS = ["scapegoat-service-runs", "scapegoat-sensor-links-established"]


def ask(row, **tools):
    """The row's command's stdout and exit code, with each tool printing what the test says."""
    params = RUNNER.resolve(ROWS[row]["params"], {"scapegoat_host": "h"})
    with tempfile.TemporaryDirectory() as d:
        for name, script in tools.items():
            p = os.path.join(d, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n" + script)
            os.chmod(p, 0o700)
        out = subprocess.run(["bash", "-c", params["cmd"]], capture_output=True, text=True,
                             env={"PATH": d + ":/usr/bin:/bin"}, check=False)
    return out.stdout.strip(), str(params["expect"]), out.returncode


def status(*sessions):
    """`scapegoat status --json` printing these (id, enabled, state) sessions."""
    body = {"health": {"ok": True}, "sessions": [{"id": i, "enabled": e, "state": s} for i, e, s in sessions]}
    return "cat <<'EOF'\n%s\nEOF\n" % json.dumps(body)


class Scapegoat(unittest.TestCase):
    # As cmd-assert judges (ops/validation/probes.py): a nonzero exit fails, else the
    # expected text must be in the output.
    def holds(self, row, **kw):
        got, want, rc = ask(row, **kw)
        self.assertEqual((rc, got), (0, want), row)

    def breaks(self, row, **kw):
        got, want, rc = ask(row, **kw)
        self.assertFalse(rc == 0 and want in got, (row, rc, got))

    def test_the_service_runs(self):
        row = "scapegoat-service-runs"
        self.holds(row, systemctl="echo active\n")
        self.breaks(row, systemctl="echo inactive; exit 3\n")
        self.breaks(row, systemctl="echo failed; exit 3\n")

    def test_every_enabled_link_is_established(self):
        row = "scapegoat-sensor-links-established"
        self.holds(row, scapegoat=status(("sensor", True, "established")))
        self.holds(row, scapegoat=status(("sensor", True, "established"), ("spare", False, "handshaking")))
        self.breaks(row, scapegoat=status(("sensor", True, "handshaking")))
        self.breaks(row, scapegoat=status(("sensor", True, "established"), ("radar-2", True, "lost")))
        # A session down whose id or state holds the word is still down.
        self.breaks(row, scapegoat=status(("established-link", True, "lost")))
        self.breaks(row, scapegoat=status(("sensor", True, "not_established")))

    def test_no_enabled_session_is_not_a_pass(self):
        row = "scapegoat-sensor-links-established"
        for st in (status(("sensor", False, "established")), status()):
            got, _, rc = ask(row, scapegoat=st)
            self.assertEqual((rc, got), (1, "no enabled session"))
            self.breaks(row, scapegoat=st)

    def test_a_tool_that_fails_is_never_a_pass(self):
        fails = "echo nothing >&2; exit 1\n"
        self.breaks("scapegoat-service-runs", systemctl=fails)
        self.breaks("scapegoat-sensor-links-established", scapegoat=fails)
        self.breaks("scapegoat-sensor-links-established", scapegoat="echo not json\n")

    def test_the_rows_ask_only_where_the_machine_is(self):
        for row in IDS:
            self.assertEqual(ROWS[row]["applies_when"], "has_scapegoat")
            self.assertEqual(ROWS[row]["params"]["host"], "{{ scapegoat_host }}")


class Values(unittest.TestCase):
    """generate-values finds the machine in its type's group and turns the rows on."""

    def values(self, inventory):
        gen = runpy.run_path(os.path.join(REPO, "ops/validation/generate-values.py"))
        with tempfile.TemporaryDirectory() as d:
            ansible = Path(d, "ops/ansible")
            for rel, text in {"group_vars/zagros_hosts/vars.yml": "site_id: zagros\n", "inventory/mgmt-hosts.ini": inventory}.items():
                p = ansible / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text)
            inv = ansible / "inventory/mgmt-hosts.ini"
            gen["generate"].__globals__["INV"] = inv
            return gen["generate"]("zagros", gv_dir=ansible / "group_vars/zagros_hosts", inv_path=inv)

    def test_a_site_with_a_scapegoat_machine(self):
        v = self.values("[zagros_hosts]\nmgmt-zagros-01-a ansible_host=192.0.2.10\n[zagros_scapegoat_hosts]\nsg-1 ansible_host=192.0.2.40\n")
        self.assertEqual(v["has_scapegoat"], "true")
        self.assertIn("192.0.2.40", v["scapegoat_host"])
        self.assertTrue(RUNNER.truthy_applies("has_scapegoat", v))

    def test_a_site_with_none_reads_not_applicable(self):
        v = self.values("[zagros_hosts]\nmgmt-zagros-01-a ansible_host=192.0.2.10\n")
        self.assertEqual(v["has_scapegoat"], "false")
        self.assertNotIn("scapegoat_host", v)
        self.assertFalse(RUNNER.truthy_applies("has_scapegoat", v))


if __name__ == "__main__":
    unittest.main()
