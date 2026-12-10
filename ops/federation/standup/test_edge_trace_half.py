"""Phase 14's edge half on a two-driver peering: edge-trace.sh.

The controller fires every probe (acceptance.sh with FED_ACCEPTANCE_TRACE=deferred)
and writes <work>/acceptance/ids.json. The edge driver, which reaches the edge host and
not the core, runs edge-trace.sh with that file: it reads our edge router's log where
acceptance.sh would (acceptance_surfaces.py, FED_EDGE_LOG_OURS over ssh to the edge
host), keeps only the lines edge_trace_filter.py keeps for those ids and that window,
and writes the file the controller's acceptance.sh decides from (FED_EDGE_TRACE_FILE).
Nothing else of the log leaves the edge. Stand-in ssh and logs; no host is reached.

Run: python3 -m pytest ops/federation/standup/test_edge_trace_half.py
"""
import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SCRIPT = HERE / "edge-trace.sh"
FILTER = HERE / "edge_trace_filter.py"

START = datetime.datetime(2026, 11, 15, 12, 0, 0, tzinfo=datetime.timezone.utc)
RUN_ID = "acc-20261115T120000Z-4242-0a0b0c0d"
ZID = "f" + "1" * 31


def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


WINDOW = {"start": stamp(START), "end": stamp(START + datetime.timedelta(minutes=2))}
# Kept: carries an id, inside the window. Dropped: no id; an id far outside the window;
# another run's id.
KEEP = [
    "%s DEBUG zenoh::acl: denied put demo/x for %s" % (stamp(START + datetime.timedelta(seconds=30)), ZID),
    "%s INFO probe %s" % (stamp(START + datetime.timedelta(seconds=40)), RUN_ID),
]
DROP = [
    "%s INFO some other line with no id" % stamp(START),
    "%s INFO probe %s" % (stamp(START - datetime.timedelta(hours=2)), RUN_ID),
    "%s INFO probe acc-20261101T000000Z-1-deadbeef" % stamp(START),
]
LOG = "\n".join(DROP[:1] + KEEP[:1] + DROP[1:] + KEEP[1:]) + "\n"


