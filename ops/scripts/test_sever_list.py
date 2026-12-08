"""Tests for ops/scripts/sever-list.py (ADR 1205 D11)."""
import datetime as dt
import importlib.util
import io
import json
import os
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("sever_list", HERE / "sever-list.py")
sl = importlib.util.module_from_spec(spec)
sys.modules["sever_list"] = sl
spec.loader.exec_module(sl)

SINCE = dt.datetime(2026, 12, 8, 10, 0, tzinfo=dt.timezone.utc)

NETBIRD_OUT = (
    "row\tnetbird\tpublic.peers\t{\"id\" : \"p1\"}\t2026-12-08 10:05:00+00\n"
    "row\tnetbird\tpublic.peers\t{\"id\" : \"p2\"}\t2026-12-08 10:06:00+00\n"
    "row\tnetbird\tpublic.events\t{\"ctid\" : \"(0,3)\"}\t2026-12-08 10:07:00+00\n"
    "unknown\tnetbird\tpublic.users\t4\n"
    "done\tnetbird\t12\n"
)
KRATOS_NONODE = "nonode\tkratos\tsite_b\ndone\tkratos\t5\n"

# The fake play: writes the facts named by SEVER_LIST_FAKE_FACTS to the
# sever_list_out the wrapper passed, as sever-list.yml would. With no facts
# file it writes nothing and fails, as a play that stopped early.
FAKE_PLAY = textwrap.dedent("""\
    import json, os, shutil, sys
    assert sys.argv[1] == "sever-list.yml" and sys.argv[2] == "-e", sys.argv
    extra = json.loads(sys.argv[3])
    with open(os.environ["SEVER_LIST_FAKE_ARGS"], "w") as f:
        json.dump(extra, f)
    src = os.environ.get("SEVER_LIST_FAKE_FACTS")
    if not src:
        print("fatal: the play stopped", file=sys.stderr)
        sys.exit(2)
    shutil.copy(src, extra["sever_list_out"])
    """)


def facts(**dbs):
    return {"hub-core-a": {"databases": dbs, "unreachable": False, "msg": ""}}


def db(stdout, rc=0, stderr=""):
    return {"rc": rc, "stdout": stdout, "stderr": stderr}


class ParseSince(unittest.TestCase):
    def test_an_offset_time_is_read(self):
        self.assertEqual(sl.parse_since("2026-12-08T10:00:00+00:00"), SINCE)

    def test_z_is_utc(self):
        self.assertEqual(sl.parse_since("2026-12-08T10:00:00Z"), SINCE)

    def test_a_time_without_an_offset_is_refused(self):
        with self.assertRaisesRegex(ValueError, "no offset"):
            sl.parse_since("2026-12-08T10:00:00")

    def test_text_that_is_not_a_time_is_refused(self):
        with self.assertRaisesRegex(ValueError, "not an ISO 8601 time"):
            sl.parse_since("yesterday")


class ParseDb(unittest.TestCase):
    def test_rows_unknown_and_done_are_read(self):
        d = sl.parse_db("netbird", 0, NETBIRD_OUT, "")
        self.assertTrue(d.read)
        self.assertEqual(d.tables, 12)
        self.assertEqual([r["key"] for r in d.rows], [{"id": "p1"}, {"id": "p2"}, {"ctid": "(0,3)"}])
        self.assertEqual(d.rows[0], {"table": "public.peers", "key": {"id": "p1"}, "committed_at": "2026-12-08 10:05:00+00"})
        self.assertEqual(d.unknown, {"public.users": 4})
        self.assertFalse(d.nonode)

    def test_no_node_here_is_read_whole(self):
        d = sl.parse_db("kratos", 0, KRATOS_NONODE, "")
        self.assertTrue(d.read)
        self.assertTrue(d.nonode)
        self.assertEqual(d.rows, [])

    def test_output_without_its_done_line_is_not_read(self):
        d = sl.parse_db("netbird", 0, NETBIRD_OUT.replace("done\tnetbird\t12\n", ""), "")
        self.assertFalse(d.read)
        self.assertEqual(d.error, "the read stopped before its last line")

    def test_a_failed_psql_is_not_read_even_with_a_done_line(self):
        d = sl.parse_db("netbird", 3, NETBIRD_OUT, "ERROR:  permission denied for table peers\n")
        self.assertFalse(d.read)
        self.assertIn("permission denied", d.error)

    def test_a_failed_psql_with_no_stderr_names_its_exit(self):
        d = sl.parse_db("netbird", 2, "", "")
        self.assertEqual(d.error, "psql exited 2")

    def test_a_key_that_is_not_json_is_kept_as_text(self):
        d = sl.parse_db("netbird", 0, "row\tnetbird\tpublic.t\tnot-json\t2026-12-08 10:05:00+00\ndone\tnetbird\t1\n", "")
        self.assertEqual(d.rows[0]["key"], "not-json")

    def test_malformed_lines_are_not_taken_for_findings(self):
        d = sl.parse_db("netbird", 0, "row\tnetbird\tpublic.t\nunknown\tnetbird\tpublic.t\tmany\ndone\tnetbird\t1\n", "")
        self.assertEqual((d.rows, d.unknown), ([], {}))


