"""Every `spire-server` call of the spire role reaches the server on the socket the server listens on.

The server's API socket is the one its configuration (roles/spire/templates/server.conf.j2)
gives in `socket_path`; with none given, the server listens on SPIRE's default and a call
that names no `-socketPath` reaches it. A call naming another socket fails with
"dial unix ...: connect: no such file or directory": the agent-only path a network-jump
machine runs (tasks/agent-only.yml) exports the bundle and mints the join token this way
on the site's CA holder.

Checked: each `spire-server` command in the role's task files names either no
`-socketPath` or the server configuration's own `socket_path`.

Run: python3 -m pytest tests/test_spire_server_calls_use_the_servers_socket.py
"""
from pathlib import Path
import re
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ops/ansible/roles/spire"


def server_socket():
    """The socket_path server.conf.j2 gives its server block, or None for SPIRE's default."""
    m = re.search(r'^\s*socket_path\s*=\s*"([^"]+)"', (ROLE / "templates/server.conf.j2").read_text(), re.M)
    return m.group(1) if m else None


def commands(node):
    """Every command line of a task list (a string, or argv joined), through blocks."""
    if isinstance(node, list):
        for t in node:
            yield from commands(t)
    elif isinstance(node, dict):
        for key in ("block", "rescue", "always"):
            yield from commands(node.get(key))
        for mod in ("ansible.builtin.command", "ansible.builtin.shell", "command", "shell"):
            v = node.get(mod)
            if isinstance(v, dict):
                v = " ".join(v["argv"]) if "argv" in v else v.get("cmd") or v.get("_raw_params")
            if isinstance(v, str):
                yield node.get("name", "?"), v


class ServerCallsUseTheServersSocket(unittest.TestCase):
    def test_every_spire_server_call_names_the_servers_own_socket_or_none(self):
        want = server_socket()
        calls = []
        for f in sorted((ROLE / "tasks").glob("*.yml")):
            for name, cmd in commands(yaml.safe_load(f.read_text())):
                if "spire-server " not in cmd:
                    continue
                named = re.findall(r"-socketPath\s+(\S+)", cmd)
                calls.append(f.name)
                for sock in named:
                    self.assertEqual(sock, want, f"{f.name}: '{name}' names -socketPath {sock}; the server listens on "
                                     f"{want or 'its default (server.conf.j2 gives no socket_path)'}")
        self.assertIn("agent-only.yml", calls, "the agent-only path's server calls are checked")
        self.assertIn("main.yml", calls)


if __name__ == "__main__":
    unittest.main()
