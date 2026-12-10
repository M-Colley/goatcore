"""goat's blocks in postgres-a's pg_hba.conf and pg_ident.conf (design row 5).

ops/ansible/files/postgres-a-hba.py keeps marked blocks in the server's
hba_file and ident_file, edited in place: the local block above the first line
matching `local all all trust`, other blocks above their own anchors, and each
block's ident lines in a block of the same name in the ident_file. A run
touches only the blocks it names. Other tasks add their own lines to the same
file. tasks/postgres-a-hba.yml runs the script after postgres-a is ready in
mgmt-host.yml and site-bootstrap.yml, and other tasks include it with their
own blocks.

Checked:
  - the local block sits above its anchor line, another block above its
    anchor, ident lines at the end of pg_ident.conf in their block;
  - a rerun does not stack: the same input gives the same file, and the
    script writes nothing and does not reload;
  - two callers: each run leaves the other's hba and ident blocks as they
    are, alternating reruns change nothing, and a block no longer above its
    anchor moves there;
  - lines other tasks add stay through a writer run, and a line added after
    the writer stays through the next run;
  - a block named with no lines is taken out, giving back the file as it was;
  - refused before anything is written: trust, a local line for database all
    and user all, a line of another type, an ident line that is not three
    fields, hba lines with no anchor, an anchor no line matches, markers that
    do not pair up;
  - the loaded-rules check names a block line that is not a rule and a block
    that is not above its anchor; when a check fails after a write, both files
    go back to their previous content and Postgres reloads;
  - the task, run by Ansible against a stand-in docker, passes the anchors
    intact and reports changed only when a file changed;
  - both playbooks include the task after they wait for postgres-a.

Run: python3 -m pytest tests/test_postgres_a_hba.py
"""
import base64
import re
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ANSIBLE = ROOT / "ops/ansible"
SCRIPT = ANSIBLE / "files/postgres-a-hba.py"
IMAGE_HBA = (ROOT / "ops/postgres/spock/conf/pg_hba.conf").read_text()
LOCAL_ANCHOR = r"^\s*local\s+all\s+all\s+(trust|peer\s+map=postgres-a-local)(\s|$)"
EXTRA_ANCHOR = r"^\s*host\s+all\s+monitoring\s"

spec = importlib.util.spec_from_file_location("postgres_a_hba", SCRIPT)
hba = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hba)

# Lines other tasks add (example addresses).
APPENDED = [
    "host all app_one 192.0.2.0/24 scram-sha-256",
    "host all app_two 192.0.2.0/24 scram-sha-256",
    "host app_three app_three 192.0.2.0/24 scram-sha-256",
    "host probe_one,probe_two probe_app 192.0.2.0/24 scram-sha-256",
    "host app_four app_four 192.0.2.0/24 scram-sha-256",
]
LOCAL_LINES = ["local spire spire peer map=goat"]
IDENT_LINES = ["goat 1000 spire"]
IDENT_BASE = "# PostgreSQL User Name Maps\n# MAPNAME SYSTEM-USERNAME PG-USERNAME\n"


def local_block(lines, ident_lines=()):
    return {"name": "local", "anchor": LOCAL_ANCHOR, "types": ["local"], "lines": list(lines),
            "ident_lines": list(ident_lines)}


def extra_block(lines, ident_lines=()):
    return {"name": "extra", "anchor": EXTRA_ANCHOR, "types": ["host"], "lines": list(lines),
            "ident_lines": list(ident_lines)}


EXTRA_LINE = "host probe_db probe 192.0.2.10/32 scram-sha-256"
EXTRA_IDENT = ["probe 2000 probe"]


def with_appended(text):
    return text + "".join(line + "\n" for line in APPENDED)


