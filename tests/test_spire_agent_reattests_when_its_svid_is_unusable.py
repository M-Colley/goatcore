"""A run of the spire role gives an agent a new join token when the SVID it stored can no longer be used.

The pinned SPIRE agent (1.11) keeps its SVID in `agent-data.json` and uses it
while it has not expired, never attesting again while it holds one. A join
token is single-use. So an agent whose stored SVID the server no longer
accepts recovers only if the play mints a new token, and, where the stored
SVID has not expired, moves that file aside so the agent attests with it.
That is the case for an agent:

- off for longer than its SVID's lifetime (spire_agent_svid_ttl): expired;
- evicted on the server, or one whose server's datastore was re-created: the
  server does not know the agent the SVID names (`agent show` NotFound);
- that removed its own SVID after the server refused it: no SVID in the file.

The play mints no token for a node whose agent the server has banned.

Checked here: what `files/spire-agent-svid-state.py` reads from agent-data.json
(absent, unreadable, no SVID, expired, valid), and that both places that mint
a token (tasks/main.yml for the server's own agent, tasks/agent-only.yml for an
agent-only node) decide by `tasks/agent-svid.yml`, not by the file's presence.

Run: python3 -m pytest tests/test_spire_agent_reattests_when_its_svid_is_unusable.py
"""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/spire"
SCRIPT = ROLE / "files/spire-agent-svid-state.py"
CHECK = "agent-svid.yml"

# Self-signed EC certificates shaped like an agent SVID (a SPIFFE ID in the URI SAN),
# each base64-encoded PEM, as SPIRE 1.11 writes `svid` and `bundle` in agent-data.json.
EXPIRED = (
    "LS0tLS1CRUdJTiBDRVJUSUZJQ0FURS0tLS0tCk1JSUIyVENDQVlDZ0F3SUJBZ0lVTk9sNHh3ZDNramlnajI5UEZGaXd5YXl3MHlvd0NnWUlLb1pJ"
    "emowRUF3SXcKSFRFTE1Ba0dBMVVFQmhNQ1ZWTXhEakFNQmdOVkJBb01CVk5RU1ZKRk1CNFhEVEl3TURFd01UQXdNREF3TUZvWApEVEl3TURFd01q"
    "QXdNREF3TUZvd0hURUxNQWtHQTFVRUJoTUNWVk14RGpBTUJnTlZCQW9NQlZOUVNWSkZNRmt3CkV3WUhLb1pJemowQ0FRWUlLb1pJemowREFRY0RR"
    "Z0FFaldJcktSLzQvU3BWYWpLL0haNEsrL2hvanJhRFo2VWEKUjhIdWtqR0V3TUN0dDYyTjhybjAxSjZPSzVyT2hpb0ZxYi9pbEpkelFwbVFaU0FH"
    "Qm0zRFpLT0JuVENCbWpBZApCZ05WSFE0RUZnUVVrdVpnMUlRbjhOVktQWEZ5TXNFZWxSVWZ6S0F3SHdZRFZSMGpCQmd3Rm9BVWt1WmcxSVFuCjhO"
    "VktQWEZ5TXNFZWxSVWZ6S0F3RHdZRFZSMFRBUUgvQkFVd0F3RUIvekJIQmdOVkhSRUVRREEraGp4emNHbG0KWm1VNkx5OTZZV2R5YjNNdWRHVnpk"
    "Qzl6Y0dseVpTOWhaMlZ1ZEM5cWIybHVYM1J2YTJWdUx6QmlOMlUxWXpKaApMV1Y0Y0dseVpXUXdDZ1lJS29aSXpqMEVBd0lEUndBd1JBSWdmQXhG"
    "VWNyZ0VyNHhnM1FpRENxa0FZbEhyVUovCldFS25wTW80QXJmZndNSUNJRmFrNnVKb3JObUs4K0JxYlhPa3Jzejl6RFl4Y2RoSThHdHJRWXhibm1a"
    "MwotLS0tLUVORCBDRVJUSUZJQ0FURS0tLS0tCg=="
)
VALID = (  # valid until 2125
    "LS0tLS1CRUdJTiBDRVJUSUZJQ0FURS0tLS0tCk1JSUIyakNDQVlDZ0F3SUJBZ0lVS3FmRTkvTUxjbnpOM0tBMjdxTXJuT1JiSVFNd0NnWUlLb1pJ"
    "emowRUF3SXcKSFRFTE1Ba0dBMVVFQmhNQ1ZWTXhEakFNQmdOVkJBb01CVk5RU1ZKRk1DQVhEVEkyTURFd01UQXdNREF3TUZvWQpEekl4TWpVd01U"
    "QXhNREF3TURBd1dqQWRNUXN3Q1FZRFZRUUdFd0pWVXpFT01Bd0dBMVVFQ2d3RlUxQkpVa1V3CldUQVRCZ2NxaGtqT1BRSUJCZ2dxaGtqT1BRTUJC"
    "d05DQUFUdTV0bDI0NGFOcDFBM3phTWFBSXlXdHZxU1ZQYmcKUENXUk5sTmFhNTl0Q2F4Zm45RHRzaDBFL1RIdlRBZFhzNGk2OWJUcEdpZW90aUh4"
    "dVkvSjhxYVBvNEdiTUlHWQpNQjBHQTFVZERnUVdCQlEzMUNwNzE5NTkrTVlHN0NublMyQ0tRTkZFbmpBZkJnTlZIU01FR0RBV2dCUTMxQ3A3CjE5"
    "NTkrTVlHN0NublMyQ0tRTkZFbmpBUEJnTlZIUk1CQWY4RUJUQURBUUgvTUVVR0ExVWRFUVErTUR5R09uTncKYVdabVpUb3ZMM3BoWjNKdmN5NTBa"
    "WE4wTDNOd2FYSmxMMkZuWlc1MEwycHZhVzVmZEc5clpXNHZNR0kzWlRWagpNbUV0ZG1Gc2FXUXdDZ1lJS29aSXpqMEVBd0lEU0FBd1JRSWdIc0Q4"
    "d0t4cTVHNW1DQlErektzMzdiVHFYeUdzCnBxUUJXMGRTQ0EzN3FPWUNJUUNEU1pYOEgrdEIxbHJhYTRlanhiQmF2NGMvZ1pDa1RCeTRPb28wMi9S"
    "QlJnPT0KLS0tLS1FTkQgQ0VSVElGSUNBVEUtLS0tLQo="
)


