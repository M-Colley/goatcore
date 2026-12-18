"""enrolment-watch fails loudly when its textfile directory does not exist.

A textfile directory that does not exist means no metrics, and then neither
alert has a series to fire on. Three places refuse it:

- the script exits 2 when ENROLWATCH_TEXTFILE_DIR is set and is not an existing
  directory, and still writes its report, which says the metrics were not
  written; with the directory present it writes enrolment_watch.prom and exits
  0 (no peer stuck) or 1 (a peer stuck), as before;
- the role's pre-flight fails, naming the path, when the directory does not
  exist, is a file or is a link to nothing, and passes when it is a directory
  or a link to one (its two tasks taken from tasks/main.yml as they are, run on
  localhost);
- the alert rules hold an absent() rule on the last-run metric, so a series
  that was never written still alerts;
- the role's teardown removes those rules and reloads prometheus, so a watch
  that is turned off does not alert on its own absent metric; a reload that
  fails fails the handler, naming the reload to run by hand, and no prometheus
  container is not an error.

The script runs against a stand-in docker first on PATH that answers inspect
and logs. Nothing here needs a container or privilege.

The role part is skipped, saying so, when ansible-playbook is not on PATH,
unless GOAT_TEST_REQUIRE_ANSIBLE=1, as in CI, where that is a failure.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROLE = Path(__file__).resolve().parent.parent
SCRIPT = ROLE / "files" / "enrolment-watch.sh"
RULES = ROLE / "files" / "enrolment-watch.rules.yml"
TASKS = ROLE / "tasks" / "main.yml"
HANDLERS = ROLE / "handlers" / "main.yml"
LAST_RUN = "goat_netbird_enrol_watch_last_run_timestamp_seconds"

KEY_OK = "A" * 43 + "="
KEY_STUCK = "B" * 43 + "="
CLEAN_LOG = f"INFO peer {KEY_OK} logged in\n"
STUCK_LOG = "".join(f"WARN failed logging in peer {KEY_STUCK}: peer is not registered\n" for _ in range(25))


def run_script(tmp, log, textfile_dir):
    b = Path(tmp) / "bin"
    b.mkdir(exist_ok=True)
    (b / "log").write_text(log)
    docker = b / "docker"
    docker.write_text(f'#!/bin/sh\ncase "$1" in\n  inspect) exit 0 ;;\n  logs) cat "{b}/log" ;;\n  *) exit 64 ;;\nesac\n')
    docker.chmod(0o755)
    report = Path(tmp) / "report" / "last-run.txt"
    env = dict(os.environ, PATH=f"{b}:{os.environ.get('PATH', '/usr/bin:/bin')}",
               ENROLWATCH_CONTAINER="management-a", ENROLWATCH_TEXTFILE_DIR=str(textfile_dir),
               ENROLWATCH_REPORT=str(report), ENROLWATCH_BASELINE_FILE="")
    p = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=60)
    return p, report.read_text() if report.exists() else ""


class Script(unittest.TestCase):
    def test_missing_dir_exits_2_and_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "no-such-textfile-dir"
            p, report = run_script(tmp, CLEAN_LOG, missing)
            self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
            self.assertIn(str(missing), p.stderr)
            self.assertIn("METRICS NOT WRITTEN", report)
            self.assertIn("VERDICT: no peer stuck.", report)
            self.assertFalse(missing.exists())

    def test_missing_dir_with_a_stuck_peer_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            p, report = run_script(tmp, STUCK_LOG, Path(tmp) / "no-such-textfile-dir")
            self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
            self.assertIn("peer(s) stuck", report)

    def test_present_dir_writes_metrics_and_exits_as_before(self):
        for log, want_rc, stuck in ((CLEAN_LOG, 0, "0"), (STUCK_LOG, 1, "1")):
            with self.subTest(want_rc=want_rc), tempfile.TemporaryDirectory() as tmp:
                tdir = Path(tmp) / "textfile"
                tdir.mkdir()
                p, _ = run_script(tmp, log, tdir)
                self.assertEqual(p.returncode, want_rc, p.stdout + p.stderr)
                prom = (tdir / "enrolment_watch.prom").read_text()
                self.assertRegex(prom, rf"(?m)^{LAST_RUN} [0-9]+$")
                self.assertRegex(prom, rf"(?m)^goat_netbird_enrol_stuck_peers {stuck}$")


class Rules(unittest.TestCase):
    def test_an_absent_last_run_metric_alerts(self):
        rules = [r for g in yaml.safe_load(RULES.read_text())["groups"] for r in g["rules"]]
        absent = [r for r in rules if r.get("expr", "").replace(" ", "") == f"absent({LAST_RUN})"]
        self.assertEqual(len(absent), 1, rules)
        self.assertIn("alert", absent[0])


def run_play(tmp, variables, tasks):
    pb = Path(tmp) / "play.yml"
    pb.write_text(yaml.safe_dump([{"hosts": "localhost", "connection": "local", "gather_facts": False,
                                   "vars": variables, "tasks": tasks}], sort_keys=False))
    env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(Path(tmp) / "a"), ANSIBLE_NOCOLOR="1",
               ANSIBLE_RETRY_FILES_ENABLED="0")
    p = subprocess.run(["ansible-playbook", "-i", "localhost,", str(pb)],
                       capture_output=True, text=True, env=env, timeout=300)
    if p.returncode != 0:
        raise AssertionError(f"ansible-playbook rc={p.returncode}\n{p.stdout[-4000:]}\n{p.stderr[-2000:]}")


def teardown_rules_task():
    """The teardown task that removes the alert rules file."""
    blocks = [t for t in yaml.safe_load(TASKS.read_text()) if t.get("name") == "enrolment-watch | teardown when disabled"]
    if len(blocks) != 1:
        raise AssertionError(f"expected one teardown block in {TASKS}")
    found = [t for t in blocks[0]["block"]
             if t.get("ansible.builtin.file", {}).get("path") == "{{ enrolment_watch_rules_dir }}/enrolment-watch.yml"]
    if len(found) != 1:
        raise AssertionError(f"expected one teardown task that removes the alert rules in {TASKS}, found {len(found)}")
    return found[0]


class Teardown(unittest.TestCase):
    def test_removes_the_rules_the_install_wrote_and_reloads(self):
        task = teardown_rules_task()
        self.assertEqual(task["ansible.builtin.file"]["state"], "absent")
        install = [t for t in yaml.safe_load(TASKS.read_text()) if t.get("name") == "enrolment-watch | install"][0]
        wrote = [t for t in install["block"] if t.get("ansible.builtin.copy", {}).get("src") == RULES.name]
        self.assertEqual(wrote[0]["ansible.builtin.copy"]["dest"], task["ansible.builtin.file"]["path"])
        self.assertEqual(wrote[0]["notify"], task["notify"])
        self.assertIn(task["notify"], [h["name"] for h in yaml.safe_load(HANDLERS.read_text())])


def run_reload_handler(tmp, ps_out, kill_rc):
    """Run the reload handler's shell with a stand-in docker that lists ps_out
    and answers kill with kill_rc."""
    handler = [h for h in yaml.safe_load(HANDLERS.read_text()) if h.get("name") == "reload prometheus for enrolment-watch"]
    if len(handler) != 1:
        raise AssertionError(f"expected one 'reload prometheus for enrolment-watch' handler in {HANDLERS}")
    b = Path(tmp) / "bin"
    b.mkdir()
    (b / "docker").write_text(f'#!/bin/sh\ncase "$1" in\n  ps) printf "%s" "{ps_out}" ;;\n  kill) echo "$*" >> "{b}/kills"; exit {kill_rc} ;;\n  *) exit 64 ;;\nesac\n')
    (b / "docker").chmod(0o755)
    env = dict(os.environ, PATH=f"{b}:{os.environ.get('PATH', '/usr/bin:/bin')}")
    p = subprocess.run(["sh", "-c", handler[0]["ansible.builtin.shell"]], capture_output=True, text=True, env=env, timeout=60)
    kills = (b / "kills").read_text() if (b / "kills").exists() else ""
    return p, kills


class ReloadHandler(unittest.TestCase):
    def test_a_failed_reload_fails_and_names_the_manual_reload(self):
        with tempfile.TemporaryDirectory() as tmp:
            p, kills = run_reload_handler(tmp, "abc123\n", 1)
            self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("docker kill -s HUP abc123", p.stderr)
            self.assertEqual(kills, "kill -s HUP abc123\n")
        self.assertNotIn("failed_when", [h for h in yaml.safe_load(HANDLERS.read_text())
                                         if h.get("name") == "reload prometheus for enrolment-watch"][0])

    def test_a_reload_that_works_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p, kills = run_reload_handler(tmp, "abc123\n", 0)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("reloaded", p.stdout)
            self.assertEqual(kills, "kill -s HUP abc123\n")

    def test_no_prometheus_container_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            p, kills = run_reload_handler(tmp, "", 0)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("skipped", p.stdout)
            self.assertEqual(kills, "")


def role_preflight(path):
    """Run the role's 'read the textfile dir' and 'must be an existing directory'
    tasks against path. Returns (failed, message)."""
    names = ("enrolment-watch | read the textfile dir", "enrolment-watch | textfile dir must be an existing directory")
    install = [t for t in yaml.safe_load(TASKS.read_text()) if t.get("name") == "enrolment-watch | install"]
    if len(install) != 1:
        raise AssertionError(f"expected one 'enrolment-watch | install' block in {TASKS}")
    tasks = [t for t in install[0]["block"] if t.get("name") in names]
    if [t["name"] for t in tasks] != list(names):
        raise AssertionError(f"expected the tasks {names} in order in {TASKS}, found {[t['name'] for t in tasks]}")
    with tempfile.TemporaryDirectory() as tmp:
        res = Path(tmp) / "res.json"
        run_play(tmp, {"enrolment_watch_textfile_dir": str(path)}, [
            {"block": tasks + [{"ansible.builtin.copy": {"content": '{"failed": false}', "dest": str(res)}}],
             "rescue": [{"ansible.builtin.copy": {
                 "content": "{{ {'failed': true, 'msg': ansible_failed_result.msg | default('')} | to_json }}",
                 "dest": str(res)}}]}])
        r = json.loads(res.read_text())
        return r["failed"], r.get("msg", "")


@unittest.skipIf(shutil.which("ansible-playbook") is None and os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") != "1",
                 "ansible-playbook is not on PATH")
class RolePreflight(unittest.TestCase):
    def test_missing_dir_fails_naming_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "no-such-textfile-dir"
            failed, msg = role_preflight(missing)
            self.assertTrue(failed)
            self.assertIn(str(missing), msg)

    def test_a_file_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "a-file"
            f.write_text("")
            failed, _ = role_preflight(f)
            self.assertTrue(failed)

    def test_existing_dir_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            failed, msg = role_preflight(Path(tmp))
            self.assertFalse(failed, msg)

    def test_a_link_to_a_directory_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "textfile"
            target.mkdir()
            link = Path(tmp) / "link"
            link.symlink_to(target)
            failed, msg = role_preflight(link)
            self.assertFalse(failed, msg)

    def test_a_link_to_nothing_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "link"
            link.symlink_to(Path(tmp) / "no-such-textfile-dir")
            failed, msg = role_preflight(link)
            self.assertTrue(failed)
            self.assertIn(str(link), msg)


@unittest.skipIf(shutil.which("ansible-playbook") is None and os.environ.get("GOAT_TEST_REQUIRE_ANSIBLE") != "1",
                 "ansible-playbook is not on PATH")
class RoleTeardown(unittest.TestCase):
    def test_the_rules_file_is_gone_and_its_neighbour_stays(self):
        task = {k: v for k, v in teardown_rules_task().items() if k != "notify"}
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "rules"
            rules.mkdir()
            (rules / "enrolment-watch.yml").write_text(RULES.read_text())
            (rules / "other.yml").write_text("groups: []\n")
            run_play(tmp, {"enrolment_watch_rules_dir": str(rules)}, [task])
            self.assertEqual([f.name for f in rules.iterdir()], ["other.yml"])

    def test_no_rules_dir_is_not_an_error(self):
        task = {k: v for k, v in teardown_rules_task().items() if k != "notify"}
        with tempfile.TemporaryDirectory() as tmp:
            run_play(tmp, {"enrolment_watch_rules_dir": ""}, [task])
            run_play(tmp, {"enrolment_watch_rules_dir": str(Path(tmp) / "absent")}, [task])


if __name__ == "__main__":
    unittest.main(verbosity=2)