class EdgeTraceHalf(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="edge-trace-half-"))
        self.addCleanup(shutil.rmtree, self.d)
        self.ids = self.d / "ids.json"
        self.ids.write_text(json.dumps({"schema": "goatbuilder.acceptance-ids/v1", "ids": [RUN_ID, ZID],
                                        "window": WINDOW}))
        self.log = self.d / "edge.log"
        self.log.write_text(LOG)
        self.out = self.d / "handoff/14/edge.json"
        self.bin = self.d / "bin"
        self.bin.mkdir()
        self.calls = self.d / "ssh-calls"
        # A stand-in ssh: records its arguments and prints the edge's log, to stderr
        # as well as stdout, as `docker logs` gives a router that logs to stderr.
        # It also lists, while the log is being read, what is in the result's directory.
        self.during = self.d / "during"
        ssh = self.bin / "ssh"
        ssh.write_text(textwrap.dedent("""\
            #!/usr/bin/env bash
            printf '%%s\\n' "$*" >> %s
            ls -A %s >> %s
            [ -n "${STUB_SSH_RC:-}" ] && exit "$STUB_SSH_RC"
            head -n 2 %s
            tail -n +3 %s >&2
            """ % (self.calls, self.out.parent, self.during, self.log, self.log)))
        ssh.chmod(0o755)
        self.known = self.d / "known_hosts"
        self.known.write_text("")
        self.repo = self.d / "repo"
        for role in ("goat-zenoh", "goat-zenoh-edge", "goat-peering-spire"):
            r = self.repo / "ops/ansible/roles" / role / "defaults"
            r.mkdir(parents=True)
            shutil.copy(REPO / "ops/ansible/roles" / role / "defaults/main.yml", r / "main.yml")
        inv = self.repo / "ops/ansible/inventory/peering-edges.ini"
        inv.parent.mkdir(parents=True)
        inv.write_text("[xab_edge]\nedge-a ansible_host=192.0.2.10 ansible_user=goat ansible_port=2222\n"
                       "[xab_core]\ncore-a ansible_host=192.0.2.20 ansible_user=goat\n")

    def run_half(self, *extra, env=None, ids=None):
        e = {k: v for k, v in os.environ.items() if not k.startswith("FED_")}
        e["PATH"] = "%s:%s" % (self.bin, e["PATH"])
        e["FED_SSH_KNOWN_HOSTS"] = str(self.known)
        e.update(env or {})
        args = ["bash", str(SCRIPT), "--peering", "xab", "--ids-file", str(ids or self.ids),
                "--out", str(self.out), "--repo", str(self.repo)] + list(extra)
        return subprocess.run(args, capture_output=True, text=True, env=e, timeout=60)

    def verify(self):
        return subprocess.run([sys.executable, str(FILTER), "--verify", str(self.out), "--against", str(self.ids)],
                              capture_output=True, text=True, timeout=60)

    def test_the_filter_takes_its_ids_and_window_from_the_ids_file(self):
        a = subprocess.run([sys.executable, str(FILTER), "--from-ids", str(self.ids)], input=LOG,
                           capture_output=True, text=True, timeout=60)
        b = subprocess.run([sys.executable, str(FILTER), "--ids", "%s,%s" % (RUN_ID, ZID),
                            "--window", "%s/%s" % (WINDOW["start"], WINDOW["end"])], input=LOG,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertEqual(a.stdout, b.stdout)
        self.assertEqual(json.loads(a.stdout)["lines"], KEEP)

    def test_an_ids_file_that_is_not_one_is_refused(self):
        bad = self.d / "bad.json"
        for doc in ({"schema": "other/v1", "ids": [RUN_ID], "window": WINDOW},
                    {"schema": "goatbuilder.acceptance-ids/v1", "ids": ["short"], "window": WINDOW},
                    {"schema": "goatbuilder.acceptance-ids/v1", "ids": [RUN_ID]},
                    {"schema": "goatbuilder.acceptance-ids/v1", "ids": [RUN_ID], "window": WINDOW, "lines": []}):
            bad.write_text(json.dumps(doc))
            p = subprocess.run([sys.executable, str(FILTER), "--from-ids", str(bad)], input=LOG,
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 2, doc)
            self.assertEqual(p.stdout, "", doc)
        p = subprocess.run([sys.executable, str(FILTER), "--from-ids", str(self.ids), "--ids", RUN_ID],
                           input=LOG, capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 2)

    def test_the_edge_log_is_read_on_the_edge_host_and_only_this_runs_lines_leave(self):
        p = self.run_half()
        self.assertEqual(p.returncode, 0, p.stderr)
        calls = self.calls.read_text().splitlines()
        self.assertEqual(len(calls), 1, calls)
        self.assertIn("ssh://goat@192.0.2.10:2222", calls[0])
        self.assertIn("StrictHostKeyChecking=yes", calls[0])
        self.assertIn("UserKnownHostsFile=%s" % self.known, calls[0])
        self.assertTrue(calls[0].endswith("docker logs goat-zenoh-edge-xab"), calls[0])
        doc = json.loads(self.out.read_text())
        self.assertEqual(doc["lines"], KEEP)
        self.assertEqual(self.verify().returncode, 0)
        for line in DROP:
            self.assertNotIn(line, self.out.read_text())

    def test_a_log_command_given_by_hand_runs_where_it_always_has(self):
        p = self.run_half(env={"FED_EDGE_LOG_OURS": "cat '%s'" % self.log})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.calls.exists())
        self.assertEqual(json.loads(self.out.read_text())["lines"], KEEP)

    def test_a_log_that_cannot_be_read_writes_no_file(self):
        # An unread log must never read as an edge that saw nothing.
        self.out.parent.mkdir(parents=True)
        self.out.write_text("stale")
        p = self.run_half(env={"STUB_SSH_RC": "255"})
        self.assertEqual(p.returncode, 2)
        self.assertIn("could not be read", p.stderr)
        self.assertFalse(self.out.exists())

    def test_an_edge_log_that_cannot_be_derived_is_refused_naming_what_to_set(self):
        (self.repo / "ops/ansible/inventory/peering-edges.ini").write_text("[xab_core]\ncore-a\n")
        p = self.run_half()
        self.assertEqual(p.returncode, 2)
        self.assertIn("FED_EDGE_LOG_OURS", p.stderr)
        self.assertFalse(self.out.exists())

    def test_a_bad_ids_file_reads_no_log(self):
        bad = self.d / "bad.json"
        bad.write_text("{}")
        p = self.run_half(ids=bad)
        self.assertEqual(p.returncode, 2)
        self.assertFalse(self.calls.exists())
        self.assertFalse(self.out.exists())

    def test_an_edge_host_whose_key_cannot_be_checked_is_not_read(self):
        p = self.run_half(env={"FED_SSH_KNOWN_HOSTS": ""})
        self.assertEqual(p.returncode, 2)
        self.assertIn("FED_SSH_KNOWN_HOSTS", p.stderr)
        self.assertFalse(self.calls.exists())
        self.assertFalse(self.out.exists())

    def test_a_derived_value_spanning_lines_runs_nothing_and_is_refused(self):
        # A value is shell-quoted as one word; its second line must never run.
        mark = self.d / "MARK"
        gv = self.repo / "ops/ansible/group_vars"
        gv.mkdir(parents=True)
        (gv / "xab_edge.yml").write_text(
            'goat_zenoh_edge_stack: "x\\nEDGE_LOG_VIA=$(touch %s) #"\n' % mark)
        p = self.run_half()
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("spans lines", p.stderr)
        self.assertFalse(mark.exists(), "a line of a derived value ran")
        self.assertFalse(self.calls.exists())
        self.assertFalse(self.out.exists())

    def test_the_log_is_never_written_to_disk(self):
        p = self.run_half()
        self.assertEqual(p.returncode, 0, p.stderr)
        seen = self.during.read_text().split()
        self.assertTrue(all(n.startswith(".edge-trace.") for n in seen), seen)
        self.assertEqual(sorted(os.listdir(self.out.parent)), ["edge.json"])

    def test_only_a_runs_ids_and_a_runs_window_are_taken(self):
        far = stamp(START + datetime.timedelta(hours=13))
        for doc in ({"schema": "goatbuilder.acceptance-ids/v1", "ids": ["INFO-line"], "window": WINDOW},
                    {"schema": "goatbuilder.acceptance-ids/v1", "ids": [ZID], "window": WINDOW},
                    {"schema": "goatbuilder.acceptance-ids/v1", "ids": [RUN_ID, "acc-20261101T000000Z-1-deadbeef"],
                     "window": WINDOW},
                    {"schema": "goatbuilder.acceptance-ids/v1", "ids": [RUN_ID, "F" * 32], "window": WINDOW},
                    {"schema": "goatbuilder.acceptance-ids/v1", "ids": [RUN_ID],
                     "window": {"start": WINDOW["start"], "end": far}}):
            bad = self.d / "bad.json"
            bad.write_text(json.dumps(doc))
            p = subprocess.run([sys.executable, str(FILTER), "--from-ids", str(bad)], input=LOG,
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 2, doc)
            self.assertEqual(p.stdout, "", doc)
            # A returned file is held to the same ids file: one that is not a run's
            # verifies nothing.
            self.out.parent.mkdir(parents=True, exist_ok=True)
            self.out.write_text(json.dumps({"schema": "goatbuilder.phase14-edge/v1", "ids": doc["ids"],
                                            "window": doc["window"], "lines": []}))
            v = subprocess.run([sys.executable, str(FILTER), "--verify", str(self.out), "--against", str(bad)],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual(v.returncode, 2, doc)

    def test_the_arguments_are_required(self):
        p = subprocess.run(["bash", str(SCRIPT), "--peering", "xab"], capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 2)
        self.assertIn("usage", p.stderr)


if __name__ == "__main__":
    unittest.main()
