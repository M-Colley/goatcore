"""goat-obs-textfile.sh publishes goat_container_netns_detached: 1 for a
container started in another container's network namespace that is no longer
in it (the peer was restarted by Docker's restart policy), 0 while it is.

A stand-in docker answers ps and inspect; PROC_ROOT holds the namespace links.
"""

import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops/compose/goat-obs/textfile-cron/goat-obs-textfile.sh"

AGENT = "a" * 64
SERVER = "b" * 64
OTHER = "c" * 64

# id -> (name, network mode, pid)
CONTAINERS = {
    AGENT: ("spire-agent", "container:" + SERVER, 101),
    SERVER: ("spire-server", "mgmt", 202),
    OTHER: ("postgres-a", "mgmt", 303),
}

STUB = r"""#!/usr/bin/env bash
# stand-in docker: ps and inspect over $STUB_TABLE (id name netmode pid per line)
table="$STUB_TABLE"
case "$1" in
  ps)
    if [ "$2" = "-q" ]; then awk '{print substr($1,1,12)}' "$table"; else awk '{print $1, $2}' "$table"; fi ;;
  inspect)
    fmt="$3"; shift 3
    for want in "$@"; do
      while read -r id name mode pid; do
        case "$id" in "$want"*) ;; *) continue ;; esac
        case "$fmt" in
          *NetworkMode*) echo "$id $name $mode $pid" ;;
          *State.Health*) echo "$id $name " ;;
          *State.Pid*) echo "$name $pid" ;;
        esac
      done < "$table"
    done ;;
esac
"""


class NetnsDetached(unittest.TestCase):
    def run_publisher(self, ns, table=CONTAINERS):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            (tmp / "bin").mkdir()
            stub = tmp / "bin" / "docker"
            stub.write_text(STUB)
            stub.chmod(0o755)
            rows = tmp / "table"
            rows.write_text("".join(f"{i} {n} {m} {p}\n" for i, (n, m, p) in table.items()))
            for pid, link in ns.items():
                d = tmp / "proc" / str(pid) / "ns"
                d.mkdir(parents=True)
                (d / "net").symlink_to(link)
            out = tmp / "out"
            out.mkdir()
            env = dict(os.environ, PATH=f"{tmp / 'bin'}:{os.environ['PATH']}",
                       STUB_TABLE=str(rows), PROC_ROOT=str(tmp / "proc"))
            subprocess.run(["bash", str(SCRIPT), str(out)], env=env, check=True)
            return [l for l in (out / "goat_obs_host.prom").read_text().splitlines()
                    if l.startswith("goat_container_netns_detached")]

    def test_same_namespace_is_zero(self):
        lines = self.run_publisher({101: "net:[4026540501]", 202: "net:[4026540501]", 303: "net:[1]"})
        self.assertEqual(lines, [
            'goat_container_netns_detached{cid="aaaaaaaaaaaa",name="spire-agent",peer="spire-server"} 0'])

    def test_peer_in_a_new_namespace_is_one(self):
        lines = self.run_publisher({101: "net:[4026540501]", 202: "net:[4026540596]", 303: "net:[1]"})
        self.assertEqual(lines, [
            'goat_container_netns_detached{cid="aaaaaaaaaaaa",name="spire-agent",peer="spire-server"} 1'])

    def test_peer_not_running_is_left_out(self):
        table = dict(CONTAINERS)
        table[SERVER] = ("spire-server", "mgmt", 0)
        lines = self.run_publisher({101: "net:[4026540501]", 303: "net:[1]"}, table)
        self.assertEqual(lines, [])

    def test_peer_container_gone_is_one(self):
        # `docker compose up -d spire-server` recreates the server under a new
        # id; the agent's network mode still names the removed one.
        table = {k: v for k, v in CONTAINERS.items() if k != SERVER}
        lines = self.run_publisher({101: "net:[4026540501]", 303: "net:[1]"}, table)
        self.assertEqual(lines, [
            'goat_container_netns_detached{cid="aaaaaaaaaaaa",name="spire-agent",peer="bbbbbbbbbbbb"} 1'])

    def test_unreadable_namespace_is_left_out(self):
        lines = self.run_publisher({202: "net:[4026540596]"})
        self.assertEqual(lines, [])

    def test_no_follower_publishes_only_the_header(self):
        table = {k: v for k, v in CONTAINERS.items() if k != AGENT}
        self.assertEqual(self.run_publisher({}, table), [])


if __name__ == "__main__":
    unittest.main()