def tasks(node):
    """(task, the block it is in or None) for every task in a task list."""
    if isinstance(node, list):
        for t in node:
            yield from tasks(t)
    elif isinstance(node, dict):
        if any(k in node for k in ("block", "rescue", "always")):
            for key in ("block", "rescue", "always"):
                for t, _ in tasks(node.get(key)):
                    yield t, node
        else:
            yield node, None


def command_text(task):
    """A command task's command line: its cmd string, or its argv joined."""
    c = task.get("ansible.builtin.command") or {}
    if not isinstance(c, dict):
        return str(c)
    return " ".join(c["argv"]) if "argv" in c else c.get("cmd", "")


def load(name):
    return yaml.safe_load((ROLE / "tasks" / name).read_text())


def whens(task, block):
    out = []
    for n in (task, block or {}):
        w = n.get("when")
        out += w if isinstance(w, list) else ([w] if w is not None else [])
    return [str(w) for w in out]


class SvidState(unittest.TestCase):
    def state(self, content):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "agent-data.json"
            if content is not None:
                p.write_text(content)
            r = subprocess.run([sys.executable, str(SCRIPT), str(p)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_no_file_is_absent(self):
        self.assertEqual(self.state(None)["state"], "absent")

    def test_a_file_that_is_not_json_is_unreadable(self):
        self.assertEqual(self.state("{not json")["state"], "unreadable")

    def test_a_file_without_an_svid_has_none(self):
        self.assertEqual(self.state(json.dumps({"svid": None, "bundle": [VALID], "reattestable": False}))["state"], "no-svid")

    def test_an_expired_svid_is_expired(self):
        s = self.state(json.dumps({"svid": [EXPIRED], "bundle": [EXPIRED], "reattestable": False}))
        self.assertEqual(s["state"], "expired")
        self.assertEqual(s["spiffe_id"], "spiffe://zagros.test/spire/agent/join_token/0b7e5c2a-expired")

    def test_a_valid_svid_names_its_agent(self):
        s = self.state(json.dumps({"svid": [VALID], "bundle": [VALID], "reattestable": False}))
        self.assertEqual(s["state"], "valid")
        self.assertEqual(s["spiffe_id"], "spiffe://zagros.test/spire/agent/join_token/0b7e5c2a-valid")


class BothPathsDecideByTheCheck(unittest.TestCase):
    def test_each_token_mint_follows_the_check_and_needs_an_unusable_svid(self):
        for f in ("main.yml", "agent-only.yml"):
            seen_check, mints = False, 0
            for t, block in tasks(load(f)):
                inc = t.get("ansible.builtin.include_tasks") or t.get("ansible.builtin.import_tasks")
                if inc == CHECK:
                    seen_check = True
                cmd = command_text(t)
                if "token generate" in cmd:
                    mints += 1
                    self.assertTrue(seen_check, f"{f}: '{t.get('name')}' mints a token before {CHECK} runs")
                    self.assertIn("not spire_agent_svid_usable", whens(t, block), f"{f}: '{t.get('name')}'")
            self.assertEqual(mints, 1, f)

    def test_no_task_judges_the_agent_by_the_files_presence(self):
        for f in sorted((ROLE / "tasks").glob("*.yml")):
            for t, _ in tasks(yaml.safe_load(f.read_text())):
                st = t.get("ansible.builtin.stat") or t.get("stat")
                if isinstance(st, dict):
                    self.assertNotIn("/agent/", str(st.get("path")), f"{f.name}: '{t.get('name')}'")

    def test_the_check_moves_an_unusable_svid_aside_only_after_stopping_the_agent(self):
        stop = move = None
        for i, (t, block) in enumerate(tasks(load(CHECK))):
            cmd = command_text(t)
            if "docker stop spire-agent" in cmd:
                stop = i
            if cmd.startswith("mv ") and "agent-data.json" in cmd:
                move = i
                self.assertIn("not spire_agent_svid_usable", whens(t, block))
        self.assertIsNotNone(move, "no task moves agent-data.json aside")
        self.assertIsNotNone(stop, "no task stops the agent")
        self.assertLess(stop, move)

    def test_the_check_refuses_a_banned_node(self):
        fails = [t for t, _ in tasks(load(CHECK)) if "ansible.builtin.fail" in t]
        self.assertTrue(any("banned" in str(t["ansible.builtin.fail"].get("msg", "")) for t in fails), fails)

    def test_an_agent_only_node_waits_for_a_valid_svid(self):
        waits = [t for t, _ in tasks(load("agent-only.yml"))
                 if "spire-agent-svid-state.py" in str(t.get("ansible.builtin.script", "")) and "until" in t]
        self.assertEqual(len(waits), 1, waits)
        self.assertIn("valid", str(waits[0]["until"]))


if __name__ == "__main__":
    unittest.main()
