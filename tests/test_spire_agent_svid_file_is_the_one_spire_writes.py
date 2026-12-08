"""The spire role tells that an agent holds an SVID by a file the pinned SPIRE agent writes.

The agent keeps what it has attested in its data dir: SPIRE 1.11 (the version
ops/pins/fleet-pins.yaml pins as spire-agent) writes `agent-data.json` and
`keys.json` there, and no `agent_svid.der`. A check of `agent_svid.der` never
finds it, so the agent-only path's wait for the SVID (tasks/agent-only.yml)
fails on an agent that did attest, and the "already holds an SVID" checks
(tasks/agent-only.yml, tasks/main.yml) mint a new join token on every run.

Checked: every read of the agent's data dir (a stat, or the role's
`spire-agent-svid-state.py`, which the check before a token and the agent-only
wait for an SVID run) names `agent-data.json`, and the pinned agent is SPIRE
1.11 or later.

Run: python3 -m pytest tests/test_spire_agent_svid_file_is_the_one_spire_writes.py
"""
from pathlib import Path
import re
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/spire"
AGENT_DIR = "{{ spire_data_dir }}/agent/"


def stats(node):
    if isinstance(node, list):
        for t in node:
            yield from stats(t)
    elif isinstance(node, dict):
        for key in ("block", "rescue", "always"):
            yield from stats(node.get(key))
        for mod in ("ansible.builtin.stat", "stat"):
            v = node.get(mod)
            if isinstance(v, dict) and isinstance(v.get("path"), str):
                yield node.get("name", "?"), v["path"]
        v = node.get("ansible.builtin.script")
        v = v.get("cmd") if isinstance(v, dict) else v
        if isinstance(v, str) and v.startswith("spire-agent-svid-state.py "):
            arg = v.split(" ", 1)[1].strip()
            # A quoted path, {{ (spire_data_dir ~ '/x') | quote }}, reads as {{ spire_data_dir }}/x.
            m = re.fullmatch(r"\{\{ \((\w+) ~ '([^']*)'\) \| quote \}\}", arg)
            yield node.get("name", "?"), "{{ %s }}%s" % m.groups() if m else arg


class AgentSvidFile(unittest.TestCase):
    def test_the_pinned_agent_is_spire_1_11_or_later(self):
        row = yaml.safe_load((ROOT / "ops/pins/fleet-pins.yaml").read_text())["components"]["spire-agent"]
        m = re.search(r"spire-agent:(\d+)\.(\d+)\.", row["fleet"])
        if "/goat-spire-agent-fips:" in row["fleet"]:
            # The FIPS build's tag is a commit, not a version: its SPIRE release is the Dockerfile's SPIRE_TAG.
            m = re.search(r"^ARG SPIRE_TAG=v(\d+)\.(\d+)\.", (ROOT / "ops/spire-fips/Dockerfile").read_text(), re.M)
        self.assertIsNotNone(m, row["fleet"])
        self.assertGreaterEqual((int(m.group(1)), int(m.group(2))), (1, 11), row["fleet"])

    def test_every_check_of_the_agents_data_dir_reads_agent_data_json(self):
        seen = []
        for f in sorted((ROLE / "tasks").glob("*.yml")):
            for name, path in stats(yaml.safe_load(f.read_text())):
                if path.startswith(AGENT_DIR):
                    seen.append(f"{f.name}: {name}")
                    self.assertEqual(path, AGENT_DIR + "agent-data.json", f"{f.name}: '{name}' reads {path}")
        self.assertEqual(len(seen), 2, seen)  # agent-svid.yml's check and agent-only.yml's wait


if __name__ == "__main__":
    unittest.main()