class Render(unittest.TestCase):
    def test_local_block_sits_above_the_first_local_all_all_trust(self):
        out, where = hba.render_hba(IMAGE_HBA, [local_block(LOCAL_LINES)])
        lines = out.splitlines()
        trust = next(i for i, l in enumerate(lines) if re.match(LOCAL_ANCHOR, l))
        self.assertEqual(lines[trust - 3:trust],
                         ["# --- BEGIN goat local ---", LOCAL_LINES[0], "# --- END goat local ---"])
        first, last, anchor_at = where["local"]
        self.assertEqual((first, last, anchor_at), (trust - 1, trust - 1, trust + 1))

    def test_extra_block_sits_above_its_anchor(self):
        out, _ = hba.render_hba(IMAGE_HBA, [local_block([]), extra_block([EXTRA_LINE])])
        lines = out.splitlines()
        at = next(i for i, l in enumerate(lines) if l.split()[:3] == ["host", "all", "monitoring"])
        self.assertEqual(lines[at - 2], EXTRA_LINE)

    def test_a_rerun_does_not_stack(self):
        blocks = [local_block(LOCAL_LINES), extra_block([EXTRA_LINE])]
        once, _ = hba.render_hba(with_appended(IMAGE_HBA), blocks)
        twice, _ = hba.render_hba(once, blocks)
        self.assertEqual(once, twice)
        self.assertEqual(once.count("BEGIN goat local"), 1)
        ident_once = hba.render_ident(IDENT_BASE, [local_block([], IDENT_LINES)])
        self.assertEqual(hba.render_ident(ident_once, [local_block([], IDENT_LINES)]), ident_once)

    def test_the_appenders_lines_survive_a_writer_run(self):
        before = with_appended(IMAGE_HBA)
        out, _ = hba.render_hba(before, [local_block(LOCAL_LINES)])
        for line in APPENDED:
            self.assertEqual(out.splitlines().count(line), 1, line)
        # Every line outside the block is kept, in order.
        self.assertEqual([l for l in out.splitlines() if l not in
                          ("# --- BEGIN goat local ---", LOCAL_LINES[0], "# --- END goat local ---")],
                         before.splitlines())

    def test_an_appender_after_a_writer_run_finds_its_line_and_the_next_run_keeps_a_new_one(self):
        out, _ = hba.render_hba(IMAGE_HBA, [local_block(LOCAL_LINES)])
        new = "host app_five app_five 192.0.2.0/24 scram-sha-256"
        out += new + "\n"                      # a role adds a line after the writer
        again, _ = hba.render_hba(out, [local_block(LOCAL_LINES)])
        self.assertEqual(again, out)
        self.assertEqual(again.splitlines()[-1], new)

    def test_a_block_named_with_no_lines_is_taken_out(self):
        base = with_appended(IMAGE_HBA)
        out, _ = hba.render_hba(base, [local_block(LOCAL_LINES), extra_block([EXTRA_LINE])])
        back, where = hba.render_hba(out, [local_block([]), extra_block([])])
        self.assertEqual(back, base)
        self.assertEqual(where, {})
        both = hba.render_ident(IDENT_BASE, [local_block([], IDENT_LINES), extra_block([], EXTRA_IDENT)])
        self.assertEqual(hba.render_ident(both, [local_block([]), extra_block([])]), IDENT_BASE)

    def test_ident_lines_go_at_the_end_in_their_block(self):
        out = hba.render_ident(IDENT_BASE, [local_block([], IDENT_LINES)])
        self.assertTrue(out.endswith("# --- BEGIN goat local ---\ngoat 1000 spire\n# --- END goat local ---\n"))
        self.assertTrue(out.startswith(IDENT_BASE))


