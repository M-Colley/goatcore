#!/usr/bin/env python3
"""ops/e2e/sever-drill.py, the sever drill (ADR 1205 D4, D12): its sever half (run) and
the restore with no rebuild (restore).

A stand-in ssh plays the hub and the site from a state file: it answers the
drill's SQL the way the two Postgres containers would, carries a marker the site
writes to the hub only while the hub is not severed (or always, in the case where
the sever does not hold), and a stand-in sever-list.py lists what reached the
hub from the site since --since. A restore_site the drill writes at the hub
plays the hub's applier: it re-creates the hub's subscriptions from the site
(enabled, replicating unless a case says otherwise) and, only in the case that
replays, carries what the site wrote while severed. Each case checks the
drill's exit code and the step its record says stopped it."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DRILL = ROOT / "ops/e2e/sever-drill.py"
HUB, SITE = "ops@192.0.2.10", "ops@192.0.2.20"
PGOPTIONS = ("PGOPTIONS=-c search_path=pg_catalog,pg_temp -c restrict_nonsystem_relation_kind=view,foreign-table "
             "-c standard_conforming_strings=on -c role=none")

FAKE_SSH = textwrap.dedent(r'''
    import json, os, sys, uuid
    path = os.environ["FAKE_STATE"]
    st = json.load(open(path))
    host, sql = sys.argv[1], sys.stdin.read()
    db = sys.argv[2].rsplit(" -d ", 1)[1]
    st["calls"].append([host, sys.argv[2]])
    def save():
        json.dump(st, open(path, "w"))
    def tick():
        st["clock"] += 1
        return f"2026-12-08T10:00:{st['clock']:02d}.000000+00:00"
    if st["flags"].get("lost") == host:
        save(); sys.exit(255)
    if "goat_hub_authorized" in sql:
        print("t" if st["authorized"] else "f")
    elif "FROM pg_catalog.pg_database" in sql:
        print("\n".join(["app", "netbird", "postgres"] + sorted(st["other_subs"])))
    elif "FROM pg_catalog.pg_extension" in sql:
        print(1 if db == "netbird" or db in st["other_subs"] else 0)
    elif "spock.local_node" in sql:
        print(st["nodes"][host])
    elif "spock.subscription" in sql:
        for name, on, status in (st["subs"] if db == "netbird" else st["other_subs"].get(db, [])):
            print(f"{name}|{'t' if on else 'f'}|{status}")
    elif "INSERT INTO public.goat_hub_directives" in sql and "'sever_site'" in sql:
        i, at = str(uuid.uuid4()), tick()
        st["hub_rows"].append(i)
        mode = st["flags"].get("applier", "applied")
        if mode == "applied":
            st["applied"][i] = ["applied", "sever_site beta: 1 subscription(s) disabled"]
            st["severed"] = True
            st["authorized"] = False
            if not st["flags"].get("keep_enabled"):
                st["subs"] = [[n, False, "disabled"] for n, _, _ in st["subs"]]
                st["other_subs"] = {d: [[n, False, "disabled"] for n, _, _ in v] for d, v in st["other_subs"].items()}
        elif mode == "failed":
            st["applied"][i] = ["failed", "sub_disable refused"]
        print(f"{i}|{at}")
    elif "INSERT INTO public.goat_hub_directives" in sql and "'restore_site'" in sql and host == st["hub_host"]:
        i, at = str(uuid.uuid4()), tick()
        st["hub_rows"].append(i)
        mode = st["flags"].get("restore_applier", "applied")
        if mode == "applied":
            st["applied"][i] = ["applied", "restore_site beta: 1 subscription(s) re-created, 0 already enabled"]
            st["severed"], st["authorized"] = False, True
            st["subs"] = [[n, True, st["flags"].get("restored_status", "replicating")] for n, _, _ in st["subs"]]
            lag = st["flags"].get("restored_db", {})
            st["other_subs"] = {d: [[n, lag.get(d, "replicating") != "disabled", lag.get(d, "replicating")] for n, _, _ in v]
                                for d, v in st["other_subs"].items()}
            if st["flags"].get("replay"):
                st["hub_rows"] += [r for r, _ in st["site_rows"] if r not in st["hub_rows"]]
        elif mode == "failed":
            st["applied"][i] = ["failed", "beta: re-creating sub_beta_alpha failed after 0 re-created"]
        print(f"{i}|{at}")
    elif "INSERT INTO public.goat_hub_directives" in sql and "'restore_site'" in sql:
        i, at = str(uuid.uuid4()), tick()
        st["site_rows"].append([i, at])
        if (not st["severed"] and not st["flags"].get("site_cut_off")) or st["flags"].get("leak"):
            st["hub_rows"].append(i)
            st["hub_from_site"].append([i, at])
        print(f"{i}|{at}")
    elif "count(*) FROM public.goat_hub_directives" in sql:
        i = sql.split("id = '")[1].split("'")[0]
        print(1 if i in st["hub_rows"] else 0)
    elif "FROM public.goat_hub_directive_applied" in sql:
        i = sql.split("id = '")[1].split("'")[0]
        if i in st["applied"]:
            print(st["applied"][i][0] if sql.startswith("SELECT verdict FROM") else "|".join(st["applied"][i]))
    else:
        print("unexpected SQL: " + sql, file=sys.stderr); save(); sys.exit(3)
    save()
''')

FAKE_SEVER_LIST = textwrap.dedent(r'''
    import argparse, json, os, sys
    ap = argparse.ArgumentParser()
    for f in ("--hub-group", "--node", "--since", "--out", "--play"):
        ap.add_argument(f, required=True)
    a = ap.parse_args()
    st = json.load(open(os.environ["FAKE_STATE"]))
    st["sever_list_args"] = vars(a)
    json.dump(st, open(os.environ["FAKE_STATE"], "w"))
    if st["flags"].get("sever_list_rc"):
        print("sever-list: netbird: NOT READ (psql exited 2)"); sys.exit(st["flags"]["sever_list_rc"])
    rows = [{"table": "goat_hub_directives", "key": {"id": i}, "committed_at": at}
            for i, at in st["hub_from_site"] if at >= a.since and not st["flags"].get("list_nothing")]
    json.dump({"node": a.node, "since": a.since, "databases": {"netbird": {"read": True, "rows": rows}}}, open(a.out, "w"))
''')


def drill_file(**over):
    doc = {"ssh": None, "timeout_s": 4, "hold_s": 1, "ssh_timeout_s": 10,
           "hub": {"host": HUB, "node": "alpha", "container": "postgres-a"},
           "site": {"host": SITE, "node": "beta", "container": "postgres-a"},
           "sever_list": {"hub_group": "alpha_hosts", "play": "ansible-preflight.sh -i inventory/zagros.ini"}}
    doc.update(over)
    return doc


class Case:
    def __init__(self, d, flags=None, subs=None, nodes=None, other_subs=None):
        self.d = Path(d)
        (self.d / "ssh.py").write_text(FAKE_SSH)
        (self.d / "sever-list.py").write_text(FAKE_SEVER_LIST)
        self.state = self.d / "state.json"
        self.state.write_text(json.dumps({
            "nodes": nodes or {HUB: "alpha", SITE: "beta"},
            "subs": [["sub_beta_alpha", True, "replicating"]] if subs is None else subs,
            "hub_rows": [], "site_rows": [], "hub_from_site": [], "applied": {}, "severed": False,
            "clock": 0, "calls": [], "flags": flags or {}, "hub_host": HUB, "authorized": True,
            "other_subs": {"hydra": [["sub_beta_hydra_alpha_hydra", True, "replicating"]],
                           "kratos": [["sub_beta_kratos_alpha_kratos", True, "replicating"]]} if other_subs is None else other_subs}))

    def run(self, cmd="run", drill=None, raw=None):
        doc = drill or drill_file()
        if doc.get("ssh") is None:
            doc["ssh"] = [sys.executable, str(self.d / "ssh.py")]
        (self.d / "drill.yml").write_text(raw if raw is not None else yaml.safe_dump(doc))
        args = [sys.executable, str(DRILL), cmd, "--drill", str(self.d / "drill.yml"), "--record", str(self.d / "rec")]
        if cmd == "run":
            args += ["--sever-list-tool", str(self.d / "sever-list.py")]
        p = subprocess.run(args, capture_output=True, text=True, env={**os.environ, "FAKE_STATE": str(self.state)}, timeout=120)
        rec_path = self.d / ("rec/restore.json" if cmd == "restore" else "rec/drill.json")
        self.rec = json.loads(rec_path.read_text()) if rec_path.is_file() else None
        return p

    def flag(self, **flags):
        st = self.st()
        st["flags"].update(flags)
        self.state.write_text(json.dumps(st))

    def st(self):
        return json.loads(self.state.read_text())

    def step(self, name):
        return next(s for s in self.rec["steps"] if s["step"] == name)


class SeverDrill(unittest.TestCase):
    def case(self, **kw):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        return Case(d.name, **kw)

    def test_a_sever_that_holds_passes_every_step_and_leaves_the_site_severed(self):
        c = self.case()
        p = c.run()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIsNone(c.rec["stopped_at"])
        self.assertEqual([s["result"] for s in c.rec["steps"]], ["ok"] * 7)
        st = c.st()
        before, after = c.rec["markers"]["before"], c.rec["markers"]["after"]
        self.assertIn(before, st["hub_rows"])
        self.assertNotIn(after, st["hub_rows"])
        self.assertEqual(c.rec["left_on_goatnet"]["severed"], "beta")
        self.assertEqual(c.step("severed")["disabled"], ["sub_beta_alpha"])
        # The list is taken from marker 1's own time, so it names marker 1.
        self.assertEqual(st["sever_list_args"]["since"], c.step("write-before")["marker"]["at"])
        self.assertEqual(st["sever_list_args"]["node"], "beta")
        self.assertEqual(st["sever_list_args"]["hub_group"], "alpha_hosts")

    def test_preflight_writes_nothing_to_either_site(self):
        c = self.case()
        p = c.run("preflight")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(c.step("preflight")["hub_subscriptions"], ["sub_beta_alpha"])
        self.assertEqual(c.step("sever")["result"], "not run")
        st = c.st()
        self.assertEqual((st["hub_rows"], st["site_rows"]), ([], []))

    def test_a_site_already_severed_stops_at_preflight(self):
        c = self.case(subs=[["sub_beta_alpha", False, "disabled"]])
        p = c.run()
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertEqual(c.rec["stopped_at"], "preflight")
        self.assertIn("already severed", c.step("preflight")["why"])
        self.assertEqual(c.st()["site_rows"], [])

    def test_a_hub_that_does_not_subscribe_from_the_site_stops_at_preflight(self):
        c = self.case(subs=[])
        p = c.run()
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("prove nothing", c.step("preflight")["why"])

    def test_a_container_that_is_another_node_stops_at_preflight(self):
        c = self.case(nodes={HUB: "alpha", SITE: "gamma"})
        p = c.run()
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("is gamma, not beta", c.step("preflight")["why"])

    def test_a_lost_host_is_a_failure_never_a_result(self):
        c = self.case(flags={"lost": SITE})
        p = c.run()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(c.rec["stopped_at"], "preflight")
        self.assertIn("ssh exit 255", c.step("preflight")["why"])

    def test_a_marker_that_never_reaches_the_hub_before_the_sever_stops_the_drill_unsevered(self):
        c = self.case(flags={"site_cut_off": True})
        p = c.run()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(c.rec["stopped_at"], "write-before")
        self.assertNotIn("left_on_goatnet", c.rec)
        self.assertFalse(any("sever_site" in "".join(call) for call in c.st()["calls"]))

    def test_an_applier_that_fails_the_sever_stops_at_severed(self):
        c = self.case(flags={"applier": "failed"})
        p = c.run()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(c.rec["stopped_at"], "severed")
        self.assertIn("recorded failed", c.step("severed")["why"])
        self.assertEqual(c.rec["left_on_goatnet"]["severed"], "beta")

    def test_an_applier_that_never_acts_stops_at_severed_after_the_timeout(self):
        c = self.case(flags={"applier": "none"})
        p = c.run()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("has not acted", c.step("severed")["why"])

    def test_a_subscription_left_enabled_stops_at_severed(self):
        c = self.case(flags={"keep_enabled": True})
        p = c.run()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("still enabled: sub_beta_alpha", c.step("severed")["why"])

    def test_a_write_after_the_sever_that_reaches_the_hub_fails_the_drill(self):
        c = self.case(flags={"leak": True})
        p = c.run()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(c.rec["stopped_at"], "not-arrived")
        self.assertIn("the sever does not hold", c.step("not-arrived")["why"])

    def test_a_sever_list_that_fails_fails_the_drill(self):
        c = self.case(flags={"sever_list_rc": 1})
        p = c.run()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(c.rec["stopped_at"], "sever-list")
        self.assertIn("NOT READ", c.step("sever-list")["why"])

    def test_a_sever_list_that_misses_marker_1_fails_the_drill(self):
        c = self.case(flags={"list_nothing": True})
        p = c.run()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("does not name marker 1", c.step("sever-list")["why"])

    def test_an_unusable_drill_file_touches_no_host(self):
        for doc, want in ((drill_file(hold_s=0), "hold_s 0"),
                          (drill_file(site={"host": SITE, "node": "alpha", "container": "postgres-a"}), "cannot sever itself"),
                          (drill_file(site={"host": SITE, "node": "beta; drop", "container": "postgres-a"}), "not a Spock node"),
                          (drill_file(hub={"host": HUB, "node": "alpha", "container": "pg a"}), "not a container name"),
                          (drill_file(db="kratos"), "netbird only"),
                          (drill_file(sever_list={"hub_group": "alpha_hosts"}), "sever_list.play")):
            with self.subTest(want=want):
                c = self.case()
                p = c.run(drill=doc)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertIn(want, p.stderr)
                self.assertEqual(c.rec["stopped_at"], "drill file")
                self.assertEqual(c.st()["calls"], [])

    # The restore, with no rebuild (ADR 1205 D4): after a run into the same --record.
    def severed_case(self, **kw):
        c = self.case(**kw)
        p = c.run()
        self.assertEqual(p.returncode, 0, p.stderr)
        return c

    def test_a_restore_after_a_sever_passes_every_step_and_does_not_replay_what_the_site_wrote_while_severed(self):
        c = self.severed_case()
        sever_rec = (c.d / "rec/drill.json").read_text()
        after = c.rec["markers"]["after"]
        p = c.run("restore")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIsNone(c.rec["stopped_at"])
        self.assertEqual([s["step"] for s in c.rec["steps"]],
                         ["preflight", "restore", "restored", "write-restored", "arrived", "not-replayed"])
        self.assertEqual([s["result"] for s in c.rec["steps"]], ["ok"] * 6)
        st = c.st()
        self.assertIn(c.rec["markers"]["restored"], st["hub_rows"])
        self.assertNotIn(after, st["hub_rows"])
        self.assertEqual(c.rec["markers"]["after"], after)
        every = {"hydra": ["sub_beta_hydra_alpha_hydra"], "kratos": ["sub_beta_kratos_alpha_kratos"], "netbird": ["sub_beta_alpha"]}
        self.assertEqual(c.step("preflight")["disabled"], every)
        self.assertEqual(c.step("restored")["replicating"], every)
        self.assertIn("re-created", c.step("restored")["applier"])
        self.assertEqual(c.rec["left_on_goatnet"]["restored"], "beta")
        # The sever run's record is read, never written.
        self.assertEqual((c.d / "rec/drill.json").read_text(), sever_rec)

    def test_a_restore_with_no_sever_run_touches_no_host(self):
        c = self.case()
        p = c.run("restore")
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("not readable", p.stderr)
        self.assertEqual(c.rec["stopped_at"], "sever record")
        self.assertEqual(c.st()["calls"], [])

    def test_a_restore_after_a_sever_run_that_failed_touches_no_host(self):
        c = self.case(flags={"applier": "failed"})
        self.assertEqual(c.run().returncode, 1)
        n = len(c.st()["calls"])
        p = c.run("restore")
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("did not pass every step", p.stderr)
        self.assertEqual(len(c.st()["calls"]), n)

    def test_a_restore_naming_another_site_than_the_sever_run_touches_no_host(self):
        c = self.severed_case()
        n = len(c.st()["calls"])
        p = c.run("restore", drill=drill_file(site={"host": SITE, "node": "gamma", "container": "postgres-a"}))
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("not gamma from alpha", p.stderr)
        self.assertEqual(len(c.st()["calls"]), n)

    def test_a_site_restored_already_stops_at_preflight_and_writes_nothing(self):
        c = self.severed_case()
        self.assertEqual(c.run("restore").returncode, 0)
        rows = len(c.st()["hub_rows"]), len(c.st()["site_rows"])
        p = c.run("restore")
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertEqual(c.rec["stopped_at"], "preflight")
        self.assertIn("not all disabled", c.step("preflight")["why"])
        self.assertEqual((len(c.st()["hub_rows"]), len(c.st()["site_rows"])), rows)

    def test_a_hub_that_reads_the_site_authorized_stops_at_preflight(self):
        c = self.severed_case()
        st = c.st()
        st["authorized"] = True
        c.state.write_text(json.dumps(st))
        p = c.run("restore")
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("already true", c.step("preflight")["why"])

    def test_an_applier_that_fails_the_restore_stops_at_restored(self):
        c = self.severed_case()
        c.flag(restore_applier="failed")
        p = c.run("restore")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(c.rec["stopped_at"], "restored")
        self.assertIn("recorded failed", c.step("restored")["why"])
        self.assertNotIn("restored", c.rec["markers"])

    def test_an_applier_that_never_acts_stops_at_restored_after_the_timeout(self):
        c = self.severed_case()
        c.flag(restore_applier="none")
        p = c.run("restore")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("has not acted", c.step("restored")["why"])

    def test_a_restored_subscription_that_does_not_replicate_stops_before_the_site_writes(self):
        c = self.severed_case()
        c.flag(restored_status="initializing")
        p = c.run("restore")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(c.rec["stopped_at"], "restored")
        self.assertIn("not yet replicating: netbird: sub_beta_alpha (enabled, initializing)", c.step("restored")["why"])
        self.assertEqual(c.step("write-restored")["result"], "not run")

    def test_a_kratos_or_hydra_subscription_that_does_not_come_back_stops_before_the_site_writes(self):
        for db, status, want in (("kratos", "initializing", "kratos: sub_beta_kratos_alpha_kratos (enabled, initializing)"),
                                 ("hydra", "disabled", "hydra: sub_beta_hydra_alpha_hydra (disabled, disabled)")):
            with self.subTest(db=db):
                c = self.severed_case()
                c.flag(restored_db={db: status})
                p = c.run("restore")
                self.assertEqual(p.returncode, 1, p.stderr)
                self.assertEqual(c.rec["stopped_at"], "restored")
                self.assertIn("not yet replicating: " + want, c.step("restored")["why"])
                self.assertEqual(c.step("write-restored")["result"], "not run")
                self.assertNotIn("restored", c.rec["markers"])

    def test_a_kratos_subscription_left_enabled_by_the_sever_stops_the_restore_at_preflight(self):
        c = self.severed_case()
        st = c.st()
        st["other_subs"]["kratos"] = [["sub_beta_kratos_alpha_kratos", True, "replicating"]]
        c.state.write_text(json.dumps(st))
        p = c.run("restore")
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("enabled kratos: sub_beta_kratos_alpha_kratos", c.step("preflight")["why"])

    def test_a_database_outside_the_appliers_list_is_left_out_of_the_restore(self):
        c = self.severed_case()
        st = c.st()
        st["other_subs"]["ledger"] = [["sub_beta_ledger_alpha_ledger", True, "replicating"]]
        c.state.write_text(json.dumps(st))
        p = c.run("restore")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(c.step("preflight")["result"], "ok")
        self.assertNotIn("ledger", c.step("restored")["replicating"])

    def test_a_hub_that_has_not_applied_the_runs_sever_stops_at_preflight(self):
        c = self.severed_case()
        st = c.st()
        sev = json.loads((c.d / "rec" / "drill.json").read_text())["left_on_goatnet"]["sever_directive"]
        st["applied"][sev] = ["failed", "sub_disable refused"]
        c.state.write_text(json.dumps(st))
        n = len(c.st()["site_rows"])
        p = c.run("restore")
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertEqual(c.rec["stopped_at"], "preflight")
        self.assertIn("has not applied the sever run's sever_site", c.step("preflight")["why"])
        self.assertEqual(len(c.st()["site_rows"]), n)

    def test_a_restore_that_replays_the_writes_while_severed_fails_the_drill(self):
        c = self.severed_case()
        c.flag(replay=True)
        p = c.run("restore")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(c.rec["stopped_at"], "not-replayed")
        self.assertIn("were replayed", c.step("not-replayed")["why"])

    def test_every_sql_goes_over_stdin_to_the_named_container(self):
        c = self.case()
        c.run()
        cmds = {cmd for _, cmd in c.st()["calls"]}
        self.assertEqual(cmds, {"sudo docker exec -i -e '" + PGOPTIONS + "' -u postgres postgres-a psql -U postgres -X -qAt -v ON_ERROR_STOP=1 -d netbird"})


if __name__ == "__main__":
    unittest.main()
