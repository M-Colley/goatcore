#!/usr/bin/env python3
"""A joining site's machines are join-node's, signal federation included
(joinnode.rs signal_federation_rows, phase 13): ops/scripts/goat-standup.sh refuses
a site that declares goatnet_founder: false before any phase (GB-611) and names the
join-node command, and a founder plans no federation row. With GOATBUILDER_BIN set to
a built goatbuilder, the binary is held to the same refusal (the standup parity gate).
The synthetic tree here is shared with the other standup tests."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CONFIG = """schema: goatbuilder/v1
preset: full
repo:
  source: example-org/goatnet-from-scratch
  image_namespace: ghcr.io/example-org
components:
  zenoh-router:
    declared_in: declared/pins.yaml
environments:
  - name: zagros
    converger: push-ansible
    sites:
      - name: alpha
        role: founder
        classes:
          core: {}
      - name: beta
        role: joiner
        joins: alpha
        classes:
          core: {}
promotion:
  path:
    - name: zagros
      kind: rung
      environment: zagros
"""


def tree(beta_extra: str = "") -> Path:
    """A throwaway checkout: the scripts and goatbuilder files, a founder alpha and a joiner beta."""
    root = Path(tempfile.mkdtemp())
    shutil.copytree(REPO / "ops/scripts", root / "ops/scripts")
    shutil.copytree(REPO / "ops/goatbuilder", root / "ops/goatbuilder")
    (root / "ops/goatbuilder/goatbuilder.yaml").write_text(CONFIG)
    gv = root / "ops/ansible/group_vars"
    (gv / "alpha_hosts").mkdir(parents=True)
    (gv / "beta_hosts").mkdir(parents=True)
    (gv / "alpha_hosts/vars.yml").write_text("goatnet_founder: true\nparticipates_in_spock: true\n")
    (gv / "beta_hosts/vars.yml").write_text(
        "goatnet_founder: false\njoin_founder_site: alpha\nparticipates_in_spock: true\n"
        "site_dns_zone: beta.example\nmesh_ip_a: \"192.0.2.20\"\n" + beta_extra)
    inv = root / "ops/ansible/inventory"
    inv.mkdir(parents=True)
    (inv / "mgmt-hosts.ini").write_text(
        "[mgmt_hosts:children]\nalpha_hosts\nbeta_hosts\n"
        "[alpha_hosts]\nmgmt-alpha-01 ansible_host=192.0.2.10\n"
        "[beta_hosts]\nmgmt-beta-01 ansible_host=192.0.2.20\n")
    return root


def script_rows(root: Path, site: str):
    """(phase, kind, label, command) for every phase row of the script's --plan."""
    env = {"PATH": os.environ["PATH"], "HOME": tempfile.mkdtemp()}
    r = subprocess.run(["bash", str(root / "ops/scripts/goat-standup.sh"), site, "--plan"],
                       capture_output=True, text=True, env=env, timeout=180)
    assert r.returncode == 0, r.stdout + r.stderr
    rows, lines = [], r.stdout.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("=== Phase ") and line.endswith(" ==="):
            head = line[len("=== Phase "):-len(" ===")]
            n, rest = head.split(" ", 1)
            kind, label = rest[1:].split("] ", 1)
            cmd = lines[i + 1].strip() if i + 1 < len(lines) else ""
            rows.append((int(n), kind, label, cmd))
    return rows


class JoinerSignalFederation(unittest.TestCase):
    def test_a_joiner_is_refused_and_named_join_node(self):
        root = tree()
        try:
            r = subprocess.run(["bash", str(root / "ops/scripts/goat-standup.sh"), "beta", "--plan"],
                               capture_output=True, text=True, timeout=180,
                               env={"PATH": os.environ["PATH"], "HOME": tempfile.mkdtemp()})
            self.assertEqual(r.returncode, 2, r.stdout[-300:] + r.stderr[-300:])
            self.assertIn("GB-611", r.stderr)
            self.assertIn("goatbuilder join-node <env> --site beta --node <first core> --class core", r.stderr)
            self.assertNotIn("=== Phase", r.stdout)
            bin_ = os.environ.get("GOATBUILDER_BIN")
            if bin_:
                out = subprocess.run([bin_, "-C", str(root), "-o", "json", "standup", "zagros", "--site", "beta", "--dry-run"],
                                     capture_output=True, text=True, timeout=180,
                                     env={"PATH": os.environ["PATH"], "HOME": tempfile.mkdtemp(), "GOAT_MESH_PROBE": "0"})
                self.assertNotEqual(out.returncode, 0, out.stdout[-300:])
                doc = json.loads(out.stdout)
                self.assertEqual(doc.get("code"), "GB-611", out.stdout[-500:])
                self.assertIn("goatbuilder join-node zagros --site beta --node <first core> --class core", doc.get("error", ""))
        finally:
            shutil.rmtree(root)

    def test_a_founder_plans_no_federation_row(self):
        root = tree()
        try:
            self.assertFalse([r for r in script_rows(root, "alpha") if "signal federation" in r[2]])
        finally:
            shutil.rmtree(root)


if __name__ == "__main__":
    unittest.main()