class Evaluate(unittest.TestCase):
    def test_one_reachable_host_is_read(self):
        host, dbs, problem = sl.evaluate(facts(netbird=db(NETBIRD_OUT), kratos=db(KRATOS_NONODE)))
        self.assertIsNone(problem)
        self.assertEqual(host, "hub-core-a")
        self.assertEqual(sorted(dbs), ["kratos", "netbird"])

    def test_two_primaries_stop_the_run(self):
        f = facts(netbird=db(NETBIRD_OUT))
        f["hub-core-b"] = f["hub-core-a"]
        _, _, problem = sl.evaluate(f)
        self.assertIn("2 primary hosts (hub-core-a, hub-core-b)", problem)

    def test_no_primary_stops_the_run(self):
        _, _, problem = sl.evaluate({})
        self.assertIn("0 primary hosts (none)", problem)

    def test_an_unreachable_hub_stops_the_run(self):
        _, _, problem = sl.evaluate({"hub-core-a": {"databases": {}, "unreachable": True, "msg": "ssh timed out"}})
        self.assertEqual(problem, "hub-core-a did not answer: ssh timed out")

    def test_a_hub_that_read_no_database_stops_the_run(self):
        _, _, problem = sl.evaluate(facts())
        self.assertEqual(problem, "hub-core-a read no database")


class Report(unittest.TestCase):
    def test_each_database_says_what_it_found(self):
        dbs = {"netbird": sl.parse_db("netbird", 0, NETBIRD_OUT, ""),
               "kratos": sl.parse_db("kratos", 0, KRATOS_NONODE, ""),
               "hydra": sl.parse_db("hydra", 1, "", "could not connect")}
        self.assertEqual(sl.report("site_b", SINCE, dbs), [
            "hydra: NOT READ (could not connect)",
            "kratos: no Spock node of site_b here (5 tables)",
            "netbird: 3 row(s) committed by site_b since 2026-12-08T10:00:00+00:00 in 12 tables: public.events 1, public.peers 2",
            "netbird: public.users: 4 row(s) whose commit origin can no longer be read (not listed)",
        ])

    def test_the_record_keeps_every_database(self):
        dbs = {"netbird": sl.parse_db("netbird", 0, NETBIRD_OUT, "")}
        r = sl.record("site_b", SINCE, "hub-core-a", dbs, SINCE)
        self.assertEqual(r["node"], "site_b")
        self.assertEqual(r["databases"]["netbird"]["origin_unknown"], {"public.users": 4})
        self.assertEqual(len(r["databases"]["netbird"]["rows"]), 3)
        self.assertTrue(r["databases"]["netbird"]["severed_node_here"])


