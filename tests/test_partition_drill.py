#!/usr/bin/env python3
"""ops/e2e/partition-drill.py preflight (gate row I5, the design's gate G4).

The drill admits a person and enrols a machine at each of two sites while they
are cut apart, so it can pass only on a goatnet where the write classes those
writes use are open at every site. The drill file names the classes; preflight
checks each against the goatnet's own group_vars and the gate G3 record in
seconds, before any host is touched, and the drill's record names the step that
stopped it."""
import http.server
import importlib.util
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DRILL = ROOT / "ops/e2e/partition-drill.py"
sys.path.insert(0, str(ROOT / "ops/ansible/tests/island-write-class-g3"))
from g3_checkout import CHANGED, CHANGES, measured_checkout  # noqa: E402
EVERY_CLASS = ["1", "2", "3", "4", "5"]


# The classes the drill's own writes use: intake and the runner's Kratos identity (4),
# approve, claim, result and the portal enrolment (2), setup keys (1).
DRILL_CLASSES = [1, 2, 4]


def run(vars_text, record=None, extra=(), classes=EVERY_CLASS, change=None, measured=True):
    """preflight with `record` (a passed map) as the G3 record of a git
    checkout, measured at its commit, and `change` (g3_checkout.CHANGES) made
    since."""
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "vars.yml").write_text(vars_text)
        (d / "drill.yml").write_text(yaml.safe_dump({} if classes is None else {"write_classes": list(classes)}))
        args = [sys.executable, str(DRILL), "preflight", "--vars", str(d / "vars.yml"), "--record", str(d / "rec"),
                "--drill", str(d / "drill.yml")]
        if record is not None:
            files = measured_checkout(d / "checkout", record["passed"], change, measured) / "files"
            args += ["--g3", str(files / "island-write-class-g3.json")]
        p = subprocess.run(args + list(extra), capture_output=True, text=True, cwd=ROOT)
        rec = json.loads((d / "rec/drill.json").read_text()) if (d / "rec/drill.json").is_file() else None
        return p, rec


def passed(*classes):
    return {"passed": {c: c in classes for c in EVERY_CLASS}}


class Preflight(unittest.TestCase):
    def test_a_goatnet_with_no_class_open_stops_at_preflight_naming_each_class(self):
        p, rec = run("island_write_classes: []\n", passed(*EVERY_CLASS))
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("class 1, 2, 3, 4, 5", p.stderr)
        self.assertIn("island-mode-multi-writer.md", p.stderr)
        self.assertEqual(rec["stopped_at"], "preflight")

    def test_a_listed_class_that_has_not_passed_g3_stops_with_gb_475(self):
        p, rec = run("island_write_classes: [1, 2, 3, 4, 5]\n", passed("1", "2", "4", "5"))
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("GB-475", p.stderr)
        self.assertIn("class 3", p.stderr)
        self.assertNotIn("class 1", p.stderr.split("GB-475", 1)[1])
        self.assertEqual(rec["stopped_at"], "preflight")

    def test_every_class_open_and_passed_clears_preflight(self):
        p, rec = run("island_write_classes: ['1', 2, 3, 4, 5]\n", passed(*EVERY_CLASS))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIsNone(rec["stopped_at"])
        self.assertEqual(rec["steps"][0], {"step": "preflight", "result": "ok", "write_classes": EVERY_CLASS})

    def test_the_record_lists_every_drill_step_and_which_ran(self):
        _, rec = run("island_write_classes: []\n", passed())
        self.assertEqual([s["step"] for s in rec["steps"]],
                         ["preflight", "cut", "admit-a", "admit-b", "enrol-a", "enrol-b", "heal", "agree", "teardown"])
        self.assertEqual({s["result"] for s in rec["steps"][1:]}, {"not run"})
        self.assertRegex(rec["goatcore"], r"^[0-9a-f]{40}$")

    def test_no_g3_record_passes_no_class(self):
        with tempfile.TemporaryDirectory() as d:
            p, rec = run("island_write_classes: [1, 2, 3, 4, 5]\n", None, ["--g3", str(Path(d) / "absent.json")])
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("no gate G3 record", p.stderr)

    def test_a_passed_class_counts_only_on_the_files_it_was_measured_on(self):
        # The record's checkout with a file that decides a harness run changed
        # since measured_at (committed, not committed, a new untracked file, or
        # under a path its filter no longer names) stops preflight.
        for change in CHANGES:
            p, rec = run("island_write_classes: [1, 2, 3, 4, 5]\n", passed(*EVERY_CLASS), change=change)
            self.assertEqual(p.returncode, 3, f"{change}: {p.stderr}")
            self.assertIn("GB-475", p.stderr, change)
            self.assertIn("deciding files changed since the measured commit", p.stderr, change)
            self.assertIn(CHANGED[change], p.stderr, change)
            self.assertEqual(rec["stopped_at"], "preflight", change)
        p, rec = run("island_write_classes: [1, 2, 3, 4, 5]\n", passed(*EVERY_CLASS), measured=False)
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("names no measured commit", p.stderr)

    def test_a_record_outside_a_git_checkout_passes_no_class(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "g3.json").write_text(json.dumps(dict(passed(*EVERY_CLASS), measured_at="a" * 40)))
            p, rec = run("island_write_classes: [1, 2, 3, 4, 5]\n", None, ["--g3", str(Path(d) / "g3.json")])
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("GB-475", p.stderr)

    def test_the_committed_record_and_defaults_stop_the_drill_today(self):
        # What the drill says about a goatnet at main's defaults: the
        # all.yml value, read against the committed G3 record.
        p, rec = run((ROOT / "ops/ansible/group_vars/all.yml").read_text(), extra=())
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertEqual(rec["stopped_at"], "preflight")