class TwoCallers(unittest.TestCase):
    """One caller keeps `local`, another `extra`; neither names the other's block."""

    def both(self):
        hba_text, _ = hba.render_hba(with_appended(IMAGE_HBA), [local_block(LOCAL_LINES, IDENT_LINES)])
        hba_text, _ = hba.render_hba(hba_text, [extra_block([EXTRA_LINE], EXTRA_IDENT)])
        ident = hba.render_ident(IDENT_BASE, [local_block(LOCAL_LINES, IDENT_LINES)])
        ident = hba.render_ident(ident, [extra_block([EXTRA_LINE], EXTRA_IDENT)])
        return hba_text, ident

    def test_a_run_leaves_the_block_it_does_not_name(self):
        hba_text, ident = self.both()
        for line in [LOCAL_LINES[0], EXTRA_LINE]:
            self.assertEqual(hba_text.splitlines().count(line), 1, line)
        for line in IDENT_LINES + EXTRA_IDENT:
            self.assertEqual(ident.splitlines().count(line), 1, line)
        # The first caller reruns with a changed line: the second's blocks stay.
        changed = ["local spire spire peer map=goat2"]
        again, _ = hba.render_hba(hba_text, [local_block(changed, ["goat2 1000 spire"])])
        again_ident = hba.render_ident(ident, [local_block(changed, ["goat2 1000 spire"])])
        self.assertIn(EXTRA_LINE, again.splitlines())
        self.assertNotIn(LOCAL_LINES[0], again.splitlines())
        self.assertIn(changed[0], again.splitlines())
        self.assertIn(EXTRA_IDENT[0], again_ident.splitlines())
        self.assertNotIn(IDENT_LINES[0], again_ident.splitlines())
        # The first caller takes its own blocks out: the second's stay.
        gone, _ = hba.render_hba(again, [local_block([])])
        gone_ident = hba.render_ident(again_ident, [local_block([])])
        self.assertNotIn("BEGIN goat local", gone)
        self.assertNotIn("BEGIN goat local", gone_ident)
        self.assertIn(EXTRA_LINE, gone.splitlines())
        self.assertIn(EXTRA_IDENT[0], gone_ident.splitlines())

    def test_alternating_reruns_change_nothing(self):
        hba_text, ident = self.both()
        # A third block on the local block's anchor: each run keeps the order.
        same_anchor = dict(local_block(["local probe probe peer"]), name="third")
        hba_text, _ = hba.render_hba(hba_text, [same_anchor])
        for blocks in ([local_block(LOCAL_LINES, IDENT_LINES)], [extra_block([EXTRA_LINE], EXTRA_IDENT)],
                       [same_anchor], [local_block(LOCAL_LINES, IDENT_LINES)]):
            self.assertEqual(hba.render_hba(hba_text, blocks)[0], hba_text)
        self.assertEqual(hba.render_ident(ident, [local_block(LOCAL_LINES, IDENT_LINES)]), ident)
        self.assertEqual(hba.render_ident(ident, [extra_block([EXTRA_LINE], EXTRA_IDENT)]), ident)

    def test_a_block_no_longer_above_its_anchor_moves_there(self):
        text = "host all all 127.0.0.1/32 scram-sha-256\n" + begin_end("local", LOCAL_LINES) + \
            "local all all trust\n"
        moved = text.replace("local all all trust\n", "").replace(
            "host all all 127.0.0.1/32 scram-sha-256\n", "host all all 127.0.0.1/32 scram-sha-256\nlocal all all trust\n")
        out, where = hba.render_hba(moved, [local_block(LOCAL_LINES)])
        lines = out.splitlines()
        self.assertEqual(lines[1:4], ["# --- BEGIN goat local ---", LOCAL_LINES[0], "# --- END goat local ---"])
        self.assertEqual(lines[4], "local all all trust")
        self.assertEqual(out.count("BEGIN goat local"), 1)
        self.assertEqual(where["local"], (3, 3, 5))


def begin_end(name, lines):
    return "".join(l + "\n" for l in [f"# --- BEGIN goat {name} ---", *lines, f"# --- END goat {name} ---"])