class Main(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp))
        (self.tmp / "ops/ansible").mkdir(parents=True)
        fake = self.tmp / "fake_play.py"
        fake.write_text(FAKE_PLAY)
        self.play = f"{sys.executable} -I {fake}"
        self.args_file = self.tmp / "args.json"
        self.out = self.tmp / "record.json"
        self.env = {"SEVER_LIST_FAKE_ARGS": str(self.args_file)}

    def run_main(self, facts_obj=None, extra=()):
        env = dict(self.env)
        if facts_obj is not None:
            src = self.tmp / "facts.json"
            src.write_text(json.dumps(facts_obj))
            env["SEVER_LIST_FAKE_FACTS"] = str(src)
        argv = ["--hub-group", "hub_hosts", "--node", "site_b", "--since", "2026-12-08T10:00:00Z",
                "--out", str(self.out), "--play", self.play, "--repo", str(self.tmp), *extra]
        out, err = io.StringIO(), io.StringIO()
        old = dict(os.environ)
        os.environ.update(env)
        try:
            with redirect_stdout(out), redirect_stderr(err):
                rc = sl.main(argv)
        finally:
            os.environ.clear()
            os.environ.update(old)
        return rc, out.getvalue(), err.getvalue()

    def test_a_whole_read_writes_the_record_and_passes(self):
        rc, out, err = self.run_main(facts(netbird=db(NETBIRD_OUT), kratos=db(KRATOS_NONODE)), ["--dbs", "netbird,kratos"])
        self.assertEqual(rc, 0, err)
        rec = json.loads(self.out.read_text())
        self.assertEqual(rec["hub_host"], "hub-core-a")
        self.assertEqual(rec["since"], "2026-12-08T10:00:00+00:00")
        self.assertEqual(oct(self.out.stat().st_mode & 0o777), "0o600")
        self.assertFalse(self.out.with_name("record.json.raw.json").exists())
        self.assertIn("netbird: 3 row(s) committed by site_b", out)
        args = json.loads(self.args_file.read_text())
        self.assertEqual(args, {"sever_list_group": "hub_hosts", "sever_list_node": "site_b",
                                "sever_list_since": "2026-12-08T10:00:00+00:00",
                                "sever_list_out": str(self.out.with_name("record.json.raw.json")),
                                "sever_list_dbs": ["netbird", "kratos"]})

    def test_without_dbs_the_play_chooses_them(self):
        self.run_main(facts(netbird=db(NETBIRD_OUT)))
        self.assertNotIn("sever_list_dbs", json.loads(self.args_file.read_text()))

    def test_a_database_not_read_writes_the_record_and_fails(self):
        rc, out, _ = self.run_main(facts(netbird=db(NETBIRD_OUT), hydra=db("", rc=2, stderr="FATAL: no such database")))
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(self.out.read_text())["databases"]["hydra"]["read"])
        self.assertIn("hydra: NOT READ (FATAL: no such database)", out)

    def test_a_play_that_wrote_nothing_fails_without_a_record(self):
        rc, _, err = self.run_main(None)
        self.assertEqual(rc, 1)
        self.assertIn("the play wrote nothing: fatal: the play stopped", err)
        self.assertFalse(self.out.exists())

    def test_an_unreachable_hub_fails_without_a_record(self):
        rc, _, err = self.run_main({"hub-core-a": {"databases": {}, "unreachable": True, "msg": "timeout"}})
        self.assertEqual(rc, 1)
        self.assertIn("hub-core-a did not answer", err)
        self.assertFalse(self.out.exists())

    def test_a_stale_raw_file_is_not_taken_for_this_run(self):
        self.out.with_name("record.json.raw.json").write_text(json.dumps(facts(netbird=db(NETBIRD_OUT))))
        rc, _, err = self.run_main(None)
        self.assertEqual(rc, 1)
        self.assertIn("the play wrote nothing", err)

    def test_a_node_no_database_knows_fails_without_a_record(self):
        rc, out, err = self.run_main(facts(netbird=db("nonode\tnetbird\tsite_b\ndone\tnetbird\t12\n"), kratos=db(KRATOS_NONODE)))
        self.assertEqual(rc, 1)
        self.assertIn("no database on hub-core-a has a Spock node named site_b (kratos, netbird)", err)
        self.assertEqual(out, "")
        self.assertFalse(self.out.exists())
        self.assertFalse(self.out.with_name("record.json.raw.json").exists())

    def test_an_old_record_with_a_wider_mode_is_replaced_owner_only(self):
        self.out.write_text("old")
        self.out.chmod(0o644)
        rc, _, err = self.run_main(facts(netbird=db(NETBIRD_OUT)))
        self.assertEqual(rc, 0, err)
        self.assertEqual(oct(self.out.stat().st_mode & 0o777), "0o600")
        self.assertEqual(json.loads(self.out.read_text())["node"], "site_b")

    def test_a_line_not_understood_leaves_the_database_not_read(self):
        d = sl.parse_db("netbird", 0, NETBIRD_OUT.replace("done\t", "row\tnetbird\tpublic.peers\t{}\n" + "done\t"), "")
        self.assertFalse(d.read)
        self.assertIn("1 line(s) not understood", d.error)
        self.assertIn("public.peers", d.error)

    def test_blank_lines_are_not_malformed(self):
        d = sl.parse_db("netbird", 0, "\n" + NETBIRD_OUT + "\n", "")
        self.assertTrue(d.read, d.error)

    def test_evaluate_stopping_the_run_removes_the_raw_file(self):
        rc, _, err = self.run_main({"a": {"databases": {}}, "b": {"databases": {}}})
        self.assertEqual(rc, 1)
        self.assertIn("primary hosts", err)
        self.assertFalse(self.out.with_name("record.json.raw.json").exists())
        self.assertFalse(self.out.exists())

    def test_a_node_name_that_is_not_spocks_is_refused(self):
        rc, _, err = self.run_main(None, ["--node", "site-b; drop"])
        self.assertEqual(rc, 2)
        self.assertIn("is not a Spock node name", err)
        self.assertFalse(self.args_file.exists())

    def test_a_since_without_an_offset_is_refused(self):
        rc, _, err = self.run_main(None, ["--since", "2026-12-08T10:00:00"])
        self.assertEqual(rc, 2)
        self.assertIn("has no offset", err)


if __name__ == "__main__":
    unittest.main()