class NamedClasses(unittest.TestCase):
    """Preflight requires the classes the drill file names, not all five: the drill runs
    the hour the classes its admission and enrolment use pass gate G3."""

    def test_the_named_classes_clear_preflight_when_only_they_have_passed_g3(self):
        p, rec = run("island_write_classes: [1, 2, 4]\n", passed("1", "2", "4"), classes=DRILL_CLASSES)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIsNone(rec["stopped_at"])
        self.assertEqual(rec["steps"][0], {"step": "preflight", "result": "ok", "write_classes": ["1", "2", "4"]})
        self.assertIn("class 1, 2, 4", p.stderr)

    def test_a_named_class_that_has_not_passed_g3_is_refused(self):
        p, rec = run("island_write_classes: [1, 2, 3, 4]\n", passed("1", "2", "4"), classes=[1, 2, 3, 4])
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("GB-475", p.stderr)
        self.assertIn("class 3", p.stderr)
        self.assertNotIn("class 1", p.stderr.split("GB-475", 1)[1])
        self.assertEqual(rec["stopped_at"], "preflight")

    def test_a_named_class_the_goatnet_does_not_open_is_refused(self):
        p, rec = run("island_write_classes: [1, 2]\n", passed(*EVERY_CLASS), classes=DRILL_CLASSES)
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("does not open class 4", p.stderr)
        self.assertEqual(rec["stopped_at"], "preflight")

    def test_a_drill_file_naming_no_class_is_not_usable(self):
        p, rec = run("island_write_classes: [1, 2, 4]\n", passed(*EVERY_CLASS), classes=None)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("write_classes", p.stderr)
        self.assertEqual(rec["stopped_at"], "drill file")

    def test_a_drill_file_omitting_a_class_the_drills_writes_use_is_not_usable(self):
        p, rec = run("island_write_classes: [1]\n", passed("1"), classes=[1])
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("class 2, 4", p.stderr)
        self.assertEqual(rec["stopped_at"], "drill file")

    def test_a_class_outside_one_to_five_is_not_usable(self):
        p, rec = run("island_write_classes: [1, 2, 4]\n", passed(*EVERY_CLASS), classes=[1, 6])
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("6", p.stderr)
        self.assertEqual(rec["stopped_at"], "drill file")