class Refusals(unittest.TestCase):
    def refused(self, spec_):
        with self.assertRaises(hba.Refused):
            hba.check_spec(hba.normalise(spec_))

    def test_trust_is_refused(self):
        self.refused({"blocks": [local_block(["local spire spire trust"])]})
        self.refused({"blocks": [extra_block(["host probe_db probe 192.0.2.10/32 trust"])]})

    def test_a_local_line_for_all_databases_and_users_is_refused(self):
        self.refused({"blocks": [local_block(["local all all peer"])]})

    def test_a_local_line_for_the_postgres_login_is_refused(self):
        # docker exec psql -U postgres logs in over the socket as postgres: a
        # block line for user postgres or all could lock the roles out.
        for line in ("local all postgres scram-sha-256", "local postgres postgres md5",
                     "local spire spire,postgres peer", "local spire all peer"):
            self.refused({"blocks": [local_block([line])]})

    def test_reload_needs_no_login(self):
        # pg_ctl signals the postmaster through its pid file, so a block's
        # rules cannot stop the reload that takes them back out.
        import importlib.util
        spec = importlib.util.spec_from_file_location("hba", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        calls = []
        mod.docker = lambda *a, **k: calls.append(a) or ""
        mod.reload("postgres-a")
        self.assertEqual(len(calls), 1)
        self.assertNotIn("psql", calls[0])
        self.assertIn("pg_ctl reload", calls[0][-1])

    def test_a_line_of_another_type_is_refused(self):
        self.refused({"blocks": [local_block(["host spire spire 192.0.2.0/24 scram-sha-256"])]})

    def test_a_short_line_is_refused(self):
        self.refused({"blocks": [local_block(["local spire peer"])]})

    def test_an_ident_line_that_is_not_three_fields_is_refused(self):
        self.refused({"blocks": [local_block([], ["goat 1000"])]})

    def test_duplicate_block_names_are_refused(self):
        self.refused({"blocks": [local_block([]), local_block([])]})

    def test_the_image_entrypoints_block_name_is_refused(self):
        self.refused({"blocks": [{"name": "postgres-a-local", "ident_lines": ["postgres-a-local spire spire"]}]})
        self.refused({"blocks": [{"name": "postgres-a-local"}]})

    def test_a_run_leaves_the_image_entrypoints_ident_block(self):
        image = begin_end("postgres-a-local", ["postgres-a-local postgres all", "postgres-a-local root all"])
        out = hba.render_ident(image, [local_block([], IDENT_LINES)])
        self.assertTrue(out.startswith(image))
        self.assertEqual(hba.render_ident(out, [local_block([], [])]), image)

    def test_hba_lines_with_no_anchor_are_refused(self):
        self.refused({"blocks": [{"name": "bare", "lines": ["local spire spire peer"]}]})
        hba.check_spec(hba.normalise({"blocks": [{"name": "bare", "ident_lines": ["goat 1000 spire"]}]}))

    def test_an_anchor_no_line_matches_is_refused(self):
        with self.assertRaises(hba.Refused):
            hba.render_hba("host all all 127.0.0.1/32 scram-sha-256\n", [local_block(LOCAL_LINES)])

    def test_markers_that_do_not_pair_up_are_refused(self):
        for text in ["# --- BEGIN goat local ---\n" + IMAGE_HBA,
                     IMAGE_HBA + "# --- END goat other ---\n",
                     begin_end("other", []) + begin_end("other", []) + IMAGE_HBA]:
            with self.assertRaises(hba.Refused):
                hba.render_hba(text, [local_block(LOCAL_LINES)])
            with self.assertRaises(hba.Refused):
                hba.render_ident(text, [local_block([], IDENT_LINES)])


class LoadedCheck(unittest.TestCase):
    def rules_of(self, text, broken=()):
        return [(i, "invalid" if i in broken else "") for i, l in enumerate(text.splitlines(), 1) if hba.is_rule(l)]

    def test_a_good_file_passes(self):
        out, where = hba.render_hba(IMAGE_HBA, [local_block(LOCAL_LINES)])
        self.assertEqual(hba.check_loaded(self.rules_of(out), [], where, {"local": LOCAL_LINES}), [])

    def test_a_block_line_with_an_error_is_named(self):
        out, where = hba.render_hba(IMAGE_HBA, [local_block(LOCAL_LINES)])
        n = where["local"][0]
        problems = hba.check_loaded(self.rules_of(out, broken={n}), [], where, {"local": LOCAL_LINES})
        self.assertTrue(any(f"line {n}" in p for p in problems), problems)
        self.assertTrue(any("not loaded" in p for p in problems), problems)

    def test_an_ident_error_is_named(self):
        out, where = hba.render_hba(IMAGE_HBA, [local_block(LOCAL_LINES)])
        self.assertEqual(hba.check_loaded(self.rules_of(out), ["bad map"], where, {"local": LOCAL_LINES}),
                         ["pg_ident.conf: bad map"])

    def test_a_block_below_its_anchor_is_named(self):
        problems = hba.check_loaded([(5, ""), (9, "")], [], {"local": (9, 9, 5)}, {"local": LOCAL_LINES})
        self.assertTrue(any("not above its anchor" in p for p in problems), problems)


# --- the script against a stand-in container -----------------------------------

FAKE_DOCKER = textwrap.dedent("""\
    #!/usr/bin/env python3
    # Stand-in docker for postgres-a-hba.py: the container's files live under
    # FAKE_ROOT; psql answers SHOW, the reload and the two rule views.
    import json, os, sys
    root = os.environ["FAKE_ROOT"]
    a = sys.argv[1:]
    with open(os.environ["FAKE_DOCKER_LOG"], "a") as log:
        log.write(json.dumps(a) + "\\n")
    def path(p):
        return root + p
    if "psql" in a:
        sql = a[a.index("-c") + 1]
        if sql == "SHOW hba_file":
            print("/srv/hba/pg_hba.conf")
        elif sql == "SHOW ident_file":
            print("/srv/ident/pg_ident.conf")
        elif "pg_hba_file_rules" in sql:
            for i, l in enumerate(open(path("/srv/hba/pg_hba.conf")).read().splitlines(), 1):
                s = l.strip()
                if s and not s.startswith("#"):
                    print(f"{i}\\t" + ("" if len(s.split()) >= 4 else "invalid"))
        sys.exit(0)
    if any("pg_ctl reload" in x for x in a):
        sys.exit(0)
    if "cat > \\"$1\\"" in a:
        open(path(a[-1]), "w").write(sys.stdin.read())
    elif "sh" in a:
        p = path(a[-1])
        if os.path.exists(p):
            sys.stdout.write(open(p).read())
    """)


class StandIn(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / "bin").mkdir()
        tool = self.tmp / "bin/docker"
        tool.write_text(FAKE_DOCKER)
        tool.chmod(0o755)
        self.root = self.tmp / "root"
        (self.root / "srv/hba").mkdir(parents=True)
        (self.root / "srv/ident").mkdir(parents=True)
        self.hba = self.root / "srv/hba/pg_hba.conf"
        self.ident = self.root / "srv/ident/pg_ident.conf"
        self.hba.write_text(with_appended(IMAGE_HBA))
        self.ident.write_text(IDENT_BASE)
        self.log = self.tmp / "docker.log"
        self.log.write_text("")
        self.env = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}",
                        FAKE_ROOT=str(self.root), FAKE_DOCKER_LOG=str(self.log), ANSIBLE_NOCOLOR="1")

    def calls(self):
        return [json.loads(l) for l in self.log.read_text().splitlines()]

    def writes(self):
        return [c for c in self.calls() if 'cat > "$1"' in c]

    def reloads(self):
        return [c for c in self.calls() if any("pg_ctl reload" in x for x in c)]