class Teardown(unittest.TestCase):
    """teardown removes the drill's synthetic administrator and its secrets file,
    through seed-platform-admin.py remove --out, and records the result."""

    def run_teardown(self, stub_exit):
        d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        argv = d / "argv.json"
        stub = d / "seed-stub.py"
        stub.write_text("import json, sys\n"
                        f"json.dump(sys.argv[1:], open({str(argv)!r}, 'w'))\n"
                        f"sys.exit({stub_exit})\n")
        (d / "rec").mkdir()
        (d / "rec/drill.json").write_text(json.dumps({"goatcore": "x", "stopped_at": "preflight",
                                                       "steps": [{"step": "preflight", "result": "stopped"},
                                                                 {"step": "teardown", "result": "not run"}]}))
        p = subprocess.run([sys.executable, str(DRILL), "teardown", "--record", str(d / "rec"), "--seed-tool", str(stub),
                            "--checkout", "/home/lab/goatcore", "--goatnet", "zagros", "--email", "drill-admin@example.org",
                            "--out", "/tmp/platform-admin.json", "--kratos-admin", "http://127.0.0.1:14434",
                            "--kratos-public", "http://127.0.0.1:14433"], capture_output=True, text=True, cwd=ROOT)
        return p, json.loads(argv.read_text()), json.loads((d / "rec/drill.json").read_text())

    def test_teardown_runs_remove_with_the_secrets_file(self):
        p, argv, rec = self.run_teardown(0)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(argv[0], "remove")
        self.assertEqual(argv[argv.index("--out") + 1], "/tmp/platform-admin.json")
        self.assertEqual(argv[argv.index("--email") + 1], "drill-admin@example.org")
        for flag in ("--checkout", "--goatnet", "--kratos-admin", "--kratos-public"):
            self.assertIn(flag, argv)
        self.assertEqual(rec["steps"][-1], {"step": "teardown", "result": "ok"})
        self.assertEqual(rec["steps"][0]["result"], "stopped")

    def test_a_failed_remove_fails_teardown_and_is_recorded(self):
        p, _, rec = self.run_teardown(1)
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(rec["steps"][-1]["step"], "teardown")
        self.assertEqual(rec["steps"][-1]["result"], "failed")
        self.assertIn("seed-platform-admin.py remove", p.stderr)

    def test_run_removes_the_administrator_in_a_finally_when_preflight_stops(self):
        d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        argv = d / "argv.json"
        stub = d / "seed-stub.py"
        stub.write_text(f"import json, sys\njson.dump(sys.argv[1:], open({str(argv)!r}, 'w'))\n")
        (d / "vars.yml").write_text("island_write_classes: []\n")
        (d / "drill.yml").write_text(yaml.safe_dump({"write_classes": DRILL_CLASSES}))
        p = subprocess.run([sys.executable, str(DRILL), "run", "--vars", str(d / "vars.yml"), "--record", str(d / "rec"),
                            "--seed-tool", str(stub), "--checkout", "/home/lab/goatcore", "--goatnet", "zagros",
                            "--email", "drill-admin@example.org", "--out", "/tmp/platform-admin.json",
                            "--kratos-admin", "http://127.0.0.1:14434", "--kratos-public", "http://127.0.0.1:14433",
                            "--drill", str(d / "drill.yml")],
                           capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(p.returncode, 3, p.stderr)
        rec = json.loads((d / "rec/drill.json").read_text())
        self.assertEqual(rec["stopped_at"], "preflight")
        self.assertEqual(rec["steps"][-1], {"step": "teardown", "result": "ok"})
        self.assertEqual(json.loads(argv.read_text())[:1], ["remove"])

    def test_run_reports_a_failed_teardown_even_when_preflight_stopped(self):
        d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        stub = d / "seed-stub.py"
        stub.write_text("import sys\nsys.exit(1)\n")
        (d / "vars.yml").write_text("island_write_classes: []\n")
        (d / "drill.yml").write_text(yaml.safe_dump({"write_classes": DRILL_CLASSES}))
        p = subprocess.run([sys.executable, str(DRILL), "run", "--vars", str(d / "vars.yml"), "--record", str(d / "rec"),
                            "--seed-tool", str(stub), "--checkout", "c", "--goatnet", "zagros", "--email", "e@example.org",
                            "--out", "f", "--kratos-admin", "http://127.0.0.1:1", "--kratos-public", "http://127.0.0.1:2",
                            "--drill", str(d / "drill.yml")],
                           capture_output=True, text=True, cwd=ROOT)
        self.assertNotIn(p.returncode, (0, 3))
        self.assertIn("teardown failed", p.stderr)
        rec = json.loads((d / "rec/drill.json").read_text())
        self.assertEqual(rec["steps"][-1], {"step": "teardown", "result": "failed"})

    def test_with_no_seed_arguments_teardown_runs_no_tool_and_records_not_needed(self):
        # A standing goatnet has no synthetic administrator: seed-platform-admin.py runs only
        # on a goatnet the VM harness built (GB-556), and the drill's steps never use it.
        d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        called = d / "called"
        stub = d / "seed-stub.py"
        stub.write_text(f"open({str(called)!r}, 'w').write('x')\n")
        (d / "rec").mkdir()
        (d / "rec/drill.json").write_text(json.dumps({"goatcore": "x", "stopped_at": None,
                                                       "steps": [{"step": "teardown", "result": "not run"}]}))
        p = subprocess.run([sys.executable, str(DRILL), "teardown", "--record", str(d / "rec"), "--seed-tool", str(stub)],
                           capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(called.exists(), "no seed tool runs when no administrator was named")
        rec = json.loads((d / "rec/drill.json").read_text())
        self.assertEqual(rec["steps"], [{"step": "teardown", "result": "not needed"}])

    def test_some_seed_arguments_but_not_all_is_a_usage_error_before_any_step(self):
        d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (d / "vars.yml").write_text("island_write_classes: [1, 2, 4]\n")
        (d / "drill.yml").write_text(yaml.safe_dump({"write_classes": DRILL_CLASSES}))
        for cmd in ("run", "teardown"):
            args = [sys.executable, str(DRILL), cmd, "--record", str(d / cmd), "--email", "e@example.org", "--out", "f"]
            if cmd == "run":
                args += ["--vars", str(d / "vars.yml"), "--drill", str(d / "drill.yml")]
            p = subprocess.run(args, capture_output=True, text=True, cwd=ROOT)
            self.assertEqual(p.returncode, 2, (cmd, p.stderr))
            self.assertIn("--checkout", p.stderr)
            self.assertIn("--kratos-public", p.stderr)
            self.assertFalse((d / cmd / "drill.json").exists(), f"{cmd} wrote a record before refusing")

    def test_the_default_seed_tool_is_the_one_beside_the_drill(self):
        p = subprocess.run([sys.executable, str(DRILL), "teardown", "--help"], capture_output=True, text=True, cwd=ROOT)
        self.assertIn("ops/e2e/vm/seed-platform-admin.py", p.stdout)


SECRET_MARKS = ("api-key-", "bundle-token-", "console-token-", "portal-token-")


class World:
    """Two stand-in sites, each serving the console's machine API and the portal's machine
    API the drill calls, over one link. A write lands at its own site, and at the other only
    while the link is up; writes made while it is down cross when it returns. The link is
    down while any host holds the drill's DROP rules, which the fake ssh adds and removes as
    the drill's iptables commands ask. An approved proposal reads back onboarded, as the
    site's onboard-runner leaves it once it has minted the person."""

    def __init__(self, d, refuse=None, drop=None, cut_holds=True, lost_after_cut=False, hang_heal=False,
                 mesh_lag=0, down_before=False):
        self.d, self.refuse, self.drop = d, refuse or {}, drop or set()
        self.stores = {"a": {"proposals": {}, "machines": {}}, "b": {"proposals": {}, "machines": {}}}
        self.pending = []
        self.lock = threading.Lock()
        self.rules = d / "rules"
        self.rules.mkdir()
        self.ssh = d / "ssh.py"
        self.ssh_log = d / "ssh.log"
        # The fake ssh: argv is [host, command]. It applies the drill's iptables commands to
        # rules/<host>, and answers a /dev/tcp probe as the link stands.
        self.ssh.write_text(f"""import os, re, sys
host, cmd = sys.argv[1], sys.argv[2]
rules, log, holds = {str(self.rules)!r}, {str(self.ssh_log)!r}, {cut_holds!r}
lost, hang = {lost_after_cut!r}, {hang_heal!r}
# mesh_lag: the probes after a heal that still find the link down, as a mesh tunnel over
# the cut addresses does while it comes back. down_before: the link is down from the start.
lag_f, lag, never = os.path.join(rules, "..", "lag"), {mesh_lag!r}, {down_before!r}
open(log, "a").write(host + "\\t" + cmd + "\\n")
f = os.path.join(rules, host)
cur = open(f).read().splitlines() if os.path.exists(f) else []
down_now = any(open(os.path.join(rules, h)).read().strip() for h in os.listdir(rules))
if lost and down_now and "/dev/tcp/" in cmd:
    sys.exit(255)  # ssh's own code: the host is lost, its command never ran
if hang and "iptables -D" in cmd:
    import time
    time.sleep(5)
for m in re.finditer(r"iptables -([ID]) (\\S+) (.*?)(?=;|&&|$)", cmd):
    rule = m.group(2) + " " + m.group(3).strip()
    if m.group(1) == "I" and rule not in cur:
        cur.append(rule)
    elif m.group(1) == "D" and rule in cur:
        cur.remove(rule)
open(f, "w").write("\\n".join(cur))
if "iptables -D" in cmd:
    open(lag_f, "w").write(str(lag))
if "/dev/tcp/" in cmd:
    # As the drill's probe line prints it: its own verdict, exit 0 either way.
    down = holds and any(open(os.path.join(rules, h)).read().strip() for h in os.listdir(rules))
    left = int(open(lag_f).read()) if os.path.exists(lag_f) else 0
    if not down and left > 0:
        open(lag_f, "w").write(str(left - 1))
        down = True
    print("BLOCKED" if down or never else "REACHED")
""")
        self.servers = {s: self.serve(s) for s in ("a", "b")}

    def link_up(self):
        return not any(p.read_text().strip() for p in self.rules.iterdir())

    def write(self, site, kind, key, value):
        with self.lock:
            self.stores[site][kind][key] = value
            other = "b" if site == "a" else "a"
            if (kind, key) in self.drop:
                return
            if self.link_up():
                self.stores[other][kind][key] = value
            else:
                self.pending.append((other, kind, key, value))

    def flush(self):
        with self.lock:
            if self.link_up():
                for other, kind, key, value in self.pending:
                    self.stores[other][kind][key] = value
                self.pending = []

    def serve(self, site):
        world = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code, doc):
                b = json.dumps(doc).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def authed(self, want):
                if self.headers.get("Authorization") != "Bearer " + want + site:
                    self.reply(401, {"error": {"code": "auth"}})
                    return False
                return True

            def do_GET(self):
                world.flush()
                st = world.stores[site]
                if self.path.startswith("/api/onboard/proposals/"):
                    if not self.authed("console-token-"):
                        return
                    p = st["proposals"].get(self.path.rsplit("/", 1)[1])
                    return self.reply(200, p) if p else self.reply(404, {"error": {"code": "not_found"}})
                if self.path.startswith("/api/machines/"):
                    if not self.authed("portal-token-"):
                        return
                    m = st["machines"].get(self.path.rsplit("/", 1)[1])
                    return self.reply(200, m) if m else self.reply(404, {"error": "not found"})
                self.reply(404, {})

            def do_POST(self):
                world.flush()
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path in world.refuse.get(site, ()):
                    return self.reply(403, {"error": {"code": "class_closed", "message": "refused at " + site}})
                if self.path == "/api/onboard/intake":
                    if not self.authed("console-token-"):
                        return
                    ident = body["manifest"]["identity"]
                    pid = "prop-" + site + "-" + ident["handle"]
                    world.write(site, "proposals", pid, {"id": pid, "status": "proposed", "handle": ident["handle"],
                                                        "email": ident["email"], "env": body.get("env")})
                    return self.reply(201, {"id": pid, "status": "proposed", "handle": ident["handle"]})
                if self.path.startswith("/api/onboard/proposals/") and self.path.endswith("/sponsor-approve"):
                    if not self.authed("console-token-"):
                        return
                    pid = self.path.split("/")[4]
                    if world.stores[site]["proposals"][pid]["status"] != "proposed":
                        return self.reply(409, {"code": "not_pending", "message": "not awaiting sponsor review"})
                    world.write(site, "proposals", pid, dict(world.stores[site]["proposals"][pid], status="sponsor_approved"))
                    return self.reply(200, {"id": pid, "status": "sponsor_approved"})
                if self.path.startswith("/api/onboard/proposals/") and self.path.endswith("/approve"):
                    if not self.authed("console-token-"):
                        return
                    pid = self.path.split("/")[4]
                    # As the console: approve only what a sponsor vouched for.
                    if world.stores[site]["proposals"][pid]["status"] != "sponsor_approved":
                        return self.reply(409, {"code": "not_pending", "message": "proposal is \"proposed\", not sponsor-approved"})
                    # The site's onboard runner claims only its own site's env
                    # (--only-env={{ site_id }}); a proposal for another env stays approved.
                    own = {"a": "zagros", "b": "beta"}[site]
                    p = dict(world.stores[site]["proposals"][pid])
                    p["status"] = "onboarded" if p.get("env") == own else "approved"
                    world.write(site, "proposals", pid, p)
                    return self.reply(200, {"id": pid, "status": "approved"})
                if self.path == "/api/machines/enroll":
                    if not self.authed("portal-token-"):
                        return
                    slot = "slot-" + site + "-" + body["machine_handle"]
                    world.write(site, "machines", slot, {"slot_id": slot, "system_handle": body["machine_handle"],
                                                        "custodian": body["custodian"]})
                    return self.reply(201, {"slot_id": slot, "system_handle": body["machine_handle"],
                                            "api_key": "api-key-" + site, "bundle_token": "bundle-token-" + site})
                self.reply(404, {})

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv

    def close(self):
        for srv in self.servers.values():
            srv.shutdown()
            srv.server_close()

    def drill_file(self, **over):
        sites = []
        for s, name, host, addr in (("a", "zagros", "ubuntu@10.88.0.2", "10.88.0.2"),
                                    ("b", "beta", "ubuntu@10.88.0.3", "10.88.0.3")):
            url = "http://127.0.0.1:%d" % self.servers[s].server_port
            for k in ("console", "portal"):
                (self.d / f"{k}-{s}.token").write_text(f"{k}-token-{s}\n")
            sites.append({"name": name, "host": host, "addresses": [addr], "console": url, "portal": url,
                          "console_token_file": str(self.d / f"console-{s}.token"),
                          "portal_token_file": str(self.d / f"portal-{s}.token")})
        (self.d / "person.json").write_text(json.dumps({"identity": {"handle": "<handle>", "email": "<email>",
                                                                     "name": "Drill Person"}}))
        doc = {"goatnet": "zagros", "manifest": str(self.d / "person.json"), "custodian": "drill-custodian",
               "node_class": "SENSOR-FEED", "autonomy": "manual", "probe_port": 5432, "timeout_s": 3,
               "ssh": [sys.executable, str(self.ssh)], "ssh_timeout_s": 2, "write_classes": DRILL_CLASSES,
               "sites": sites}
        doc.update(over)
        f = self.d / "drill.yml"
        f.write_text(yaml.safe_dump(doc))
        return f


class Steps(unittest.TestCase):
    """The drill after preflight: cut the sites apart, admit a person and enrol a machine at
    each through that site's own console and portal, heal, and check every site holds what
    every site wrote. Against stand-in sites whose replication follows the link."""

    def drill(self, world, drill_file=None, seed=True):
        d = world.d
        (d / "vars.yml").write_text("island_write_classes: [1, 2, 3, 4, 5]\n")
        g3 = measured_checkout(d / "checkout", passed(*EVERY_CLASS)["passed"]) / "files/island-write-class-g3.json"
        stub = d / "seed-stub.py"
        stub.write_text("import sys\n")
        seed_args = ["--seed-tool", str(stub), "--checkout", "c", "--goatnet", "zagros",
                     "--email", "drill-admin@example.org", "--out", "f",
                     "--kratos-admin", "http://127.0.0.1:1", "--kratos-public", "http://127.0.0.1:2"] if seed else []
        p = subprocess.run([sys.executable, str(DRILL), "run", "--vars", str(d / "vars.yml"), "--g3", str(g3),
                            "--record", str(d / "rec"), "--drill", str(drill_file or world.drill_file()), *seed_args],
                           capture_output=True, text=True, cwd=ROOT, timeout=120)
        rec = json.loads((d / "rec/drill.json").read_text())
        return p, rec, {s["step"]: s for s in rec["steps"]}

    def world(self, **kw):
        w = World(Path(self.enterContext(tempfile.TemporaryDirectory())), **kw)
        self.addCleanup(w.close)
        return w

    def test_the_drill_passes_when_each_side_admits_and_enrols_while_cut_and_the_sites_agree(self):
        w = self.world()
        p, rec, st = self.drill(w)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIsNone(rec["stopped_at"])
        self.assertEqual([s["result"] for s in rec["steps"]], ["ok"] * 9, rec["steps"])
        # Each side's admission and enrolment stayed at that side while cut: the drill read it
        # absent at the other site before the heal.
        for s, other in (("a", "beta"), ("b", "zagros")):
            self.assertEqual(st["admit-" + s]["absent_at"], other)
            self.assertEqual(st["enrol-" + s]["absent_at"], other)
        # After the heal every site holds both people (onboarded) and both machines.
        for s in ("a", "b"):
            self.assertEqual({p["status"] for p in w.stores[s]["proposals"].values()}, {"onboarded"})
            self.assertEqual(len(w.stores[s]["proposals"]), 2)
            self.assertEqual(len(w.stores[s]["machines"]), 2)
        self.assertEqual(len(st["agree"]["checked"]), 8, st["agree"])
        # The link is back: no drill rule left on either host.
        self.assertTrue(w.link_up())

    def test_on_a_goatnet_with_no_synthetic_administrator_a_passing_drill_exits_0(self):
        w = self.world()
        p, rec, st = self.drill(w, seed=False)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIsNone(rec["stopped_at"])
        self.assertEqual([s["result"] for s in rec["steps"]], ["ok"] * 8 + ["not needed"], rec["steps"])
        self.assertTrue(w.link_up())

    def test_the_cut_names_every_peer_address_and_is_tagged_for_the_heal(self):
        w = self.world()
        self.drill(w)
        log = w.ssh_log.read_text()
        for host, peer in (("ubuntu@10.88.0.2", "10.88.0.3"), ("ubuntu@10.88.0.3", "10.88.0.2")):
            lines = [l for l in log.splitlines() if l.startswith(host + "\t") and "iptables -I" in l]
            self.assertTrue(lines, log)
            self.assertIn(peer, lines[0])
            self.assertIn("goat-partition-drill", lines[0])

    def test_no_credential_reaches_the_record_or_the_output(self):
        w = self.world()
        p, rec, _ = self.drill(w)
        text = json.dumps(rec) + p.stdout + p.stderr
        for mark in SECRET_MARKS:
            self.assertNotIn(mark, text)

    def test_a_cut_that_does_not_hold_stops_the_drill_and_the_link_is_still_restored(self):
        w = self.world(cut_holds=False)
        p, rec, st = self.drill(w)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(rec["stopped_at"], "cut")
        self.assertIn("10.88.0.3", st["cut"]["why"])
        self.assertEqual(st["heal"]["result"], "ok")
        self.assertEqual(st["admit-a"]["result"], "not run")
        self.assertEqual(st["teardown"]["result"], "ok")
        self.assertEqual(w.stores["a"]["proposals"], {}, "nothing is admitted on a goatnet the drill could not cut")

    def test_a_site_that_refuses_the_admission_stops_the_drill_the_link_is_restored(self):
        w = self.world(refuse={"b": ["/api/onboard/intake"]})
        p, rec, st = self.drill(w)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(rec["stopped_at"], "admit-b")
        self.assertIn("403", st["admit-b"]["why"])
        self.assertIn("class_closed", st["admit-b"]["why"])
        self.assertEqual(st["admit-a"]["result"], "ok")
        self.assertEqual(st["heal"]["result"], "ok")
        self.assertEqual(st["agree"]["result"], "not run")
        self.assertTrue(w.link_up())

    def test_each_admission_is_vouched_for_before_it_is_approved(self):
        w = self.world()
        p, rec, st = self.drill(w)
        self.assertEqual(st["admit-a"]["result"], "ok", st["admit-a"].get("why"))
        self.assertEqual(st["admit-b"]["result"], "ok", st["admit-b"].get("why"))

    def test_each_admission_names_its_own_site_so_that_sites_runner_mints_it(self):
        w = self.world()
        p, rec, st = self.drill(w)
        self.assertEqual(st["admit-b"]["result"], "ok", st["admit-b"].get("why"))
        # Each store holds both proposals after the heal; each was made at its own site.
        envs = {k: v["env"] for k, v in w.stores["b"]["proposals"].items()}
        self.assertEqual({k.split("-")[1]: e for k, e in envs.items()}, {"a": "zagros", "b": "beta"}, envs)

    def test_the_cut_drops_container_traffic_too(self):
        # Docker routes a container's traffic through FORWARD, past INPUT and OUTPUT:
        # without FORWARD rules the postgres containers keep replicating through the cut.
        spec = importlib.util.spec_from_file_location("pd", DRILL)
        pd = importlib.util.module_from_spec(spec); spec.loader.exec_module(pd)
        got = {tuple(r.split()[:3]) for r in pd.rules({"addresses": ["10.88.0.3"]})}
        self.assertEqual(got, {("INPUT", "-s", "10.88.0.3"), ("OUTPUT", "-d", "10.88.0.3"),
                               ("FORWARD", "-s", "10.88.0.3"), ("FORWARD", "-d", "10.88.0.3")})

    def test_a_refused_vouch_stops_the_drill_naming_it(self):
        w = self.world(refuse=_RefuseSuffix("a", "/sponsor-approve"))
        p, rec, st = self.drill(w)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(rec["stopped_at"], "admit-a")
        self.assertIn("sponsor-approve", st["admit-a"]["why"])
        self.assertTrue(w.link_up())

    def test_sites_that_do_not_agree_after_the_heal_fail_the_drill_naming_what_is_missing_where(self):
        w = self.world(drop=_DropB())
        p, rec, st = self.drill(w)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(rec["stopped_at"], "agree")
        self.assertIn("zagros", st["agree"]["why"])
        self.assertIn("slot-b-", st["agree"]["why"])

    def test_a_drill_file_missing_a_site_field_is_refused_before_any_host_is_touched(self):
        w = self.world()
        f = w.drill_file()
        doc = yaml.safe_load(f.read_text())
        del doc["sites"][1]["addresses"]
        f.write_text(yaml.safe_dump(doc))
        p, rec, st = self.drill(w, f)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("addresses", p.stderr)
        self.assertFalse(w.ssh_log.exists(), "no host was touched")
        self.assertEqual(st["cut"]["result"], "not run")
        self.assertEqual(st["teardown"]["result"], "ok")

    def test_a_host_lost_after_the_cut_is_not_a_cut_that_holds(self):
        # ssh exits 255 when it loses the host: no verdict line, so the drill cannot say the
        # cut holds; it stops at cut and still tries the heal.
        w = self.world(lost_after_cut=True)
        p, rec, st = self.drill(w)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(rec["stopped_at"], "cut")
        self.assertIn("255", st["cut"]["why"])
        self.assertNotEqual(st["heal"]["result"], "not run")
        self.assertIn("iptables -D", w.ssh_log.read_text())
        self.assertEqual(st["admit-a"]["result"], "not run")

    def test_the_heal_waits_for_a_link_that_comes_back_some_seconds_after_the_rules_go(self):
        # The sites' mesh tunnel rides the addresses the cut dropped: the first probes
        # after the rules go still find the other site unreached.
        w = self.world(mesh_lag=3)
        p, rec, st = self.drill(w)
        self.assertEqual(st["heal"]["result"], "ok", st["heal"].get("why"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(st["agree"]["result"], "ok")

    def test_a_link_that_never_comes_back_fails_the_heal_after_timeout_s(self):
        w = self.world(mesh_lag=1000)
        p, rec, st = self.drill(w)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(st["heal"]["result"], "failed")
        self.assertIn("after 3 s", st["heal"]["why"])
        self.assertIn("BLOCKED", st["heal"]["why"])

    def test_sites_that_do_not_reach_each_other_before_the_cut_stop_the_drill_at_cut(self):
        w = self.world(down_before=True)
        p, rec, st = self.drill(w)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(rec["stopped_at"], "cut")
        self.assertIn("before the cut", st["cut"]["why"])
        self.assertEqual(st["admit-a"]["result"], "not run")
        self.assertEqual(w.stores["a"]["proposals"], {}, "nothing is admitted on a goatnet whose link was already down")

    def test_a_heal_that_times_out_is_recorded_failed(self):
        w = self.world(hang_heal=True)
        p, rec, st = self.drill(w)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(st["heal"]["result"], "failed")
        self.assertIn("timed out", st["heal"]["why"])
        self.assertEqual(st["teardown"]["result"], "ok")

    def refused_file(self, edit):
        w = self.world()
        f = w.drill_file()
        doc = yaml.safe_load(f.read_text())
        edit(doc)
        f.write_text(yaml.safe_dump(doc))
        p, _, _ = self.drill(w, f)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertFalse(w.ssh_log.exists(), "no host was touched")
        return p.stderr

    def test_a_network_is_not_an_address(self):
        self.assertIn("10.88.0.0/24", self.refused_file(lambda d: d["sites"][1].update(addresses=["10.88.0.0/24"])))

    def test_an_address_that_is_not_one_is_refused(self):
        self.assertIn("beta-core", self.refused_file(lambda d: d["sites"][1].update(addresses=["beta-core"])))

    def test_the_drill_machines_own_address_is_refused(self):
        self.assertIn("127.0.0.1", self.refused_file(lambda d: d["sites"][0].update(addresses=["127.0.0.1"])))

    def test_a_probe_port_must_be_a_port(self):
        self.assertIn("probe_port", self.refused_file(lambda d: d.update(probe_port="spock")))

    def test_a_host_must_name_its_user(self):
        self.assertIn("user@host", self.refused_file(lambda d: d["sites"][0].update(host="10.88.0.2")))

    def test_the_record_and_the_docs_name_what_a_run_leaves_on_the_goatnet(self):
        w = self.world()
        _, rec, st = self.drill(w)
        left = rec["left_on_goatnet"]
        self.assertEqual(sorted(left["people"]), sorted(st[k]["handle"] + "@example.org" for k in ("admit-a", "admit-b")))
        self.assertEqual(sorted(left["machines"]), sorted(st[k]["slot"] for k in ("enrol-a", "enrol-b")))
        row = next(l for l in (ROOT / "docs/design/goatbuilder-v1-gate.md").read_text().splitlines() if l.startswith("| I5 "))
        self.assertIn("each run leaves", row)


class _DropB:
    """Drops every machine enrolled at site b from replication."""

    def __contains__(self, item):
        kind, key = item
        return kind == "machines" and key.startswith("slot-b-")


class _RefuseSuffix:
    """Refuses at one site every path ending in a suffix (the refuse map's shape)."""

    def __init__(self, site, suffix):
        self.site, self.suffix = site, suffix

    def get(self, site, default=()):
        return _Ends(self.suffix) if site == self.site else default


class _Ends:
    def __init__(self, suffix):
        self.suffix = suffix

    def __contains__(self, path):
        return path.endswith(self.suffix)


if __name__ == "__main__":
    unittest.main()