class Script(StandIn):
    def run_script(self, spec_, ok=True):
        r = subprocess.run([sys.executable, str(SCRIPT), "postgres-a",
                            base64.b64encode(json.dumps(spec_).encode()).decode()],
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr)
        return json.loads(r.stdout.splitlines()[-1]) if ok else r.stderr

    def test_writes_once_then_a_rerun_changes_nothing(self):
        spec_ = {"blocks": [local_block(LOCAL_LINES, IDENT_LINES)]}
        self.assertEqual(self.run_script(spec_), {"hba_changed": True, "ident_changed": True})
        self.assertEqual((len(self.writes()), len(self.reloads())), (2, 1))
        written = self.hba.read_text()
        self.assertEqual(self.run_script(spec_), {"hba_changed": False, "ident_changed": False})
        self.assertEqual((len(self.writes()), len(self.reloads())), (2, 1))
        self.assertEqual(self.hba.read_text(), written)
        for line in APPENDED:
            self.assertEqual(written.splitlines().count(line), 1, line)

    def test_nothing_set_and_no_block_reads_and_checks_nothing_more(self):
        before = self.hba.read_text()
        self.assertEqual(self.run_script({"blocks": [local_block([])]}),
                         {"hba_changed": False, "ident_changed": False})
        self.assertEqual(self.writes(), [])
        self.assertFalse(any("pg_hba_file_rules" in " ".join(c) for c in self.calls()))
        self.assertEqual(self.hba.read_text(), before)

    def test_two_callers_each_keep_their_own_blocks(self):
        first = {"blocks": [local_block(LOCAL_LINES, IDENT_LINES)]}
        second = {"blocks": [extra_block([EXTRA_LINE], EXTRA_IDENT)]}
        self.run_script(first)
        self.assertEqual(self.run_script(second), {"hba_changed": True, "ident_changed": True})
        hba_text, ident = self.hba.read_text(), self.ident.read_text()
        for spec_ in (first, second, first):
            self.assertEqual(self.run_script(spec_), {"hba_changed": False, "ident_changed": False})
        self.assertEqual((self.hba.read_text(), self.ident.read_text()), (hba_text, ident))
        self.assertEqual(self.run_script({"blocks": [local_block([])]}),
                         {"hba_changed": True, "ident_changed": True})
        self.assertIn(EXTRA_LINE, self.hba.read_text().splitlines())
        self.assertIn(EXTRA_IDENT[0], self.ident.read_text().splitlines())
        self.assertNotIn("BEGIN goat local", self.hba.read_text() + self.ident.read_text())

    def test_a_refused_line_writes_nothing(self):
        err = self.run_script({"blocks": [local_block(["local spire spire trust"])]}, ok=False)
        self.assertIn("names trust", err)
        self.assertEqual(self.calls(), [])

    def test_a_block_line_the_server_rejects_fails_after_the_write(self):
        # 'local spire spire' passes the field-count refusal only with a
        # fourth field; the stand-in rejects nothing that has four, so make the
        # anchor's own line short to see the check fire.
        anchor = next(l for l in IMAGE_HBA.splitlines() if re.match(LOCAL_ANCHOR, l))
        self.hba.write_text(IMAGE_HBA.replace(anchor, anchor + "\nlocal broken", 1))
        before_hba, before_ident = self.hba.read_text(), self.ident.read_text()
        err = self.run_script({"blocks": [local_block(LOCAL_LINES, IDENT_LINES)]}, ok=False)
        self.assertIn("invalid", err)
        self.assertIn("previous files are written back", err)
        # Both files are back as they were, and Postgres reloaded them.
        self.assertEqual((self.hba.read_text(), self.ident.read_text()), (before_hba, before_ident))
        self.assertEqual((len(self.writes()), len(self.reloads())), (4, 2))

    def test_a_failed_check_with_nothing_written_writes_nothing(self):
        spec_ = {"blocks": [local_block(LOCAL_LINES, IDENT_LINES)]}
        self.run_script(spec_)
        self.hba.write_text(self.hba.read_text() + "local broken\n")   # another task's bad line
        before, writes = self.hba.read_text(), len(self.writes())
        err = self.run_script(spec_, ok=False)
        self.assertIn("invalid", err)
        self.assertNotIn("written back", err)
        self.assertEqual((self.hba.read_text(), len(self.writes())), (before, writes))


class Task(StandIn):
    def setUp(self):
        super().setUp()
        if not shutil.which("ansible-playbook"):
            if os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") == "1":
                self.fail("GOAT_TEST_REQUIRE_ANSIBLE=1 but ansible-playbook is not on PATH")
            self.skipTest("ansible-playbook is required")

    def play(self, vars_):
        play = self.tmp / "play" / "play.yml"
        play.parent.mkdir(exist_ok=True)
        (play.parent / "files").mkdir(exist_ok=True)
        shutil.copy(SCRIPT, play.parent / "files" / SCRIPT.name)
        play.write_text(textwrap.dedent(f"""\
            - hosts: localhost
              connection: local
              gather_facts: false
              vars: {json.dumps(vars_)}
              tasks:
                - ansible.builtin.include_tasks: {ANSIBLE / 'tasks/postgres-a-hba.yml'}
            """))
        r = subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)],
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def test_the_task_places_the_blocks_and_a_rerun_is_ok_not_changed(self):
        vars_ = {"postgres_a_hba_local_lines": LOCAL_LINES, "postgres_a_ident_lines": IDENT_LINES,
                 "ansible_python_interpreter": sys.executable}
        self.assertIn("changed=1", self.play(vars_))
        lines = self.hba.read_text().splitlines()
        trust = next(i for i, l in enumerate(lines) if re.match(LOCAL_ANCHOR, l))
        self.assertEqual(lines[trust - 2], LOCAL_LINES[0])
        self.assertIn("goat 1000 spire", self.ident.read_text())
        self.assertIn("changed=0", self.play(vars_))

    def test_on_an_image_with_the_peer_rule_the_local_block_goes_above_it(self):
        text = self.hba.read_text()
        trust = next(l for l in text.splitlines() if re.match(LOCAL_ANCHOR, l))
        self.hba.write_text(text.replace(trust, "local all all peer map=postgres-a-local", 1))
        vars_ = {"postgres_a_hba_local_lines": LOCAL_LINES, "postgres_a_ident_lines": IDENT_LINES,
                 "ansible_python_interpreter": sys.executable}
        self.assertIn("changed=1", self.play(vars_))
        lines = self.hba.read_text().splitlines()
        peer = lines.index("local all all peer map=postgres-a-local")
        self.assertEqual(lines[peer - 2], LOCAL_LINES[0])
        self.assertIn("changed=0", self.play(vars_))

    def test_another_caller_includes_the_task_with_its_own_blocks(self):
        local = {"postgres_a_hba_local_lines": LOCAL_LINES, "postgres_a_ident_lines": IDENT_LINES,
                 "ansible_python_interpreter": sys.executable}
        own = {"ansible_python_interpreter": sys.executable,
               "postgres_a_hba_blocks": [extra_block([EXTRA_LINE], EXTRA_IDENT)]}
        self.play(local)
        self.assertIn("changed=1", self.play(own))
        lines = self.hba.read_text().splitlines()
        at = next(i for i, l in enumerate(lines) if l.split()[:3] == ["host", "all", "monitoring"])
        self.assertEqual(lines[at - 2], EXTRA_LINE)
        self.assertIn(LOCAL_LINES[0], lines)
        self.assertIn("changed=0", self.play(local))
        self.assertIn(EXTRA_IDENT[0], self.ident.read_text().splitlines())
        self.assertIn("changed=0", self.play(dict(own, postgres_a_hba_blocks=[])))

    def test_the_task_with_nothing_set_changes_nothing(self):
        before = self.hba.read_text()
        self.assertIn("changed=0", self.play({"ansible_python_interpreter": sys.executable}))
        self.assertEqual(self.hba.read_text(), before)


class Playbooks(unittest.TestCase):
    def tasks_named(self, playbook):
        names = []

        def walk(items):
            for t in items or []:
                if isinstance(t, dict):
                    names.append((t.get("name", ""), t))
                    for key in ("block", "rescue", "always", "tasks"):
                        walk(t.get(key))
        walk(yaml.safe_load((ANSIBLE / playbook).read_text()))
        return names

    def check(self, playbook, wait_name):
        names = [n for n, _ in self.tasks_named(playbook)]
        include = [i for i, (n, t) in enumerate(self.tasks_named(playbook))
                   if t.get("ansible.builtin.include_tasks") == "tasks/postgres-a-hba.yml"]
        self.assertEqual(len(include), 1, playbook)
        self.assertEqual(names.index(wait_name) + 1, include[0], playbook)

    def test_mgmt_host_runs_the_writer_after_postgres_a_is_ready(self):
        self.check("mgmt-host.yml", "Wait for postgres-a ready")

    def test_site_bootstrap_spock_only_runs_the_writer_after_postgres_a_is_ready(self):
        self.check("site-bootstrap.yml", "wait for postgres-a ready")


if __name__ == "__main__":
    unittest.main()
