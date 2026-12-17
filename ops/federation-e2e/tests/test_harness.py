#!/usr/bin/env python3
"""The federation e2e harness, checked without Docker (CI: check-federation-e2e-harness.sh).

    python3 ops/federation-e2e/tests/test_harness.py

1. The catalog: unique scenario ids, every unit it names exists as units/<unit>.sh, every
   scenario has a pass condition, runs_where is ci or local, every check names a step.
2. The outcome rules of lib/verdict.py on synthetic records: a passing step is PASS, a failing
   one FAIL; a unit that stopped makes its later checks BLOCKED; a unit not run is SKIP; a
   mark carries its outcome and reason; a required BLOCKED or SKIP never exits 0; a scenario
   whose required checks are all NOT APPLICABLE is NOT APPLICABLE; the result validates
   against result.schema.json.
3. lib/handoff.py on the two-driver contract's own hand-off object: it reads a stop's hand-off
   and an edge run's way back, refuses a confirm code that is not the result's, fills only
   whole-element tokens, and finds each command quoted in the person's text.
4. lib/srctree.sh on a worktree that has just fetched a commit no ref holds, its objects
   loose: the clone build() makes is checked out at that commit and holds every object of it,
   so the commit stays readable after the source repository drops those loose objects; and a
   clone an earlier run left without a checkout is made again, not reused. The same from a
   shallow source repository, where git ignores --shared and --local: the clone gets no
   alternates and only the objects the source's refs reach. A sha that is not 40 lowercase
   hex (an empty one names the directory of every cached tree) is refused before anything is
   removed.
5. lib/srctree.sh's src_clone_ref, the clone the preview, the reverts and the upgrade unit
   check out a ref in: it owns its objects, so it keeps a commit after the source drops that
   commit's loose objects; it checks out a tag; a shallow source, whose history the merges
   and reverts read, is refused before anything is removed. No script of the harness makes a
   --shared clone.
6. lib/samples.py, the reader of the key-rotation scenario (federation-key-rotation.md §6):
   its recorder keeps each event's key under the flow's prefix and skips everything else; its check passes a step
   where every number arrived on time, fails a missing number and a refused release, fails
   a late number in a step with no gap, and with --gap passes a step whose numbers all
   arrived late, naming the gap, and fails one with a number lost, naming the gap's length.
   Every check units/rotation.sh marks for a refused key (rot_checks) is a check of the
   key-rotation scenario, so a refusal can never mark a check the catalog does not hold.
   Before the first key turns, units/rotation.sh journals both sides' confirmations (phases
   5 and 6, with the partner's key, its CA fingerprint and our agreement's digest), as the
   partner's step after a transport rotation does. Every file in units/rotation-keys.d/
   is read in name order, none when the directory is empty or absent; a key whose file
   defines rot_partner_step_<key> has that function run as the partner's step, in place
   of the unit's own step or BLOCKED mark for that key. The leaves leg runs phase 10's
   admission on the rotating side (the setup's review_and_admit) and then phases 11 to 13,
   each its own step, before acceptance; samples-<key> takes --gap for leaves, carrier,
   transport, ca and ca-gap. drive_rotate passes a key's stage words after it (ROT_ARGS),
   and none for a key without them; units/rotation-keys.d/ca.sh gives ca's announce
   --next-ca and ca-gap's gap --compromised --next-ca, runs switch and then retire after the
   partner's step, resumes the gap after the partner takes our package, gives the partner
   one --partner-ca-fingerprint per CA our package names, and asks for package v2 on both
   sides (units/nohand.sh, NH_PACKAGE_<side>). units/rotation-keys.d/signing.sh gives
   signing --new-seed, makes the rotating side's seed a writable copy that its edge group
   declares and every drive names (lib/engine.sh fe2e_signing_key), mints the new seed and
   its verifying key, and runs the partner's step from phase 5 with that key and our new
   package's digest; partner-keyring passes only when the partner's keyring holds it.
7. lib/hostfw.sh's edge values, rendered by roles/goat-host-firewall and read by
   lib/fwdeclared.py: the probe sessions' REST ports (PL_PORT to PL_PORT+2) are admitted
   from the docker host and from the ops host, the driver's address when FE2E_DRIVER is
   workspace (a driver on the edge reaches them over loopback), and not from an address the
   values do not name.
8. lib/joinsite.py, the judge of the join-site-plan scenario: a service declared on the node
   that a plan command builds there, or that the plan names, passes; one built only on
   another node, one neither built nor named (SILENT), and one both built and named (BOTH)
   fail; a model that places nothing on the node fails.
9. lib/joinsite_lab.py, the join-site-hosts lab: layout on the tree's fixture leaves two sites
   (alpha's node named mgmt-alpha-01, gamma's gamma-core-1) at the given addresses, with beta
   and delta gone and alpha's signal federation declared off; reach passes a plan whose
   targets are the lab's, and fails one that names the fixture's documentation address, a
   limit outside the lab, or no command at all.
10. The units that stage a probe launcher's folder (units/bilateral.sh, units/onecmd.sh,
    units/nohand-loop.sh) leave its private keys 0600 and open only its certificates to
    0644: no unit makes the whole folder world-readable.
11. lib/burst.py, the lane-pacing burst (ADR 1244), on two receiving-edge logs recorded in the
   shape the lab's edge router writes (tests/fixtures/edge-burst-*.log): `edge` counts a
   burst key as crossed only from its ingress allow on the partner link, never from the
   core link or another run's prefix, counts each downsampling drop of a burst key, gives
   the smallest gap between crossings, and counts the samples that crossed out of put order;
   `judge` passes a paced burst only when every sample crossed in put order and was stored
   with no drop at the edge, no queue_full drop at the sender and no gap under 1/hz, fails
   an unpaced one naming the drops, fails a reordered one naming the first sample out of
   order, and in the overflow case
   passes only when the sender counted what the edge never saw and warned; `metric` sums the
   republisher's queue_full series; `hz` reads the lane's rule from the edge config.
12. live-host.sh `images` and live.sh `--images-present`: an image already held at its digest
    is used as it is and never pulled, one not held is pulled, and the zenoh image is held to
    its pinned digest either way; with `--images-present`, live.sh needs no token and logs no
    host in, and without it, a missing token is still refused. FED_LIVE_PORT_BASE_PASTURE and
    _MEADOW move the laptop's forwards. prereqs keeps a Docker with its compose plugin that the
    host already runs; where there is none it installs Docker's own packages, the docker-engine
    role's list from Docker's repository under the role's pinned key, never Ubuntu's docker.io,
    which conflicts with them when the host later joins a goatnet. reset takes off everything a
    run puts on a host: the bundle units by any partner's name, the core address unit and its
    interface fed-core0, and the republisher's container.
    clone turns auto gc off in the repository it removes, between its init and its commit.
    collect prints the driver's step logs whole.
13. Phase 14 on the host (lib/engine.sh's accept_as, units/solo.sh's accept_solo) runs
    goatbuilder at verbose, where it prints the acceptance-counts line the checks read,
    unless the caller set GOATBUILDER_LEVEL; under env run as under run.sh.
14. run.sh --prepare-only, which needs no Docker, runs no docker command, at exit either:
    run with a recording stand-in for docker and a goatbuilder that refuses everything,
    the stand-in records no call. The negative control, the same run without
    --prepare-only's exit path (KEEP unset, its teardown run directly), does record one.
15. With FE2E_CORE=role, lib/engine.sh's start_core_role declares the CA root it places at
    ops/enrollment/ca/<site>/root-cert.pem through the trunk (core_declare) and writes nothing
    into the controller's checkout itself, so a two-driver phase 1 finds the checkout clean.
Exit 0 when all hold; prints one line per failure otherwise.
"""
import pathlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FAIL = []


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_yaml(path):
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write_text(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def check(cond, what):
    if not cond:
        FAIL.append(what)


def catalog_checks():
    cat = read_yaml(os.path.join(ROOT, "scenarios", "catalog.yaml"))
    ids = [s["id"] for s in cat["scenarios"]]
    check(len(ids) == len(set(ids)), "catalog: duplicate scenario ids")
    for s in cat["scenarios"]:
        check(bool((s.get("pass_condition") or "").strip()), f"catalog: {s['id']} has no pass condition")
        check(s.get("runs_where", "local") in ("ci", "local"), f"catalog: {s['id']} runs_where is not ci or local")
        units = s.get("unit")
        units = list(units.values()) if isinstance(units, dict) else ([units] if units else [])
        if not s.get("not_built"):
            check(bool(units), f"catalog: {s['id']} is built but names no unit")
        for u in units:
            check(os.path.exists(os.path.join(ROOT, "units", f"{u}.sh")), f"catalog: {s['id']} names unit {u}, no units/{u}.sh")
        for c in s.get("checks", []):
            check(bool(c.get("step")), f"catalog: {s['id']}.{c.get('id')} names no step")


def backout_edge_check():
    """The back-out removes the peering's entry from the edge's host firewall and,
    with no peering left, unloads the baseline (roles/goat-host-firewall/tasks/
    absent.yml, docs/design/peering-host-firewall.md "Taking a peering out"), so
    back-out-to-before holds the edge to its snapshot like the core: the edge check
    is required, and the scenario records no known failure."""
    cat = read_yaml(os.path.join(ROOT, "scenarios", "catalog.yaml"))
    sc = next((s for s in cat["scenarios"] if s["id"] == "back-out-to-before"), None)
    check(sc is not None, "catalog: no back-out-to-before scenario")
    if sc is None:
        return
    check(not sc.get("known_failure"), "catalog: back-out-to-before still records a known failure")
    by = {c["id"]: c for c in sc.get("checks", [])}
    for cid in ("edge-as-before", "core-as-before"):
        check(cid in by, f"catalog: back-out-to-before has no {cid} check")
        check(by.get(cid, {}).get("required", True) is not False, f"catalog: back-out-to-before's {cid} check is not required")


def write(d, name, rows):
    with open(os.path.join(d, name), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def step(n, name, status):
    return {"n": n, "name": name, "status": status, "command": ["true"], "exit": 0 if status == "pass" else 1,
            "expected_exit": 0, "duration_s": 0.1, "started": "2026-01-01T00:00:00Z", "log": f"{n:02d}-{name}.log"}


def verdict_checks():
    cat = {"schema": "fed-e2e-catalog/1", "params": {"A": "xaa"}, "scenarios": [
        {"id": "all-pass", "title": "t", "unit": "u1", "pass_condition": "p", "checks": [{"id": "a", "step": "s-{A}-a"}]},
        {"id": "one-fails", "title": "t", "unit": "u1", "pass_condition": "p", "checks": [{"id": "a", "step": "s-{A}-a"}, {"id": "b", "step": "s-b"}]},
        {"id": "stopped", "title": "t", "unit": "u2", "pass_condition": "p", "checks": [{"id": "c", "step": "s-c"}]},
        {"id": "not-run", "title": "t", "unit": "u3", "pass_condition": "p", "checks": [{"id": "d", "step": "s-d"}]},
        {"id": "excluded", "title": "t", "unit": "u1", "pass_condition": "p", "checks": [{"id": "e", "step": "s-e"}]},
        {"id": "optional-fail", "title": "t", "unit": "u1", "pass_condition": "p", "checks": [{"id": "a", "step": "s-{A}-a"}, {"id": "f", "step": "s-b", "required": False}]},
        {"id": "mark-beats-pass", "title": "t", "unit": "u1", "pass_condition": "p", "checks": [{"id": "g", "step": "s-xaa-a"}]},
        {"id": "fail-beats-mark", "title": "t", "unit": "u1", "pass_condition": "p", "checks": [{"id": "h", "step": "s-b"}]},
    ]}
    with tempfile.TemporaryDirectory() as t:
        cp = os.path.join(t, "catalog.yaml")
        write_text(cp, yaml.safe_dump(cat))
        u1, u2 = os.path.join(t, "u1"), os.path.join(t, "u2")
        os.makedirs(u1); os.makedirs(u2)
        write(u1, "report.jsonl", [step(1, "s-xaa-a", "pass"), step(2, "s-b", "fail")])
        write(u1, "marks.jsonl", [{"check": "excluded.e", "outcome": "NOT APPLICABLE", "reason": "agreement offers no such flow"},
                                  {"check": "mark-beats-pass.g", "outcome": "NOT APPLICABLE", "reason": "nothing to exercise on this host"},
                                  {"check": "fail-beats-mark.h", "outcome": "BLOCKED", "reason": "an excuse"}])
        write_text(os.path.join(u2, "stopped.json"), json.dumps({"reason": "probe did not come up"}))
        out = os.path.join(t, "r.json")
        p = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "verdict.py"), "--catalog", cp, "--record", u1, "--record", u2,
                            "--ref-name", "fixture", "--ref-sha", "0" * 40, "--avenue", "goatbuilder", "--out", out],
                           capture_output=True, text=True)
        check(os.path.exists(out), f"verdict wrote no result: {p.stderr[-300:]}")
        if not os.path.exists(out):
            return
        r = read_json(out)
        by = {s["id"]: s for s in r["scenarios"]}
        want = {"all-pass": "PASS", "one-fails": "FAIL", "stopped": "BLOCKED", "not-run": "SKIP", "excluded": "NOT APPLICABLE", "optional-fail": "PASS",
                "mark-beats-pass": "NOT APPLICABLE", "fail-beats-mark": "FAIL"}
        for k, v in want.items():
            check(by[k]["outcome"] == v, f"verdict: {k} is {by[k]['outcome']}, want {v}")
        check(by["excluded"]["checks"][0]["reason"] == "agreement offers no such flow", "verdict: a mark lost its reason")
        check(p.returncode == 1 and r["verdict"]["exit"] == 1, "verdict: a required FAIL, BLOCKED or SKIP exited 0")
        # Only passing and excluded scenarios: exit 0.
        p2 = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "verdict.py"), "--catalog", cp, "--record", u1, "--only", "all-pass,excluded,optional-fail",
                             "--ref-name", "fixture", "--ref-sha", "0" * 40, "--avenue", "goatbuilder", "--out", out], capture_output=True, text=True)
        check(p2.returncode == 0, "verdict: PASS and NOT APPLICABLE only did not exit 0")
        # A ref that did not build: every scenario BLOCKED with the reason, and a non-zero exit.
        p4 = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "verdict.py"), "--catalog", cp, "--record", u1,
                             "--blocked-all", "the tools did not build", "--harness-fp", "abc123",
                             "--ref-name", "fixture", "--ref-sha", "0" * 40, "--avenue", "goatbuilder", "--out", out + ".4"], capture_output=True, text=True)
        r4 = read_json(out + ".4") if os.path.exists(out + ".4") else {"scenarios": []}
        check(p4.returncode == 1 and r4["scenarios"] and all(x["outcome"] == "BLOCKED" for x in r4["scenarios"]), "verdict: --blocked-all did not make every scenario BLOCKED")
        check(r4.get("harness", {}).get("fingerprint") == "abc123", "verdict: the harness fingerprint is not in the result")
        check("directory" not in r4, "verdict: a result on the pinned directory carries a directory field")
        # A directory built from a saltlick commit is named in the result.
        p5 = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "verdict.py"), "--catalog", cp, "--record", u1,
                             "--directory-ref", "origin/example", "--directory-sha", "1" * 40,
                             "--ref-name", "fixture", "--ref-sha", "0" * 40, "--avenue", "goatbuilder", "--out", out + ".5"], capture_output=True, text=True)
        r5 = read_json(out + ".5") if os.path.exists(out + ".5") else {}
        check(r5.get("directory") == {"ref": "origin/example", "sha": "1" * 40}, "verdict: --directory-ref is not in the result: " + p5.stderr[-300:])
        # A mark may not say PASS or FAIL.
        write(u2, "marks.jsonl", [{"check": "stopped.c", "outcome": "PASS", "reason": "trust me"}])
        p3 = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "verdict.py"), "--catalog", cp, "--record", u2,
                             "--ref-name", "fixture", "--ref-sha", "0" * 40, "--avenue", "goatbuilder", "--out", out + ".3"], capture_output=True, text=True)
        check(p3.returncode != 0 and "may say only" in p3.stderr + p3.stdout, "verdict: a PASS mark was accepted")
        try:
            import jsonschema
            jsonschema.validate(read_json(out), read_json(os.path.join(ROOT, "result.schema.json")))
        except ImportError:
            FAIL.append("jsonschema is not installed")


def handoff_checks():
    """lib/handoff.py on the contract's own hand-off object (federation-two-drivers.md)."""
    h = os.path.join(ROOT, "lib", "handoff.py")
    run = lambda *a: subprocess.run([sys.executable, h, *a], capture_output=True, text=True)
    with tempfile.TemporaryDirectory() as d:
        stop = {"ok": True, "handoff": {"phase": 3, "code": "GB-NNN", "run_on": "edge",
                "command": ["goatbuilder", "federate", "xab", "--side", "edge", "--from", "3", "--to", "3",
                            "--expect-commit", "c" * 40],
                "commit": "c" * 40, "carry": [], "result": "handoff/3/edge-half.json",
                "import": ["goatbuilder", "federate", "import", "xab", "3", "{result}", "--sha256", "{code}"],
                "then": ["goatbuilder", "federate", "xab", "--from", "3"]}}
        write_text(os.path.join(d, "stop.json"), json.dumps(stop))
        r = run("next", os.path.join(d, "stop.json"))
        check(r.returncode == 0 and json.loads(r.stdout)["run_on"] == "edge", f"handoff next reads the stop: {r.stderr.strip()}")
        nocommit = json.loads(json.dumps(stop)); del nocommit["handoff"]["commit"]
        write_text(os.path.join(d, "nocommit.json"), json.dumps(nocommit))
        r = run("next", os.path.join(d, "nocommit.json"))
        check(r.returncode == 2, "handoff next refuses an edge hand-off that names no commit")
        badcarry = json.loads(json.dumps(stop)); badcarry["handoff"]["carry"] = [{"file": "agreement.json", "sha256": "a" * 64}]
        write_text(os.path.join(d, "badcarry.json"), json.dumps(badcarry))
        r = run("next", os.path.join(d, "badcarry.json"))
        check(r.returncode == 2, "handoff next refuses a carry entry without in: checkout|work")
        okcarry = json.loads(json.dumps(stop)); okcarry["handoff"]["carry"] = [{"file": "agreement.json", "in": "work", "sha256": "a" * 64}]
        write_text(os.path.join(d, "okcarry.json"), json.dumps(okcarry))
        r = run("next", os.path.join(d, "okcarry.json"))
        check(r.returncode == 0, f"handoff next reads a work carry entry: {r.stderr.strip()}")
        write_text(os.path.join(d, "none.json"), json.dumps({"ok": True}))
        r = run("next", os.path.join(d, "none.json"))
        check(r.returncode == 0 and json.loads(r.stdout)["run_on"] is None, "handoff next: a report without a hand-off is none")
        sha = "ab12" * 16
        code = " ".join(sha[:32][i:i + 4] for i in range(0, 32, 4))
        way = {"handoff": {"phase": 3, "code": "GB-NNN", "run_on": "controller", "command": None,
               "result_path": "/var/lib/goat-federation/xab/handoff/3/edge-half.json", "result_sha256": sha,
               "confirm_code": code, "import": ["goatbuilder", "federate", "import", "xab", "3", "{result}", "--sha256", code],
               "then": ["goatbuilder", "federate", "xab", "--from", "3"]}}
        write_text(os.path.join(d, "way.json"), json.dumps(way))
        r = run("wayback", os.path.join(d, "way.json"))
        check(r.returncode == 0 and json.loads(r.stdout)["confirm_code"] == code, f"handoff wayback reads the edge's code: {r.stderr.strip()}")
        way["handoff"]["confirm_code"] = "0000 " * 8
        write_text(os.path.join(d, "bad.json"), json.dumps(way))
        r = run("wayback", os.path.join(d, "bad.json"))
        check(r.returncode == 2, "handoff wayback refuses a confirm code that is not the result's")
        # goatbuilder writes result_sha256 as sha256:<hex>, as in its journal and carry entries.
        way["handoff"]["confirm_code"], way["handoff"]["result_sha256"] = code, "sha256:" + sha
        write_text(os.path.join(d, "way2.json"), json.dumps(way))
        r = run("wayback", os.path.join(d, "way2.json"))
        check(r.returncode == 0 and json.loads(r.stdout)["confirm_code"] == code, f"handoff wayback refuses goatbuilder's sha256:<hex>: {r.stderr.strip()}")
        way["handoff"]["confirm_code"] = "0000 " * 8
        write_text(os.path.join(d, "bad2.json"), json.dumps(way))
        r = run("wayback", os.path.join(d, "bad2.json"))
        check(r.returncode == 2, "handoff wayback refuses a confirm code that is not a sha256:<hex> result's")
        r = run("fill", json.dumps(stop["handoff"]["import"]), "--result", "/tmp/r.json", "--code", code)
        check(r.returncode == 0 and json.loads(r.stdout)[5:] == ["/tmp/r.json", "--sha256", code], f"handoff fill replaces whole-element tokens: {r.stderr.strip()}")
        r = run("fill", json.dumps(["x", "--file={result}"]), "--result", "/tmp/r.json")
        check(r.returncode == 2, "handoff fill refuses a token inside an element")
        write_text(os.path.join(d, "text.txt"), "continue on the edge driver:\n  goatbuilder federate xab --side edge --from 3 --to 3 --expect-commit " + "c" * 40 + "\n")
        r = run("text-holds", os.path.join(d, "text.txt"), json.dumps(stop["handoff"]["command"]))
        check(r.returncode == 0, f"handoff text-holds finds the quoted argv: {r.stderr.strip()}")
        r = run("text-holds", os.path.join(d, "text.txt"), json.dumps(stop["handoff"]["then"]))
        check(r.returncode == 2, "handoff text-holds refuses a text that lacks the argv")


def fwdeclared_checks():
    """lib/fwdeclared.py: the ports a goat-host-firewall rule set admits from one source."""
    ruleset = """table inet goat_host_firewall
delete table inet goat_host_firewall
table inet goat_host_firewall {
  chain input {
    type filter hook input priority filter; policy drop;
    iifname "lo" accept comment "loopback"
    udp sport 67 udp dport 68 accept comment "dhcp-client"
    iifname "br-*" accept comment "container-bridges"
    ip saddr { 198.51.100.10/32 } tcp dport { 22 } accept comment "ssh-management"
    ip saddr { 192.0.2.10 } udp dport { 51820 } accept comment "wg-fed0/tunnel"
    iifname "wg-fed0" ip saddr { 169.254.10.0 } tcp dport { 7448 } accept comment "wg-fed0/edge-router"
    tcp dport { 7447 } accept comment "fabric-tls"
    counter drop comment "default-deny"
  }
  chain published_new {
    ip saddr { 203.0.113.5/32 } meta l4proto tcp ct original proto-dst { 9999 } accept comment "other"
  }
}
"""
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "ruleset.nft")
        write_text(f, ruleset)

        def run(saddr, iif):
            p = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "fwdeclared.py"), "--ruleset", f, "--saddr", saddr, "--iif", iif],
                               capture_output=True, text=True)
            return json.loads(p.stdout) if p.returncode == 0 else None

        r = run("198.51.100.10", "eth0")
        check(r and r["tcp"] == [22, 7447] and r["udp"] == [], f"fwdeclared: management source got {r and (r['tcp'], r['udp'])}")
        r = run("169.254.10.0", "wg-fed0")
        check(r and r["tcp"] == [7447, 7448], f"fwdeclared: the far link address on the tunnel got {r and r['tcp']}")
        r = run("169.254.10.0", "eth0")
        check(r and r["tcp"] == [7447], "fwdeclared: a rule bound to the tunnel interface admitted another interface")
        r = run("192.0.2.10", "eth1")
        check(r and r["udp"] == [51820] and r["by_port"].get("udp/51820") == ["wg-fed0/tunnel"], "fwdeclared: the tunnel port from the partner endpoint")
        r = run("203.0.113.5", "eth0")
        check(r and r["tcp"] == [7447], "fwdeclared: a rule outside chain input or a fixed expression was counted")
        write_text(f, "table inet other {}\n")
        check(run("198.51.100.10", "eth0") is None, "fwdeclared: a file without the goat_host_firewall table was read as a rule set")


def hostfw_checks():
    """lib/hostfw.sh: the edge's other-tcp override admits a side's own driver to its probe ports."""
    with open(os.path.join(ROOT, "lib", "engine.sh"), encoding="utf-8") as fh:
        engine = fh.read()
    helpers = []
    for name in ("party_pos", "octet", "core_ip", "edge_ip", "ops_ip", "partners", "probe_port"):
        m = re.search(r"^%s\(\) \{.*\}.*$" % name, engine, re.M)
        check(m is not None, f"hostfw: engine.sh defines no one-line {name}()")
        if m:
            helpers.append(m.group(0))
    m = re.search(r"^pidx\(\) \{.*?^\}$", engine, re.M | re.S)
    check(m is not None, "hostfw: engine.sh defines no pidx()")
    if not m or len(helpers) != 7:
        return
    helpers.append(m.group(0))
    render = os.path.join(os.path.dirname(ROOT), "ansible", "roles", "goat-host-firewall", "files",
                          "goat-host-firewall-render.py")
    with tempfile.TemporaryDirectory() as d:
        edge, core = os.path.join(d, "edge.yml"), os.path.join(d, "core.yml")
        script = "\n".join(['NB=10.77; PARTIES="xaa xab"; P_xaa=xab; P_xab=xaa'] + helpers +
                           ['. "%s"' % os.path.join(ROOT, "lib", "hostfw.sh"),
                            'fw_profile_vars xaa 0 "$1" "$2"',
                            'echo "$PL_PORT $(ops_ip xaa) $NB.$(octet xaa).1"'])
        p = subprocess.run(["bash", "-c", script, "hostfw", edge, core], capture_output=True, text=True)
        check(p.returncode == 0, f"hostfw: fw_profile_vars failed: {p.stderr.strip()}")
        if p.returncode != 0:
            return
        pl, ops, gw = p.stdout.split()
        pl = int(pl)
        v = read_yaml(edge)
        inp = {"schema": "goat-host-firewall-input/v1", "profile": "edge",
               "host": {"ssh_port": 22, "management_sources": v["goat_host_firewall_management_sources"],
                        "mesh_interface": "wt0", "mesh_udp_ports": []},
               "peerings": [{"name": "wg-fed0", "transport": "wireguard", "listen_port": 51820,
                             "peer_addr": "10.77.2.20", "tunnel_interface": "wg-fed0",
                             "remote_link_ip": "169.254.10.1", "edge_port": 7448, "extra_tcp_ports": [],
                             "via_forwarder": False}]}
        write_text(os.path.join(d, "in.json"), json.dumps(inp))
        write_text(os.path.join(d, "ov.json"), json.dumps(v["goat_host_firewall_override"]))
        r = subprocess.run([sys.executable, render, "--input", os.path.join(d, "in.json"),
                            "--override", os.path.join(d, "ov.json")], capture_output=True, text=True)
        check(r.returncode == 0, f"hostfw: the role refused the edge values: {r.stderr.strip()}")
        if r.returncode != 0:
            return
        rules = os.path.join(d, "edge.nft")
        write_text(rules, r.stdout)

        def tcp(saddr):
            q = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "fwdeclared.py"), "--ruleset", rules,
                                "--saddr", saddr, "--iif", "eth0"], capture_output=True, text=True)
            return set(json.loads(q.stdout)["tcp"]) if q.returncode == 0 else set()

        want = {pl, pl + 1, pl + 2}
        check(want <= tcp(gw), f"hostfw: the docker host {gw} is not admitted to the probe ports {sorted(want)}")
        check(want <= tcp(ops), f"hostfw: the ops host {ops}, a workspace driver, is not admitted to its own "
                                f"probe ports {sorted(want)} (got {sorted(tcp(ops))})")
        check(not (want & tcp("10.77.1.99")), "hostfw: an address the values do not name reaches the probe ports")
def launcher_key_mode_checks():
    """A launcher folder's private keys stay 0600; only certificates are opened to 0644."""
    for unit in ("bilateral.sh", "onecmd.sh", "nohand-loop.sh"):
        text = pathlib.Path(os.path.join(ROOT, "units", unit)).read_text(encoding="utf-8")
        check(not re.search(r'chmod 0644 "\$pl"/\*(\s|;|$)', text, re.M),
              f"launcher keys: units/{unit} makes the whole launcher folder 0644, private keys included")
        check(re.search(r'chmod 0600 "\$pl"/\*-key\.pem', text) is not None,
              f"launcher keys: units/{unit} does not leave the launcher folder's private keys 0600")



def accept_far_ca_checks():
    """Phase 14's probes (units/onecmd.sh oc_accept, which the rotation's acceptance runs) run
    on the partner's edge host and dial our edge. They trust it by the CA set the partner holds
    for us, <work>/pki/partner-ca.pem on the partner's driver, as the partner's own edge does:
    across our CA's rotation that set holds the next CA from announce on, where the CA our side
    was minted with alone would refuse our edge after switch. A copy left by an earlier phase 14
    is removed first, and when the partner holds no set the run says so."""
    oc = pathlib.Path(os.path.join(ROOT, "units", "onecmd.sh")).read_text(encoding="utf-8")
    m = re.search(r"^oc_accept\(\) \{.*?^\}$", oc, re.S | re.M)
    body = m.group(0) if m else ""
    check('far_ca_from "$(drv_host "$them")" "/var/lib/goat-federation/$s" "$pl/far-ca.pem"' in body
          and 'keys/ca.pem" "$pl/far-ca.pem"' not in body,
          "onecmd.sh: oc_accept does not give the probes the CA set the partner holds for us as far-ca.pem")
    eng = read_text(os.path.join(ROOT, "lib", "engine.sh"))
    fm = re.search(r"^far_ca_from\(\) \{.*?^\}$", eng, re.S | re.M)
    with tempfile.TemporaryDirectory() as d:
        dest = os.path.join(d, "far-ca.pem")
        held = os.path.join(d, "held.pem")
        write_text(held, "BOTH CAS\n")
        stub = ('docker() { [ "$1" = cp ] || return 2; case "$3" in drv-ok:*) cp "%s" "$4" ;; *) return 1 ;; esac; }\n' % held)
        def run(host):
            write_text(dest, "AN OLD COPY\n")
            return subprocess.run(["bash", "-c", stub + (fm.group(0) if fm else "") + '\nfar_ca_from "$1" /var/lib/goat-federation/xaa "$2"', "x", host, dest],
                                  capture_output=True, text=True)
        ok = run("drv-ok")
        check(fm is not None and ok.returncode == 0 and read_text(dest) == "BOTH CAS\n",
              f"engine.sh: far_ca_from does not copy the partner's held set: rc {ok.returncode} {ok.stderr.strip()[-200:]}")
        bad = run("drv-none")
        check(fm is not None and bad.returncode != 0 and not os.path.exists(dest)
              and "/var/lib/goat-federation/xaa/pki/partner-ca.pem" in bad.stderr and "holds no CA set" in bad.stderr,
              f"engine.sh: far_ca_from leaves an old far-ca.pem or does not name the missing set: rc {bad.returncode} {bad.stderr.strip()[-200:]}")
def accept_runs_a_given_command_checks():
    """oc_accept runs phase 14 as the route does: `federate test <partner>` with the drill's
    acceptance surfaces (FED_ACCEPTANCE_STRICT, FED_THEIRS_REST, the probe launcher). A
    goatbuilder command that runs phase 14 itself, such as `rotate <partner> ca distrust`,
    which runs phases 11 to 14 in one call, is given to oc_accept as OC_ACCEPT_CMD: it runs
    with the same surfaces and the drive's environment (oc_env_more), so its own phase 14 is
    strict acceptance and not a check that lacks its surfaces."""
    oc = read_text(os.path.join(ROOT, "units", "onecmd.sh"))
    m = re.search(r"^oc_accept\(\) \{.*?^\}$", oc, re.S | re.M)
    stub = r"""set -u; T="$1"; WORK="$1/work"; HERE="$1/here"; HP=hp; NP=np; PL_PORT=1; ZENOH_IMAGE=z; GB=gb
gb() { echo "usage: federate test <partner>"; }
drv_host() { echo "drv-$1"; }; core_ip() { echo 192.0.2.1; }; edge_ip() { echo 192.0.2.2; }; drill_reach_ip() { echo 192.0.2.3; }
host_exec() { :; }; far_ca_from() { echo CA > "$3"; }; probe_leaves_mint() { for f in forged impersonate; do echo x > "$4/$f-cert.pem"; echo x > "$4/$f-key.pem"; done; }
oc_env() { OC_ENV=(-e BASE=1); }; oc_env_more() { OC_ENV+=(-e MORE=1); }; oc_as() { echo "--as $1"; }
docker() {
  case "$1" in
    cp) case "$4" in *agreement.json) echo '{"transport":{"link_subnet":"192.0.2.0/30"},"parties":[{"sovereign_id":"xaa"},{"sovereign_id":"xab"}]}' > "$4" ;;
                    *:*) ;; *) echo x > "$4" ;; esac ;;
    exec) case " $* " in *" goatbuilder "*) echo "EXEC $*" >> "$T/log" ;; esac ;;
  esac
  return 0
}
mkdir -p "$WORK/xab/keys" "$WORK/xaa/keys"; for f in forged forged-key impersonate-xaa impersonate-xaa-key; do echo k > "$WORK/xab/keys/$f.pem"; done
echo pub > "$WORK/xaa/keys/id_ed25519.pub"
"""
    def run(env):
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.run(["bash", "-c", stub + (m.group(0) if m else "") + "\noc_accept xaa xab", "x", d],
                               capture_output=True, text=True, env={**os.environ, **env})
            log = read_text(os.path.join(d, "log")) if os.path.exists(os.path.join(d, "log")) else ""
            return p, log
    p, log = run({})
    check(m is not None and p.returncode == 0 and "federate test xab --as xaa" in log and "FED_ACCEPTANCE_STRICT=1" in log and "MORE=1" not in log,
          f"onecmd.sh: oc_accept without OC_ACCEPT_CMD does not run `federate test` with the acceptance surfaces alone: rc {p.returncode} {log.strip()[-300:]} {p.stderr.strip()[-300:]}")
    p, log = run({"OC_ACCEPT_CMD": "rotate xab ca distrust --fingerprint sha256:ab"})
    check(m is not None and p.returncode == 0 and "federate rotate xab ca distrust --fingerprint sha256:ab --as xaa" in log
          and "FED_ACCEPTANCE_STRICT=1" in log and "FED_PROBE_LAUNCHER=" in log and "MORE=1" in log,
          f"onecmd.sh: oc_accept does not run OC_ACCEPT_CMD with the acceptance surfaces and the drive's environment: rc {p.returncode} {log.strip()[-400:]} {p.stderr.strip()[-300:]}")


def launcher_far_ca_checks():
    """The drill's probes run on the partner's edge host and dial our edge. They trust our edge
    by the CA set the partner holds for us, read from the partner's driver at each phase 14
    (<work>/pki/partner-ca.pem), as the partner's own edge does: across our CA's rotation that
    set holds the next CA from announce on, and a copy of the CA our side was minted with
    would refuse our edge once switch re-issues its leaves under the next CA."""
    text = pathlib.Path(os.path.join(ROOT, "units", "nohand-loop.sh")).read_text(encoding="utf-8")
    m = re.search(r"^loop_reach_on\(\) \{.*?^\}$", text, re.S | re.M)
    body = m.group(0) if m else ""
    check('docker cp -q "$(drv_host "$them"):/var/lib/goat-federation/$s/pki/partner-ca.pem" "$pl/far-ca.pem"' in body
          and 'keys/ca.pem" "$pl/far-ca.pem"' not in body,
          "nohand-loop.sh: loop_reach_on does not give the probes the CA set the partner holds for us "
          "(<partner's driver>:/var/lib/goat-federation/<us>/pki/partner-ca.pem) as far-ca.pem")

def srctree_checks():
    """src_tree: the source tree of the commit under test holds every object of it."""
    with tempfile.TemporaryDirectory() as d:
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                   GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.org")
        git = lambda *a, cwd=d: subprocess.run(["git", *a], cwd=cwd, env=env, capture_output=True, text=True)
        git("init", "-q", "-b", "main", "upstream")
        up = os.path.join(d, "upstream")
        git("commit", "-q", "--allow-empty", "-m", "one", cwd=up)
        git("clone", "-q", "--bare", "upstream", "main.git")
        common = os.path.join(d, "main.git")
        git("worktree", "add", "-q", os.path.join(d, "wt"), "main", cwd=common)
        write_text(os.path.join(up, "f"), "the commit under test\n")
        git("add", "f", cwd=up)
        git("commit", "-q", "-m", "two", cwd=up)
        sha = git("rev-parse", "HEAD", cwd=up).stdout.strip()
        # Fetched into the worktree by sha alone: its objects are loose, and no ref holds them.
        git("fetch", "-q", up, sha, cwd=os.path.join(d, "wt"))
        loose = [os.path.join(common, "objects", o[:2], o[2:]) for o in
                 git("rev-list", "--objects", sha, "--not", "main", cwd=common).stdout.split()[::2] if len(o) == 40]
        check(loose and all(os.path.exists(p) for p in loose), f"srctree: the fetched commit's objects are not loose in the source ({loose})")

        def tree(dest):
            return subprocess.run(["bash", "-c", '. "$1"; src_tree "$2" "$3" "$4"', "_", os.path.join(ROOT, "lib", "srctree.sh"), common, sha, dest],
                                  env=env, capture_output=True, text=True)

        def holds(dest):
            head = git("rev-parse", "-q", "--verify", "HEAD", cwd=dest).stdout.strip() if os.path.isdir(dest) else ""
            readable = os.path.isdir(dest) and git("cat-file", "-e", f"{sha}^{{tree}}", cwd=dest).returncode == 0
            return head == sha and readable and os.path.exists(os.path.join(dest, "f"))

        dest = os.path.join(d, "src", sha)
        p = tree(dest)
        check(p.returncode == 0 and holds(dest), f"srctree: the clone is not checked out at the fetched commit: {p.stderr.strip()}")
        # The source drops the commit's loose objects, as git prune or gc may: the clone still has them.
        for o in loose:
            os.remove(o)
        check(os.path.isdir(dest) and git("cat-file", "-e", f"{sha}^{{tree}}", cwd=dest).returncode == 0,
              "srctree: the clone lost the commit's tree when the source dropped its loose objects (it borrows objects it does not hold)")

        # A shallow source: git clones it by transfer, with no alternates, and sends only what
        # its refs reach, so a commit fetched by sha alone is not in the clone unless fetched.
        git("clone", "-q", "--bare", "--depth", "1", "file://" + up, "shallow.git")
        sh_common = os.path.join(d, "shallow.git")
        check(os.path.exists(os.path.join(sh_common, "shallow")), "srctree: the shallow source is not shallow")
        git("worktree", "add", "-q", os.path.join(d, "wt-shallow"), "main", cwd=sh_common)
        write_text(os.path.join(up, "g"), "a later commit under test\n")
        git("add", "g", cwd=up)
        git("commit", "-q", "-m", "three", cwd=up)
        sha3 = git("rev-parse", "HEAD", cwd=up).stdout.strip()
        git("fetch", "-q", up, sha3, cwd=os.path.join(d, "wt-shallow"))
        dest3 = os.path.join(d, "src", sha3)
        p = subprocess.run(["bash", "-c", '. "$1"; src_tree "$2" "$3" "$4"', "_", os.path.join(ROOT, "lib", "srctree.sh"), sh_common, sha3, dest3],
                           env=env, capture_output=True, text=True)
        head3 = git("rev-parse", "-q", "--verify", "HEAD", cwd=dest3).stdout.strip() if os.path.isdir(dest3) else ""
        check(p.returncode == 0 and head3 == sha3 and os.path.exists(os.path.join(dest3, "g")),
              f"srctree: from a shallow source, the clone could not check out a commit fetched by sha: {p.stderr.strip()}")

        # A sha that is not 40 lowercase hex is refused before anything is removed: with an
        # empty one, DEST would be the directory of every cached tree.
        sib = os.path.join(d, "src", "f" * 40)
        os.makedirs(sib, exist_ok=True)
        write_text(os.path.join(sib, "kept"), "a sibling tree\n")
        for bad in ("", "abc123", sha.upper()):
            dest_bad = os.path.join(d, "src", bad)
            p = subprocess.run(["bash", "-c", '. "$1"; src_tree "$2" "$3" "$4"', "_", os.path.join(ROOT, "lib", "srctree.sh"), common, bad, dest_bad],
                               env=env, capture_output=True, text=True)
            check(p.returncode != 0 and "not a full sha" in p.stderr, f"srctree: the sha {bad!r} was not refused: rc {p.returncode} {p.stderr.strip()}")
            check(os.path.exists(os.path.join(sib, "kept")), f"srctree: the sha {bad!r} removed a sibling tree")
            if not os.path.exists(os.path.join(sib, "kept")):
                os.makedirs(sib, exist_ok=True)
                write_text(os.path.join(sib, "kept"), "a sibling tree\n")

        # A clone an earlier run left with no checkout is made again, not reused.
        git("fetch", "-q", up, sha, cwd=os.path.join(d, "wt"))
        broken = os.path.join(d, "src", "broken")
        git("clone", "-q", "--no-checkout", common, broken)
        p = tree(broken)
        check(p.returncode == 0 and holds(broken), f"srctree: an earlier clone with no checkout was reused: {p.stderr.strip()}")


def srcclone_checks():
    """src_clone_ref: a clone at a ref that owns its objects, never from a shallow source."""
    with tempfile.TemporaryDirectory() as d:
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                   GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.org")
        git = lambda *a, cwd=d: subprocess.run(["git", *a], cwd=cwd, env=env, capture_output=True, text=True)
        lib = os.path.join(ROOT, "lib", "srctree.sh")

        def clone(src, ref, dest):
            return subprocess.run(["bash", "-c", '. "$1"; src_clone_ref "$2" "$3" "$4"', "_", lib, src, ref, dest],
                                  env=env, capture_output=True, text=True)

        git("init", "-q", "-b", "main", "src")
        src = os.path.join(d, "src")
        git("commit", "-q", "--allow-empty", "-m", "one", cwd=src)
        git("tag", "v1", cwd=src)
        write_text(os.path.join(src, "f"), "a commit a ref names\n")
        git("add", "f", cwd=src)
        git("commit", "-q", "-m", "two", cwd=src)
        sha = git("rev-parse", "HEAD", cwd=src).stdout.strip()
        loose = [os.path.join(src, ".git", "objects", o[:2], o[2:]) for o in
                 git("rev-list", "--objects", sha, "--not", "v1", cwd=src).stdout.split()[::2] if len(o) == 40]
        check(loose and all(os.path.exists(p) for p in loose), f"srcclone: the commit's objects are not loose in the source ({loose})")
        dest = os.path.join(d, "preview")
        p = clone(src, "main", dest)
        head = git("rev-parse", "-q", "--verify", "HEAD", cwd=dest).stdout.strip() if os.path.isdir(dest) else ""
        check(p.returncode == 0 and head == sha, f"srcclone: the clone is not checked out at the ref: rc {p.returncode} {p.stderr.strip()}")
        # A tag, as the upgrade unit checks out a release.
        tagged = os.path.join(d, "release")
        p = clone(src, "v1", tagged)
        check(p.returncode == 0 and git("describe", "--tags", "--exact-match", cwd=tagged).stdout.strip() == "v1",
              f"srcclone: the clone is not checked out at the tag: {p.stderr.strip()}")
        # The source drops the commit's loose objects, as git prune or gc may: the clone keeps them.
        for o in loose:
            os.remove(o)
        check(os.path.isdir(dest) and git("cat-file", "-e", f"{sha}^{{tree}}", cwd=dest).returncode == 0
              and git("log", "-q", "--format=%H", "-n", "2", cwd=dest).returncode == 0,
              "srcclone: the clone lost a commit when the source dropped its loose objects (it borrows objects it does not hold)")
        # A shallow source: its history is cut, so a merge or a revert there would read too
        # little. Refused, and the destination left as it was.
        git("clone", "-q", "--depth", "1", "file://" + src, "shallow")
        shallow = os.path.join(d, "shallow")
        kept = os.path.join(d, "kept")
        os.makedirs(kept)
        write_text(os.path.join(kept, "marker"), "an earlier clone\n")
        p = clone(shallow, "HEAD", kept)
        check(p.returncode != 0 and "shallow" in p.stderr, f"srcclone: a shallow source was not refused: rc {p.returncode} {p.stderr.strip()}")
        check(os.path.exists(os.path.join(kept, "marker")), "srcclone: a refused clone removed its destination")
        # An empty destination is refused before anything is removed.
        p = clone(src, "main", "")
        check(p.returncode != 0, "srcclone: an empty destination was not refused")
    # No script of the harness borrows objects from its source any more.
    shared = []
    for base, _, files in os.walk(ROOT):
        for name in files:
            if name.endswith(".sh") or name in ("env", "run.sh"):
                path = os.path.join(base, name)
                with open(path, encoding="utf-8", errors="replace") as fh:
                    for n, line in enumerate(fh, 1):
                        if "clone" in line and "--shared" in line and not line.lstrip().startswith("#"):
                            shared.append(f"{os.path.relpath(path, ROOT)}:{n}")
    check(not shared, f"srcclone: these make a --shared clone, which reads its objects from the source: {shared}")


def samples_checks():
    """lib/samples.py: the numbered samples a reader recorded, judged per step (§6)."""
    lib = os.path.join(ROOT, "lib", "samples.py")
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "arrived")
        stream = ("event: PUT\ndata: {\"key\": \"from/xaa/all/fla2b100n1\", \"value\": \"x\"}\n\n"
                  ": keep-alive\ndata: not json\ndata: {\"value\": \"no key\"}\n"
                  "data: {\"key\": \"from/xaa/all/fla2b101n2\"}\n"
                  "data: {\"key\": \"from/xaa/all/round-trip-n7\"}\n")
        p = subprocess.run([sys.executable, lib, "record", out, "--prefix", "fla2b"], input=stream, capture_output=True, text=True)
        with open(out, encoding="utf-8") as fh:
            rows = [r.split("\t") for r in fh.read().splitlines()]
        check(p.returncode == 0 and [r[1] for r in rows] == ["fla2b100n1", "fla2b101n2"],
              f"samples record: kept {[r[1:] for r in rows]}, rc {p.returncode}")

        def flow(sent, arrived):
            fs, fa = os.path.join(d, "sent"), os.path.join(d, "arr")
            write_text(fs, "".join(f"{t}\tfla2b{int(t)}n{n}\t{code}\n" for t, n, code in sent))
            write_text(fa, "".join(f"{t}\tfla2b{int(t)}n{n}\n" for t, n in arrived))
            return fs, fa

        def run(sent, arrived, *extra):
            fs, fa = flow(sent, arrived)
            p = subprocess.run([sys.executable, lib, "check", "--sent", fs, "--arrived", fa, "--from", "100", "--to", "110", *extra],
                               capture_output=True, text=True)
            return p.returncode, p.stdout.strip().splitlines()[-1] if p.stdout.strip() else p.stderr

        sent = [(100 + i, i + 1, "200") for i in range(10)]
        on_time = [(t + 0.2, n) for t, n, _ in sent]
        rc, last = run(sent, on_time)
        check(rc == 0 and "every number arrived on time" in last, f"samples: an on-time step is not a PASS: {rc} {last}")
        rc, last = run(sent, [a for a in on_time if a[1] != 4])
        check(rc == 1 and "1 number(s) never reached the reader" in last, f"samples: a missing number is not a FAIL: {rc} {last}")
        rc, last = run([(t, n, "503" if n == 2 else c) for t, n, c in sent], on_time)
        check(rc == 1 and "did not accept 1 release" in last, f"samples: a refused release is not a FAIL: {rc} {last}")
        late = [(t + (12 if 4 <= n <= 6 else 0.2), n) for t, n, _ in sent]
        rc, last = run(sent, late)
        check(rc == 1 and "late, in a step that has no gap" in last, f"samples: a late number in a step with no gap is not a FAIL: {rc} {last}")
        rc, last = run(sent, late, "--gap")
        check(rc == 0 and "re-delivered after a gap of 4.0 s" in last, f"samples --gap: late but complete is not a PASS naming the gap: {rc} {last}")
        rc, last = run(sent, [a for a in late if a[1] != 5], "--gap")
        check(rc == 1 and "1 number(s) lost outside a rotation's gap" in last, f"samples --gap: a number lost in a run too short for a gap is not a FAIL: {rc} {last}")

        # A transport rotation's gap loses what was released while the tunnel was down
        # (measured, §6): the numbers of each run inside a rotated side's window are recorded
        # with the run's length and count, and pass; a loss outside such a run fails.
        def run_window(sent, arrived, t0, t1, *extra):
            fs, fa = flow(sent, arrived)
            p = subprocess.run([sys.executable, lib, "check", "--sent", fs, "--arrived", fa, "--from", str(t0), "--to", str(t1), *extra],
                               capture_output=True, text=True)
            return p.returncode, (p.stdout.strip().splitlines() or [p.stderr])[-1], p.stdout

        long_sent = [(100 + i, i + 1, "200") for i in range(80)]
        two_gaps = [(t + 0.2, n) for t, n, _ in long_sent if not (11 <= n <= 30 or 51 <= n <= 70)]
        rots = ("--rotation", "105", "135", "--rotation", "145", "175")
        rc, last, out = run_window(long_sent, two_gaps, 100, 180, "--gap", *rots)
        check(rc == 0 and "20 number(s) lost in a gap of 21.0 s" in last and last.count("lost in a gap") == 2,
              f"samples --gap: two rotations' gaps of lost numbers are not a PASS naming each: {rc} {last}")
        rep = json.loads((out.strip().splitlines() or ["{}"])[0])
        check([(g["first"], g["last"], g["lost"]) for g in rep.get("gaps", [])] == [(11, 30, 20), (51, 70, 20)] and rep.get("lost_outside") == [],
              f"samples --gap: the report does not list each gap: {rep}")
        stray = [a for a in two_gaps if a[1] != 76]
        rc, last, out = run_window(long_sent, stray, 100, 180, "--gap", *rots)
        # 76 is a second loss in the second side's window: that window holds no gap.
        check(rc == 1 and 76 in json.loads((out.strip().splitlines() or ["{}"])[0]).get("lost_outside", []),
              f"samples --gap: a loss outside the gaps is not a FAIL naming it: {rc} {last}")
        rc, last = run([(t + 50, n, c) for t, n, c in sent], [])
        check(rc == 1 and "no sample was released inside the window" in last, f"samples: an empty window is not a FAIL: {rc} {last}")

        # A gap counts only when the flow recovers after it, it lies inside a rotation's
        # window (one gap per rotated side) and it is no longer than GAP_MAX_S. 120
        # samples at one a second; one rotation window, 140 to 170.
        many = [(100 + i, i + 1, "200") for i in range(120)]
        def keep(drop):
            return [(t + 0.2, n) for t, n, _ in many if not drop(n)]
        one_rot = ("--rotation", "140", "170")
        rc, last, out = run_window(many, keep(lambda n: 46 <= n <= 65), 100, 220, "--gap", *one_rot)
        check(rc == 0 and "20 number(s) lost in a gap of 21.0 s" in last,
              f"samples --gap: a 20 s gap inside the rotation's window, recovered, is not a PASS: {rc} {last}")
        rc, last, out = run_window(many, keep(lambda n: n >= 51), 100, 220, "--gap", *one_rot)
        check(rc == 1 and "not followed by an on-time number" in last,
              f"samples --gap: a flow that never recovers is not a FAIL: {rc} {last}")
        rc, last, out = run_window(many, keep(lambda n: 11 <= n <= 110), 100, 220, "--gap", "--rotation", "100", "220")
        check(rc == 1 and "longer than" in last,
              f"samples --gap: a 100 s outage is not a FAIL: {rc} {last}")
        rc, last, out = run_window(many, keep(lambda n: 46 <= n <= 51 or 61 <= n <= 66), 100, 220, "--gap", *one_rot)
        check(rc == 1 and "lossy runs inside one rotated side's window" in last,
              f"samples --gap: two 6 s losses in one rotation (flapping) are not a FAIL: {rc} {last}")
        rc, last, out = run_window(many, [], 100, 220, "--gap", *one_rot)
        check(rc == 1 and "lost outside a rotation's gap" in last,
              f"samples --gap: a flow where nothing arrives is not a FAIL: {rc} {last}")
        rc, last, out = run_window(many, keep(lambda n: 16 <= n <= 35), 100, 220, "--gap", *one_rot)
        check(rc == 1 and "outside every rotation's window" in last,
              f"samples --gap: a gap outside the rotation's window is not a FAIL: {rc} {last}")
        # A release the sending core refused while it restarted inside a rotated side's
        # window is a number lost in that side's gap: with --gap it joins the run of lost
        # numbers, under the same rules. Outside every window, or without --gap, a refused
        # release fails.
        def refuse(ns):
            return [(t, n, "000" if n in ns else c) for t, n, c in many]
        rc, last, out = run_window(refuse({64, 65}), keep(lambda n: 46 <= n <= 65), 100, 220, "--gap", *one_rot)
        rep = json.loads((out.strip().splitlines() or ["{}"])[0])
        check(rc == 0 and [(g["first"], g["last"], g["s"], g["lost"]) for g in rep.get("gaps", [])] == [(46, 65, 21.0, 20)]
              and rep.get("refused_by_sender") == [] and rep.get("refused_in_window") == [64, 65],
              f"samples --gap: refused releases inside the window that extend a lost run are not one gap that passes: {rc} {last} {rep}")
        rc, last, out = run_window(refuse({60, 61}), keep(lambda n: n in (60, 61)), 100, 220, "--gap", *one_rot)
        check(rc == 0 and "2 number(s) lost in a gap of 3.0 s" in last,
              f"samples --gap: two refused releases inside the window are not the side's one gap that passes: {rc} {last}")
        # The criterion bounds loss: at most one gap per rotated side, at most GAP_MAX_S long,
        # an on-time number after it, and nothing lost outside it. A gap has no lower bound.
        rc, last, out = run_window(many, keep(lambda n: n == 50), 100, 220, "--gap", *one_rot)
        rep = json.loads((out.strip().splitlines() or ["{}"])[0])
        check(rc == 0 and [(g["first"], g["last"], g["s"], g["lost"]) for g in rep.get("gaps", [])] == [(50, 50, 2.0, 1)],
              f"samples --gap: one number lost, a 2.0 s gap inside the window, is not a PASS: {rc} {last}")
        rc, last, out = run_window(many, keep(lambda n: n in (45, 60)), 100, 220, "--gap", *one_rot)
        check(rc == 1 and "lost outside a rotation's gap" in last,
              f"samples --gap: two short gaps inside one side's window are not a FAIL: {rc} {last}")
        rc, last, out = run_window(many, keep(lambda n: 40 <= n <= 99), 100, 220, "--gap", "--rotation", "130", "210")
        check(rc == 1 and "longer than 60 s" in last,
              f"samples --gap: a 61 s gap is not a FAIL: {rc} {last}")
        rc, last, out = run_window(many, keep(lambda n: 46 <= n <= 65 or n == 90), 100, 220, "--gap", *one_rot)
        check(rc == 1 and json.loads((out.strip().splitlines() or ["{}"])[0]).get("lost_outside") == [90],
              f"samples --gap: one number lost outside every window, beside the side's gap, is not a FAIL: {rc} {last}")
        rc, last, out = run_window(refuse({10}), keep(lambda n: 46 <= n <= 65 or n == 10), 100, 220, "--gap", *one_rot)
        check(rc == 1 and "did not accept 1 release" in last,
              f"samples --gap: a refused release outside every rotated side's window is not a FAIL: {rc} {last}")
        rc, last, out = run_window(refuse({64, 65}), keep(lambda n: n in (64, 65)), 100, 220)
        check(rc == 1 and "did not accept 2 release" in last,
              f"samples: refused releases without --gap are not a FAIL: {rc} {last}")
    # Each rotation records the rotating side's material before and after, and the
    # partner's. A side's own snapshot keeps its name across both sides' rotations:
    # the second rotation once overwrote the first side's before-file with the key it
    # rotated to, and old-retired-transport then read the new key as the old one.
    snap = ('RECORD=/r; eval "$(sed -n \'/^rot_snap()/,/^}/p\' units/rotation.sh)"; '
            'rot_snap transport xaa xaa before; rot_snap transport xab xaa before; '
            'rot_snap transport xab xab before; rot_snap transport xaa xab after')
    p = subprocess.run(["bash", "-c", snap], cwd=ROOT, capture_output=True, text=True)
    names = p.stdout.split()
    check(p.returncode == 0 and len(names) == 4 and len(set(names)) == 4
          and names[0] == "/r/rot-transport-xaa-before.txt" and names[2] == "/r/rot-transport-xab-before.txt",
          f"rotation: rot_snap does not keep each side's own snapshot apart from the partner's: {names} {p.stderr.strip()}")
    unit = pathlib.Path(os.path.join(ROOT, "units", "rotation.sh")).read_text(encoding="utf-8")
    body = re.sub(r"(?ms)^rot_snap\(\).*?^}\n", "", unit)
    raw = [l.strip() for l in body.splitlines() if re.search(r"-(before|after)\.txt", l)]
    check(not raw, f"rotation: a snapshot path is spelled outside rot_snap: {raw}")
    # The partner's step after a transport rotation stops at phase 10's hand-off (drive_x
    # 5 14), so it must go on from phase 11, where the partner replaces our peer key;
    # without it the tunnel stays down. It stops at 13: the unit's own acceptance step
    # covers 14, and phase 14 through drive has no acceptance surfaces.
    one = re.search(r"(?ms)^rot_one\(\).*?^}\n", unit)
    body1 = one.group(0) if one else ""
    step = body1.find('drive_x "$them" "$s" "$AVENUE" 5 14')
    back = body1.find('rec "rot-tunnel-back-$k-$s"')
    on = body1.find('drive "$them" "$s" "$AVENUE" 11 13', step if step >= 0 else 0)
    check(step >= 0 and back > step and step < on < back,
          "rotation: the partner's step does not go on from phase 11 (drive $them $s $AVENUE 11 13) before the tunnel check")
    # The partner's step from phase 11 runs drive in the unit's own shell (rot_here), and
    # rec.py, which starts its command as a program, records its output. The line is run
    # here through the real rec.py, with `drive` a stub that is NOT exported.
    line = next((l.strip() for l in unit.splitlines() if 'rec "rot-partner-step-from-11-' in l), "")
    with tempfile.TemporaryDirectory() as d:
        script = (f'REC={os.path.join(os.path.dirname(ROOT), "e2e", "rec.py")!r}; export E2E_RECORD_DIR={d!r}; FAILS=0\n'
                  'rec() { python3 "$REC" "$@" || FAILS=$((FAILS + 1)); }\n'
                  'drive() { echo "drive $*" > "$E2E_RECORD_DIR/drive.called"; }\n'
                  'rot_here() { local o="$1"; shift; ( "$@" ) > "$o" 2>&1; }\n'
                  'RECORD="$E2E_RECORD_DIR"; k=transport s=xaa them=xab AVENUE=wg\n'
                  f'{line.replace("local ", "")}\n'
                  'echo "FAILS=$FAILS"\n')
        p = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True)
        called = os.path.join(d, "drive.called")
        got = pathlib.Path(called).read_text().strip() if os.path.exists(called) else ""
        check(line and "FAILS=0" in p.stdout and got == "drive xab xaa wg 11 13",
              f"rotation: the partner's step from phase 11 does not start through rec.py: {line!r} {got!r} {p.stdout.strip()} {p.stderr.strip()[-300:]}")
    # The samples check is given each rotated side's window: from the side's rotation to
    # the end of its partner's step, recorded around rot_one.
    kr = unit.split("rot_key_round() {", 1)[1].split("\n}\n", 1)[0] if "rot_key_round() {" in unit else ""
    check("side-start" in kr and "side-end" in kr and "rot_one" in kr and "--rotation" in unit,
          "rotation: each side's rotation window is not recorded and passed to samples.py (--rotation)")
    cat = read_yaml(os.path.join(ROOT, "scenarios", "catalog.yaml"))
    ids = {c["id"] for sc in cat["scenarios"] if sc["id"] == "key-rotation" for c in sc.get("checks", [])}
    script = ('eval "$(sed -n \'/^rot_checks()/,/^}/p\' units/rotation.sh)"; '
              'for k in leaves carrier transport signing; do for o in first second; do rot_checks $k $o; done; done')
    p = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True)
    marked = set(p.stdout.split())
    check(p.returncode == 0 and len(marked) > 40, f"rotation: rot_checks printed {len(marked)} checks, rc {p.returncode}: {p.stderr.strip()}")
    check(marked <= ids, f"rotation: rot_checks names checks the catalog does not hold: {sorted(marked - ids)}")


def burst_checks():
    """lib/burst.py: what the receiving edge did with a burst on one lane (ADR 1244)."""
    lib = os.path.join(ROOT, "lib", "burst.py")
    fx = os.path.join(HERE, "fixtures")
    pre = "from/xaa/all/fe2ebst7/"

    def edge(name):
        p = subprocess.run([sys.executable, lib, "edge", "--log", os.path.join(fx, name), "--key-prefix", pre],
                           capture_output=True, text=True)
        try:
            return p.returncode, json.loads(p.stdout)
        except ValueError:
            return p.returncode, {"stderr": p.stderr.strip()}

    rc, paced = edge("edge-burst-paced.log")
    check(rc == 0 and (paced.get("crossed"), paced.get("dropped")) == (10, 0),
          f"burst edge: the paced log is not 10 crossed, 0 dropped: {rc} {paced}")
    check(paced.get("min_gap_ms") == 11.0, f"burst edge: the paced log's smallest gap is not 11.0 ms: {paced.get('min_gap_ms')}")
    rc, unpaced = edge("edge-burst-unpaced.log")
    check(rc == 0 and (unpaced.get("crossed"), unpaced.get("dropped")) == (2, 8),
          f"burst edge: the unpaced log is not 2 crossed (another run's prefix and the core link left out), 8 dropped: {rc} {unpaced}")
    check(unpaced.get("dropped_keys", [None])[0] == pre + "b2" and unpaced.get("info_drop_lines") == 1,
          f"burst edge: the unpaced log's drops are not named: {unpaced}")
    check((paced.get("out_of_order"), unpaced.get("out_of_order")) == (0, 0),
          f"burst edge: an in-order log counts samples out of order: {paced.get('out_of_order')} {unpaced.get('out_of_order')}")
    rc, reordered = edge("edge-burst-reordered.log")
    check(rc == 0 and (reordered.get("crossed"), reordered.get("out_of_order"), reordered.get("first_out_of_order"))
          == (5, 1, pre + "b3"), f"burst edge: b3 crossing after b4 is not one sample out of order, named: {rc} {reordered}")

    with tempfile.TemporaryDirectory() as d:
        def sent(n, code="200"):
            f = os.path.join(d, "sent")
            write_text(f, "".join(f"{100 + i / 1000}\trelease/all/fe2ebst7/b{i + 1}\t{code}\n" for i in range(n)))
            return f

        def judge(e, *extra, n=10):
            fe = os.path.join(d, "edge.json")
            write_text(fe, json.dumps(e))
            p = subprocess.run([sys.executable, lib, "judge", "--sent", sent(n), "--edge", fe, "--hz", "100", *extra],
                               capture_output=True, text=True)
            out = p.stdout.strip().splitlines()
            return p.returncode, out[-1] if out else p.stderr.strip()

        q0 = ["--queue-full-before", "0", "--queue-full-after", "0"]
        rc, last = judge(paced, "--stored", "10", *q0)
        check(rc == 0 and last.startswith("burst: PASS"), f"burst judge: a paced burst is not a PASS: {rc} {last}")
        rc, last = judge(unpaced, "--stored", "2", *q0)
        check(rc == 1 and "8 dropped at the receiving edge" in last and pre + "b2" in last,
              f"burst judge: an unpaced burst is not a FAIL naming the drops: {rc} {last}")
        rc, last = judge(paced, "--stored", "9", *q0)
        check(rc == 1 and "9 of 10 stored" in last, f"burst judge: a sample not stored is not a FAIL: {rc} {last}")
        rc, last = judge(paced, "--stored", "10", "--queue-full-before", "3", "--queue-full-after", "5")
        check(rc == 1 and "2 queue_full" in last, f"burst judge: a queue_full drop in a paced burst is not a FAIL: {rc} {last}")
        close = dict(paced, min_gap_ms=6.0)
        rc, last = judge(close, "--stored", "10", *q0)
        check(rc == 1 and "6.0 ms" in last, f"burst judge: a gap under 1/hz is not a FAIL naming it: {rc} {last}")
        ov = dict(paced, crossed=4, dropped=0)
        over = ["--stored", "4", "--queue-full-before", "0", "--queue-full-after", "6", "--overflow"]
        rc, last = judge(ov, *over, "--warned", "1")
        check(rc == 0 and last.startswith("burst: PASS") and "6 queue_full" in last,
              f"burst judge --overflow: counted and warned is not a PASS: {rc} {last}")
        rc, last = judge(ov, *over, "--warned", "0")
        check(rc == 1 and "no queue-full warning" in last, f"burst judge --overflow: no warning is not a FAIL: {rc} {last}")
        rc, last = judge(ov, "--stored", "4", "--queue-full-before", "0", "--queue-full-after", "5", "--overflow", "--warned", "1")
        check(rc == 1 and "1 sample(s) unaccounted" in last, f"burst judge --overflow: a silent loss is not a FAIL: {rc} {last}")
        rc, last = judge(reordered, "--stored", "5", *q0, n=5)
        check(rc == 1 and "1 crossed out of put order" in last and pre + "b3" in last,
              f"burst judge: a reordered burst is not a FAIL naming the sample: {rc} {last}")
        rc, last = judge(dict(ov, out_of_order=1, first_out_of_order=pre + "b9"), *over, "--warned", "1")
        check(rc == 1 and "out of put order" in last, f"burst judge --overflow: a reordered overflow is not a FAIL: {rc} {last}")
        rc, last = judge(paced, "--stored", "10", *q0, n=0)
        check(rc == 1 and "nothing was sent" in last, f"burst judge: an empty burst is not a FAIL: {rc} {last}")

    prom = ('# HELP goat_fed_republisher_dropped_total x\n'
            'goat_fed_republisher_dropped_total{prefix="release/all/",reason="queue_full"} 3\n'
            'goat_fed_republisher_dropped_total{prefix="release/xab/",reason="queue_full"} 2\n'
            'goat_fed_republisher_dropped_total{prefix="release/all/",reason="edge_down"} 7\n'
            'goat_fed_republisher_source_info_dropped_total{reason="queue_full"} 9\n')
    p = subprocess.run([sys.executable, lib, "metric"], input=prom, capture_output=True, text=True)
    check(p.returncode == 0 and p.stdout.strip() == "5", f"burst metric: queue_full is not summed to 5: {p.returncode} {p.stdout!r}")
    p = subprocess.run([sys.executable, lib, "metric"], input="", capture_output=True, text=True)
    check(p.returncode == 0 and p.stdout.strip() == "0", f"burst metric: no series is not 0: {p.stdout!r}")
    with tempfile.TemporaryDirectory() as d:
        cfg = os.path.join(d, "config.json5")
        write_text(cfg, 'downsampling: [ { id: "partner-ingress-rate", rules: [\n'
                        '  { key_expr: "from/xab/**", freq: 50 },\n  { key_expr: "from/xaa/**", freq: 100 },\n] } ]\n')
        p = subprocess.run([sys.executable, lib, "hz", "--config", cfg, "--key", "from/xaa/**"], capture_output=True, text=True)
        check(p.returncode == 0 and p.stdout.strip() == "100", f"burst hz: the lane's rule is not read: {p.returncode} {p.stdout!r}")
        p = subprocess.run([sys.executable, lib, "hz", "--config", cfg, "--key", "from/xac/**"], capture_output=True, text=True)
        check(p.returncode == 1, f"burst hz: a lane with no rule is not an error: {p.returncode} {p.stdout!r}")

def drive_rotate_checks():
    """units/rotation.sh copies lib/engine.sh's drive() as drive_rotate with only its
    goatbuilder command line swapped. The copy is refused when the swap finds no
    line, or when it changes any line but that one."""
    engine = os.path.join(ROOT, "lib", "engine.sh")
    real = subprocess.run(["sed", "-n", "/^drive()/,/^}/p", engine], capture_output=True, text=True).stdout
    check("--from \"$from\" --to \"$to\"" in real, "drive_rotate: lib/engine.sh's drive() was not read")
    line = '    goatbuilder) docker exec "${env[@]}" -w /opt/goat "$h" goatbuilder -C /opt/goat --yes federate "$them" --as "$s" --from "$from" --to "$to" ;;'
    twice = real.replace(line, line + "\n" + line.replace("goatbuilder)", "again)"), 1)
    none = real.replace('--from "$from" --to "$to" ;;', '--from "$from" ;;', 1)
    def run(drive):
        script = ('die() { echo "DIE $*"; exit 3; }; '
                  'eval "$(sed -n \'/^make_drive_rotate()/,/^}/p\' units/rotation.sh)"; '
                  'eval "$DRIVE"; make_drive_rotate; declare -f drive_rotate | grep -c "federate rotate"')
        p = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "DRIVE": drive})
        return p.returncode, (p.stdout + p.stderr).strip()
    rc, out = run(real)
    check(rc == 0 and out.endswith("1"), f"drive_rotate: the copy of today's drive() is refused: {rc} {out}")
    rc, out = run(twice)
    check(rc == 3 and "DIE" in out and "diff lines" in out, f"drive_rotate: a copy that changes a second line is not refused: {rc} {out}")
    rc, out = run(none)
    check(rc == 3 and "no longer has the command line" in out, f"drive_rotate: a drive() with no line to swap is not refused: {rc} {out}")


def gbrelease_checks():
    """--goatbuilder-version: the released asset, checked against its .sha256, on the release's own ref."""
    sha = "a" * 40
    with tempfile.TemporaryDirectory() as d:
        home = os.path.join(d, "fe2e")
        asset = os.path.join(d, "served-goatbuilder")
        write_text(asset, "the published goatbuilder\n")
        good = subprocess.run(["sha256sum", asset], capture_output=True, text=True).stdout.split()[0]
        called = os.path.join(d, "release-tool-called")
        # release_tool and release_tag are env's own, cut out of it; curl serves the asset and a sum.
        prelude = ('set -u; FE2E_HOME="$1"; lock() { :; }; unlock() { :; }; '
                   'eval "$(sed -n \'/^release_tag()/p; /^release_tool()/,/^}/p\' env)"; '
                   'curl() { local o=""; while [ $# -gt 1 ]; do [ "$1" = -o ] && o="$2"; shift; done; '
                   'if [ -n "$o" ]; then cp "$ASSET" "$o"; else echo "$SUM  goatbuilder-linux-amd64"; fi; }; '
                   'crate_version() { echo "$CRATE_V"; }; '
                   '. lib/gbrelease.sh; ')

        def run(body, gb_version, crate_v="0.7.1", served_sum=good, spy=False):
            e = {**os.environ, "ASSET": asset, "SUM": served_sum, "CRATE_V": crate_v, "GB_VERSION": gb_version}
            pre = prelude
            if spy:  # records that the release was fetched at all
                pre += f'eval "real_$(declare -f release_tool)"; release_tool() {{ : > {called}; real_release_tool "$@"; }}; '
            p = subprocess.run(["bash", "-c", pre + body, "_", home], cwd=ROOT, capture_output=True, text=True, env=e)
            return p.returncode, p.stdout.strip(), p.stderr.strip()

        rc, out, err = run(f'gb_under_test {sha}; gb_tools "$(gb_under_test {sha})" | wc -l', "")
        check(rc == 0 and out.splitlines() == [f"{home}/bin/{sha}/goatbuilder", "0"],
              f"gbrelease: without --goatbuilder-version a unit does not run the ref's own build, or tools.txt changes: {rc} {out} {err}")

        rc, out, err = run(f'p="$(gb_under_test {sha})" && echo "$p" && gb_tools "$p"', "0.7.1")
        rel = os.path.join(home, "release", "goatbuilder-0.7.1", "goatbuilder")
        check(rc == 0 and out.splitlines() == [rel, "GOATBUILDER_RELEASE=0.7.1", f"GOATBUILDER_SHA256={good}"],
              f"gbrelease: the release asset is not the goatbuilder under test, or tools.txt does not name it: {rc} {out} {err}")

        rc, out, err = run(f'gb_under_test {sha}', "0.7.2", crate_v="0.7.2", served_sum="0" * 64)
        check(rc != 0 and "not published as a release asset" in err and not os.path.exists(os.path.join(home, "release", "goatbuilder-0.7.2", "goatbuilder")),
              f"gbrelease: an asset that does not match its .sha256 was used: {rc} {out} {err}")

        rc, out, err = run(f'gb_under_test {sha}', "0.7.1", crate_v="0.7.0", spy=True)
        check(rc != 0 and "is goatbuilder 0.7.0, not 0.7.1" in err and not os.path.exists(called),
              f"gbrelease: a ref that is not the release was run with the released goatbuilder: {rc} {out} {err}")

    def fp(gb_version):
        p = subprocess.run(["bash", "-c", 'eval "$(sed -n \'/^fingerprint()/,/^}/p\' env)"; fingerprint . all'],
                           cwd=ROOT, capture_output=True, text=True, env={**os.environ, "GB_VERSION": gb_version})
        return p.stdout.strip()
    built, r1, r2 = fp(""), fp("0.7.1"), fp("0.7.2")
    check(len(built) == 12 and len({built, r1, r2}) == 3,
          f"gbrelease: the fingerprint does not tell a released goatbuilder from a build, or one release from another: {built} {r1} {r2}")


def joinsite_checks():
    def run(services, checks):
        with tempfile.TemporaryDirectory() as t:
            m, pl = os.path.join(t, "model.json"), os.path.join(t, "plan.json")
            write_text(m, json.dumps({"services": services}))
            write_text(pl, json.dumps({"checks": checks}))
            p = subprocess.run([sys.executable, os.path.join(ROOT, "lib", "joinsite.py"), m, pl, "n1"],
                               capture_output=True, text=True)
            return p.returncode, p.stdout
    on = lambda: {"present": True, "hosts": ["n1"]}
    ory = {"name": "cmd", "detail": "cd x && ansible-playbook ory-deploy.yml --limit n1 -e a=b"}
    named = {"name": "not-run", "detail": "portal \u2014 declared, not yet built at this site (gate row I1, I4)"}
    rc, out = run({"ory": on(), "portal": on(), "minio": {"present": False, "hosts": ["n1"]}}, [ory, named])
    check(rc == 0 and "built   ory  by ory-deploy.yml" in out and "named   portal" in out and "minio" not in out,
          f"joinsite: a built and a named service do not pass: {rc} {out}")
    rc, out = run({"ory": on()}, [{"name": "cmd", "detail": "ansible-playbook ory-deploy.yml --limit n2"}])
    check(rc == 1 and "SILENT  ory" in out, f"joinsite: a service built on another node passes: {rc} {out}")
    rc, out = run({"portal": on(), "grafana": on()}, [named])
    check(rc == 1 and "SILENT  grafana" in out, f"joinsite: a silent service passes: {rc} {out}")
    rc, out = run({"ory": on()}, [ory, {"name": "not-run", "detail": "ory \u2014 declared at n1 (gate row I3)"}])
    check(rc == 1 and "BOTH    ory" in out, f"joinsite: a service built and named passes: {rc} {out}")
    rc, out = run({"ory": {"present": True, "hosts": ["n2"]}}, [ory])
    check(rc == 1, f"joinsite: a model that places nothing on the node passes: {rc} {out}")


def joinsite_lab_checks():
    lab = os.path.join(ROOT, "lib", "joinsite_lab.py")
    fixture = os.path.join(ROOT, "..", "goatbuilder", "fixtures", "join-node-third-site")
    with tempfile.TemporaryDirectory() as t:
        dest = os.path.join(t, "tree")
        p = subprocess.run([sys.executable, lab, "layout", fixture, dest, "10.77.6.10", "10.77.6.20"],
                           capture_output=True, text=True)
        check(p.returncode == 0, f"joinsite_lab: layout failed: {p.stderr}")
        with open(os.path.join(dest, "ops/ansible/inventory/mgmt-hosts.ini"), encoding="utf-8") as fh:
            inv = fh.read()
        check("mgmt-alpha-01 ansible_host=10.77.6.10" in inv and "gamma-core-1 ansible_host=10.77.6.20" in inv
              and "beta" not in inv and "delta" not in inv, f"joinsite_lab: the lab inventory is not two sites: {inv}")
        gv = os.path.join(dest, "ops/ansible/group_vars")
        check(sorted(os.listdir(gv)) == ["alpha_hosts", "gamma_hosts"], f"joinsite_lab: group_vars left: {os.listdir(gv)}")
        with open(os.path.join(gv, "alpha_hosts", "vars.yml"), encoding="utf-8") as fh:
            alpha = fh.read()
        check("signal_federation_proxy_enabled" not in alpha and "federation_peer" not in alpha
              and "signal_federation_absent_reason:" in alpha and "goatnet_founder: true" in alpha,
              f"joinsite_lab: alpha's signal federation is not declared off: {alpha}")
        with open(os.path.join(dest, "ops/ansible/inventory/mgmt-hosts-mesh.ini"), encoding="utf-8") as fh:
            mesh = fh.read()
        check("mgmt-alpha-01 " in mesh and "alpha-core-1" not in mesh and "beta" not in mesh,
              f"joinsite_lab: the mesh inventory is not the lab's: {mesh}")

        def reach(cmds, timeout=None):
            plan = os.path.join(t, "plan.json")
            write_text(plan, json.dumps({"checks": [{"name": "cmd", "detail": c} for c in cmds]}))
            r = subprocess.run([sys.executable, lab, "reach", plan, "mgmt-alpha-01=10.77.6.10", "gamma-core-1=10.77.6.20",
                                "alpha_hosts", "gamma_hosts"], capture_output=True, text=True, timeout=timeout)
            return r.returncode, r.stdout
        good = ["ansible-playbook x.yml -l 'mgmt-alpha-01*'", "ssh -o BatchMode=yes goat@10.77.6.20 true",
                "ansible-playbook y.yml --limit gamma-core-1", "ansible-playbook z.yml -e target=alpha_hosts"]
        rc, out = reach(good)
        check(rc == 0 and " 0 reach outside the lab" in out, f"joinsite_lab: a lab plan does not pass: {rc} {out}")
        rc, out = reach(good + ["ssh goat@192.0.2.30 true"])
        check(rc == 1 and "the fixture's address 192.0.2.30" in out, f"joinsite_lab: the fixture's address passes: {rc} {out}")
        rc, out = reach(good + ["ansible-playbook x.yml -l 'mgmt-beta-01*'"])
        check(rc == 1 and "outside the lab, mgmt-beta-01*" in out, f"joinsite_lab: a foreign limit passes: {rc} {out}")
        rc, out = reach([])
        check(rc == 1, f"joinsite_lab: an empty plan passes: {rc} {out}")
        rc, out = reach(good + ["ssh -o BatchMode=yes -p 22 goat@203.0.113.5 true"])
        check(rc == 1 and "outside the lab, 203.0.113.5" in out, f"joinsite_lab: a foreign ssh target passes: {rc} {out}")
        rc, out = reach(good + ["bash -c 'ssh -o BatchMode=yes goat@10.77.6.10 true'"])
        check(rc == 0, f"joinsite_lab: an ssh to the lab inside a quoted command fails: {rc} {out}")
        # A long run of options with no target is read in linear time, not by backtracking.
        try:
            rc, out = reach(good + ["ssh" + " -!" * 40 + " x"], timeout=20)
            check(rc == 0, f"joinsite_lab: an ssh with no user@host target fails: {rc} {out}")
        except subprocess.TimeoutExpired:
            check(False, "joinsite_lab: reach did not finish within 20 s on a long ssh option run")


def refused_marks_checks():
    """A refused rotation marks BLOCKED only what the refusal stops: the refused side's own
    checks and the key's checks, never the other side's, which runs its own rotate and
    records its own result. Marks outrank passing steps, so marking the other side would
    hide its real results."""
    script = ('eval "$(sed -n \'/^rot_checks()/,/^}/p\' units/rotation.sh)"; '
              'eval "$(sed -n \'/^rot_refused_marks()/,/^}/p\' units/rotation.sh)"; '
              'rot_refused_marks "$K" "$O"')
    def run(k, o):
        p = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "K": k, "O": o})
        rows = [l.split("\t", 1) for l in p.stdout.splitlines() if l.strip()]
        return p.returncode, {c: why for c, why in rows}
    rc, m = run("carrier", "second")
    check(rc == 0 and m, f"refused marks: nothing printed for a refused second side: rc {rc}")
    check(not any(c.endswith("-first") for c in m), f"refused marks: a second side's refusal marks the first side's checks: {sorted(c for c in m if c.endswith('-first'))}")
    check("rotate-carrier-second-ran" in m and "samples-carrier" in m and "old-retired-carrier" in m,
          f"refused marks: a second side's refusal leaves its own or the key's checks unmarked: {sorted(m)}")
    rc, m = run("transport", "first")
    check("rotate-transport-first-ran" in m and "samples-transport" in m,
          f"refused marks: a first side's refusal leaves its own or the key's checks unmarked: {sorted(m)}")
    check(not any(c.endswith("-second") or c.endswith("-second-ran") for c in m),
          f"refused marks: a first side's refusal marks the second side, which still runs its own rotate: {sorted(c for c in m if 'second' in c)}")
    # The second side still attempts its own rotate after the first side's refusal (a refusal
    # changes nothing), so one run shows each side's own refusal.
    src = pathlib.Path(os.path.join(ROOT, "units", "rotation.sh")).read_text(encoding="utf-8")
    body = src.split("rot_one() {", 1)[1].split("\n}\n", 1)[0] if "rot_one() {" in src else ""
    check(body and 'case " $ROT_REFUSED " in *" $k "*) return 0' not in body.split("drive_rotate", 1)[0],
          "refused marks: rot_one still skips the second side's rotate once the first side was refused")


def rotation_key_steps_checks():
    """units/rotation.sh reads every units/rotation-keys.d/*.sh in name order (none when the
    directory is absent or empty), and rot_one hands the partner's step for a key to
    rot_partner_step_<key> when such a file defines it, with the rotating side, the
    partner and the side's order; without it, the unit's own step or BLOCKED mark stands."""
    load = 'eval "$(sed -n \'/^rot_load_key_steps()/,/^}/p\' units/rotation.sh)"; rot_load_key_steps; '
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "units"))
        p = subprocess.run(["bash", "-c", "set -eu; " + load + "echo loaded"], cwd=ROOT,
                           capture_output=True, text=True, env={**os.environ, "HERE": d})
        check(p.returncode == 0 and p.stdout.strip() == "loaded",
              f"key steps: an absent units/rotation-keys.d stops the unit: rc {p.returncode} {p.stderr.strip()}")
        kd = os.path.join(d, "units", "rotation-keys.d")
        os.makedirs(kd)
        with open(os.path.join(kd, "b-second.sh"), "w") as f:
            f.write('ORDER="${ORDER:-}b"\n')
        with open(os.path.join(kd, "a-first.sh"), "w") as f:
            f.write('ORDER="${ORDER:-}a"\nrot_partner_step_signing() { echo "step $*"; }\n')
        with open(os.path.join(kd, "notes.txt"), "w") as f:
            f.write("ORDER=x\n")
        p = subprocess.run(["bash", "-c", "set -eu; " + load + 'echo "$ORDER"; declare -F rot_partner_step_signing'],
                           cwd=ROOT, capture_output=True, text=True, env={**os.environ, "HERE": d})
        check(p.returncode == 0 and p.stdout.split() == ["ab", "rot_partner_step_signing"],
              f"key steps: units/rotation-keys.d/*.sh not read in name order, or a file not ending .sh read: {p.stdout!r} {p.stderr.strip()}")
    src = open(os.path.join(ROOT, "units", "rotation.sh"), encoding="utf-8").read()
    check(re.search(r"^rot_load_key_steps$", src, re.M) is not None,
          "key steps: units/rotation.sh defines rot_load_key_steps but never calls it")
    body = src.split("rot_one() {", 1)[1].split("\n}\n", 1)[0] if "rot_one() {" in src else ""
    hook = 'if declare -F "rot_partner_step_$k" >/dev/null; then\n    "rot_partner_step_$k" "$s" "$them" "$ord"\n  else'
    at = body.find(hook)
    rest = body[at:] if at >= 0 else ""
    check(at >= 0 and rest.find('case "$k" in') > 0,
          "key steps: rot_one does not run rot_partner_step_<key> in place of its own partner step")
    # Signing's partner step is units/rotation-keys.d/signing.sh's: rot_one neither marks
    # partner-keyring BLOCKED nor stops the unit at it.
    check("partner-keyring-$ord\" BLOCKED" not in body and "signing) rot_die" not in body,
          "key steps: rot_one still marks signing's partner-keyring BLOCKED or stops the unit at signing's partner step")

def refused_changed_nothing_checks():
    """A refused rotation's proof that it changed nothing counts in the verdict: the catalog
    has refused-changed-nothing-<key>-<side> for every key, on the unit's own step, and a
    rotation that runs marks it NOT APPLICABLE, so a key that rotates is never BLOCKED by it."""
    cat = read_yaml(os.path.join(ROOT, "scenarios", "catalog.yaml"))
    sc = [s for s in cat["scenarios"] if s["id"] == "key-rotation"]
    checks = {c["id"]: c.get("step") for c in (sc[0]["checks"] if sc else [])}
    for k in ("leaves", "carrier", "transport", "signing"):
        for o, side in (("first", "{A}"), ("second", "{B}")):
            cid = f"refused-changed-nothing-{k}-{o}"
            check(checks.get(cid) == f"rot-refused-{k}-{side}-changed-nothing",
                  f"refused changed nothing: key-rotation has no check {cid} on step rot-refused-{k}-{side}-changed-nothing (got {checks.get(cid)!r})")
    src = pathlib.Path(os.path.join(ROOT, "units", "rotation.sh")).read_text(encoding="utf-8")
    body = src.split("rot_one() {", 1)[1].split("\n}\n", 1)[0] if "rot_one() {" in src else ""
    after = body.split("local f0=", 1)[-1] if "local f0=" in body else ""
    ran = body.split("local f0=", 1)[0].rsplit("return 0\n  fi", 1)[-1] + after.split('rec "rot-rotate-$k-$s-ran"', 1)[0]
    check('mark "key-rotation.refused-changed-nothing-$k-$ord" "NOT APPLICABLE"' in ran,
          "refused changed nothing: a rotation that runs does not mark its refused-changed-nothing check NOT APPLICABLE before it records rotate-<key>-ran")


def mint_ca(keys, name):
    """A throwaway CA at <keys>/<name>.pem; returns its fingerprint as goatbuilder gives it."""
    os.makedirs(keys, exist_ok=True)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                    "-keyout", os.path.join(keys, name + "-key.pem"), "-out", os.path.join(keys, name + ".pem"),
                    "-days", "2", "-subj", "/CN=" + name], capture_output=True, check=True)
    der = subprocess.run(["openssl", "x509", "-in", os.path.join(keys, name + ".pem"), "-outform", "DER"],
                         capture_output=True, check=True).stdout
    return "sha256:" + hashlib.sha256(der).hexdigest()


def rotation_kept_reads_every_key_checks():
    """The kept checks compare every key's material across a rotation, not only the keys the
    run rotates: a run of FE2E_ROT_KEYS="ca ca-gap" still reads leaves, carrier, transport and
    signing, so the CA leg's kept check has something to compare."""
    with tempfile.TemporaryDirectory() as d:
        script = ('set -u; ROT_KEYS="ca ca-gap"; '
                  'rot_material() { echo "material of $2 on $1"; }; '
                  'eval "$(sed -n \'/^ROT_ALL_KEYS=/p; /^rot_all_material()/,/^}/p\' units/rotation.sh)"; '
                  'rot_all_material xaa "$1"')
        p = subprocess.run(["bash", "-c", script, "x", os.path.join(d, "m.txt")], cwd=ROOT, capture_output=True, text=True)
        got = [l[3:].strip() for l in read_text(os.path.join(d, "m.txt")).splitlines() if l.startswith("## ")] if os.path.exists(os.path.join(d, "m.txt")) else []
        check(p.returncode == 0 and set(got) >= {"leaves", "carrier", "transport", "signing", "ca", "ca-gap"},
              f"rotation kept: rot_all_material reads only the rotated keys: {got} {p.stderr.strip()[-200:]}")


def rotation_partner_fps_checks():
    """Every phase 5 the unit drives is given our CA fingerprint read from the CA file the lab
    minted for the side, the CA it issues under now (ca, or the one the CA leg moved it to,
    keys/ca-now), never from the package phase 5 compares it with: rot_confirmed and the
    transport partner step use rot_ca_partner_fps, which rotation.sh itself defines. And
    rot_ca_kept fails when it compares nothing."""
    u = read_text(os.path.join(ROOT, "units", "rotation.sh"))
    check('["identity"]["ca_fingerprint"]' not in u,
          "partner fps: units/rotation.sh still reads a CA fingerprint from a package")
    one = u.split("rot_one() {", 1)[1].split("\n}\n", 1)[0] if "rot_one() {" in u else ""
    tr = one.split("      transport)", 1)[-1].split("\n        ;;", 1)[0]
    check('fp="$(rot_ca_partner_fps "$s" "$(rot_ca_now "$s")")"' in tr,
          "partner fps: the transport partner step does not read our CA fingerprint from the minted CA file")
    with tempfile.TemporaryDirectory() as d:
        keys = os.path.join(d, "xaa", "keys")
        ca, nxt = mint_ca(keys, "ca"), mint_ca(keys, "ca-next")
        script = ('set -u; eval "$(sed -n \'/^rot_ca_fp()/,/^}/p; /^rot_ca_now()/,/^}/p; /^rot_ca_partner_fps()/,/^}/p\' units/rotation.sh)"; '
                  'rot_ca_partner_fps xaa "$(rot_ca_now xaa)"; echo ca-next > "$WORK/xaa/keys/ca-now"; rot_ca_partner_fps xaa "$(rot_ca_now xaa)"')
        p = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True, env={**os.environ, "WORK": d})
        check(p.returncode == 0 and p.stdout.split("\n")[:2] == [f"--partner-ca-fingerprint {ca}", f"--partner-ca-fingerprint {nxt}"],
              f"partner fps: rotation.sh does not give the minted current CA's fingerprint: {p.stdout!r} {p.stderr.strip()[-300:]}")
    # rot_ca_kept with no material sections compares nothing, and must fail.
    with tempfile.TemporaryDirectory() as d:
        before = os.path.join(d, "before.txt")
        write_text(before, "")
        script = ('set -u; RECORD="$1"; rot_all_material() { : > "$2"; }; '
                  'rec() { while [ "$1" != -- ]; do shift; done; shift; "$@"; }; '
                  'eval "$(sed -n \'/^rot_ca_kept()/,/^}/p\' units/rotation-keys.d/ca.sh)"; rot_ca_kept xaa switch "$2"')
        p = subprocess.run(["bash", "-c", script, "x", d, before], cwd=ROOT, capture_output=True, text=True)
        check(p.returncode != 0 and "compared is not empty" in p.stdout,
              f"partner fps: rot_ca_kept passes when it compares nothing: rc {p.returncode} {p.stdout.strip()!r}")


def rotation_confirmed_checks():
    """units/rotation.sh journals each side's two confirmations before the first key turns, the
    way the partner's step after a transport rotation does: phases 5 and 6 with the partner's
    verifying key, the partner's CA fingerprint read from the partner's minted CA file (never
    from the package phase 5 confirms), and our agreement's digest. The lab binds the keyring by hand, so without this the first side to rotate
    transport has no confirmation on record and stops at phase 5 for the call."""
    u = read_text(os.path.join(ROOT, "units", "rotation.sh"))
    main = re.search(r"^unit_main\(\) \{.*?^\}$", u, re.S | re.M)
    body = main.group(0) if main else ""
    check(0 <= body.find("rot_confirmed") < body.find("for k in $ROT_KEYS"),
          "rotation.sh: unit_main does not journal the confirmations before the first key")
    with tempfile.TemporaryDirectory() as d:
        for s in ("xaa", "xab"):
            os.makedirs(os.path.join(d, s, "keys"))
            write_text(os.path.join(d, s, "keys", "signing.pub"), f"PUB-{s}\n")
        fps = {s: mint_ca(os.path.join(d, s, "keys"), "ca") for s in ("xaa", "xab")}
        # docker stands in for each driver: a package would carry another CA fingerprint,
        # our agreement's digest comes from sha256sum, each read on the host that holds it.
        script = ('set -u; NATED=xaa; PARTNER=xab; AVENUE=goatbuilder; RECORD="$1"; '
                  'other() { [ "$1" = xaa ] && echo xab || echo xaa; }; drv_host() { echo "drv-$1"; }; '
                  'rec() { shift; [ "$1" = -- ] && shift; "$@"; }; '
                  'docker() { case "$*" in '
                  '*sha256sum*) echo "DIGEST-on-$2-$(basename "$(dirname "$4")")  x" ;; '
                  '*ca_fingerprint*) echo "FP-on-$2" ;; *) echo "docker $*" ;; esac; }; '
                  'drive_x() { echo "drive_x $* :: $DRIVE_EXTRA"; }; '
                  'export -f other drv_host docker drive_x; '
                  'eval "$(sed -n \'/^rot_here()/p; /^rot_ca_fp()/,/^}/p; /^rot_ca_now()/,/^}/p; /^rot_ca_partner_fps()/,/^}/p; /^rot_confirmed()/,/^}/p\' units/rotation.sh)"; '
                  'WORK="$1"; rot_confirmed xaa; rot_confirmed xab')
        p = subprocess.run(["bash", "-c", script, "x", d], cwd=ROOT, capture_output=True, text=True)
        out = (p.stdout + p.stderr).strip()
        for s, them in (("xaa", "xab"), ("xab", "xaa")):
            want = (f"drive_x {s} {them} goatbuilder 5 6 :: --partner-key PUB-{them} "
                    f"--partner-ca-fingerprint {fps[them]} --agreement-digest DIGEST-on-drv-{s}-{them}")
            check(p.returncode == 0 and want in out, f"rotation.sh: {s}'s confirmations are not journaled as the partner step's are: {p.returncode} {out!r}")


def rotation_leaves_leg_checks():
    """The leaves leg of units/rotation.sh does what an operator does after
    `goatbuilder federate rotate <partner> leaves` stops at phase 10: phase 10's admission on
    the rotating side, the same review_and_admit the setup runs, then phases 11 to 13, each
    its own step, after the kept checks and before acceptance. Another key runs neither. The
    samples check of leaves, carrier and transport takes --gap and the rotated sides' windows."""
    u = read_text(os.path.join(ROOT, "units", "rotation.sh"))
    # rot_one, run with every helper stubbed: each rec step's name and its bash -c command,
    # in order.
    stubs = ('set -u; NATED=xaa; PARTNER=xab; AVENUE=goatbuilder; N=fwd; FAILS=0; ROT_REFUSED=""; RECORD="$1"; WORK="$1"; HP=fed\n'
             'other() { [ "$1" = xaa ] && echo xab || echo xaa; }; drv_host() { echo "drv-$1"; }\n'
             'rec() { local n="$1" c=""; shift; while [ "$#" -gt 0 ] && [ "$1" != -- ]; do shift; done; shift\n'
             '  [ "$1" = bash ] && [ "${2:-}" = -c ] && c="$3"; printf "STEP %s :: %s\\n" "$n" "$(printf %s "$c" | tr "\\n" " ")"; printf %s "$c" > "$RECORD/cmd-$n"; }\n'
             'mark() { :; }; say() { :; }; die() { echo "die $*"; exit 1; }; rot_die() { die "$@"; }\n'
             'rot_all_material() { :; }; rot_keep_old_leaf() { :; }; rot_drop_old_leaf() { :; }\n'
             'drive_rotate() { echo rotated; }; rot_checks() { :; }; rot_refused_marks() { :; }\n'
             'docker() { echo x; }; date() { echo 1; }; accept_as() { :; }\n'
             # A step that reaches goatbuilder runs in the unit's shell (rot_here), its
             # output recorded by rec: each such command, named by its output file.
             'rot_here() { local o="$1"; shift; printf "HERE %s :: %s\\n" "$(basename "$o" .out)" "$*"; }\n'
             'eval "$(sed -n \'/^rot_snap()/,/^}/p; /^rot_admit()/,/^}/p\' units/rotation.sh)"\n'
             'eval "$(sed -n \'/^rot_one()/,/^}/p\' units/rotation.sh)"\n')
    with tempfile.TemporaryDirectory() as d:
        steps, here = {}, {}
        os.makedirs(os.path.join(d, "xaa", "keys"))
        write_text(os.path.join(d, "xaa", "keys", "signing.pub"), "PUB\n")
        for k in ("leaves", "carrier", "transport"):
            p = subprocess.run(["bash", "-c", stubs + f"rot_one {k} xaa", "x", d], cwd=ROOT, capture_output=True, text=True)
            steps[k] = [l[5:].split(" :: ", 1) for l in p.stdout.splitlines() if l.startswith("STEP ")]
            here[k] = dict(l[5:].split(" :: ", 1) for l in p.stdout.splitlines() if l.startswith("HERE "))
            check(p.returncode == 0, f"rotation leaves leg: rot_one {k} did not run with stubs: {p.returncode} {p.stderr.strip()[-300:]}")
        names = [n for n, _ in steps["leaves"]]
        cmd = dict((n, c) for n, c in steps["leaves"])

        def at(n):
            return names.index(n) if n in names else -1
        kept, admit, on, acc = (at("rot-partner-kept-leaves-xaa"), at("rot-admit-leaves-xaa"),
                                at("rot-from-11-leaves-xaa"), at("rot-acceptance-leaves-xaa"))
        check(0 <= kept < admit < on < acc,
              f"rotation leaves leg: phase 10's admission and phases 11 to 13 do not run after the kept checks and before acceptance: {names}")
        check("review_and_admit 'xaa' 'xab'" in cmd.get("rot-admit-leaves-xaa", ""),
              f"rotation leaves leg: phase 10 is not the setup's review_and_admit on the rotating side: {cmd.get('rot-admit-leaves-xaa')!r}")
        check(here["leaves"].get("rot-from-11-leaves-xaa", "").strip() == "drive xaa xab goatbuilder 11 13",
              f"rotation leaves leg: phases 11 to 13 are not driven on the rotating side: {here['leaves'].get('rot-from-11-leaves-xaa')!r}")
        # The ordinary command again runs phases 1 to 13: drive has no acceptance surfaces for
        # phase 14, and the acceptance steps before it cover 14.
        for k in ("leaves", "carrier"):
            rr = dict((n, c) for n, c in steps[k]).get(f"rot-rerun-after-{k}-xaa", "")
            check(here[k].get(f"rot-rerun-after-{k}-xaa", "").strip() == "drive xaa xab goatbuilder 1 13"
                  and "for n in 3 6 9" in rr and "--rotate" in rr
                  and "grep -q 'Phase 13 '" in rr and "phase 13 unchanged since it passed" in rr,
                  f"rotation: rerun-after-{k} does not drive phases 1 to 13 with its skip, phase-13-ran and no-rotate checks: {rr!r}")
        # rerun-after's verdict on the ordinary command's output. Phase 13 runs after the
        # leaves leg, which ran phase 10 itself; after another key the run may stop instead at
        # phase 10's operator step. Either way 3, 6 and 9 are skipped and nothing rotates.
        skips = "".join(f"  skipped: phase {n} unchanged since it passed at t; not run again\n" for n in (3, 6, 9))
        ran13 = "Phase 13 \u00b7 federate the SPIRE trust domains\n  ok\n"
        stop10 = ("Phase 10 \u00b7 review what apply rendered\n  stopped: an operator step: do it as the run's "
                  "table shows, then re-run with --from 11\nfederate: ok\n")
        for k, out, want in (("leaves", skips + ran13, 0), ("leaves", skips + stop10, 1), ("transport", skips + stop10, 0),
                             ("transport", skips + ran13, 0), ("transport", stop10, 1), ("transport", skips + ran13 + "--rotate\n", 1)):
            cf = os.path.join(d, f"cmd-rot-rerun-after-{k}-xaa")
            c = pathlib.Path(cf).read_text() if os.path.exists(cf) else "exit 9"
            write_text(os.path.join(d, f"rot-rerun-after-{k}-xaa.out"), out)
            q = subprocess.run(["bash", "-c", c], capture_output=True, text=True)
            check((q.returncode == 0) == (want == 0),
                  f"rotation: rerun-after-{k} on {'phase 13 run' if 'Phase 13' in out else 'the stop at 10'}"
                  f"{'' if '3 unchanged' in out else ' without the skips'}{' with a rotation' if '--rotate' in out else ''} "
                  f"exits {q.returncode}, want {'0' if want == 0 else 'non-zero'}: {q.stdout.strip()[-200:]}")
        other_names = [n for n, _ in steps["carrier"]]
        check(other_names and not any(n.startswith(("rot-admit-", "rot-from-11-")) for n in other_names),
              f"rotation leaves leg: a carrier rotation runs the leaves leg's admission or phases 11 to 13: {other_names}")
    # The admission step runs through rec.py in a child shell, so review_and_admit and what it
    # calls are exported, and a failed step inside it (admit_by_role records its own) fails it.
    line = next((l.strip() for l in u.splitlines() if 'rot_admit "rot-admit-leaves-' in l), "")
    admit_fn = u.split("rot_admit() {", 1)[1].split("\n}\n", 1)[0] if "rot_admit() {" in u else ""
    exported = " ".join(l for l in u.splitlines() if l.lstrip().startswith("export"))
    for f in ("review_and_admit", "admit_by_role", "core_declare", "role_peerings_declared", "rec", "ACL_ASSEMBLE", "REC"):
        check(re.search(r"\b%s\b" % f, exported), f"rotation leaves leg: {f} is not exported for the admission step's child shell")
    with tempfile.TemporaryDirectory() as d:
        for fails, want in ((0, "FAILS=0"), (1, "STOP rot-admit-leaves-xaa failed")):
            script = (f'REC={os.path.join(os.path.dirname(ROOT), "e2e", "rec.py")!r}; export E2E_RECORD_DIR={d!r}; FAILS=0\n'
                      'rec() { python3 "$REC" "$@" || FAILS=$((FAILS + 1)); }\n'
                      f'review_and_admit() {{ echo "admit $*" > "$E2E_RECORD_DIR/admit.called"; FAILS=$((FAILS + {fails})); }}; export -f review_and_admit\n'
                      'die() { echo "STOP $*"; exit 1; }\n'
                      f'rot_admit() {{{admit_fn}\n}}\n'
                      'k=leaves s=xaa them=xab N=fwd\n'
                      f'{line}\n'
                      'echo "FAILS=$FAILS"\n')
            p = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True)
            called = os.path.join(d, "admit.called")
            got = pathlib.Path(called).read_text().strip() if os.path.exists(called) else ""
            check(line and want in p.stdout and got.startswith("admit xaa xab"),
                  f"rotation leaves leg: the admission step through rec.py (inner failures {fails}) is not {want}: {line!r} {got!r} {p.stdout.strip()} {p.stderr.strip()[-300:]}")
    # samples-<key>: --gap for every key whose leg restarts what carries the flow.
    m = re.search(r'\$\(case "\$k" in ([^)]+)\) echo --gap ;; esac\)', u)
    got = {}
    if m:
        p = subprocess.run(["bash", "-c", f'for k in leaves carrier transport signing; do case "$k" in {m.group(1)}) echo "$k gap" ;; *) echo "$k none" ;; esac; done'],
                           capture_output=True, text=True)
        got = dict(l.split() for l in p.stdout.splitlines())
    check(got == {"leaves": "gap", "carrier": "gap", "transport": "gap", "signing": "none"},
          f"rotation leaves leg: samples-<key> does not pass --gap for leaves, carrier and transport only: {got}")


def flow_reader_checks():
    """lib/flow.sh's reader opens the receiving core's subscription again whenever its stream
    ends, until flow_stop, all through one samples.py recorder; flow_stop leaves no reader or
    curl running. Numbers released while the reader was away count as lost: the gap across a
    reconnect is reported with its first and last number and its seconds, and passes only
    inside a rotated side's window."""
    lib = os.path.join(ROOT, "lib", "samples.py")
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "bin"))
        # curl stands in for the core's REST subscription: each connection sends one sample;
        # the first two connections then end (the router restarting), the third stays open.
        fake = os.path.join(d, "bin", "curl")
        write_text(fake, '#!/bin/sh\nc=$(cat "$FAKE/count" 2>/dev/null || echo 0); c=$((c + 1)); echo "$c" > "$FAKE/count"\n'
                         'printf \'data: {"key": "from/xaa/all/flt1100n%s"}\\n\' "$c"\n'
                         '[ "$c" -ge 3 ] || exit 0\nwhile :; do sleep 1; done\n')
        os.chmod(fake, 0o755)
        script = ('set -euo pipefail; export FAKE="$1" RECORD="$1" HERE="$2" PATH="$1/bin:$PATH"\n'
                  'core_ip() { echo 127.0.0.1; }; put_release() { echo 200; }; stored_at() { :; }\n'
                  'sleep() { command sleep 0.2; }\n'
                  '. "$HERE/lib/flow.sh"\n'
                  'flow_start xaa xab t1 reader\n'
                  'for _ in $(seq 1 50); do [ "$(cat "$FAKE/count" 2>/dev/null)" = 3 ] && grep -q n3 "$RECORD/flow-t1.arrived" && break; command sleep 0.2; done\n'
                  'flow_stop t1\n'
                  'command sleep 0.5\n'
                  'kill -0 "$(cat "$RECORD/flow-t1.reader.pid")" 2>/dev/null && echo "READER LEFT" || true\n'
                  'pgrep -f "$FAKE/bin/curl" >/dev/null && echo "CURL LEFT" || true\n'
                  'cut -f2 "$RECORD/flow-t1.arrived" | tr "\\n" " "; echo\n')
        p = subprocess.run(["bash", "-c", script, "x", d, ROOT], capture_output=True, text=True, timeout=60)
        out = p.stdout
        check("flt1100n1 flt1100n2 flt1100n3" in out,
              f"flow reader: the reader does not open the subscription again after its stream ends: {out.strip()!r} {p.stderr.strip()[-300:]}")
        check("READER LEFT" not in out and "CURL LEFT" not in out,
              f"flow reader: flow_stop leaves the reader or its curl running: {out.strip()!r}")
        subprocess.run(["pkill", "-f", os.path.join(d, "bin", "curl")], capture_output=True)
    # The recorder fed two streams in turn, the first cut mid-event: what was released while
    # the reader was away never arrives, so it counts as lost and the gap is reported.
    with tempfile.TemporaryDirectory() as d:
        arrived, sent = os.path.join(d, "arrived"), os.path.join(d, "sent")
        base = time.time() - 2
        ev = lambda n: f'data: {{"key": "from/xaa/all/flt1{int(base) + n}n{n}"}}\n'
        stream = "".join(ev(n) for n in range(1, 41)) + 'data: {"key": "from/xaa/al' + "\n" + "".join(ev(n) for n in range(61, 101))
        p = subprocess.run([sys.executable, lib, "record", arrived, "--prefix", "flt1"], input=stream, capture_output=True, text=True)
        write_text(sent, "".join(f"{base + n:.3f}\tflt1{int(base) + n}n{n}\t200\n" for n in range(1, 101)))

        def judge(*rot):
            q = subprocess.run([sys.executable, lib, "check", "--sent", sent, "--arrived", arrived, "--from", str(base),
                                "--to", str(base + 101), "--gap", *rot], capture_output=True, text=True)
            lines = q.stdout.strip().splitlines()
            return q.returncode, json.loads(lines[0]) if lines else {}, lines[-1] if lines else q.stderr
        rc, rep, last = judge("--rotation", str(base + 30), str(base + 70))
        check(p.returncode == 0 and rc == 0 and rep.get("missing") == list(range(41, 61))
              and [(g["first"], g["last"], g["s"], g["lost"]) for g in rep.get("gaps", [])] == [(41, 60, 21.0, 20)],
              f"flow reader: the gap across a reconnect is not counted lost and reported in the side's window: {rc} {rep} {last}")
        rc, rep, last = judge("--rotation", str(base + 70), str(base + 90))
        check(rc == 1 and rep.get("lost_outside") == list(range(41, 61)),
              f"flow reader: a gap across a reconnect outside every rotated side's window is not a FAIL: {rc} {rep} {last}")


def rotate_refusal_checks():
    """units/rotation.sh reads a key the goatbuilder under test refuses to rotate
    from the refusal's code, and marks that key's checks BLOCKED instead of
    failing the unit. Every code `rotate` refuses with before anything runs
    (each goat_errors::coded in crates/goatbuilder/src/federate/rotation.rs) must
    be one it reads: a hand-declared forwarder's GB-312, for one."""
    unit = pathlib.Path(os.path.join(ROOT, "units", "rotation.sh")).read_text()
    m = re.search(r"why=\"\$\(grep -m1 -oE '([^']+)' \"\$out\"", unit)
    check(m is not None, "rotate refusals: units/rotation.sh has no refusal grep")
    if m is None:
        return
    pattern = m.group(1)
    src = pathlib.Path(os.path.join(ROOT, "..", "..", "crates", "goatbuilder", "src", "federate", "rotation.rs")).read_text()
    # A run's own fault is not a refusal of the key, and the unit fails on it:
    # a file it could not write (GB-254), a rotation id file that is not one
    # (GB-321), a state the code rules out (GB-322).
    faults = {"GB-254", "GB-321", "GB-322"}
    codes = sorted(set(re.findall(r'goat_errors::coded\(\s*"(GB-\d+)"', src)) - faults)
    check(len(codes) >= 3, f"rotate refusals: rotation.rs names too few codes: {codes}")
    for code in codes:
        sample = f"`rotate xab carrier`: peering xab on zagros declares something. Nothing ran ({code}). Do this instead\n"
        p = subprocess.run(["grep", "-m1", "-oE", pattern], input=sample, capture_output=True, text=True)
        check(p.returncode == 0 and code in p.stdout, f"rotate refusals: units/rotation.sh does not read {code} as a refusal (pattern {pattern})")


def live_images_checks():
    """live-host.sh images against a docker that holds only the images named in HELD."""
    zen = "ghcr.io/usareur-af/zenoh-pqc@sha256:" + "1" * 64
    spire = "ghcr.io/spiffe/spire-server:1.0@sha256:" + "2" * 64
    rp = "ghcr.io/example-org/goat-fed-republisher@sha256:" + "3" * 64
    with tempfile.TemporaryDirectory() as d:
        log = os.path.join(d, "docker.log")
        os.makedirs(os.path.join(d, "bin"))
        write_text(os.path.join(d, "bin", "docker"),
                   "#!/bin/sh\necho \"$*\" >> %s\n"
                   "case \"$1 $2\" in \"image inspect\") case \" $HELD \" in *\" $3 \"*) exit 0 ;; esac; exit 1 ;; esac\n"
                   "[ \"$1\" = pull ] && [ \"$2\" = -q ] && exit 0\nexit 2\n" % log)
        os.chmod(os.path.join(d, "bin", "docker"), 0o700)
        env = dict(os.environ, PATH=os.path.join(d, "bin") + ":" + os.environ["PATH"], HELD=zen,
                   FED_ZENOH_IMAGE=zen, FED_SPIRE_IMAGE=spire, FED_REPUBLISHER_IMAGE=rp)
        r = subprocess.run(["bash", os.path.join(ROOT, "live-host.sh"), "images"], env=env, capture_output=True, text=True)
        calls = ""
        if os.path.exists(log):
            with open(log, encoding="utf-8") as fh:
                calls = fh.read()
        check(r.returncode == 0 and "present: " + zen in r.stdout and "images ok" in r.stdout, f"live images: a held image is not used as it is: {r.returncode} {r.stdout}{r.stderr}")
        check("pull -q " + zen not in calls, f"live images: a held image was pulled: {calls}")
        check("pull -q " + spire in calls and "pull -q " + rp in calls and "pulled: " + spire in r.stdout, f"live images: an image not held was not pulled: {calls}")
        env["FED_ZENOH_IMAGE"] = "ghcr.io/usareur-af/zenoh-pqc:latest"
        r = subprocess.run(["bash", os.path.join(ROOT, "live-host.sh"), "images"], env=env, capture_output=True, text=True)
        check(r.returncode != 0 and "digest-pinned" in r.stderr, f"live images: an image by tag is not refused: {r.returncode} {r.stderr}")
    with tempfile.TemporaryDirectory() as d:
        for held in (True, False):
            b = os.path.join(d, str(held))
            os.makedirs(b)
            write_text(os.path.join(b, "docker"), "#!/bin/sh\n[ \"$1 $2\" = \"compose version\" ] && exit %d\nexit 0\n" % (0 if held else 1))
            os.chmod(os.path.join(b, "docker"), 0o700)
            r = subprocess.run(["bash", os.path.join(ROOT, "live-host.sh"), "packages"], env=dict(os.environ, PATH=b + ":/usr/bin:/bin"), capture_output=True, text=True)
            words = set(r.stdout.split())
            ubuntu_docker = {"docker.io", "docker-compose-v2"}
            role = set(read_yaml(os.path.join(os.path.dirname(ROOT), "ansible/roles/docker-engine/defaults/main.yml"))["docker_engine_packages"])
            check(r.returncode == 0 and "wireguard-tools" in words and ubuntu_docker.isdisjoint(words)
                  and (role.isdisjoint(words) if held else role <= words),
                  f"live packages: docker {'held' if held else 'absent'}: {r.returncode} {r.stdout}{r.stderr}")
    base = ["bash", os.path.join(ROOT, "live.sh"), "--dry-run", "--scenario", "1", "--pasture-host", "192.0.2.11", "--meadow-host", "192.0.2.12"]
    env = {k: v for k, v in os.environ.items() if k != "GHCR_READ_TOKEN"}
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run(base + ["--images-present", "--record", d], env=env, capture_output=True, text=True)
        out = r.stdout + r.stderr
        check(r.returncode == 0 and "docker login" not in out and "logout" not in out, f"live --images-present: a dry run logs a host in or fails: {r.returncode} {out[-600:]}")
        r = subprocess.run(base + ["--images-present", "--record", d], env=dict(env, FED_LIVE_PORT_BASE_PASTURE="38", FED_LIVE_PORT_BASE_MEADOW="48"), capture_output=True, text=True)
        check(r.returncode == 0 and "-L 38000,38101-38103 to pasture; 48000,48101-48103 to meadow" in r.stderr, f"live: the forwards' ports do not move with FED_LIVE_PORT_BASE_*: {r.returncode} {r.stderr[-600:]}")
    # The zenoh image is public: with no token the hosts pull it anonymously, and a token,
    # when one is set, still logs each host in.
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run(base + ["--record", d], env=env, capture_output=True, text=True)
        out = r.stdout + r.stderr
        check(r.returncode == 0 and "docker login" not in out and "anonymously" in out,
              f"live: without a token a dry run logs a host in, or fails: {r.returncode} {out[-600:]}")
        r = subprocess.run(base + ["--record", d], env=dict(env, GHCR_READ_TOKEN="fixture-token"), capture_output=True, text=True)
        out = r.stdout + r.stderr
        check(r.returncode == 0 and out.count("docker login ghcr.io") == 2 and "fixture-token" not in out,
              f"live: with a token a dry run does not log both hosts in: {r.returncode} {out[-600:]}")
    gb = os.path.join(tempfile.gettempdir(), "no-such-binary")
    r = subprocess.run(["bash", os.path.join(ROOT, "live.sh"), "--goat", gb, "--goatbuilder", gb, "--pasture-host", "192.0.2.11", "--meadow-host", "192.0.2.12"], env=env, capture_output=True, text=True)
    check(r.returncode != 0 and "GHCR_READ_TOKEN" not in r.stderr, f"live: a missing token is refused, though the image is public: {r.returncode} {r.stderr}")


def live_reset_and_docker_ce_checks():
    """reset takes off what a run leaves; prereqs installs Docker's own packages under the role's key."""
    src = pathlib.Path(os.path.join(ROOT, "live-host.sh")).read_text(encoding="utf-8")
    reset = src.split("\nreset)\n", 1)[1].split("\n  ;;\n", 1)[0] if "\nreset)\n" in src else ""
    for want, what in (("'goat-peering-bundle-*'", "the bundle units by any partner's name"),
                       ("fed-live-core-addr.service", "the core address unit"),
                       ("ip link del fed-core0", "the core address interface"),
                       ("--filter name=goat-fed-republisher", "the republisher's container"),
                       ("/etc/systemd/system/fed-live-core-addr.service", "the core address unit file")):
        check(want in reset, f"live reset: does not take off {what} ({want})")
    check("goat-peering-bundle-in.socket" not in reset, "live reset: still names the bundle units without the partner")
    disable = [l for l in reset.splitlines() if l.strip().startswith("systemctl disable")]
    check(len(disable) == 1 and "*" not in disable[0],
          f"live reset: systemctl disable takes no glob, so it must name the bundle units: {disable}")
    check("list-unit-files --no-legend 'goat-peering-bundle-*'" in reset and "$bundles" in disable[0] if disable else False,
          "live reset: the bundle units are not disabled by the names systemd lists")
    check("/etc/systemd/system/*.wants/goat-peering-bundle-*" in reset,
          "live reset: the .wants links of bundle units whose file is gone survive the reset")
    # The script runs under set -euo pipefail, and list-unit-files exits 1 when no unit
    # matches: on a clean host the listing line must leave bundles empty, not end the reset.
    listing = [l.strip() for l in reset.splitlines() if l.strip().startswith("bundles=")]
    with tempfile.TemporaryDirectory() as d:
        write_text(os.path.join(d, "systemctl"), "#!/usr/bin/env bash\necho '0 unit files listed.' >&2\nexit 1\n")
        os.chmod(os.path.join(d, "systemctl"), 0o755)
        r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + (listing[0] if listing else "false") + "\necho \"[$bundles]\""],
                           env=dict(os.environ, PATH=d + os.pathsep + os.environ["PATH"]), capture_output=True, text=True)
    check(r.returncode == 0 and r.stdout.strip() == "[]",
          f"live reset: with no bundle unit, the listing line ends the reset under set -euo pipefail: rc={r.returncode} {r.stdout!r}")
    prereqs = src.split("\nprereqs)\n", 1)[1].split("\n  ;;\n", 1)[0] if "\nprereqs)\n" in src else ""
    role = read_text(os.path.join(os.path.dirname(ROOT), "ansible/roles/docker-engine/defaults/main.yml"))
    key = re.search(r'docker_engine_apt_key_sha256: "([0-9a-f]{64})"', role).group(1)
    check(key in src, "live prereqs: Docker's key is not pinned to the docker-engine role's digest")
    check("https://download.docker.com/linux/ubuntu" in src and "signed-by=" in src, "live prereqs: Docker's repository is not set up under its key")
    check("docker.io" in prereqs and "purge" in prereqs, "live prereqs: a host's Ubuntu docker.io is not replaced by Docker's packages")


def live_clone_gc_checks():
    """live-host.sh clone turns auto gc off in the repository it removes, before the commit that would start one."""
    src = pathlib.Path(os.path.join(ROOT, "live-host.sh")).read_text(encoding="utf-8")
    body = src.split("\nclone)\n", 1)[1].split("\n  ;;\n", 1)[0] if "\nclone)\n" in src else ""
    lines = [l.strip() for l in body.splitlines()]
    def at(text):
        return next((i for i, l in enumerate(lines) if text in l), -1)
    init, off, commit, rm = at('git -C "$D/src" init'), at('git -C "$D/src" config gc.auto 0'), at('git -C "$D/src" commit'), max(i for i, l in enumerate(lines) if l == 'rm -rf "$D/src"') if 'rm -rf "$D/src"' in lines else -1
    check(-1 < init < off < commit < rm, f"live clone: auto gc is not off between init and commit in the repository clone removes (init {init}, gc.auto 0 {off}, commit {commit}, rm {rm})")


def live_collect_step_logs_checks():
    """live-host.sh collect prints the driver's step logs whole: the only place a failed task's output is."""
    src = pathlib.Path(os.path.join(ROOT, "live-host.sh")).read_text(encoding="utf-8")
    body = src.split("\ncollect)\n", 1)[1].split("\n  ;;\n", 1)[0] if "\ncollect)\n" in src else ""
    check("/root/.goat/state/runs/*/logs/*.log" in body and 'cat "$f"' in body, "live collect: the driver's step logs are not in the record")


def prepare_only_runs_no_docker_checks():
    """run.sh --prepare-only says it needs no Docker; its exit runs no docker command either."""
    with tempfile.TemporaryDirectory() as d:
        bindir, log = os.path.join(d, "bin"), os.path.join(d, "docker.log")
        os.makedirs(bindir)
        write_text(os.path.join(bindir, "docker"), '#!/bin/sh\necho "$*" >> "%s"\nexit 0\n' % log)
        write_text(os.path.join(bindir, "goatbuilder"), "#!/bin/sh\nexit 1\n")
        for f in ("docker", "goatbuilder"):
            os.chmod(os.path.join(bindir, f), 0o755)
        env = dict(os.environ, PATH=bindir + os.pathsep + os.environ["PATH"])
        env.pop("KEEP", None)
        p = subprocess.run(["bash", os.path.join(ROOT, "run.sh"), "--prepare-only",
                            "--goatbuilder", os.path.join(bindir, "goatbuilder"), "--work", os.path.join(d, "work")],
                           env=env, capture_output=True, text=True, timeout=600)
        calls = read_text(log).splitlines() if os.path.exists(log) else []
        check(p.returncode in (0, 1) and "spire image:" in p.stdout and not calls,
              f"prepare-only: rc {p.returncode}, docker called {len(calls)} time(s): {calls[:2]}")
        # The SPIRE image is components.spire.fleet as the fleet pins it, the org filled in: the
        # upstream server or the FIPS build (ops/spire-fips).
        pin = str(((yaml.safe_load(read_text(os.path.join(ROOT, "..", "pins", "fleet-pins.yaml"))).get("components") or {})
                   .get("spire") or {}).get("fleet") or "").replace("{{ ghcr_org }}", "usareur-af")
        shown = re.search(r"^spire image: (\S+)$", p.stdout, re.M)
        check(shown is not None and shown.group(1) == pin,
              f"prepare-only: the SPIRE image is not the fleet pin {pin!r}: {shown.group(1) if shown else None!r}")
        # The negative control: the teardown the full run's exit runs does reach the stand-in.
        script = (f'set -euo pipefail; HERE={ROOT}; REPO={os.path.dirname(os.path.dirname(ROOT))}; WORK={d}/work; '
                  f'RECORD={d}/rec; GOAT=; GB=; KEEP=0; ONLY=; . {ROOT}/lib/engine.sh; sleep() {{ :; }}; final || true')
        subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, cwd=ROOT, timeout=120)
        check(os.path.exists(log) and "rm -f -v" in read_text(log),
              "prepare-only control: the full run's teardown made no docker call through the stand-in")


def twodriver_end_state_checks():
    """lib/handoff.py's end-state judges and lib/edgekill.sh, for the two-driver scenario (gate row B10)."""
    h = os.path.join(ROOT, "lib", "handoff.py")
    run = lambda *a: subprocess.run([sys.executable, h, *a], capture_output=True, text=True)
    with tempfile.TemporaryDirectory() as d:
        # stop-text: the person's text in the report's own "handoff" row names every argv, quoted
        # as goatbuilder quotes it (a safe word as it is, any other in single quotes).
        cmd = ["goatbuilder", "federate", "xab", "--side", "edge", "--from", "11", "--to", "11", "--expect-commit", "c" * 40]
        imp = ["goatbuilder", "federate", "import", "xab", "11", "{result}", "--sha256", "{code}"]
        thn = ["goatbuilder", "federate", "xab", "--from", "12", "--note", "it's"]
        lines = ["goatbuilder federate xab --side edge --from 11 --to 11 --expect-commit " + "c" * 40,
                 "goatbuilder federate import xab 11 '{result}' --sha256 '{code}'",
                 "goatbuilder federate xab --from 12 --note 'it'\\''s'"]
        def report(text):
            return {"ok": True, "handoff": {"phase": 11, "run_on": "edge", "command": cmd, "commit": "c" * 40, "carry": [],
                    "result": "handoff/11/edge.json", "import": imp, "then": thn},
                    "checks": [{"name": "handoff", "ok": True, "detail": text}, {"name": "note", "ok": True, "detail": lines[2]}]}
        write_text(os.path.join(d, "st.json"), json.dumps(report("waiting:\n  " + "\n  ".join(lines))))
        r = run("stop-text", os.path.join(d, "st.json"))
        check(r.returncode == 0, f"stop-text: a text naming every argv is refused: {r.stderr.strip()}")
        write_text(os.path.join(d, "st2.json"), json.dumps(report("waiting:\n  " + "\n  ".join(lines[:2]))))
        r = run("stop-text", os.path.join(d, "st2.json"))
        check(r.returncode == 2 and "then" in r.stderr, f"stop-text: a text without the then argv (named only in another row) passes: {r.returncode} {r.stderr.strip()}")
        write_text(os.path.join(d, "st3.json"), json.dumps(report("waiting:\n  " + lines[0] + " --extra\n  " + "\n  ".join(lines[1:]))))
        r = run("stop-text", os.path.join(d, "st3.json"))
        check(r.returncode == 2, "stop-text: a line that only begins with the command passes")
        write_text(os.path.join(d, "st4.json"), json.dumps({"ok": True}))
        r = run("stop-text", os.path.join(d, "st4.json"))
        check(r.returncode == 2, "stop-text: a report without a hand-off passes")
        # journal: every phase 1..14 passed at its latest line, each edge phase imported and unchanged.
        sha = "sha256:" + "ab" * 32
        def status(phases=None, imported=None, **kw):
            p = {"peering": "xab", "journal": "ok", "next": "",
                 "phases": phases if phases is not None else [{"phase": n, "outcome": "passed", "at": "t", "run": "r", "attempts": 1} for n in range(1, 15)],
                 "imported": imported if imported is not None else [{"phase": n, "file": f"handoff/{n}/edge.json", "sha256": sha, "at": "t", "run": "r", "file_now": "as imported"} for n in (1, 2, 3, 11, 12, 13, 14)]}
            p.update(kw)
            return {"schema": "goatbuilder.federate.status/v1", "peerings": [p]}
        edge = "1,2,3,11,12,13,14"
        def j(name, doc):
            write_text(os.path.join(d, name), json.dumps(doc))
            return run("journal", os.path.join(d, name), "--edge", edge)
        r = j("j0.json", status())
        check(r.returncode == 0, f"journal: a complete journal is refused: {r.stderr.strip()}")
        r = j("j1.json", status(imported=[i for i in status()["peerings"][0]["imported"] if i["phase"] != 12]))
        check(r.returncode == 2 and "12" in r.stderr, "journal: a missing phase 12 import passes")
        imps = status()["peerings"][0]["imported"]; imps[3]["file_now"] = "changed: sha256:" + "cd" * 32
        r = j("j2.json", status(imported=imps))
        check(r.returncode == 2, "journal: an imported file changed since passes")
        ph = status()["peerings"][0]["phases"] + [{"phase": 9, "outcome": "failed", "at": "t2", "run": "r2", "attempts": 2}]
        r = j("j3.json", status(phases=ph))
        check(r.returncode == 2 and "9" in r.stderr, "journal: a phase whose latest line failed passes")
        r = j("j4.json", status(phases=[x for x in status()["peerings"][0]["phases"] if x["phase"] != 5]))
        check(r.returncode == 2, "journal: a phase missing from the journal passes")
        imps = status()["peerings"][0]["imported"]; imps[0]["sha256"] = "sha256:short"
        r = j("j5.json", status(imported=imps))
        check(r.returncode == 2, "journal: an import with no sha256 passes")
        # at14: phase 14 passed, no hand-off waiting, acceptance PASS with nothing failed, skipped or blocked, on this agreement.
        acc = {"verdict": "PASS", "counts": {"PASS": 12, "FAIL": 0, "BLOCKED": 0, "SKIP": 0, "NOT APPLICABLE": 2}, "agreement": "current", "path": "p"}
        def a(name, doc):
            write_text(os.path.join(d, name), json.dumps(doc))
            return run("at14", os.path.join(d, name))
        r = a("a0.json", status(acceptance=acc))
        check(r.returncode == 0, f"at14: a peering at phase 14 with its evidence is refused: {r.stderr.strip()}")
        r = a("a1.json", status())
        check(r.returncode == 2, "at14: a status with no acceptance passes")
        r = a("a2.json", status(acceptance=dict(acc, counts=dict(acc["counts"], SKIP=1))))
        check(r.returncode == 2, "at14: an acceptance with a skipped check passes")
        r = a("a3.json", status(acceptance=dict(acc, agreement="stale")))
        check(r.returncode == 2, "at14: an acceptance on another agreement passes")
        r = a("a4.json", status(acceptance=acc, handoff={"phase": 14}))
        check(r.returncode == 2, "at14: a peering still waiting on the edge passes")
        r = a("a5.json", status(acceptance=acc, phases=[x for x in status()["peerings"][0]["phases"] if x["phase"] != 14]))
        check(r.returncode == 2, "at14: a peering without phase 14 passes")
        # lib/edgekill.sh against a stand-in docker that runs the command here: the edge half is
        # killed by its process group once its play runs, then run again to its way back.
        bind = os.path.join(d, "bin"); os.mkdir(bind)
        write_text(os.path.join(bind, "docker"), "#!/usr/bin/env bash\n[ \"$1\" = exec ] || exit 99\nshift\nwhile :; do case \"$1\" in -e|-w) shift 2 ;; -i) shift ;; *) break ;; esac; done\nshift\nexec \"$@\"\n")
        os.chmod(os.path.join(bind, "docker"), 0o700)
        code = " ".join(("ab" * 32)[i:i + 4] for i in range(0, 32, 4))
        wb = json.dumps({"handoff": {"run_on": "controller", "command": None, "result_path": "/r", "result_sha256": "ab" * 32,
                                     "confirm_code": code, "import": ["i"], "then": ["t"]}})
        fake = os.path.join(d, "fake-edge")
        write_text(fake, "#!/usr/bin/env bash\nm=\"$TD_TEST_DIR/started\"\nif [ -e \"$m\" ]; then printf '%s\\n' '" + wb + "'; exit 0; fi\n: > \"$m\"\nexec python3 -c 'import time; time.sleep(60)' fake-ansible-playbook\n")
        os.chmod(fake, 0o700)
        env = dict(os.environ, PATH=bind + os.pathsep + os.environ["PATH"], TD_TEST_DIR=d, TD_KILL_PIDFILE=os.path.join(d, "pgid"), TD_KILL_WAIT="20")
        lib = os.path.join(ROOT, "lib", "edgekill.sh")
        way = os.path.join(d, "way.json")
        t0 = time.time()
        r = subprocess.run(["bash", "-c", f". '{lib}' && td_kill_resume edrv xab '{way}' fake-ansible-playbook '{fake}'"], env=env, capture_output=True, text=True, timeout=60)
        check(r.returncode == 0 and "killed" in r.stdout and time.time() - t0 < 30, f"edgekill: the edge half is not killed and resumed: {r.returncode} {r.stdout} {r.stderr}")
        check(os.path.exists(way) and '"run_on": "controller"' in read_text(way), "edgekill: the resumed run's way back is not where the unit reads it")
        if os.path.exists(os.path.join(d, "started")):
            os.remove(os.path.join(d, "started"))
        write_text(os.path.join(d, "quick"), "#!/usr/bin/env bash\nprintf '%s\\n' '" + wb + "'\n")
        os.chmod(os.path.join(d, "quick"), 0o700)
        r = subprocess.run(["bash", "-c", f". '{lib}' && td_kill_resume edrv xab '{way}' fake-ansible-playbook '{os.path.join(d, 'quick')}'"], env=env, capture_output=True, text=True, timeout=60)
        check(r.returncode != 0 and "before" in (r.stdout + r.stderr), f"edgekill: an edge half that ended before the kill counts as killed: {r.returncode} {r.stdout} {r.stderr}")
    # run-line: the argv the unit runs, as one shell line, with the operator's --yes after
    # goatbuilder (no terminal to confirm on: GB-008), each word quoted for the shell.
    r = run("run-line", json.dumps(["goatbuilder", "federate", "xab", "--side", "edge", "--from", "1", "--to", "1"]))
    check(r.returncode == 0 and r.stdout.strip() == "goatbuilder --yes federate xab --side edge --from 1 --to 1", f"run-line: no --yes after goatbuilder: {r.stdout!r} {r.stderr.strip()}")
    r = run("run-line", json.dumps(["goatbuilder", "--yes", "federate", "import", "xab", "1", "/tmp/a b.json"]))
    check(r.returncode == 0 and r.stdout.strip() == "goatbuilder --yes federate import xab 1 '/tmp/a b.json'", f"run-line: --yes doubled or a word unquoted: {r.stdout!r}")
    r = run("run-line", json.dumps(["sh", "-c", "true"]))
    check(r.returncode == 2, "run-line: an argv that is not goatbuilder's is run")
    u0 = read_text(os.path.join(ROOT, "units", "twodrivers.sh"))
    check("shlex.join" not in u0 and u0.count('"$TD_HANDOFF" run-line') >= 3, "twodrivers.sh: runs a hand-off argv without handoff.py run-line")
    # td_sync_checkout, against a stand-in docker: it fails when any of its steps fails (the
    # controller's bundle, the copies, the edge's fetch or checkout), and passes when all do.
    u1 = read_text(os.path.join(ROOT, "units", "twodrivers.sh"))
    m = re.search(r"^td_sync_checkout\(\) \{.*?^\}$", u1, re.S | re.M)
    check(m is not None, "twodrivers.sh: no td_sync_checkout")
    if m:
        with tempfile.TemporaryDirectory() as d:
            bind = os.path.join(d, "bin"); os.mkdir(bind)
            write_text(os.path.join(bind, "docker"), "#!/usr/bin/env bash\ncase \"$*\" in\n  *'bundle create'*) exit \"${STUB_BUNDLE_RC:-0}\" ;;\n  *'checkout -q --detach'*) exit \"${STUB_CHECKOUT_RC:-0}\" ;;\nesac\nexit 0\n")
            os.chmod(os.path.join(bind, "docker"), 0o700)
            fn = os.path.join(d, "fn.sh"); write_text(fn, m.group(0) + "\n")
            def sync(**rc):
                env = dict(os.environ, PATH=bind + os.pathsep + os.environ["PATH"], HP="fe2e-l1", WORK=d, **{k: str(v) for k, v in rc.items()})
                os.makedirs(os.path.join(d, "xaa"), exist_ok=True)
                return subprocess.run(["bash", "-c", f". '{fn}' && td_sync_checkout xaa {'c' * 40}"], env=env, capture_output=True, text=True, timeout=30)
            r = sync()
            check(r.returncode == 0, f"td_sync_checkout: refused when every step passed: {r.stdout} {r.stderr}")
            r = sync(STUB_BUNDLE_RC=128)
            check(r.returncode != 0, "td_sync_checkout: passes when the controller's checkout gave no bundle")
            r = sync(STUB_CHECKOUT_RC=1)
            check(r.returncode != 0, "td_sync_checkout: passes when the edge's checkout of the commit failed")
    # docker cp reaches beneath a tmpfs: systemd mounts one at /tmp inside each host, so a file
    # docker cp writes or reads there is not the one a process in the host sees.
    for ln in u1.splitlines():
        check(not ("docker cp" in ln and re.search(r'-(ops|edrv|edge|core)[^ ]*:/tmp/', ln)), f"twodrivers.sh: docker cp to or from /tmp in a host: {ln.strip()}")
    # The edge driver reaches its edge host at the address the inventory names (edge_ip), the
    # one goatbuilder's probe and plays use, through its own network; the check proves that one.
    m = re.search(r"^td_edge_driver\(\) \{.*?^\}$", u1, re.S | re.M)
    check(m is not None and 'ip route add "$(edge_ip "$s")/32" via "$(edrv_edge_ip "$s")"' in m.group(0),
          "twodrivers.sh: the edge driver has no route to the edge host's inventory address")
    reach = [ln for ln in u1.splitlines() if '"td-$s-edge-driver-reaches-the-edge"' in ln]
    check(len(reach) == 1 and 'goat@$(edge_ip "$s")' in reach[0],
          "twodrivers.sh: the edge driver's reach check does not use the inventory's address")
    # The controller runs every goatbuilder command, the import and the run after it included,
    # in the environment drive gives the one-driver avenue (the CA, the signing key, the core,
    # the context, the directory): the same variable names, read from both functions.
    eng = read_text(os.path.join(ROOT, "lib", "engine.sh"))
    dm = re.search(r"^drive\(\) \{.*?^\}$", eng, re.S | re.M)
    tm = re.search(r"^td_ctl_exec\(\) \{.*?^\}$", u1, re.S | re.M)
    # (drive's lines for the script avenue only are not the controller's: this unit drives goatbuilder)
    names = lambda body: set(re.findall(r"-e \"?([A-Z_][A-Z0-9_]*)[=\"]",
                                        "\n".join(x for x in body.splitlines() if '= script ]' not in x)))
    check(dm is not None and tm is not None and names(dm.group(0)) == names(tm.group(0)),
          f"twodrivers.sh: td_ctl_exec's environment is not drive's: {sorted(names(dm.group(0)) ^ names(tm.group(0))) if dm and tm else 'no td_ctl_exec'}")
    for step in ("imported", "then"):
        ln = [x for x in u1.splitlines() if f'"td-$s-handoff-$phase-{step}"' in x]
        nxt = u1.splitlines()[u1.splitlines().index(ln[0]) + 1] if ln else ""
        check("td_ctl_exec" in nxt, f"twodrivers.sh: the controller's {step} step does not run in td_ctl_exec")
    # The controller holds the operator's goat context (profile, CA roots, declaration) and its
    # working directory, which prepare_edge places on the workspace, as peer_agree does for the
    # one-driver units; the side that listens first is A.
    um = re.search(r"^unit_main\(\) \{.*?^\}$", u1, re.S | re.M)
    body = um.group(0) if um else ""
    pa, pb = body.find('prepare_edge "$A" "$B" true'), body.find('prepare_edge "$B" "$A" false')
    dl = body.find("td_declare_two")
    check(pa >= 0 and pb >= 0 and dl > max(pa, pb), "twodrivers.sh: the controllers get no goat context (prepare_edge) before the run")
    # `drivers: two` reaches the controller's checkout through its trunk (core_declare: commit in
    # the clone, push to origin, fast-forward the driver), as a reviewed change does: the plays'
    # preflight refuses a local main that has diverged from origin.
    dm2 = re.search(r"^td_declare_two\(\) \{.*?^\}$", u1, re.S | re.M)
    dbody = dm2.group(0) if dm2 else ""
    check("core_declare" in dbody and "git commit" not in dbody and "git add" not in dbody,
          "twodrivers.sh: td_declare_two commits on the controller instead of through its trunk (core_declare)")
    # Phases 5 and 10 stop for a person and hand nothing off (FED_NO_DIRECTORY: the packages are
    # exchanged by hand; phase 10: review and admission). The unit follows each side to the
    # phase-5 stop, exchanges as the one-driver units do, follows from 6 to the phase-10 stop,
    # reviews and admits on both sides, then follows from 11 to the end.
    # After the exchange each side runs phase 5 again over what is placed now: goatbuilder records
    # a by-hand step as done (at --from 6) only over what the phase read when it stopped.
    order = [body.find(x) for x in ('td_follow "$s" "$(other "$s")" "" 5', 'exchange "$A" "$B"',
                                    'td_follow "$s" "$(other "$s")" 5 5',
                                    'td_follow "$s" "$(other "$s")" 6 10', 'review_and_admit "$A" "$B"',
                                    'review_and_admit "$B" "$A"', 'td_follow "$s" "$(other "$s")" 11 ""')]
    check(all(i >= 0 for i in order) and order == sorted(order),
          f"twodrivers.sh: unit_main does not follow to 5, exchange, run 5 again, follow 6-10, admit both, follow from 11: {order}")
    fm = re.search(r"^td_follow\(\) \{.*?^\}$", u1, re.S | re.M)
    fbody = fm.group(0) if fm else ""
    check('--from' in fbody.split("while")[0] and '"$TD_HANDOFF" stopped' in fbody,
          "twodrivers.sh: td_follow neither starts from a phase nor checks the stop it ends at")
    check('stops-at-phase-$stop${from:+-from-$from}' in fbody,
          "twodrivers.sh: a stop checked twice (phase 5, then 5 again) records two steps of one name")
    with tempfile.TemporaryDirectory() as d:
        def st(phases, handoff=None):
            p = {"peering": "xab", "phases": [{"phase": n, "outcome": o} for n, o in phases]}
            if handoff:
                p["handoff"] = handoff
            write_text(os.path.join(d, "s.json"), json.dumps({"peerings": [p]}))
            return run("stopped", os.path.join(d, "s.json"), "5")
        r = st([(n, "passed") for n in range(1, 5)] + [(5, "stopped")])
        check(r.returncode == 0, f"stopped: a run stopped by hand at 5 is refused: {r.stderr.strip()}")
        r = st([(n, "passed") for n in range(1, 5)] + [(5, "failed")])
        check(r.returncode == 2, "stopped: a phase 5 that failed reads as stopped")
        r = st([(n, "passed") for n in range(1, 4)] + [(4, "failed"), (5, "stopped")])
        check(r.returncode == 2, "stopped: a stop after a failed phase passes")
        r = st([(n, "passed") for n in range(1, 5)] + [(5, "stopped")], handoff={"phase": 5})
        check(r.returncode == 2, "stopped: a stop with a hand-off waiting passes")
        # An earlier by-hand stop stays 'stopped' at its latest line once the run carries on
        # past it (--from 6): at the phase-10 stop, phase 5 at 'stopped' is the exchange done.
        def st10(phases):
            p = {"peering": "xab", "phases": [{"phase": n, "outcome": o} for n, o in phases]}
            write_text(os.path.join(d, "s10.json"), json.dumps({"peerings": [p]}))
            return run("stopped", os.path.join(d, "s10.json"), "10")
        r = st10([(n, "passed") for n in range(1, 5)] + [(5, "stopped")] + [(n, "passed") for n in range(6, 10)] + [(10, "stopped")])
        check(r.returncode == 0, f"stopped: phase 5's by-hand stop refuses the phase-10 stop: {r.stderr.strip()}")
        r = st10([(n, "passed") for n in range(1, 4)] + [(4, "stopped")] + [(n, "passed") for n in range(5, 10)] + [(10, "stopped")])
        check(r.returncode == 2, "stopped: a phase that is no by-hand stop passes at 'stopped'")
    # A step that runs a unit function in `bash -c` needs the function exported (the kill step's
    # td_kill_resume from lib/edgekill.sh was not: "command not found").
    ek = read_text(os.path.join(ROOT, "lib", "edgekill.sh"))
    exported = set()
    for src in (u1, ek):
        for line in src.splitlines():
            if line.startswith("export -f "):
                exported.update(line.split()[2:])
    called = set(re.findall(r'"\s*(td_[a-z_]+) ', u1))
    check(called and not (called - exported), f"twodrivers.sh: bash -c steps call functions that are not exported: {sorted(called - exported)}")
    # A failed edge run or then step leaves its fatal line in the driver's own run log
    # (~/.goat/state/runs/<run>/logs): the unit copies that run's logs into the record.
    check("td_run_logs" in fbody and "/root/.goat/state/runs" in u1,
          "twodrivers.sh: a failed edge run or then step does not copy the driver's run logs into the record")
    # The edge driver manages the edge over SSH from its own address: the edge's host firewall
    # admits it as a management source (GB-213 otherwise), declared through the trunk before
    # phase 1, as `drivers: two` is.
    fw = re.search(r"^td_fw_admit_edge_driver\(\) \{.*?^\}$", u1, re.S | re.M)
    fwb = fw.group(0) if fw else ""
    check("edrv_ip" in fwb and "core_declare" in fwb and "goat_host_firewall_management_sources" in fwb
          and 0 <= body.find("td_fw_admit_edge_driver") < body.find("controller-phase-1-hands-off"),
          "twodrivers.sh: the edge driver's address is not a management source on the edge before phase 1")
    # The unit records the end state from these judges, and no step is a fixed failure.
    u = read_text(os.path.join(ROOT, "units", "twodrivers.sh"))
    for needle in ('"$TD_HANDOFF" journal', '"$TD_HANDOFF" at14', '"$TD_HANDOFF" stop-text', "td_kill_resume", "lib/edgekill.sh"):
        check(needle in u, f"twodrivers.sh: does not use {needle}")
    check("is measured once the hand-offs run end to end" not in u, "twodrivers.sh: the killed-and-resumed step is still a fixed failure")


def rest_relay_checks():
    """The lab's REST relays (lib/engine.sh core_rest_relay) are stopped on every core host
    of the run, and a pid file that names no running relay is neither killed nor taken for
    one: RELAY_RUNNING, run here against a stand-in pid file and relay."""
    with open(os.path.join(ROOT, "lib", "engine.sh"), encoding="utf-8") as fh:
        e = fh.read()
    m = re.search(r"^RELAY_RUNNING='(.*)'$", e, re.M)
    check(m is not None, "relay: engine.sh defines no one-line RELAY_RUNNING")
    fin = re.search(r"^final\(\) \{\n(.*?)\n\}", e, re.M | re.S)
    check(fin is not None and "partner_list" not in fin.group(1) and "docker ps" not in fin.group(1)
          and '"${HOSTS[@]}"' in fin.group(1) and "*-core)" in fin.group(1)
          and "$RELAY_RUNNING" in fin.group(1),
          "relay: final() does not stop the relay on each of this run's own core hosts (HOSTS) through RELAY_RUNNING")
    # The loop itself, run with docker standing in: a lab beside this one under another
    # prefix (fed-nh beside fed) is never touched.
    if fin is not None:
        with tempfile.TemporaryDirectory() as d:
            write_text(os.path.join(d, "docker"), "#!/bin/sh\n[ \"$1\" = exec ] && echo \"$2\" >> \"%s/touched\"\n[ \"$1\" = ps ] && printf 'fed-xaa-core\\nfed-nh-xaa-core\\nfed-xaa-edge\\n'\nexit 0\n" % d)
            os.chmod(os.path.join(d, "docker"), 0o755)
            script = ("HP=fed; HOSTS=(fed-xaa-core fed-xaa-edge fed-xaa-ops fed-xab-core); KEEP=1; RELAY_RUNNING=true\n"
                      "teardown() { :; }\nfinal() {\n" + fin.group(1) + "\n}\nfinal\n")
            p = subprocess.run(["bash", "-c", script], env=dict(os.environ, PATH=d + ":" + os.environ["PATH"]),
                               capture_output=True, text=True)
            got = read_text(os.path.join(d, "touched")).split() if os.path.exists(os.path.join(d, "touched")) else []
            check(p.returncode == 0 and got == ["fed-xaa-core", "fed-xab-core"],
                  f"relay: final() stopped relays on {got} (rc {p.returncode}), not on this run's own cores fed-xaa-core fed-xab-core")
    start = re.search(r"^core_rest_relay\(\) \{.*?^\}", e, re.M | re.S)
    check(start is not None and 'sh -c "$RELAY_RUNNING" && return 0' in start.group(0),
          "relay: core_rest_relay does not check the pid file names a running relay")
    if m is None:
        return
    with tempfile.TemporaryDirectory() as d:
        pidf, relay = os.path.join(d, "pid"), os.path.join(d, "relay.py")
        write_text(relay, "import time\ntime.sleep(30)\n")
        snip = m.group(1).replace("/run/fe2e-rest-relay.pid", pidf).replace("/usr/local/bin/fe2e-rest-relay.py", relay)
        run = lambda: subprocess.run(["sh", "-c", snip], capture_output=True).returncode
        proc = subprocess.Popen([sys.executable, relay])
        try:
            got = {}
            for case, pid in (("relay", str(proc.pid)), ("other", str(os.getpid())), ("dead", "999999999"), ("empty", "")):
                write_text(pidf, pid + "\n")
                got[case] = run()
            os.remove(pidf)
            got["absent"] = run()
        finally:
            proc.kill()
            proc.wait()
        check(got["relay"] == 0 and all(got[k] != 0 for k in ("other", "dead", "empty", "absent")),
              f"relay: RELAY_RUNNING judges the pid file wrongly: {got}")


def twodriver_phase_14_checks():
    """units/twodrivers.sh's phase 14 (gate row B10): each side is followed to phase 13 only, the
    round-trip responders and the probes are started as the one-driver units start them, and then
    each side's phase 14 runs through its hand-off with the environment accept_as gives acceptance
    (lib/engine.sh), less what the two-driver contract replaces: the edge log is the edge
    driver's trace (phase 14's hand-off), and the run's own values are td_ctl_exec's."""
    u = read_text(os.path.join(ROOT, "units", "twodrivers.sh"))
    eng = read_text(os.path.join(ROOT, "lib", "engine.sh"))
    um = re.search(r"^unit_main\(\) \{.*?^\}$", u, re.S | re.M)
    body = um.group(0) if um else ""
    # The full run: what follows setup_hosts (TD_PHASE_14_ONLY's steps come before it).
    full = body[body.find('setup_hosts "$n"'):] if 'setup_hosts "$n"' in body else ""
    to13 = full.find('td_follow "$s" "$(other "$s")" 11 "" 13')
    ready = full.find('td_acceptance_ready "$s"')
    p14 = full.find('td_follow "$s" "$(other "$s")" 14')
    end = full.find("td_end_state")
    check(0 <= to13 < ready < p14 < end,
          "twodrivers.sh: the sides are not followed to 13, then made ready for acceptance, then each run at 14, before the end state")
    check("TD_ACCEPT=1" in full[ready:end], "twodrivers.sh: phase 14 runs without the acceptance environment (TD_ACCEPT=1)")
    fm = re.search(r"^td_follow\(\) \{.*?^\}$", u, re.S | re.M)
    f = fm.group(0) if fm else ""
    check("${to:+--to $to}" in f, "twodrivers.sh: td_follow's first run does not stop at its --to")
    check(re.search(r'thn=.*"--to"', f) is not None, "twodrivers.sh: a hand-off's then runs past td_follow's --to")
    rm = re.search(r"^td_acceptance_ready\(\) \{.*?^\}$", u, re.S | re.M)
    r = rm.group(0) if rm else ""
    check("fed-responder.py" in r and all(f"start_probe \"$s\" \"$them\" {n}" in r for n in ("agreed", "forged", "impersonate")),
          "twodrivers.sh: td_acceptance_ready does not start the responder and the three probes")
    # The edge made its outward key (goat_zenoh_edge_keys_on_edge) and keeps it: the agreed probe
    # reads the leaf, its key and the partner CA where the edge's router reads them, on the edge.
    check('drv_host() { echo "$HP-$1-edge"; }' in r and '"/etc/goat-zenoh-edge-$them/tls/peering-outward-key.pem"' in r
          and '"/etc/goat-zenoh-edge-$them/tls/partner-ca.pem"' in r,
          "twodrivers.sh: the agreed probe does not read the edge's own leaf, key and partner CA on the edge")
    check('core_rest_relay "$s"' in r, "twodrivers.sh: td_acceptance_ready does not make sure the core's REST relay runs")
    # The partner's surfaces (its core's REST and SPIRE server, its edge's probes) are read from the
    # controller, as accept_as reads them from the lab's own host: for phase 14 only, the
    # controller joins the partner's network and its key is let in on the partner's core, and
    # td_acceptance_done takes both back after phase 14, in the full run and in TD_PHASE_14_ONLY.
    # At the partner's drill reach address (drill_reach_ip), the one the partner edge's host
    # firewall admits to its probe ports, as units/onecmd.sh attaches a partner's host.
    check('docker network connect --ip "$(drill_reach_ip "$them" "$s")" "$NP-$them" "$HP-$s-ops"' in r and '"$HP-$them-core"' in r and "authorized_keys" in r,
          "twodrivers.sh: the controller does not reach the partner's surfaces for phase 14")
    dm = re.search(r"^td_acceptance_done\(\) \{.*?^\}$", u, re.S | re.M)
    d = dm.group(0) if dm else ""
    check('docker network disconnect "$NP-$them" "$HP-$s-ops"' in d and "authorized_keys" in d,
          "twodrivers.sh: td_acceptance_done does not take the controller's reach to the partner back")
    check(body.count('td_acceptance_done "$s"') == 2, "twodrivers.sh: the partner reach is not taken back after phase 14 in both paths")
    # Phase 14's edge half reads the edge router's log over ssh and checks the edge host's key
    # (FED_SSH_KNOWN_HOSTS): the file holds the edge host's own host key, read on the edge host,
    # never a key scanned over the network; the edge driver's phase 14 run is given it.
    check("ssh_host_ed25519_key.pub" in r and '"$HP-$s-edrv"' in r and "fed-edge-known-hosts" in r and "ssh-keyscan" not in r,
          "twodrivers.sh: the edge driver gets no known_hosts holding the edge host's own key")
    # With two drivers the edge's trace is read later, by the edge driver, and keeps only the
    # lines that carry an id the controller named: the agreed probe's session id is one of them,
    # or the allowed control's line never reaches the controller.
    check('"FED_PROBE_THEIRS_ZID=$(probe_zid "$them-$s" agreed)"' in u,
          "twodrivers.sh: phase 14 does not name the partner's agreed probe session (FED_PROBE_THEIRS_ZID)")
    # Phase 14's verdict is the run after the import, which decides the edge's lines; its
    # acceptance-counts line is on that run's stderr, kept beside its JSON, and the end state
    # reads it there. TD_PHASE_14_ONLY never runs phase 11, so it records no kill either way.
    check("""2> '$out.err'""" in u and """cat '$out.err' >&2""" in u
          and "td-$s-ctl-14.json.err" in u,
          "twodrivers.sh: the acceptance verdict is not read from phase 14's run after the import (its stderr)")
    check('[ "${TD_PHASE_14_ONLY:-0}" = 1 ] || [ -e "$RECORD/td-kill-tried" ] || rec "td-edge-half-killed-and-resumed"' in u,
          "twodrivers.sh: TD_PHASE_14_ONLY records the phase 11 kill as failed")
    ran = [x for x in f.splitlines() if "$HP-$s-edrv $cl -o json" in x]
    check(len(ran) == 1 and "${TD_ACCEPT:+-e FED_SSH_KNOWN_HOSTS=/root/fed-edge-known-hosts}" in ran[0],
          "twodrivers.sh: phase 14's edge run is not given FED_SSH_KNOWN_HOSTS")
    # The harness's SPIRE servers serve the bundle endpoint on the host port roles/spire
    # publishes it on, which goat-peering-spire's inbound forward targets.
    spd = read_text(os.path.join(ROOT, "..", "ansible", "roles", "spire", "defaults", "main.yml"))
    hp = re.search(r'^spire_federation_bundle_host_port:\s*"?(\d+)"?\s*$', spd, re.M)
    ss = re.search(r"^start_spire\(\) \{.*?^\}$", eng, re.S | re.M)
    check(hp is not None and ss is not None and f"-p {hp.group(1)}:8443 " in ss.group(0),
          "engine.sh: start_spire does not publish the bundle endpoint on roles/spire's spire_federation_bundle_host_port")
    lh = read_text(os.path.join(ROOT, "live-host.sh"))
    check(hp is not None and re.search(r'render-spire\.py .*\n.*/opt/spire/config/server\.conf "\$core" %s\n' % hp.group(1), lh) is not None,
          "live-host.sh: spire-server on the host network does not listen on roles/spire's spire_federation_bundle_host_port")
    ns = read_text(os.path.join(ROOT, "units", "nodesec.sh"))
    nm = re.search(r"""^    core:mgmt\) echo '\{"tcp": \[8000, (\d+)\], "udp": \[\]\}' ;;$""", ns, re.M)
    check(hp is not None and nm is not None and nm.group(1) == hp.group(1),
          "nodesec.sh: the drill list declares the core's SPIRE server on another port than roles/spire's spire_federation_bundle_host_port")
    sp = re.search(r"^start_probe\(\) \{.*?^\}$", eng, re.S | re.M)
    check(sp is not None and 'far_ca="${7:-$w/pki/partner-ca.pem}"' in sp.group(0) and '"far-ca.pem:$far_ca"' in sp.group(0),
          "engine.sh: start_probe takes no partner CA path (its 7th argument, default <work>/pki/partner-ca.pem)")
    # TD_PHASE_14_ONLY=1, on a lab env up kept at phase 13: the acceptance steps alone.
    only = body.find("TD_PHASE_14_ONLY")
    setup = body.find('setup_hosts "$n"')
    check(0 <= only < setup and "td_acceptance_ready" in body[only:setup] and "td_end_state" in body[only:setup] and "return" in body[only:setup],
          "twodrivers.sh: TD_PHASE_14_ONLY does not run phase 14 alone, before the lab would be set up again")
    am = re.search(r"^accept_as\(\) \{.*?^\}$", eng, re.S | re.M)
    want = set(re.findall(r'"(FED_[A-Z_]+)=', am.group(0) if am else "")) - {"FED_WORK", "FED_EDGE_LOG_OURS"}
    tm = re.search(r"^td_accept_args\(\) \{.*?^\}$", u, re.S | re.M)
    have = set(re.findall(r'"(FED_[A-Z_]+)=', tm.group(0) if tm else ""))
    check(want and want <= have, f"twodrivers.sh: td_accept_args lacks what accept_as gives acceptance: {sorted(want - have)}")
    cm = re.search(r"^td_ctl_exec\(\) \{.*?^\}$", u, re.S | re.M)
    check(cm is not None and "TD_ACCEPT" in cm.group(0) and "td_accept_args" in cm.group(0),
          "twodrivers.sh: td_ctl_exec does not add td_accept_args when TD_ACCEPT=1")


def acceptance_level_checks():
    """Phase 14's checks read goatbuilder's acceptance-counts line, which it prints at verbose.
    lib/engine.sh's accept_as and units/solo.sh's accept_solo run goatbuilder on the host with
    an env list of their own, so each names the level: verbose unless the caller set one, as
    run.sh and the containers' drive() do, under env run as under run.sh."""
    for path, fn_name in (("lib/engine.sh", "accept_as"), ("units/solo.sh", "accept_solo")):
        with tempfile.TemporaryDirectory() as d:
            gb = os.path.join(d, "goatbuilder")
            write_text(gb, '#!/bin/sh\necho "level=${GOATBUILDER_LEVEL:-unset}"\n')
            os.chmod(gb, 0o755)
            os.makedirs(os.path.join(d, "work", "xaa"))
            write_text(os.path.join(d, "work", "xaa", "agreement-xab.json"), "{}\n")
            script = ('core_ip() { echo 192.0.2.1; }; edge_ip() { echo 192.0.2.2; }; '
                      'probe_port() { echo 8101; }; probe_zid() { echo z; }; '
                      f'eval "$(sed -n \'/^{fn_name}()/,/^}}/p\' {path})"; '
                      f'{fn_name} xaa xab goatbuilder')
            base = {k: v for k, v in os.environ.items() if k != "GOATBUILDER_LEVEL"}
            base.update(GB=gb, WORK=os.path.join(d, "work"), HP="fe2e")
            for given, want in ((None, "level=verbose"), ("quiet", "level=quiet")):
                e = dict(base) if given is None else {**base, "GOATBUILDER_LEVEL": given}
                p = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True, env=e)
                out = (p.stdout + p.stderr).strip()
                check(p.returncode == 0 and out == want,
                      f"{fn_name} ({path}): goatbuilder ran at {out!r}, not {want!r} (GOATBUILDER_LEVEL {given or 'unset'})")


def rotation_carrier_by_goatbuilder_checks():
    """key-rotation's carrier is rotated: the peering comes up with the forwarder goatbuilder
    declares and applies (units/forwarder-gb.sh), not the hand-declared one of
    units/forwarder.sh, which goatbuilder refuses to rotate (GB-312). The side with no
    forwarder has no carrier (GB-317): its own carrier checks are NOT APPLICABLE, and the
    key's checks still read the forwarder side's rotation. First and second are {A} and {B},
    the catalog's, whichever side is behind the NAT."""
    u = pathlib.Path(os.path.join(ROOT, "units", "rotation.sh")).read_text(encoding="utf-8")
    check('. "$HERE/units/forwarder-gb.sh"' in u and '. "$HERE/units/forwarder.sh"' not in u,
          "carrier: units/rotation.sh still brings its peering up with the hand-declared forwarder (units/forwarder.sh)")
    cat = read_yaml(os.path.join(ROOT, "scenarios", "catalog.yaml"))
    check(cat.get("units", {}).get("rotation", {}).get("parties") == "xaa xab",
          f"carrier: the rotation unit's parties are not forwarder-gb's two: {cat.get('units', {}).get('rotation')}")
    fns = ('eval "$(sed -n \'/^rot_ord()/,/^}/p; /^rot_checks()/,/^}/p; /^rot_refused_marks()/,/^}/p; /^rot_one()/,/^}/p\' units/rotation.sh)"; ')
    def run(side, code):
        script = ('set -euo pipefail; A=xaa; B=xab; NATED=xab; PARTNER=xaa; HP=fe; RECORD="$1"; ROT_REFUSED=""; '
                  'other() { [ "$1" = xaa ] && echo xab || echo xaa; }; drv_host() { echo "fe-$1-ops"; }; '
                  'rot_snap() { echo "$RECORD/snap-$1-$2-$3-$4"; }; rot_all_material() { echo m > "$2"; }; '
                  'rot_keep_old_leaf() { :; }; rot_drop_old_leaf() { :; }; say() { :; }; '
                  'rec() { :; }; mark() { printf "%s\\t%s\\n" "$1" "$2" >> "$RECORD/marks.txt"; }; '
                  'drive_rotate() { echo "Nothing ran ($CODE). x"; return 1; }; '
                  + fns + 'rot_one carrier "$SIDE"; echo "REFUSED=[$ROT_REFUSED]"')
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.run(["bash", "-c", script, "x", d], cwd=ROOT, capture_output=True, text=True,
                               env={**os.environ, "SIDE": side, "CODE": code})
            mk = os.path.join(d, "marks.txt")
            marks = dict(l.split("\t", 1) for l in read_text(mk).splitlines()) if os.path.exists(mk) else {}
            return p, marks
    # {A} (xaa) is not behind the NAT here: it has no forwarder, so no carrier.
    p, marks = run("xaa", "GB-317")
    check(p.returncode == 0, f"carrier: a GB-317 refusal stops the unit: {p.stderr[-300:]}")
    check(marks.get("key-rotation.rotate-carrier-first-ran") == "NOT APPLICABLE"
          and all(v == "NOT APPLICABLE" for v in marks.values()),
          f"carrier: the side with no forwarder does not read NOT APPLICABLE: {marks}")
    check(not any(k.endswith(("samples-carrier", "old-retired-carrier")) or "-second" in k for k in marks),
          f"carrier: GB-317 on the side with no forwarder marks the key's or the other side's checks: {sorted(marks)}")
    check("REFUSED=[]" in p.stdout, f"carrier: GB-317 on the side with no forwarder counts the key as refused: {p.stdout[-200:]}")
    # acceptance-carrier-first is recorded during {B}'s rotation (both sides' acceptance after
    # each rotation): a real result, which a mark would outrank.
    check("key-rotation.acceptance-carrier-first" not in marks,
          f"carrier: GB-317 on the side with no forwarder marks acceptance-carrier-first, which {{B}}'s rotation records: {sorted(marks)}")
    # The forwarder's own side refused, by GB-312 or GB-317 alike, is still BLOCKED and the key refused.
    for code in ("GB-312", "GB-317"):
        p, marks = run("xab", code)
        check(marks.get("key-rotation.rotate-carrier-second-ran") == "BLOCKED" and "carrier" in p.stdout.split("REFUSED=", 1)[-1],
              f"carrier: {code} on the forwarder's side is not BLOCKED: {marks} {p.stdout[-200:]}")
    # First and second follow the catalog's {A} and {B}, not which side is behind the NAT.
    check(re.search(r'for s in "\$A" "\$B"; do', u) is not None and 'ord="$([ "$s" = "$NATED" ]' not in u,
          "carrier: the rotation order or first/second still follows the NAT side, not {A} then {B}")


def rotation_goatbuilder_route_checks():
    """The rotation unit's peering is forwarder-gb's (goatbuilder's own route, units/nohand.sh):
    every goatbuilder call the unit makes after it, the rotate, the partner's steps and the
    rerun, carries that route's environment (oc_env, then oc_env_more), never the engine
    route's drive() values (FED_CORE_CN=core-<s>, FED_CORE_CONFIG_PATH), and acceptance is
    the route's own strict run with the probe launcher (oc_accept), and the far edge is read
    from the agreement on the side's driver host, which the engine route's agreement-<them>.json
    copy never holds on this route."""
    with tempfile.TemporaryDirectory() as d:
        for x in ("bin", "rec", "work"):
            os.makedirs(os.path.join(d, x))
        ag = {"transport": {"link_subnet": "169.254.40.0/30"}, "parties": [{"sovereign_id": "xaa"}, {"sovereign_id": "xab"}]}
        write_text(os.path.join(d, "ag.json"), json.dumps(ag))
        write_text(os.path.join(d, "bin", "docker"), '#!/bin/sh\ncase "$*" in *agreement.json*) cat "%s/ag.json" ;; esac\nexit 0\n' % d)
        write_text(os.path.join(d, "bin", "gbx"), "#!/bin/sh\nexit 0\n")
        for f in ("docker", "gbx"):
            os.chmod(os.path.join(d, "bin", f), 0o755)
        env = dict(os.environ, PATH=os.path.join(d, "bin") + os.pathsep + os.environ["PATH"], SRC=os.path.dirname(os.path.dirname(ROOT)),
                   GOAT=os.path.join(d, "bin", "gbx"), GB=os.path.join(d, "bin", "gbx"), AVENUE="goatbuilder",
                   WORK=os.path.join(d, "work"), RECORD=os.path.join(d, "rec"), RP_IMAGE="x", FE2E_PARTIES="xaa xab")
        script = (f'set -euo pipefail; HERE={ROOT}; REPO={os.path.dirname(os.path.dirname(ROOT))}; UNIT=rotation; '
                  f'. "$HERE/lib/engine.sh"; mark() {{ :; }}; . "$HERE/units/rotation.sh"; '
                  'for f in drive drive_x drive_rotate accept_as; do echo "== $f"; declare -f "$f"; done; '
                  'echo "== far"; rot_far_edge xaa xab; rot_far_edge xab xaa')
        p = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, cwd=ROOT, timeout=120)
        out = p.stdout
        parts = dict((b.split("\n", 1)[0].strip(), b.split("\n", 1)[1] if "\n" in b else "") for b in out.split("== ")[1:])
        for f in ("drive", "drive_x", "drive_rotate"):
            body = parts.get(f, "")
            check("OC_ENV" in body and "oc_env_more" in body and "FED_CORE_CONFIG_PATH" not in body,
                  f"goatbuilder route: {f} does not carry forwarder-gb's environment (oc_env, oc_env_more): rc {p.returncode} {p.stderr[-300:]}")
        check("oc_accept" in parts.get("accept_as", ""), "goatbuilder route: acceptance is not the route's own strict run (oc_accept)")
        check(parts.get("far", "").split() == ["169.254.40.1", "169.254.40.0"] or parts.get("far", "").split() == ["169.254.40.2", "169.254.40.1"],
              f"goatbuilder route: the far edge is not read from the agreement on the driver host: {parts.get('far', '')!r} {p.stderr[-300:]}")


def rotation_route_in_child_shells_checks():
    """rec runs a step's command as a program (bash -c), where the route's helpers (oc_env,
    the loop's oc_env_more, oc_accept) and the values they read are not defined. So every
    step that reaches goatbuilder (drive, drive_x, accept_as) runs in a subshell of the unit's
    own shell, and rec records its output: there the route's -e words are made."""
    with tempfile.TemporaryDirectory() as d:
        for x in ("bin", "rec", "work"):
            os.makedirs(os.path.join(d, x))
        write_text(os.path.join(d, "bin", "docker"), '#!/bin/sh\necho "DOCKER $*"\nexit 0\n')
        write_text(os.path.join(d, "bin", "gbx"), "#!/bin/sh\nexit 0\n")
        for f in ("docker", "gbx"):
            os.chmod(os.path.join(d, "bin", f), 0o755)
        env = dict(os.environ, PATH=os.path.join(d, "bin") + os.pathsep + os.environ["PATH"], SRC=os.path.dirname(os.path.dirname(ROOT)),
                   GOAT=os.path.join(d, "bin", "gbx"), GB=os.path.join(d, "bin", "gbx"), AVENUE="goatbuilder",
                   WORK=os.path.join(d, "work"), RECORD=os.path.join(d, "rec"), RP_IMAGE="x", FE2E_PARTIES="xaa xab")
        script = (f'set -euo pipefail; HERE={ROOT}; REPO={os.path.dirname(os.path.dirname(ROOT))}; UNIT=rotation; '
                  f'. "$HERE/lib/engine.sh"; mark() {{ :; }}; . "$HERE/units/rotation.sh"; '
                  'set_partners xaa xab; set_partners xab xaa; NH_CORE_CN=core-from-run; '
                  'rot_here "$RECORD/one" drive xaa xab goatbuilder 1 14; cat "$RECORD/one"; echo ==; '
                  'DRIVE_EXTRA="--partner-key K" rot_here "$RECORD/two" drive_x xab xaa goatbuilder 5 14; cat "$RECORD/two"')
        p = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, cwd=ROOT, timeout=120)
    one, _, two = p.stdout.partition("==")
    check(p.returncode == 0 and "command not found" not in p.stdout + p.stderr,
          f"route: a step lacks the route's helpers: rc {p.returncode} {(p.stdout + p.stderr)[-400:]}")
    for label, out, them in (("drive", one, "xab"), ("drive_x", two, "xaa")):
        check("GOAT_CONTEXT=" in out and "FED_SIGNING_KEY=/etc/fed-e2e/signing.key" in out and "FED_CORE_CN=core-from-run" in out
              and f"federate {them}" in out and (label == "drive" or "--partner-key K" in out),
              f"route: {label} does not carry the route's environment: {out.strip()[-400:]}")
    unit = pathlib.Path(os.path.join(ROOT, "units", "rotation.sh")).read_text(encoding="utf-8")
    bad = [l.strip() for l in unit.splitlines() if re.search(r'bash -c\s.*\b(drive|drive_x|accept_as)\s', l)]
    check(not bad, f"route: a step runs drive, drive_x or accept_as under rec's bash -c: {bad}")


def rotation_windows_checks():
    """samples.py --gap takes a lossy gap only inside a rotating side's window: a side whose
    rotation did not run (its carrier checks NOT APPLICABLE) writes no window, so a gap there
    is not excused and one gap per rotating side holds."""
    fns = 'eval "$(sed -n \'/^rot_key_round()/,/^}/p\' units/rotation.sh)"; '
    script = ('set -euo pipefail; A=xaa; B=xab; RECORD="$1"; '
              'rot_one() { ROT_NA=""; [ "$2" = xab ] || ROT_NA=1; }; '
              + fns + 'rot_key_round carrier; cat "$RECORD/rot-carrier.window"')
    with tempfile.TemporaryDirectory() as d:
        p = subprocess.run(["bash", "-c", script, "x", d], cwd=ROOT, capture_output=True, text=True)
    lines = [l.split("\t") for l in p.stdout.splitlines()]
    sides = [l[2] for l in lines if len(l) > 2 and l[1] in ("side-start", "side-end")]
    check(p.returncode == 0 and sides == ["xab", "xab"],
          f"windows: a side whose rotation did not run writes a rotation window, or the round is missing: rc {p.returncode} {sides} {p.stderr[-200:]}")


def samples_loss_decided_checks():
    """The loss tolerance (decided 4 Dec): each rotating side may have at most one gap
    of at most 60 s, and nothing is lost outside it, which samples.py check --gap judges. So
    samples-loss is a result, passing only when every key's samples row passed, never BLOCKED."""
    u = pathlib.Path(os.path.join(ROOT, "units", "rotation.sh")).read_text(encoding="utf-8")
    check('mark "key-rotation.samples-loss" BLOCKED' not in u, "samples-loss: still BLOCKED on a decision the operator has made")
    check(re.search(r'rec "rot-samples-loss"', u) is not None, "samples-loss: no rot-samples-loss step is recorded")


def old_retired_leaves_checks():
    """old-retired-leaves is driven, not BLOCKED (federation-key-rotation.md §6): before a side
    rotates its leaves, its old peering-outward pair is kept on its edge (goatbuilder removes
    the old pairs once the new ones are installed); once both sides rotated, each edge opens a
    session to the far edge presenting the old leaf. The design says the old leaf still
    authenticates until its notAfter, so the check passes when the far edge accepts it, the
    installed leaf is another one and notAfter is still ahead, and it records the exposure
    left in seconds. A refused old leaf, an unchanged leaf or a passed notAfter fails it."""
    u = read_text(os.path.join(ROOT, "units", "rotation.sh"))
    one = u.split("rot_one() {", 1)[1].split("\n}\n", 1)[0] if "rot_one() {" in u else ""
    keep, drive = one.find("rot_keep_old_leaf"), one.find("drive_rotate")
    check(0 <= keep < drive, "old-retired-leaves: rot_one does not keep the old leaf before drive_rotate")
    check(re.search(r'if \[ "\$k" = leaves \]; then rot_keep_old_leaf "\$s"; fi', one) is not None,
          "old-retired-leaves: rot_one keeps the old leaf for a key other than leaves, or without a guard")
    ret = re.search(r"^rot_retired\(\) \{.*?^\}$", u, re.S | re.M)
    leaves = ret.group(0).split("leaves)", 1)[-1] if ret else ""
    check(ret is not None and "BLOCKED" not in leaves,
          "old-retired-leaves: rot_retired still marks the leaves' check BLOCKED")
    fns = 'eval "$(sed -n \'/^rot_keep_old_leaf()/,/^}/p; /^rot_drop_old_leaf()/,/^}/p; /^rot_old_leaf_verdict()/,/^}/p; /^rot_retired()/,/^}/p\' units/rotation.sh)"; '
    with tempfile.TemporaryDirectory() as d:
        def run(refused="", serial_new="serial=02", end="Jan  1 00:00:00 2099 GMT", missing=""):
            for f in ("rec.txt", "rm.txt"):
                if os.path.exists(os.path.join(d, f)):
                    os.remove(os.path.join(d, f))
            rec = os.path.join(d, "rec.txt")
            script = ('set -euo pipefail; NATED=xaa; PARTNER=xab; HP=fe; RECORD="$1"; ROT_REFUSED=""; '
                      'other() { [ "$1" = xaa ] && echo xab || echo xaa; }; '
                      'rot_far_edge() { echo "far-of-$2"; }; rot_die() { echo "DIE $*"; exit 9; }; '
                      'mark() { echo "MARK $*" >> "$RECORD/rec.txt"; }; '
                      'rec() { local n="$1"; shift; [ "$1" = -- ] && shift; local o rc=0; o="$("$@" 2>&1)" || rc=$?; '
                      'printf "REC %s rc=%s\\n%s\\n" "$n" "$rc" "$o" >> "$RECORD/rec.txt"; }; '
                      'docker() { case "$*" in '
                      '*s_client*) echo "CONNECTED(00000003)"; echo "$*" >> "$RECORD/sclient.txt"; echo "Resumption PSK: 5EC2E7"; '
                      '[ -z "$REFUSE" ] || { echo "SSL alert number 48: tlsv1 alert unknown ca"; return 1; } ;; '
                      '*" rm -f "*) echo "$*" >> "$RECORD/rm.txt" ;; '
                      '*rot-old-leaf*-serial*) [ -z "$MISSING" ] || return 1; echo "serial=01" ;; *-serial*) echo "$SERIAL_NEW" ;; '
                      '*-enddate*) echo "notAfter=$END" ;; *cp*) echo "kept: $*" >> "$RECORD/kept.txt" ;; *) echo "docker $*" ;; esac; }; '
                      'export -f other rot_far_edge docker; '
                      + fns +
                      'rot_keep_old_leaf xaa; rot_keep_old_leaf xab; rot_retired leaves')
            p = subprocess.run(["bash", "-c", script, "x", d], cwd=ROOT, capture_output=True, text=True,
                               env={**os.environ, "REFUSE": refused, "SERIAL_NEW": serial_new, "END": end, "MISSING": missing})
            out = read_text(rec) if os.path.exists(rec) else ""
            return p, out
        p, out = run()
        kept = read_text(os.path.join(d, "kept.txt")) if os.path.exists(os.path.join(d, "kept.txt")) else ""
        check(p.returncode == 0 and "REC rot-old-retired-leaves rc=0" in out,
              f"old-retired-leaves: an accepted old leaf does not pass: {p.returncode} {p.stderr[-400:]} {out[-600:]}")
        check("MARK" not in out, f"old-retired-leaves: a driven check is still marked: {out[-400:]}")
        check("peering-outward.pem" in kept and "peering-outward-key.pem" in kept and "/root/rot-old-leaf-xaa" in kept,
              f"old-retired-leaves: the old peering-outward pair is not kept on the edge: {kept!r}")
        lg = os.path.join(d, "rot-leaves-old-leaf-xaa.log")
        lg = read_text(lg) if os.path.exists(lg) else ""
        sc = os.path.join(d, "sclient.txt")
        sc = read_text(sc) if os.path.exists(sc) else ""
        check("far-of-xab:7448" in sc and "/root/rot-old-leaf-xaa.pem" in sc and "/root/rot-old-leaf-xaa-key.pem" in sc,
              f"old-retired-leaves: the session does not present the kept old leaf to the far edge: {sc[-600:]}")
        exp = os.path.join(d, "rot-leaves-exposure.txt")
        e = read_text(exp) if os.path.exists(exp) else ""
        check(re.search(r"^xaa .*serial=01.*serial=02.*exposure [0-9]+ s", e, re.M) is not None
              and re.search(r"^xab ", e, re.M) is not None,
              f"old-retired-leaves: the exposure is not recorded per side: {e!r}")
        check("5EC2E7" not in lg, "old-retired-leaves: the session log keeps the s_client transcript's session lines")
        def dropped():
            r = os.path.join(d, "rm.txt")
            r = read_text(r) if os.path.exists(r) else ""
            return all(f"fe-{x}-edge rm -f /root/rot-old-leaf-{x}.pem /root/rot-old-leaf-{x}-key.pem" in r for x in ("xaa", "xab"))
        check(dropped(), "old-retired-leaves: the kept old leaves are not removed from the edges after the session")
        # A refused old leaf or a kept file gone (s_client or openssl exits non-zero under the
        # unit's set -euo pipefail) is the check's FAIL row, never a stopped unit.
        for why, kw in (("a refused old leaf", {"refused": "1"}),
                        ("an unchanged leaf", {"serial_new": "serial=01"}),
                        ("a passed notAfter", {"end": "Jan  1 00:00:00 2001 GMT"}),
                        ("a kept leaf that is gone", {"missing": "1"})):
            p, out = run(**kw)
            check(p.returncode == 0 and "REC rot-old-retired-leaves rc=1" in out,
                  f"old-retired-leaves: {why} does not record a failing check (exit {p.returncode}): {p.stderr[-300:]} {out[-600:]}")
            check(dropped(), f"old-retired-leaves: {why} leaves the kept old leaves on the edges")
    # Every other path removes the kept leaves too: a refused leaves rotation (rot_one's refusal
    # branch and rot_retired's early return) and the unit's exit, by any path (final, which the
    # EXIT trap runs, also after rot_die or a signal, and under --keep).
    refusal = one.split("local f0=", 1)[0]
    check("rot_drop_old_leaf" in refusal, "old-retired-leaves: a refused rotation leaves the kept old leaf on the edge")
    check(ret is not None and "rot_drop_old_leaf" in ret.group(0).split("leaves)", 1)[0],
          "old-retired-leaves: rot_retired's early return for a refused key leaves the kept old leaves on the edges")
    fin = re.search(r"^final\(\) \{.*?^\}$", u, re.S | re.M)
    check(fin is not None and "rot_drop_old_leaf" in fin.group(0) and "rot_final_before" in fin.group(0)
          and re.search(r"declare -f final \| sed '1s/\^final /rot_final_before /'", u) is not None,
          "old-retired-leaves: the unit's exit (final) does not remove the kept old leaves before its own teardown")
    cat = read_yaml(os.path.join(ROOT, "scenarios", "catalog.yaml"))
    sc = [s for s in cat["scenarios"] if s["id"] == "key-rotation"]
    pc = sc[0].get("pass_condition", "") if sc else ""
    check("not driven yet and\n      reads BLOCKED" not in pc and "old leaf's exposure until notAfter is not driven" not in " ".join(pc.split()),
          "old-retired-leaves: the catalog still says the old leaf's exposure is not driven")


catalog_checks()

# A stand-in for goatbuilder's phases 3 to 14 on one side, enough for the CA leg's order:
# a stage run (announce, retire, gap) writes a new package at phase 3 and stops at phase 5's
# operator step, exit 0, naming the command that carries on; a plain run stops at 5 too unless
# --accept-partner-package takes the partner's package. Phase 6 composes the agreement from
# our package and the partner's package taken; with any confirmation value it compares
# --agreement-digest with the agreement just composed (GB-191 on a mismatch, exit 1), and
# without the digest stops waiting for it, exit 0. Phase 8 is logged; phase 10 stops.
CA_LEG_GOATBUILDER = r"""
gb() { # $1 side, $2 partner, $3 from, $4 to, $5 stage word or empty, $6... confirmation values
  local s="$1" them="$2" from="$3" to="$4" stage="$5" n d own; shift 5
  local extra="$*"; d="$T/drv-$s/var/lib/goat-federation/$them"; mkdir -p "$d"
  echo "GB $s $from-$to ${stage:-plain} :: $extra" >> "$T/log"
  for n in $(seq "$from" "$to"); do
    case "$n" in
      3) if [ -n "$stage" ]; then echo $(( $(cat "$T/pkg-$s") + 1 )) > "$T/pkg-$s"; echo "package $s $(cat "$T/pkg-$s")" > "$d/ours.canonical.json"; fi ;;
      5) case "$extra" in
           *--accept-partner-package*)
             if [ -e "$T/distrusts-$s" ] && [ "$(cat "$T/pkg-$them")" = "$(cat "$T/distrusts-$s")" ]; then
               echo "GB-319: the package of $them names a CA this peering distrusts"; echo "GB319 $s" >> "$T/log"; return 1
             fi
             cp "$T/pkg-$them" "$T/took-$s" ;;
           *) echo "stopped: an operator step: do it as the run's table shows, then re-run with --from 6"
              [ -z "$stage" ] || echo "the command that carries on: goatbuilder federate rotate $them ca $stage --next-ca <pem> --from 6"
              echo "STOP5 $s ${stage:-plain}" >> "$T/log"; return 0 ;;
         esac ;;
      6) if [ "$s" = xaa ]; then echo "xaa=$(cat "$T/pkg-xaa") xab=$(cat "$T/took-xaa")"; else echo "xaa=$(cat "$T/took-xab") xab=$(cat "$T/pkg-xab")"; fi > "$d/agreement.json"
         own="$(sha256sum "$d/agreement.json" | cut -d' ' -f1)"
         if [ -n "$extra" ]; then
           case "$extra" in
             *--agreement-digest*)
               local given="${extra##*--agreement-digest }"; given="${given%% *}"
               if [ "$given" != "$own" ]; then echo "GB-191: --agreement-digest $given is not this agreement's digest $own"; echo "GB191 $s" >> "$T/log"; return 1; fi
               echo "CONFIRMED $s $(cat "$d/agreement.json")" >> "$T/log" ;;
             *) echo "waiting for the agreement digest to be compared: read $own to the partner"; return 0 ;;
           esac
         fi ;;
      8) echo "PHASE8 $s ${stage:-plain}" >> "$T/log" ;;
      11) [ "$stage" = distrust ] && cat "$T/took-$s" > "$T/distrusts-$s" ;;
      10) [ "$from" -lt 10 ] && { echo "stopped: an operator step: re-run with --from 11"; return 0; } ;;
    esac
  done
}
drive() { gb "$1" "$2" "$4" "$5" ""; }
drive_x() { local e="${DRIVE_EXTRA-}"; set -f; set -- "$@" $e; set +f; gb "$1" "$2" "$4" "$5" "" "${@:6}"; }
drive_rotate() { # ROT_KEY ca, ROT_ARGS the stage and its flags
  local st from=3 a; st="${ROT_ARGS%% *}"; a=" $ROT_ARGS "
  case "$a" in *" --from "*) from="${a##* --from }"; from="${from%% *}" ;; esac
  [ "$st" = switch ] && [ "$from" -lt 8 ] && from=8
  [ "$st" = distrust ] && [ "$from" -lt 11 ] && from=11
  echo "ROTATE $1 $ROT_KEY $ROT_ARGS" >> "$T/log"
  gb "$1" "$2" "$from" 14 "$st"
}
"""


def rotation_ca_leg_follows_the_phase_5_stop_checks():
    """`rotate <partner> ca announce`, `retire` and `gap` re-run phase 3, so each stops at
    phase 5's operator step (exit 0) and our side has not composed the new agreement. The CA
    leg goes on as operators do: the partner's phase 5 takes our package and its phase 6
    composes and stops for the digest; our phase 6 composes and compares with the digest of
    the partner's agreement; the partner's phase 6 compares with the digest of ours and runs
    on. Each digest comes from the other side's agreement. Then our side carries on from 7
    (phase 8 runs before our admission), and the gap's resume re-issues our leaves."""
    ca = os.path.join(ROOT, "units", "rotation-keys.d", "ca.sh")
    stubs = ('set -u; A=xaa; B=xab; AVENUE=goatbuilder; N=fwd; FAILS=0; T="$1"; RECORD="$1/rec"; WORK="$1/work"; mkdir -p "$RECORD"\n'
             'other() { [ "$1" = xaa ] && echo xab || echo xaa; }; drv_host() { echo "drv-$1"; }\n'
             'docker() { [ "$1" = exec ] && [ "$3" = sha256sum ] && { echo "READ $2 $4" >> "$T/log"; sha256sum "$T/$2$4"; return; }; echo "docker $*"; }\n'
             + CA_LEG_GOATBUILDER +
             'rec() { local n="$1"; shift; while [ "$1" != -- ]; do shift; done; shift\n'
             '  if "$@" > "$RECORD/$n.rec" 2>&1; then echo "STEP $n ok" >> "$T/log"; else echo "STEP $n FAIL" >> "$T/log"; FAILS=$((FAILS + 1)); fi; }\n'
             'review_and_admit() { echo "ADMIT $1 $2" >> "$T/log"; }\n'
             'rot_die() { echo "DIE $*" >> "$T/log"; exit 3; }\n'
             # Phase 14 as the unit runs it; a command given as OC_ACCEPT_CMD (distrust) runs through it.
             'accept_as() { [ -n "${OC_ACCEPT_CMD:-}" ] || return 0; local w; read -r -a w <<< "$OC_ACCEPT_CMD"; ROT_KEY="${w[2]}" ROT_ARGS="${w[*]:3}" drive_rotate "$1" "$2" goatbuilder 0 0; }\n'
             'export T; export -f gb drive drive_x drive_rotate other drv_host docker review_and_admit\n'
             'rot_here() { local o="$1"; shift; ( "$@" ) > "$o" 2>&1; }\n'
             'rot_ca_fp() { echo "fp-$(basename "$1" .pem)"; }; rot_ca_now() { echo ca; }\n'
             'rot_ca_partner_fps() { local s="$1" n out=""; shift; for n in "$@"; do out="$out --partner-ca-fingerprint fp-$n"; done; echo "${out# }"; }\n'
             '. units/rotation-keys.d/ca.sh\n'
             'N=t; die() { echo "DIE $*" >> "$T/log"; exit 3; }; eval "$(sed -n \'/^rot_admit()/,/^}/p\' units/rotation.sh)"\n'
             'for f in rot_ca_record_is rot_ca_file_is rot_ca_accept rot_ca_core_roots rot_all_material rot_ca_leaves_under rot_ca_kept rot_ca_as_goatbuilder_reads rot_ca_distrusted_is rot_ca_mint rot_ca_key_to; do eval "$f() { :; }"; done\n'
             'for x in xaa xab; do echo 0 > "$T/pkg-$x"; echo 0 > "$T/took-$x"; mkdir -p "$WORK/$x/keys"; echo "PUB-$x" > "$WORK/$x/keys/signing.pub"; done\n'
             'echo ca > "$WORK/xaa/keys/ca-gap-replaces"\n'
             # The peering as the setup left it: both sides hold the same agreement.
             'for x in xaa xab; do y="$(other "$x")"; mkdir -p "$T/drv-$x/var/lib/goat-federation/$y"; echo "xaa=0 xab=0" > "$T/drv-$x/var/lib/goat-federation/$y/agreement.json"; done\n')
    legs = {
        "ca": 'ROT_KEY=ca ROT_ARGS="$(rot_rotate_args_ca xaa | cut -d" " -f2-)" drive_rotate xaa xab goatbuilder 0 0 > "$T/rotate.out"; rot_partner_step_ca xaa xab first',
        "ca-gap": 'ROT_KEY=ca ROT_ARGS="$(rot_rotate_args_ca-gap xaa | cut -d" " -f2-)" drive_rotate xaa xab goatbuilder 0 0 > "$T/rotate.out"; "rot_partner_step_ca-gap" xaa xab first',
        "ca-distrust": 'ROT_KEY=ca ROT_ARGS="$(rot_rotate_args_ca-distrust xaa | cut -d" " -f2-)" drive_rotate xaa xab goatbuilder 0 0 > "$T/rotate.out"; "rot_partner_step_ca-distrust" xaa xab first',
    }
    for leg, run in legs.items():
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.run(["bash", "-c", stubs + run + '\necho "FAILS=$FAILS"', "x", d], cwd=ROOT, capture_output=True, text=True)
            log = read_text(os.path.join(d, "log")) if os.path.exists(os.path.join(d, "log")) else ""
            lines = log.splitlines()
            what = f"ca leg after the phase 5 stop ({leg}):"
            check(p.returncode == 0 and "FAILS=0" in p.stdout and "GB191" not in log and "DIE" not in log,
                  f"{what} a step failed or the run stopped: rc {p.returncode} {p.stdout.strip()[-200:]} {p.stderr.strip()[-300:]} log: {[l for l in lines if 'FAIL' in l or 'GB191' in l or 'DIE' in l]}")
            # Every stage that stopped at 5 ends with the same new agreement confirmed on both
            # sides, and our phase 8 runs after the stop and before our admission.
            stops = [i for i, l in enumerate(lines) if l.startswith("STOP5 xaa ") and not l.endswith(" plain")]
            check(stops, f"{what} no stage stopped at phase 5: {lines[:6]}")
            for k, i in enumerate(stops):
                end = stops[k + 1] if k + 1 < len(stops) else len(lines)
                seg = lines[i:end]
                conf = {l.split(" ", 2)[1]: l.split(" ", 2)[2] for l in seg if l.startswith("CONFIRMED ")}
                gen = sum(1 for l in lines[:i + 1] if l.startswith("STOP5 xaa ") and not l.endswith(" plain"))
                want = f"xaa={gen} xab=0"
                check(conf.get("xaa") == want and conf.get("xab") == want,
                      f"{what} after the stop {lines[i]!r} both sides do not confirm the agreement {want}: {conf}")
                adm = next((j for j, l in enumerate(seg) if l == "ADMIT xaa xab"), None)
                p8 = next((j for j, l in enumerate(seg) if l.startswith("PHASE8 xaa")), None)
                check(adm is not None and p8 is not None and p8 < adm,
                      f"{what} after the stop {lines[i]!r} our phase 8 does not run before our admission: {seg}")
            if leg == "ca-gap":
                check(any(l == "PHASE8 xaa gap" for l in lines),
                      f"{what} the gap's resume does not re-issue our leaves at phase 8: {lines}")
            if leg == "ca-distrust":
                # The partner distrusts our announced next CA by its fingerprint, from phase 11,
                # after its admission of our package naming it and before our leaves move: no
                # switch and no retire. Its phase 5 then refuses that package (GB-319), and a
                # second announce, of another CA, is taken and confirmed on both sides.
                dis = next((i for i, l in enumerate(lines) if l.startswith("GB xab 11-14 distrust ")), None)
                check(dis is not None and lines[dis - 1] == "ROTATE xab ca distrust --fingerprint fp-ca-distrusted",
                      f"{what} the partner does not run `ca distrust --fingerprint` on our announced CA from phase 11: {[l for l in lines if l.startswith('GB xab')]}")
                adm = [i for i, l in enumerate(lines) if l == "ADMIT xab xaa"]
                check(dis is not None and adm and adm[0] < dis,
                      f"{what} the partner's distrust does not follow its admission of our package: {lines}")
                check(not any(" switch " in l or " retire " in l for l in lines if l.startswith("GB ")),
                      f"{what} our leaves move (a switch or retire ran): {[l for l in lines if ' switch ' in l or ' retire ' in l]}")
                check(any(l == "GB319 xab" for l in lines[dis or 0:]) and "STEP rot-ca-distrust-refuses-package-xaa ok" in log,
                      f"{what} the partner's phase 5 does not refuse our package naming the distrusted CA (GB-319), or the step does not pass on it: {[l for l in lines if 'GB319' in l or 'refuses' in l]}")
                # Our side recovers by the gap to another CA (`gap --compromised --next-ca`): announce
                # refuses while our rotation is announced, and the gap may replace the next CA.
                gap = [i for i, l in enumerate(lines) if l == "ROTATE xaa ca gap --compromised --next-ca /etc/fed-e2e/ca-after-distrust.pem"]
                check(len(stops) == 2 and stops[1] > (dis or 0) and lines[stops[1]] == "STOP5 xaa gap" and gap and gap[0] > (dis or 0),
                      f"{what} our side does not recover after the distrust by `gap --compromised` to another CA: {[lines[i] for i in stops]}")
                check(any(l == "PHASE8 xaa gap" for l in lines[stops[1]:]),
                      f"{what} the recovery gap's resume does not re-issue our leaves at phase 8: {lines[stops[1]:][:12]}")
            # Each digest is read from the other side's agreement, never from the agreement it confirms.
            other = {"xaa": "xab", "xab": "xaa"}
            last = None
            for l in lines:
                if l.startswith("READ ") and l.endswith("/agreement.json"):
                    last = l.split(" ")[1]
                elif l.startswith("GB ") and "--agreement-digest" in l:
                    side = l.split(" ")[1]
                    check(last == f"drv-{other[side]}",
                          f"{what} {side}'s --agreement-digest was not read from {other[side]}'s agreement (last read on {last}): {l}")
    # A probe of the switch stage (FE2E_ROT_CA_STOP_AFTER=switch): the leg runs announce and
    # switch with their checks, then ends the unit cleanly, saying why, before retire.
    with tempfile.TemporaryDirectory() as d:
        p = subprocess.run(["bash", "-c", "FE2E_ROT_CA_STOP_AFTER=switch\n" + stubs + legs["ca"] + '\necho "AFTER"', "x", d],
                           cwd=ROOT, capture_output=True, text=True)
        log = read_text(os.path.join(d, "log")) if os.path.exists(os.path.join(d, "log")) else ""
        why = read_text(os.path.join(d, "rec", "stopped.reason")) if os.path.exists(os.path.join(d, "rec", "stopped.reason")) else ""
        check(p.returncode == 0 and "AFTER" not in p.stdout and "STEP rot-ca-switch-xaa-ran ok" in log
              and "retire" not in log and "FE2E_ROT_CA_STOP_AFTER" in why,
              f"ca leg probe: FE2E_ROT_CA_STOP_AFTER=switch does not end the unit after switch, before retire, saying why: rc {p.returncode} {why!r} {[l for l in log.splitlines() if 'retire' in l or 'switch' in l][:6]} {p.stderr.strip()[-200:]}")
    # A probe of the retire stage (FE2E_ROT_CA_STOP_AFTER=retire): the leg runs on to retire,
    # the partner's admission of our package naming the next CA alone and our side's steps
    # after it, then ends the unit cleanly, saying why, before the second side's round.
    with tempfile.TemporaryDirectory() as d:
        p = subprocess.run(["bash", "-c", "FE2E_ROT_CA_STOP_AFTER=retire\n" + stubs + legs["ca"] + '\necho "AFTER"', "x", d],
                           cwd=ROOT, capture_output=True, text=True)
        log = read_text(os.path.join(d, "log")) if os.path.exists(os.path.join(d, "log")) else ""
        why = read_text(os.path.join(d, "rec", "stopped.reason")) if os.path.exists(os.path.join(d, "rec", "stopped.reason")) else ""
        check(p.returncode == 0 and "AFTER" not in p.stdout and "STEP rot-ca-retire-xaa-ran ok" in log
              and "STEP rot-ca-partner-admit-retire-xaa ok" in log and "rot-ca-partner-from-11-retire-xaa ok" in log
              and "FE2E_ROT_CA_STOP_AFTER=retire" in why,
              f"ca leg probe: FE2E_ROT_CA_STOP_AFTER=retire does not end the unit after retire and the partner's admission, saying why: rc {p.returncode} {why!r} {[l for l in log.splitlines() if 'retire' in l][:8]} {p.stderr.strip()[-300:]}")


def readmit_core_may_be_unchanged_checks():
    """A peering's first admission changes the core's live config, so the core deploy must
    restart the router. A rotation's admission of the same peering again (rot_admit, which
    sets ADMIT_READMIT=1) may change nothing the router reads: after our CA's retire, the
    partner's core holds the same peering, fragment and leaf. Then no restart is owed. When
    such a re-admission does change the live config (the F-258 publish task reports changed),
    the restart is still required. core_readmit_judge reads the deploy's output."""
    eng = read_text(os.path.join(ROOT, "lib", "engine.sh"))
    m = re.search(r"^core_readmit_judge\(\) \{.*?^\}$", eng, re.S | re.M)
    unchanged = ("TASK [goat-zenoh : F-258 | publish assembled live config (idempotent; notifies restart on change)] ***\nok: [xab-core]\n"
                 "TASK [goat-zenoh : Orphaned stores | record the list on the host for later disposal] ***\nchanged: [xab-core]\n"
                 "xab-core : ok=54 changed=1 unreachable=0 failed=0 skipped=56\n")
    changed = ("TASK [goat-zenoh : F-258 | publish assembled live config (idempotent; notifies restart on change)] ***\n\x1b[0;33mchanged: [xab-core]\x1b[0m\n"
               "RUNNING HANDLER [goat-zenoh : Restart zenoh router] ***\nchanged: [xab-core]\nxab-core : ok=55 changed=2 unreachable=0 failed=0\n")
    changed_no_restart = changed.replace("RUNNING HANDLER [goat-zenoh : Restart zenoh router] ***\nchanged: [xab-core]\n", "")
    def judge(out, rc="0"):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "out"); write_text(f, out)
            return subprocess.run(["bash", "-c", (m.group(0) if m else "") + '\ncore_readmit_judge "$1" "$2"', "x", f, rc], capture_output=True, text=True)
    ok = judge(unchanged)
    check(m is not None and ok.returncode == 0, f"engine.sh: core_readmit_judge refuses a re-admission that changes nothing the router reads: {ok.stdout.strip()} {ok.stderr.strip()[-200:]}")
    ok = judge(changed)
    check(m is not None and ok.returncode == 0, f"engine.sh: core_readmit_judge refuses a re-admission that changed the live config and restarted: {ok.stdout.strip()} {ok.stderr.strip()[-200:]}")
    bad = judge(changed_no_restart)
    check(m is not None and bad.returncode != 0, "engine.sh: core_readmit_judge passes a changed live config with no restart")
    bad = judge(unchanged, "2")
    check(m is not None and bad.returncode != 0, "engine.sh: core_readmit_judge passes a core deploy that failed")
    # A restart handler that only printed its name (skipped) is no restart.
    skipped = changed.replace("RUNNING HANDLER [goat-zenoh : Restart zenoh router] ***\nchanged: [xab-core]\n",
                              "RUNNING HANDLER [goat-zenoh : Restart zenoh router] ***\nskipping: [xab-core]\n")
    bad = judge(skipped)
    check(m is not None and bad.returncode != 0, "engine.sh: core_readmit_judge passes a changed live config whose restart handler skipped")
    # With the restart owed (ADMIT_RESTART_OWED=1), the router restarts in phase 12's joint
    # restart: the deploy must have written the owed mark and not restarted the router.
    owed = skipped.replace("xab-core : ok", "RUNNING HANDLER [goat-zenoh : Owe zenoh router restart] ***\nchanged: [xab-core]\nxab-core : ok")
    def judge_owed(out):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "out"); write_text(f, out)
            return subprocess.run(["bash", "-c", (m.group(0) if m else "") + '\nADMIT_RESTART_OWED=1 core_readmit_judge "$1" 0', "x", f], capture_output=True, text=True)
    ok = judge_owed(owed)
    check(m is not None and ok.returncode == 0 and "owed" in ok.stdout, f"engine.sh: core_readmit_judge refuses a changed live config whose restart is owed: {ok.stdout.strip()} {ok.stderr.strip()[-200:]}")
    bad = judge_owed(changed)
    check(m is not None and bad.returncode != 0, "engine.sh: core_readmit_judge passes a router restarted now when the restart was to be owed")
    ok = judge_owed(unchanged)
    check(m is not None and ok.returncode == 0, "engine.sh: core_readmit_judge refuses an owed re-admission that changes nothing the router reads")
    body = re.search(r"^admit_by_role\(\) \{.*?^\}$", eng, re.S | re.M)
    body = body.group(0) if body else ""
    check('-e goat_zenoh_restart_owed=true' in body and 'ADMIT_RESTART_OWED' in body,
          "engine.sh: admit_by_role does not pass goat_zenoh_restart_owed to the core deploy when ADMIT_RESTART_OWED=1")
    check('--expect-in "Restart zenoh router"' in body and "ADMIT_READMIT" in body and "core_readmit_judge" in body,
          "engine.sh: admit_by_role does not keep the restart required on a first admission and judge a re-admission with core_readmit_judge")
    rot = read_text(os.path.join(ROOT, "units", "rotation.sh"))
    ra = rot.split("rot_admit() {", 1)[1].split("\n}\n", 1)[0] if "rot_admit() {" in rot else ""
    check("ADMIT_READMIT=1 review_and_admit" in ra, "rotation.sh: rot_admit does not mark its admissions as re-admissions (ADMIT_READMIT=1)")


def probe_leaves_from_agreed_issuer_checks():
    """Phase 14's forged-name and impersonation probes hold leaves the partner's CA minted. The
    partner's edge must let them through TLS, so they come from the CA that issued the partner's
    agreed leaf at the time acceptance runs, not the CA the lab minted at setup: after a CA
    rotation retires that one, a leaf it issued never reaches the edge's log and both checks
    read BLOCKED. probe_leaves_mint finds that CA among the side's keys and mints from it."""
    eng = read_text(os.path.join(ROOT, "lib", "engine.sh"))
    m = re.search(r"^probe_leaves_mint\(\) \{.*?^\}$", eng, re.S | re.M)
    with tempfile.TemporaryDirectory() as d:
        k = os.path.join(d, "xab", "keys"); os.makedirs(k)
        sh = ('set -e; k="$1"; for n in ca ca-next; do openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes '
              '-keyout "$k/$n-key.pem" -out "$k/$n.pem" -days 30 -subj "/CN=xab $n" 2>/dev/null; done; '
              'openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$k/agreed-key.pem" -out "$k/agreed.csr" -subj "/CN=fed.xab.xaa" 2>/dev/null; '
              'printf "basicConstraints=CA:FALSE\\n" > "$k/a.ext"; '
              'openssl x509 -req -in "$k/agreed.csr" -CA "$k/ca-next.pem" -CAkey "$k/ca-next-key.pem" -CAcreateserial -out "$1/agreed-cert.pem" -days 30 -extfile "$k/a.ext" 2>/dev/null')
        subprocess.run(["bash", "-c", sh, "x", k], check=True, capture_output=True)
        out = os.path.join(d, "out"); os.makedirs(out)
        p = subprocess.run(["bash", "-c", (m.group(0) if m else "") + '\nWORK="$1" probe_leaves_mint xab xaa "$2/agreed-cert.pem" "$3"', "x", d, k, out],
                           capture_output=True, text=True)
        def verify(ca, leaf):
            return subprocess.run(["openssl", "verify", "-CAfile", os.path.join(k, ca), os.path.join(out, leaf)], capture_output=True).returncode == 0
        ok = m is not None and p.returncode == 0 and all(os.path.exists(os.path.join(out, f)) for f in ("forged-cert.pem", "forged-key.pem", "impersonate-cert.pem", "impersonate-key.pem"))
        check(ok and verify("ca-next.pem", "forged-cert.pem") and verify("ca-next.pem", "impersonate-cert.pem")
              and not verify("ca.pem", "forged-cert.pem"),
              f"engine.sh: probe_leaves_mint does not mint the probe leaves from the CA that issued the agreed leaf: rc {p.returncode} {p.stdout.strip()[-200:]} {p.stderr.strip()[-300:]}")
        if ok:
            subj = lambda f: subprocess.run(["openssl", "x509", "-in", os.path.join(out, f), "-noout", "-subject"], capture_output=True, text=True).stdout
            check("fed.xab.forged.01" in subj("forged-cert.pem") and "core-xaa" in subj("impersonate-cert.pem"),
                  f"engine.sh: probe_leaves_mint's probe names are not the setup's (fed.<side>.forged.01, core-<partner>): {subj('forged-cert.pem')} {subj('impersonate-cert.pem')}")
        # Mid-announce the drive's CA pair is split (units/rotation-keys.d/ca.sh): ca-current.pem is
        # still the old CA, which issued the agreed leaf, while ca-current-key.pem is already the
        # next CA's key. That pair cannot mint; the CA whose own key matches it (ca.pem) does.
        sh2 = ('set -e; k="$1"; openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$k/old-key.pem" -out "$k/ca-old.pem" -days 30 -subj "/CN=xab old" 2>/dev/null; '
               'cp "$k/ca-old.pem" "$k/aa-split.pem"; cp "$k/ca-next-key.pem" "$k/aa-split-key.pem"; cp "$k/old-key.pem" "$k/ca-old-key.pem"; '
               'openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$k/a2-key.pem" -out "$k/a2.csr" -subj "/CN=fed.xab.xaa" 2>/dev/null; '
               'openssl x509 -req -in "$k/a2.csr" -CA "$k/ca-old.pem" -CAkey "$k/old-key.pem" -CAcreateserial -out "$1/agreed-old.pem" -days 30 -extfile "$k/a.ext" 2>/dev/null')
        subprocess.run(["bash", "-c", sh2, "x", k], check=True, capture_output=True)
        out2 = os.path.join(d, "out2"); os.makedirs(out2)
        p = subprocess.run(["bash", "-c", (m.group(0) if m else "") + '\nWORK="$1" probe_leaves_mint xab xaa "$2/agreed-old.pem" "$3"', "x", d, k, out2],
                           capture_output=True, text=True)
        v = subprocess.run(["openssl", "verify", "-CAfile", os.path.join(k, "ca-old.pem"), os.path.join(out2, "forged-cert.pem")], capture_output=True).returncode == 0
        check(m is not None and p.returncode == 0 and v,
              f"engine.sh: probe_leaves_mint fails on a CA file whose key file is another CA's (mid-announce): rc {p.returncode} {p.stdout.strip()[-200:]} {p.stderr.strip()[-200:]}")
        os.remove(os.path.join(k, "ca-next-key.pem"))
        p = subprocess.run(["bash", "-c", (m.group(0) if m else "") + '\nWORK="$1" probe_leaves_mint xab xaa "$2/agreed-cert.pem" "$3"', "x", d, k, out],
                           capture_output=True, text=True)
        check(m is not None and p.returncode != 0 and "agreed" in (p.stdout + p.stderr),
              "engine.sh: probe_leaves_mint does not refuse, naming the agreed leaf, when no CA it holds a key for issued it")
    oc = read_text(os.path.join(ROOT, "units", "onecmd.sh"))
    check('probe_leaves_mint "$them" "$s" "$pl/agreed-cert.pem" "$pl"' in oc and 'keys/forged.pem" "$pl/forged-cert.pem"' not in oc,
          "onecmd.sh: oc_accept still copies the setup's probe leaves instead of minting them from the agreed leaf's issuer")


def rotation_cores_admitted_before_flows_checks():
    """The rotation unit's peering comes up by goatbuilder's own route, whose cores start from
    the lab's seed config. The first role admission then renders the core's config for the
    first time (its sovereign peerings and ACL) and restarts the router. That restart belongs
    to the setup, not to a key's rotation: the unit admits each core through the role once
    after the peering is up and before the flows start, so no key's window carries it."""
    unit = read_text(os.path.join(ROOT, "units", "rotation.sh"))
    body = unit.split("\nunit_main() {", 1)[-1].split("\n}\n", 1)[0] if "\nunit_main() {" in unit else ""
    i_up = body.find("rot_peering_up"); i_core = body.find("rot_cores_by_role"); i_flow = body.find("flow_start")
    check(0 <= i_up < i_core < i_flow,
          f"rotation.sh: unit_main does not admit the cores through the role after the peering is up and before the flows start (up {i_up}, cores {i_core}, flows {i_flow})")
    fn = unit.split("rot_cores_by_role() {", 1)[-1].split("\n}\n", 1)[0] if "rot_cores_by_role() {" in unit else ""
    check("review_and_admit" in fn and "ADMIT_READMIT" not in fn and '"$NATED" "$PARTNER"' in fn and "rot-core-by-role-" in fn,
          "rotation.sh: rot_cores_by_role does not run the role admission (a first admission, which must restart) on both sides, as rot-core-by-role-<side>")
    cat = read_text(os.path.join(ROOT, "scenarios", "catalog.yaml"))
    check('step: "rot-core-by-role-{A}"' in cat and 'step: "rot-core-by-role-{B}"' in cat,
          "catalog.yaml: key-rotation has no row for each side's core admitted through the role before the flows")


def distrust_recovery_moves_site_ca_checks():
    """The distrust recovery's gap (`ca gap --compromised --next-ca ca-after-distrust.pem`) waits
    until the profile derives that CA (GB-318), as the ca-gap key's does. Before that stage the
    recovery moves the site's CA as goatbuilder reads it to ca-after-distrust, and the core trusts
    it beside the CA it replaces, the same setup rot_before_ca-gap gives the ca-gap key."""
    ca = read_text(os.path.join(ROOT, "units", "rotation-keys.d", "ca.sh"))
    fn = ca.split("rot_ca_mint_after_distrust() {", 1)[-1].split("\n}\n", 1)[0] if "rot_ca_mint_after_distrust() {" in ca else ""
    check('rot_ca_core_roots "$s" ca-after-distrust' in fn and 'rot_ca_as_goatbuilder_reads "$s" ca-after-distrust "rot-ca-distrust-recovery-profile-$s"' in fn,
          "ca.sh: the distrust recovery does not move the core's roots and the site's CA as goatbuilder reads it to ca-after-distrust before its gap")
    i_setup = ca.find('rot_ca_mint_after_distrust "$s"'); i_gap = ca.find('rot-ca-distrust-recovery-gap-$s')
    check(0 <= i_setup < i_gap, "ca.sh: the distrust recovery's setup does not run before its gap stage")
    # The recovery's gap moves both sides at once, as the ca-gap key's does: the partner's
    # phases 11-13 are left to rot_ca_both_from_11, which runs them beside ours.
    rec_body = ca[ca.find('rot_ca_mint_after_distrust "$s"'):ca.find('rot-ca-distrust-recovered-$s')]
    check('ROT_CA_PARTNER_FROM_11=0 rot_ca_partner_takes "$s" "$them" after-distrust' in rec_body
          and 'rot_ca_both_from_11 "$s" "$them" after-distrust' in rec_body and "rot_ca_ours_on" not in rec_body,
          "ca.sh: the distrust recovery runs the partner's phases 11-13, our admission and ours one after the other")
    cat = read_text(os.path.join(ROOT, "scenarios", "catalog.yaml"))
    check('step: "rot-ca-distrust-recovery-profile-{A}"' in cat and 'step: "rot-ca-distrust-recovery-profile-{B}"' in cat,
          "catalog.yaml: no row for the distrust recovery's profile move on each side")


def ca_gap_both_sides_move_together_checks():
    """A gap rotation stops the data from the partner's edge restart (its phases 11-13 drop our
    old CA) until our edge restarts with leaves under the new CA (our phase 12). Run one after
    the other, the partner's phases 11-13, our admission and our phases 11-13 make that gap
    their sum (about 100 s). The ca-gap key runs the partner's phases 11-13 while our admission
    and our phases 11-13 run, and records both afterwards, from the unit's own shell."""
    ca = read_text(os.path.join(ROOT, "units", "rotation-keys.d", "ca.sh"))
    step = ca.split("rot_partner_step_ca-gap() {", 1)[-1].split("\n}\n", 1)[0] if "rot_partner_step_ca-gap() {" in ca else ""
    check("ROT_CA_PARTNER_FROM_11=0 rot_ca_partner_takes" in step and "rot_ca_both_from_11" in step and "rot_ca_ours_on" not in step,
          "ca.sh: the ca-gap key runs the partner's phases 11-13 before our admission instead of beside it")
    takes = ca.split("rot_ca_partner_takes() {", 1)[-1].split("\n}\n", 1)[0]
    check('"${ROT_CA_PARTNER_FROM_11:-1}"' in takes, "ca.sh: rot_ca_partner_takes cannot leave its phases 11-13 to the caller")
    both = ca.split("rot_ca_both_from_11() {", 1)[-1].split("\n}\n", 1)[0] if "rot_ca_both_from_11() {" in ca else ""
    bg = both.split(") &", 1)[0] if ") &" in both else ""
    i_admit = both.find('rot_admit "rot-ca-admit-$t-$s"'); i_bg = both.find(") &"); i_wait = both.find("wait ")
    check(bool(bg) and 'drive "$them" "$s" "$AVENUE" 11 13' in bg and "rec " not in bg
          and 0 <= i_admit < i_bg < i_wait
          and 'rec "rot-ca-partner-from-11-$t-$s"' in both and 'rec "rot-ca-from-11-$t-$s"' in both,
          "ca.sh: rot_ca_both_from_11 does not run our admission first and then the partner's phases 11-13 in the background beside ours, recording both after the wait")
    # Between the background start and the wait, nothing may stop the unit (rot_die, exit, or
    # rot_admit, whose failure stops it): the partner's run would be left behind.
    between = both[i_bg:i_wait] if 0 <= i_bg < i_wait else ""
    check(i_bg >= 0 and not any(w in between for w in ("rot_die", "exit ", "rot_admit", "rot_ca_stage")),
          "ca.sh: rot_ca_both_from_11 can stop the unit while the partner's phases 11-13 run in the background")


def ca_admissions_owe_core_restart_checks():
    """Every admission of the CA key is followed by phases 11 to 13, so it owes the core's
    restart to phase 12's joint restart (ROT_ADMIT_OWED=1, which rot_admit passes to the
    admission as ADMIT_RESTART_OWED). The setup's admissions (rot_cores_by_role) are not
    followed by phase 12, and never owe it. The distrust key's announce moves both sides at
    once after the partner's step, as the gap and the recovery do."""
    ca = read_text(os.path.join(ROOT, "units", "rotation-keys.d", "ca.sh"))
    rot = read_text(os.path.join(ROOT, "units", "rotation.sh"))
    admits = re.findall(r"^\s*(.*)\brot_admit \"rot-ca-", ca, re.M)
    check(len(admits) >= 3 and all("ROT_ADMIT_OWED=1" in a for a in admits),
          f"ca.sh: an admission of the CA key does not owe the core's restart (ROT_ADMIT_OWED=1): {admits}")
    body = re.search(r"^rot_admit\(\) \{.*?^\}$", rot, re.S | re.M)
    body = body.group(0) if body else ""
    check("ADMIT_RESTART_OWED=" in body and "ROT_ADMIT_OWED" in body,
          "rotation.sh: rot_admit does not pass ROT_ADMIT_OWED to the admission as ADMIT_RESTART_OWED")
    by_role = re.search(r"^rot_cores_by_role\(\) \{.*?^\}$", rot, re.S | re.M)
    check(by_role is not None and "OWED" not in by_role.group(0),
          "rotation.sh: the setup's admissions owe the core's restart, but no phase 12 follows them")
    step = re.search(r"^rot_partner_step_ca-distrust\(\) \{.*?^\}$", ca, re.S | re.M)
    step = step.group(0) if step else ""
    check('ROT_CA_PARTNER_FROM_11=0 rot_ca_partner_takes "$s" "$them" distrust' in step
          and 'rot_ca_both_from_11 "$s" "$them" distrust' in step and "rot_ca_ours_on" not in step,
          "ca.sh: the distrust key's announce runs the partner's phases 11-13 and ours one after the other")


def driver_pull_meets_staged_copy_checks():
    """goatbuilder's phase 10 stages peerings.yml in the driver's checkout, uncommitted, for
    review. core_declare then commits the reviewed copy to the trunk and pulls it on the driver:
    a staged copy that is the declared blob is removed so the pull places it; one that differs
    stops core_declare, naming both, with neither overwritten. admit_by_role declares
    goatbuilder's staged copy when its peering list is the reviewed one, and stops naming both
    when it is not. A failed admission in the rotation leg stops the unit there."""
    eng = os.path.join(ROOT, "lib", "engine.sh")
    rel = "ops/ansible/group_vars/core_router/peerings.yml"
    stub = ('drv_host() { echo drv; }; '
            'host_exec() { shift; local a=() x; for x in "$@"; do a+=("${x//\\/opt\\/goat/$DRV}"); done; "${a[@]}"; }; ')
    genv = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org", "GIT_CONFIG_GLOBAL": "/dev/null"}

    def world(d, staged):
        g = lambda *a, cwd=None: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, env=genv)
        g("init", "-q", "--bare", "-b", "main", os.path.join(d, "origin.git"))
        c, drv = os.path.join(d, "xaa", "clone"), os.path.join(d, "drv")
        g("clone", "-q", os.path.join(d, "origin.git"), c)
        write_text(os.path.join(c, "README"), "x\n"); g("add", "README", cwd=c); g("commit", "-q", "-m", "one", cwd=c)
        g("push", "-q", "origin", "HEAD:main", cwd=c)
        g("clone", "-q", os.path.join(d, "origin.git"), drv)
        if staged is not None:
            os.makedirs(os.path.dirname(os.path.join(drv, rel)))
            write_text(os.path.join(drv, rel), staged)
        return c, drv

    declared = "zenoh_sovereign_peerings:\n- sovereign: xab\n  cn: fed-xab\n"
    for name, staged, ok in (("none", None, True), ("same", declared, True), ("differs", declared + "# not reviewed\n", False)):
        with tempfile.TemporaryDirectory() as d:
            c, drv = world(d, staged)
            src = os.path.join(d, "peerings.yml"); write_text(src, declared)
            script = (f'set -u; WORK="{d}"; DRV="{drv}"; {stub}'
                      'eval "$(sed -n \'/^core_declare()/,/^}/p\' "$1")"; core_declare xaa "$2" "$3" "xaa: admit"')
            p = subprocess.run(["bash", "-c", script, "x", eng, rel, src], capture_output=True, text=True, env=genv)
            head = subprocess.run(["git", "-C", drv, "log", "-1", "--format=%s"], capture_output=True, text=True).stdout.strip()
            have = read_text(os.path.join(drv, rel)) if os.path.exists(os.path.join(drv, rel)) else None
            if ok:
                check(p.returncode == 0 and head == "xaa: admit" and have == declared,
                      f"driver pull ({name}): core_declare does not bring the driver onto the trunk with the declared copy: rc {p.returncode} head {head!r} {p.stderr.strip()[-300:]}")
            else:
                check(p.returncode != 0 and head == "one" and have == staged
                      and f"/opt/goat/{rel}" in p.stderr and src in p.stderr,
                      f"driver pull ({name}): a staged copy that is not the declared one does not stop core_declare naming both, untouched: rc {p.returncode} head {head!r} {p.stderr.strip()[-300:]}")

    # admit_by_role declares goatbuilder's staged copy when its list is the reviewed one.
    render = "# Each admitted peering, its whole entry from its reviewed fragment (phase 10).\n" + declared
    gb = "# Each partner this core admits (the goat-zenoh role's zenoh_sovereign_peerings),\n# goatbuilder admission.\n" + declared
    for name, staged, want in (("none", None, "render"), ("same list", gb, "staged"), ("other list", gb.replace("fed-xab", "fed-other"), None),
                              ("same list, another key", gb + "zenoh_other: unreviewed\n", None)):
        with tempfile.TemporaryDirectory() as d:
            drv = os.path.join(d, "drv"); os.makedirs(drv)
            subprocess.run(["git", "init", "-q", drv], check=True, env=genv)
            if staged is not None:
                os.makedirs(os.path.dirname(os.path.join(drv, rel)))
                write_text(os.path.join(drv, rel), staged)
            r = os.path.join(d, "render.yml"); write_text(r, render)
            script = (f'set -u; WORK="{d}"; DRV="{drv}"; {stub}'
                      'die() { echo "die: $*" >&2; exit 1; }; '
                      'eval "$(sed -n \'/^role_peerings_declared()/,/^}/p\' "$1")"; role_peerings_declared xaa "$2"')
            p = subprocess.run(["bash", "-c", script, "x", eng, r], capture_output=True, text=True, env=genv)
            out = p.stdout.strip()
            if want == "render":
                check(p.returncode == 0 and out == r, f"admit_by_role ({name}): with no staged copy the reviewed render is not declared: {out!r} {p.stderr.strip()[-200:]}")
            elif want == "staged":
                check(p.returncode == 0 and out != r and os.path.exists(out) and read_text(out) == staged,
                      f"admit_by_role ({name}): goatbuilder's staged copy is not what is declared: {out!r} {p.stderr.strip()[-200:]}")
            else:
                check(p.returncode != 0 and f"/opt/goat/{rel}" in p.stderr and r in p.stderr,
                      f"admit_by_role ({name}): a staged document that is not the reviewed one does not stop, naming both: rc {p.returncode} {p.stderr.strip()[-300:]}")
    check("role_peerings_declared" in read_text(eng).split("admit_by_role() {", 1)[-1].split("\n}\n", 1)[0],
          "admit_by_role: does not declare through role_peerings_declared")

    # admit_by_role renders each partner's whole entry from its reviewed fragment, as
    # goatbuilder's phase 10 writes it (admit_role.rs fragment_entry, #2677), so the staged
    # copy of a reviewed admission is the reviewed document.
    body = read_text(eng).split("admit_by_role() {", 1)[-1].split("\n}\n", 1)[0]
    py = re.search(r"<<'PY'[^\n]*\n(.*?)\nPY\n", body, re.S)
    rule = lambda rid, keys: ('      {\n        id: "%s",\n        messages: ["put", "delete"],\n        flows: ["egress"],\n'
                              '        permission: "allow",\n        key_exprs: [\n%s        ],\n      },\n'
                              % (rid, "".join(f'          "{k}",\n' for k in keys)))
    subject = lambda sid, cn: f'      {{\n        id: "{sid}",\n        cert_common_names: ["{cn}"],\n      }},\n'
    whole = ("// GENERATED\n##ACL-ORG-REGION write-rules\n" + rule("fed-w-xab", ["from/xab/**"])
             + rule("fed-r-xab", ["from/xaa/all/**", "from/xaa/xab/**"]) + rule("fed-r-interest-xab", ["from/xaa/**"])
             + rule("fed-rp-r-xab", ["release/all/**", "release/xab/**"]) + rule("fed-rp-w-xab", ["from/xaa/all/**"])
             + "##ACL-ORG-REGION subjects\n" + subject("fed-xab", "fed.xab.xaa.01")
             + subject("fed-rp-xab", "fed.xaa.xab.republisher.01") + "##ACL-ORG-REGION policies\n")
    staged = {"zenoh_sovereign_peerings": [{
        "sovereign": "xab", "cn": "fed.xab.xaa.01",
        "release_key_exprs": ["from/xaa/all/**", "from/xaa/xab/**"], "release_interest_key_exprs": ["from/xaa/**"],
        "republisher_cn": "fed.xaa.xab.republisher.01", "republisher_release_key_exprs": ["release/all/**", "release/xab/**"]}]}
    plain = "// GENERATED\n##ACL-ORG-REGION subjects\n" + subject("fed-xab", "fed.xab.xaa.01")
    for name, frag, want in (("whole", whole, staged),
                             ("subject only", plain, {"zenoh_sovereign_peerings": [{"sovereign": "xab", "cn": "fed.xab.xaa.01"}]})):
        with tempfile.TemporaryDirectory() as d:
            write_text(os.path.join(d, "fragment-xab.json5"), frag)
            p = subprocess.run(["python3", "-", d, "xab", "xac"], input=py.group(1) if py else "", capture_output=True, text=True)
            got = yaml.safe_load(p.stdout) if p.returncode == 0 else None
            check(py is not None and got == want,
                  f"admit_by_role ({name}): the reviewed render is not the whole entry goatbuilder's phase 10 stages: rc {p.returncode} {p.stdout.strip()[-300:]} {p.stderr.strip()[-200:]}")

    # A failed admission stops the rotation unit there, so later steps read BLOCKED.
    u = read_text(os.path.join(ROOT, "units", "rotation.sh")) + read_text(os.path.join(ROOT, "units", "rotation-keys.d", "ca.sh"))
    check(not re.search(r'rec "rot-[^"]*admit[^"]*" -- bash -c "FAILS=0; review_and_admit', u),
          "rotation: an admission step is recorded with rec, not rot_admit, so a failed one does not stop the leg")
    with tempfile.TemporaryDirectory() as d:
        script = ('set -u; RECORD="$2"; FAILS=0; rec() { FAILS=$((FAILS + 1)); }; '
                  'N=fwd; die() { printf "%s\\n" "$*" >> "$RECORD/stopped.reason"; exit 1; }; '
                  'eval "$(sed -n \'/^rot_admit()/,/^}/p\' "$1")"; rot_admit rot-admit-leaves-xaa xaa xab; echo after')
        p = subprocess.run(["bash", "-c", script, "x", os.path.join(ROOT, "units", "rotation.sh"), d], capture_output=True, text=True)
        why = read_text(os.path.join(d, "stopped.reason")) if os.path.exists(os.path.join(d, "stopped.reason")) else ""
        check(p.returncode != 0 and "after" not in p.stdout and "rot-admit-leaves-xaa" in why,
              f"rotation: a failed admission does not stop the unit naming the step: rc {p.returncode} {why!r} {p.stderr.strip()[-200:]}")


def rotation_ca_checks():
    """Our CA's rotation in stages (ADR 1242) is a key of the scenario: units/rotation-keys.d/ca.sh
    gives each stage's command line after `rotate <partner>` (announce with --next-ca, switch,
    retire; gap --compromised with --next-ca for the gap leg), and drive_rotate passes those
    words to goatbuilder after the key, one argument each, while a key with no stage words
    passes none. Every ca and ca-gap check rot_checks names is a check of the scenario, the
    partner is given one --partner-ca-fingerprint per CA our package names, the peering runs
    package v2 when a ca key is driven, and samples-ca and samples-ca-gap take --gap."""
    engine = os.path.join(ROOT, "lib", "engine.sh")
    real = subprocess.run(["sed", "-n", "/^drive()/,/^}/p", engine], capture_output=True, text=True).stdout
    stubs = ('die() { echo "DIE $*"; exit 3; }; ctx_of() { echo default; }; core_ip() { echo 192.0.2.1; }; '
             'core_config() { echo /c; }; nodir() { return 1; }; percp() { return 1; }; drv_host() { echo h-$1; }; '
             'fe2e_signing_key() { echo /etc/fed-e2e/signing.key; }; '
             'docker() { shift; while [ "$1" = -e ] || [ "$1" = -w ]; do shift 2; done; shift; echo "ARGV $*"; }; DIRECTORY_IP=192.0.2.9; ')
    def argv(env):
        script = ('set -u; ' + stubs + 'eval "$(sed -n \'/^make_drive_rotate()/,/^}/p\' units/rotation.sh)"; '
                  'eval "$DRIVE"; make_drive_rotate; drive_rotate xaa xab goatbuilder 0 0')
        p = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "DRIVE": real, **env})
        return p.returncode, (p.stdout + p.stderr).strip()
    rc, out = argv({"ROT_KEY": "ca", "ROT_ARGS": "announce --next-ca /etc/fed-e2e/ca-next.pem"})
    check(rc == 0 and out.endswith("ARGV goatbuilder -C /opt/goat --yes federate rotate xab ca announce --next-ca /etc/fed-e2e/ca-next.pem --as xaa"),
          f"ca: drive_rotate does not pass a stage's words after the key: {rc} {out}")
    rc, out = argv({"ROT_KEY": "leaves"})
    check(rc == 0 and out.endswith("ARGV goatbuilder -C /opt/goat --yes federate rotate xab leaves --as xaa"),
          f"ca: drive_rotate passes words for a key with none, or fails under set -u: {rc} {out}")
    ca = os.path.join(ROOT, "units", "rotation-keys.d", "ca.sh")
    check(os.path.isfile(ca), "ca: no units/rotation-keys.d/ca.sh")
    if not os.path.isfile(ca):
        return
    load = ('A=xaa; B=xab; HERE="$PWD"; drive_rotate() { echo "ROTATE $ROT_KEY ${ROT_ARGS-}"; }; '
            'eval "$(sed -n \'/^rot_ca_fp()/,/^}/p; /^rot_ca_now()/,/^}/p; /^rot_ca_partner_fps()/,/^}/p; /^rot_load_key_steps()/,/^}/p\' units/rotation.sh)"; rot_load_key_steps; ')
    p = subprocess.run(["bash", "-c", "set -u; " + load +
                        'for k in ca ca-gap; do "rot_rotate_args_$k" xaa; done; '
                        'for f in rot_partner_step_ca rot_partner_step_ca-gap rot_before_ca rot_before_ca-gap rot_ca_material rot_ca_old_retired; do declare -F "$f" >/dev/null || echo "MISSING $f"; done; '
                        'rot_setup_ca; echo "PKG $NH_PACKAGE_xaa $NH_PACKAGE_xab"; '
                        'true'],
                       cwd=ROOT, capture_output=True, text=True)
    lines = p.stdout.splitlines()
    check(p.returncode == 0 and lines[:2] == ["ca announce --next-ca /etc/fed-e2e/ca-next.pem",
                                             "ca gap --compromised --next-ca /etc/fed-e2e/ca-gap.pem"],
          f"ca: the stage words are not announce --next-ca and gap --compromised --next-ca: {p.stdout!r} {p.stderr.strip()[-300:]}")
    check(not [l for l in lines if l.startswith("MISSING")], f"ca: ca.sh does not define {[l for l in lines if l.startswith('MISSING')]}")
    check("PKG v2 v2" in lines, f"ca: rot_setup_ca does not make both sides' peering package v2: {lines}")
    # The partner's phase 5 compares the fingerprints read aloud with our package's CA set, so
    # they come from the CA files the lab minted, as an operator reads their own CA aloud, never
    # from the package they confirm: a package naming another CA is then refused at phase 5.
    with tempfile.TemporaryDirectory() as d:
        keys = os.path.join(d, "xaa", "keys")
        os.makedirs(keys)
        fps = {}
        for n in ("ca", "ca-next", "other"):
            subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                            "-keyout", os.path.join(keys, n + "-key.pem"), "-out", os.path.join(keys, n + ".pem"),
                            "-days", "2", "-subj", "/CN=" + n], capture_output=True, check=True)
            der = subprocess.run(["openssl", "x509", "-in", os.path.join(keys, n + ".pem"), "-outform", "DER"],
                                 capture_output=True, check=True).stdout
            fps[n] = "sha256:" + hashlib.sha256(der).hexdigest()
        p = subprocess.run(["bash", "-c", "set -u; " + load +
                            'rot_ca_partner_fps xaa ca ca-next; rot_ca_partner_fps xaa ca-next'],
                           cwd=ROOT, capture_output=True, text=True, env={**os.environ, "WORK": d})
        got = p.stdout.splitlines()
        check(p.returncode == 0 and got[:2] == [f"--partner-ca-fingerprint {fps['ca']} --partner-ca-fingerprint {fps['ca-next']}",
                                                f"--partner-ca-fingerprint {fps['ca-next']}"],
              f"ca: the partner's fingerprints are not those of the minted CA files: {got} {p.stderr.strip()[-300:]}")
        # A package naming another CA: the flags still name the minted CA, so phase 5 sees the difference.
        check(fps["other"] not in p.stdout, "ca: the partner's fingerprints follow a CA the package names")
    src = open(ca, encoding="utf-8").read()
    step = src.split("rot_ca_partner_takes() {", 1)[1].split("\n}\n", 1)[0] if "rot_ca_partner_takes() {" in src else ""
    check(step and "ours.canonical.json | " not in step and "rot_ca_partner_fps" in step,
          "ca: rot_ca_partner_takes builds the partner's fingerprints from our package, the thing they confirm")
    for stage, names in (("announce", '"$cur" ca-next'), ("retire", "ca-next"), ("gap", "ca-gap")):
        check(f"rot_ca_partner_takes \"$s\" \"$them\" {stage} {names}" in src,
              f"ca: the partner step after {stage} is not given the CA files {names}")
    # Switch and retire run outside rot_one's kept compare: each has its own, every other key's
    # material unchanged (leaves excepted at switch, which re-issues them).
    one2 = src.split("rot_partner_step_ca() {", 1)[1].split("\n}\n", 1)[0] if "rot_partner_step_ca() {" in src else ""
    check('rot_ca_kept "$s" switch' in one2 and 'rot_ca_kept "$s" retire' in one2,
          "ca: switch and retire have no kept compare of the other keys")
    # The stages after announce, in order, through drive_rotate: switch, then retire; the gap
    # leg resumes the same gap after the partner's step.
    src = open(ca, encoding="utf-8").read()
    one = src.split("rot_partner_step_ca() {", 1)[1].split("\n}\n", 1)[0] if "rot_partner_step_ca() {" in src else ""
    i_sw, i_re = one.find('"ca switch"'), one.find('"ca retire"')
    check(0 <= i_sw < i_re, "ca: the partner step after announce does not run switch and then retire")
    gap = src.split("rot_partner_step_ca-gap() {", 1)[1].split("\n}\n", 1)[0] if "rot_partner_step_ca-gap() {" in src else ""
    check("rot_ca_partner_takes" in gap and gap.find("rot_ca_partner_takes") < gap.find("rot_rotate_args_ca-gap"),
          "ca: the gap leg does not resume the same gap after the partner takes our new package")
    nohand = open(os.path.join(ROOT, "units", "nohand.sh"), encoding="utf-8").read()
    check("NH_PACKAGE_" in nohand and 'entry["package"]' in nohand,
          "ca: units/nohand.sh does not write the peering's package version from NH_PACKAGE_<side>")
    unit = open(os.path.join(ROOT, "units", "rotation.sh"), encoding="utf-8").read()
    body = unit.split("rot_one() {", 1)[1].split("\n}\n", 1)[0] if "rot_one() {" in unit else ""
    check('rot_rotate_args_$k' in body and 'ROT_ARGS="$ra"' in body and 'rot_before_$k' in body,
          "ca: rot_one does not take a key's stage words and its preparation from rotation-keys.d")
    setup = unit.split("rot_setup_keys() {", 1)[-1].split("\n}\n", 1)[0] if "rot_setup_keys() {" in unit else ""
    check('"rot_setup_$k"' in setup and "rot_setup_keys" in unit.split("unit_main() {", 1)[-1].split("rot_peering_up", 1)[0],
          "ca: unit_main does not run each key's setup before the peering is stood up")
    check(re.search(r"leaves\|transport\|carrier\|ca\|ca-gap(\|ca-distrust)?\) echo --gap", unit) is not None,
          "ca: samples-ca and samples-ca-gap do not take --gap")
    # ca-distrust: the partner distrusts a CA we announced while our leaves stay on our current
    # one; our recovery is a gap, so samples-ca-distrust takes --gap. It is a key of the
    # scenario (ROT_ALL_KEYS) and every check rot_checks names for it is in the catalog.
    p = subprocess.run(["bash", "-c", "set -u; " + load + 'rot_rotate_args_ca-distrust xaa; '
                        'for f in rot_partner_step_ca-distrust rot_before_ca-distrust rot_setup_ca-distrust rot_ca_distrusted_is; do declare -F "$f" >/dev/null || echo "MISSING $f"; done'],
                       cwd=ROOT, capture_output=True, text=True)
    check(p.returncode == 0 and p.stdout.splitlines()[:1] == ["ca announce --next-ca /etc/fed-e2e/ca-distrusted.pem"] and "MISSING" not in p.stdout,
          f"ca-distrust: ca.sh does not announce ca-distrusted.pem or misses a function: {p.stdout!r} {p.stderr.strip()[-300:]}")
    cat = read_yaml(os.path.join(ROOT, "scenarios", "catalog.yaml"))
    ids = {c["id"] for sc in cat["scenarios"] if sc["id"] == "key-rotation" for c in sc.get("checks", [])}
    p = subprocess.run(["bash", "-c", 'eval "$(sed -n \'/^rot_checks()/,/^}/p\' units/rotation.sh)"; for o in first second; do rot_checks ca-distrust $o; done'],
                       cwd=ROOT, capture_output=True, text=True)
    named = set(p.stdout.split())
    check(p.returncode == 0 and {"ca-distrusted-first", "ca-distrust-refuses-package-second", "samples-ca-distrust"} <= named and named <= ids,
          f"ca-distrust: rot_checks does not name its checks, or names some the catalog does not hold: {sorted(named - ids)} {sorted(named)[:6]}")
    check("ca-distrust" not in ids, "ca-distrust: the catalog still holds the single BLOCKED check the per-side checks replace")
    # The edge's trust of our CAs is the file it mounts from the partner's driver (install_certs
    # off, the lab and the default): <work>/pki/partner-ca.pem, not an installed copy under /etc.
    dis = src.split("rot_ca_distrusted_is() {", 1)[1].split("\n}\n", 1)[0] if "rot_ca_distrusted_is() {" in src else ""
    check('/var/lib/goat-federation/$s/pki/partner-ca.pem" "$f-edge.pem"' in dis and "/etc/goat-zenoh-edge-" not in dis,
          "ca-distrust: the edge check does not read the partner-ca.pem the edge mounts from the partner's driver")
    check(re.search(r'^ROT_ALL_KEYS="[^"]*\bca-distrust\b', unit, re.M) is not None and re.search(r"\|ca-distrust\) echo --gap", unit) is not None,
          "ca-distrust: not a key of the scenario (ROT_ALL_KEYS), or its samples take no --gap (the recovery gap retires our current CA at once)")
    cat = read_yaml(os.path.join(ROOT, "scenarios", "catalog.yaml"))
    ids = {c["id"] for sc in cat["scenarios"] if sc["id"] == "key-rotation" for c in sc.get("checks", [])}
    script = ('eval "$(sed -n \'/^rot_checks()/,/^}/p\' units/rotation.sh)"; '
              'for k in ca ca-gap; do for o in first second; do rot_checks $k $o; done; done')
    p = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True)
    marked = set(p.stdout.split())
    want = {"ca-announced-first", "ca-file-both-first", "ca-switch-ran-first", "ca-switched-first", "ca-leaves-next-first",
            "ca-profile-next-first", "ca-retire-ran-first", "ca-retired-first", "ca-file-next-first",
            "acceptance-ca-announce-second", "acceptance-ca-switch-second", "ca-partner-step-announce-second",
            "ca-partner-step-retire-second", "samples-ca", "old-retired-ca", "samples-ca-gap", "old-retired-ca-gap",
            "ca-gap-recorded-first", "ca-gap-partner-step-second", "ca-gap-resumed-ran-first", "ca-gap-leaves-next-second",
            "ca-gap-file-next-first", "ca-gap-profile-next-second", "ca-kept-switch-first", "ca-kept-retire-second"}
    check(want <= marked, f"ca: rot_checks does not name {sorted(want - marked)}")
    check(marked <= ids, f"ca: rot_checks names checks the catalog does not hold: {sorted(marked - ids)}")
    for k in ("ca", "ca-gap", "ca-distrust"):
        for o in ("first", "second"):
            check(f"refused-changed-nothing-{k}-{o}" in ids, f"ca: the catalog has no refused-changed-nothing-{k}-{o}")


def ed25519_pub_of_seed(seed_hex):
    """The base64 Ed25519 public key of a 64-hex seed, as lib/engine.sh gen_sovereign writes
    signing.pub: the seed wrapped in PKCS#8 for openssl, its public half's last 32 bytes."""
    der = bytes.fromhex("302e020100300506032b657004220420" + seed_hex)
    p = subprocess.run(["openssl", "pkey", "-inform", "DER", "-pubout", "-outform", "DER"],
                       input=der, capture_output=True, check=True)
    import base64
    return base64.b64encode(p.stdout[-32:]).decode()


def rotation_signing_checks():
    """`rotate <partner> signing --new-seed <file>` writes the new seed over the seed the
    peering resolves, which the driver host mounts read-only at /etc/fed-e2e. So
    units/rotation-keys.d/signing.sh, before a side rotates, puts a writable copy of its seed on
    the driver host, declares it as the peering's edge group's goat_federation_signing_key
    (which goatbuilder resolves first), and marks the side ($WORK/<side>/signing.rw) so every
    drive names that copy as FED_SIGNING_KEY (lib/engine.sh fe2e_signing_key), and mints the
    new seed and its verifying key as the setup mints the first. The partner's step is the
    ordinary command from phase 5 with our new verifying key and our new package's digest,
    then phases 11 to 13; partner-keyring passes when the partner's keyring line for us holds
    the new key, and only then does keys/signing.pub become the new key."""
    sig = os.path.join(ROOT, "units", "rotation-keys.d", "signing.sh")
    check(os.path.isfile(sig), "signing: no units/rotation-keys.d/signing.sh")
    engine = os.path.join(ROOT, "lib", "engine.sh")
    eng = read_text(engine)
    # fe2e_signing_key: the read-only seed, or the writable copy once the side is marked.
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "xaa"))
        os.makedirs(os.path.join(d, "xab"))
        write_text(os.path.join(d, "xaa", "signing.rw"), "")
        stubs = ('die() { echo "DIE $*"; exit 3; }; ctx_of() { echo default; }; core_ip() { echo 192.0.2.1; }; '
                 'core_config() { echo /c; }; nodir() { return 1; }; percp() { return 1; }; drv_host() { echo h-$1; }; '
                 'docker() { echo "DOCKER $*"; }; DIRECTORY_IP=192.0.2.9; ')
        script = ('set -u; ' + stubs + 'eval "$(sed -n \'/^fe2e_signing_key()/,/^}/p; /^drive()/,/^}/p\' lib/engine.sh)"; '
                  'drive xaa xab goatbuilder 1 14; drive xab xaa goatbuilder 1 14')
        p = subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True, env={**os.environ, "WORK": d})
        lines = [l for l in p.stdout.splitlines() if l.startswith("DOCKER ")]
        check(p.returncode == 0 and len(lines) == 2
              and "FED_SIGNING_KEY=/var/lib/fed-e2e/signing.key" in lines[0]
              and "FED_SIGNING_KEY=/etc/fed-e2e/signing.key" in lines[1],
              f"signing: drive() does not name the writable seed for a marked side and the mounted one otherwise: {p.returncode} {p.stdout[-400:]} {p.stderr[-300:]}")
    exp = re.search(r"^export_helpers\(\) \{.*?^\}$", eng, re.S | re.M)
    check(exp is not None and "fe2e_signing_key" in exp.group(0),
          "signing: fe2e_signing_key is not exported with the helpers rec's child shells run")
    onecmd = read_text(os.path.join(ROOT, "units", "onecmd.sh"))
    oc = re.search(r"^oc_env\(\) \{.*?^\}$", onecmd, re.S | re.M)
    check(oc is not None and 'FED_SIGNING_KEY=$(fe2e_signing_key "$s")' in oc.group(0),
          "signing: the goatbuilder route's environment (oc_env) does not name the side's seed through fe2e_signing_key")
    # The rotation unit's drive, drive_x and drive_rotate (made from drive by sed) carry it.
    with tempfile.TemporaryDirectory() as d:
        for x in ("bin", "rec", "work", "work/xaa"):
            os.makedirs(os.path.join(d, x))
        write_text(os.path.join(d, "work", "xaa", "signing.rw"), "")
        write_text(os.path.join(d, "bin", "docker"), '#!/bin/sh\necho "DOCKER $*"\nexit 0\n')
        write_text(os.path.join(d, "bin", "gbx"), "#!/bin/sh\nexit 0\n")
        for f in ("docker", "gbx"):
            os.chmod(os.path.join(d, "bin", f), 0o755)
        env = dict(os.environ, PATH=os.path.join(d, "bin") + os.pathsep + os.environ["PATH"], SRC=os.path.dirname(os.path.dirname(ROOT)),
                   GOAT=os.path.join(d, "bin", "gbx"), GB=os.path.join(d, "bin", "gbx"), AVENUE="goatbuilder",
                   WORK=os.path.join(d, "work"), RECORD=os.path.join(d, "rec"), RP_IMAGE="x", FE2E_PARTIES="xaa xab")
        script = (f'set -euo pipefail; HERE={ROOT}; REPO={os.path.dirname(os.path.dirname(ROOT))}; UNIT=rotation; '
                  f'. "$HERE/lib/engine.sh"; mark() {{ :; }}; . "$HERE/units/rotation.sh"; '
                  'set_partners xaa xab; set_partners xab xaa; '
                  'rot_here "$RECORD/one" drive xaa xab goatbuilder 1 14; cat "$RECORD/one"; echo ==; '
                  'DRIVE_EXTRA="--partner-key K" rot_here "$RECORD/two" drive_x xab xaa goatbuilder 5 14; cat "$RECORD/two"; echo ==; '
                  'ROT_KEY=signing ROT_ARGS="--new-seed /n" rot_here "$RECORD/three" drive_rotate xaa xab goatbuilder 0 0; cat "$RECORD/three"')
        p = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, cwd=ROOT, timeout=120)
        parts = p.stdout.split("==")
        check(p.returncode == 0 and len(parts) == 3
              and "FED_SIGNING_KEY=/var/lib/fed-e2e/signing.key" in parts[0]
              and "FED_SIGNING_KEY=/etc/fed-e2e/signing.key" in parts[1]
              and "FED_SIGNING_KEY=/var/lib/fed-e2e/signing.key" in parts[2]
              and "federate rotate xab signing --new-seed /n --as xaa" in parts[2],
              f"signing: the rotation unit's drive, drive_x and drive_rotate do not name each side's seed: rc {p.returncode} {p.stdout[-500:]} {p.stderr[-300:]}")
    # rot_material reads the seed the drive names when the edge group declares none.
    rot = read_text(os.path.join(ROOT, "units", "rotation.sh"))
    mat = re.search(r"^rot_material\(\) \{.*?^\}$", rot, re.S | re.M)
    mbody = mat.group(0) if mat else ""
    check("fe2e_signing_key" in mbody and "k=${k:-/etc/fed-e2e/signing.key}" not in mbody,
          "signing: rot_material does not default to the seed the drive names (fe2e_signing_key)")
    cat = read_yaml(os.path.join(ROOT, "scenarios", "catalog.yaml"))
    kr = next((sc for sc in cat["scenarios"] if sc["id"] == "key-rotation"), {})
    check("reads BLOCKED until it exists" not in kr.get("pass_condition", "")
          and "signing rotation waits on" not in kr.get("pass_condition", ""),
          "signing: the key-rotation pass condition still says signing's partner step waits on §5")
    if not os.path.isfile(sig):
        return
    load = ('set -u; A=xaa; B=xab; HERE="$PWD"; '
            'eval "$(sed -n \'/^fe2e_signing_key()/,/^}/p\' lib/engine.sh)"; '
            'eval "$(sed -n \'/^rot_ca_fp()/,/^}/p; /^rot_ca_now()/,/^}/p; /^rot_ca_partner_fps()/,/^}/p; /^rot_load_key_steps()/,/^}/p\' units/rotation.sh)"; rot_load_key_steps; ')
    p = subprocess.run(["bash", "-c", load + 'rot_rotate_args_signing xaa; '
                        'for f in rot_before_signing rot_rotate_args_signing rot_partner_step_signing; do declare -F "$f" >/dev/null || echo "MISSING $f"; done'],
                       cwd=ROOT, capture_output=True, text=True)
    lines = p.stdout.splitlines()
    check(p.returncode == 0 and lines[:1] == ["signing --new-seed /etc/fed-e2e/signing-next.key"],
          f"signing: rot_rotate_args_signing does not give `signing --new-seed <file>`: {p.stdout!r} {p.stderr.strip()[-300:]}")
    check(not [l for l in lines if l.startswith("MISSING")], f"signing: signing.sh does not define {[l for l in lines if l.startswith('MISSING')]}")
    # rot_before_signing: the writable copy on the driver host, the edge group's declaration,
    # the mark, and a new seed with its verifying key, the seed differing from the current one.
    with tempfile.TemporaryDirectory() as d:
        keys = os.path.join(d, "xaa", "keys")
        os.makedirs(keys)
        write_text(os.path.join(keys, "signing.key"), "11" * 32 + "\n")
        script = (load + 'RECORD="$1"; WORK="$1"; T="$1"; '
                  'drv_host() { echo "drv-$1"; }; other() { [ "$1" = xaa ] && echo xab || echo xaa; }; '
                  'host_exec() { echo "HOST $*" >> "$T/log"; }; '
                  'core_declare() { echo "DECLARE $1 $2 $(cat "$3") :: $4" >> "$T/log"; }; '
                  'rot_die() { echo "DIE $*" >> "$T/log"; exit 3; }; '
                  'rot_before_signing xaa xab; echo "NOW $(fe2e_signing_key xaa) $(fe2e_signing_key xab)"')
        p = subprocess.run(["bash", "-c", script, "x", d], cwd=ROOT, capture_output=True, text=True)
        log = read_text(os.path.join(d, "log")) if os.path.exists(os.path.join(d, "log")) else ""
        check(p.returncode == 0 and "NOW /var/lib/fed-e2e/signing.key /etc/fed-e2e/signing.key" in p.stdout,
              f"signing: rot_before_signing does not mark the rotating side alone: rc {p.returncode} {p.stdout[-200:]} {p.stderr[-300:]}")
        host = [l for l in log.splitlines() if l.startswith("HOST drv-xaa ")]
        check(any("/etc/fed-e2e/signing.key" in l and "/var/lib/fed-e2e/signing.key" in l and "0600" in l for l in host),
              f"signing: rot_before_signing does not copy the seed to a writable 0600 file on the driver host: {host}")
        check(re.search(r"^DECLARE xaa ops/ansible/group_vars/xab_edge/\S+\.yml goat_federation_signing_key: /var/lib/fed-e2e/signing\.key ::", log, re.M) is not None,
              f"signing: rot_before_signing does not declare the writable seed as the edge group's goat_federation_signing_key: {log!r}")
        nk = os.path.join(keys, "signing-next.key")
        npub = os.path.join(keys, "signing-next.pub")
        seed = read_text(nk).strip() if os.path.exists(nk) else ""
        check(re.fullmatch(r"[0-9a-f]{64}", seed) is not None and seed != "11" * 32,
              f"signing: the new seed is not 64 hex characters, or is the current one: {seed!r}")
        if re.fullmatch(r"[0-9a-f]{64}", seed):
            pub = read_text(npub).strip() if os.path.exists(npub) else ""
            check(pub == ed25519_pub_of_seed(seed), f"signing: keys/signing-next.pub is not the new seed's verifying key: {pub!r}")
    # The partner's step: the ordinary command from 5 with our new key and our new package's
    # digest (read on our driver), our CA fingerprint and the agreement digest read on the
    # partner's, then 11 to 13; partner-keyring reads the partner's keyring line for us.
    for keyring, ok in (("NEWPUB", True), ("OLDPUB", False)):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "rec"))
            keys = os.path.join(d, "work", "xaa", "keys")
            os.makedirs(keys)
            write_text(os.path.join(keys, "signing.pub"), "OLDPUB")
            write_text(os.path.join(keys, "signing-next.pub"), "NEWPUB")
            os.makedirs(os.path.join(d, "work", "xab", "keys"))
            write_text(os.path.join(d, "work", "xab", "keys", "signing.pub"), "THEIRPUB")
            script = (load + 'T="$1"; RECORD="$1/rec"; WORK="$1/work"; AVENUE=goatbuilder; FAILS=0; KR="$2"; '
                      'drv_host() { echo "drv-$1"; }; other() { [ "$1" = xaa ] && echo xab || echo xaa; }; '
                      'docker() { case "$*" in *sha256sum*ours.canonical.json*) echo "PKG-on-$2  f" ;; *sha256sum*agreement.json*) echo "AG-on-$2  f" ;; '
                      '*keys.txt*) echo "xaa=$KR" ;; *) echo "docker $*" ;; esac; }; '
                      'rot_ca_partner_fps() { shift; echo "--partner-ca-fingerprint fp-$1"; }; '
                      'drive_x() { echo "DRIVE_X $* :: $DRIVE_EXTRA" >> "$T/log"; }; drive() { echo "DRIVE $*" >> "$T/log"; }; '
                      'rec() { local n="$1"; shift; while [ "$1" != -- ]; do shift; done; shift; '
                      '  if "$@" > "$RECORD/$n.rec" 2>&1; then echo "STEP $n ok" >> "$T/log"; else echo "STEP $n FAIL" >> "$T/log"; FAILS=$((FAILS + 1)); fi; }; '
                      'export KR; export -f docker drv_host other; '
                      'rot_here() { local o="$1"; shift; ( "$@" ) > "$o" 2>&1; }; rot_die() { echo "DIE $*" >> "$T/log"; exit 3; }; '
                      'rot_partner_step_signing xaa xab first; echo "PUB $(cat "$WORK/xaa/keys/signing.pub")"')
            p = subprocess.run(["bash", "-c", script, "x", d, keyring], cwd=ROOT, capture_output=True, text=True)
            log = read_text(os.path.join(d, "log")) if os.path.exists(os.path.join(d, "log")) else ""
            lines = log.splitlines()
            what = f"signing partner step (keyring {keyring}):"
            dx = [l for l in lines if l.startswith("DRIVE_X xab ")]
            check(len(dx) == 1 and dx[0].startswith("DRIVE_X xab xaa goatbuilder 5 14 :: ")
                  and "--accept-partner-package PKG-on-drv-xaa" in dx[0] and "--partner-key NEWPUB" in dx[0]
                  and "--partner-ca-fingerprint fp-ca" in dx[0] and "--agreement-digest AG-on-drv-xab" in dx[0],
                  f"{what} the partner's phase 5 does not take our new key and package: {dx} {p.stderr[-300:]}")
            i5 = next((i for i, l in enumerate(lines) if l.startswith("DRIVE_X ")), -1)
            i11 = next((i for i, l in enumerate(lines) if l == "DRIVE xab xaa goatbuilder 11 13"), -1)
            ik = next((i for i, l in enumerate(lines) if l.startswith("STEP rot-partner-keyring-xaa ")), -1)
            check(0 <= i5 < i11 < ik, f"{what} the steps are not phase 5 to 14, then 11 to 13, then the keyring check: {lines}")
            check(f"STEP rot-partner-keyring-xaa {'ok' if ok else 'FAIL'}" in lines,
                  f"{what} partner-keyring does not {'pass' if ok else 'fail'}: {lines}")
            check(f"PUB {'NEWPUB' if ok else 'OLDPUB'}" in p.stdout,
                  f"{what} keys/signing.pub is not {'the new key after the keyring took it' if ok else 'kept while the keyring holds the old key'}: {p.stdout[-200:]}")
            # Our side carries on after the partner's step, as ca.sh's rot_ca_ours_on does: our
            # rotate stopped at phase 5's stop. Our phase 5 runs again with the values read aloud
            # on the call, the partner's (unchanged) verifying key and CA fingerprint: that is
            # what rewrites our keyring, our own line with our new key included
            # (federate/confirm/keys.rs write_keyring), so compose binds the key our package is
            # signed with. A plain run from 5 stops there again; one from 6 keeps our old key.
            ours = [l for l in lines if l.startswith("DRIVE_X xaa xab ") or l.startswith("DRIVE xaa xab ")]
            io = next((i for i, l in enumerate(lines) if l.startswith("DRIVE_X xaa xab goatbuilder 5 13 :: ")), -1)
            check(ik < io and len(ours) == 1 and "--partner-key THEIRPUB" in ours[0]
                  and "--partner-ca-fingerprint fp-ca" in ours[0] and "--accept-partner-package" not in ours[0],
                  f"{what} our side does not run phases 5 to 13 with the partner's key and CA fingerprint after the partner's step: {ours}")
            check("STEP rot-ours-on-signing-xaa ok" in lines,
                  f"{what} our side's phases 5 to 13 are not recorded as rot-ours-on-signing-xaa: {lines}")


def rotation_ca_placement_checks():
    """The driver host mounts $WORK/<side>/keys read-only at /etc/fed-e2e (lib/engine.sh
    start_host), so ca.sh writes each new CA file on this host under keys/ with its own name,
    and the mount shows it: no docker cp into the mount. The setup's ca.pem and ca-key.pem
    are never written: the drive's CA is its own pair, keys/ca-current.pem and
    keys/ca-current-key.pem (FE2E_CA_FILE, set by rot_setup_ca, made by gen_sovereign from
    the setup's CA, named as FED_CA_CERT/FED_CA_KEY by oc_env and in goatbuilder.yaml by
    units/nohand.sh), and only that pair follows the CA leg."""
    ca = os.path.join(ROOT, "units", "rotation-keys.d", "ca.sh")
    src = read_text(ca)
    bad = [l.strip() for l in src.splitlines() if re.search(r"docker cp\b.*:\$ROT_CA_DIR|docker cp\b.*:/etc/fed-e2e", l)]
    check(not bad, f"ca placement: ca.sh copies into the read-only /etc/fed-e2e mount: {bad}")
    with tempfile.TemporaryDirectory() as d:
        keys = os.path.join(d, "xaa", "keys")
        mint_ca(keys, "ca")
        subprocess.run(["openssl", "req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                        "-keyout", os.path.join(keys, "profile-key.pem"), "-out", os.path.join(keys, "profile.csr"),
                        "-subj", "/CN=operator-xaa"], capture_output=True, check=True)
        write_text(os.path.join(keys, "profile.ext"), "basicConstraints=CA:FALSE\n")
        for n in ("ca", "ca-key"):
            shutil.copy(os.path.join(keys, n + ".pem"), os.path.join(keys, n.replace("ca", "ca-current", 1) + ".pem"))
        before = {n: open(os.path.join(keys, n), "rb").read() for n in ("ca.pem", "ca-key.pem")}
        # docker refuses a copy into the mount, as a read-only bind mount does.
        script = ('set -u; WORK="$1"; RECORD="$1"; A=xaa; B=xab; FE2E_CA_FILE=ca-current; '
                  'die() { echo "DIE $*"; exit 3; }; rot_die() { die "$@"; }; '
                  'other() { [ "$1" = xaa ] && echo xab || echo xaa; }; drv_host() { echo "h-$1"; }; ctx_of() { echo default; }; '
                  'host_exec() { echo "host_exec $*"; }; rec() { echo "rec $1"; }; '
                  'docker() { if [ "$1" = cp ]; then case "$*" in *:/etc/fed-e2e*) echo "Error response from daemon: mounted volume is marked read-only"; return 1 ;; esac; fi; echo "docker $*"; }; '
                  'eval "$(sed -n \'/^rot_ca_fp()/,/^}/p\' units/rotation.sh)"; '
                  '. units/rotation-keys.d/ca.sh; '
                  'rot_ca_mint xaa ca-next && rot_ca_key_to xaa ca-next && rot_ca_as_goatbuilder_reads xaa ca-next step-x ca && echo PLACED')
        p = subprocess.run(["bash", "-c", script, "x", d], cwd=ROOT, capture_output=True, text=True)
        out = (p.stdout + p.stderr).strip()
        check(p.returncode == 0 and "PLACED" in out, f"ca placement: the CA leg's placement fails on a read-only mount: {p.returncode} {out[-400:]}")
        after = {n: open(os.path.join(keys, n), "rb").read() for n in ("ca.pem", "ca-key.pem")}
        check(after == before, "ca placement: the setup's ca.pem or ca-key.pem changed")
        def same(a, b):
            pa, pb = os.path.join(keys, a), os.path.join(keys, b)
            return os.path.exists(pa) and os.path.exists(pb) and open(pa, "rb").read() == open(pb, "rb").read()
        check(same("ca-current.pem", "ca-next.pem") and same("ca-current-key.pem", "ca-next-key.pem"),
              "ca placement: the drive's pair keys/ca-current*.pem does not follow the CA leg to ca-next")
        check("/etc/fed-e2e/profile-ca-next.pem" in out and "/etc/fed-e2e/ca-roots-ca-next.pem" in out,
              f"ca placement: the profile and roots are not installed from the mount's own files: {out[-400:]}")
    eng = read_text(os.path.join(ROOT, "lib", "engine.sh"))
    gen = re.search(r"^gen_sovereign\(\) \{.*?^\}$", eng, re.S | re.M)
    check(gen is not None and "FE2E_CA_FILE" in gen.group(0), "ca placement: gen_sovereign does not make the drive's CA pair")
    one = read_text(os.path.join(ROOT, "units", "onecmd.sh"))
    check('FED_CA_CERT=/etc/fed-e2e/${FE2E_CA_FILE:-ca}.pem' in one and 'FED_CA_KEY=/etc/fed-e2e/${FE2E_CA_FILE:-ca}-key.pem' in one,
          "ca placement: oc_env does not name the drive's CA pair")
    nh = read_text(os.path.join(ROOT, "units", "nohand.sh"))
    check("FE2E_CA_FILE" in nh and '"ca_cert": f"/etc/fed-e2e/{ca}.pem"' in nh,
          "ca placement: goatbuilder.yaml's secrets.federation does not name the drive's CA pair")
    p = subprocess.run(["bash", "-c", 'A=xaa; B=xab; . units/rotation-keys.d/ca.sh; rot_setup_ca; echo "$FE2E_CA_FILE"'],
                       cwd=ROOT, capture_output=True, text=True)
    check(p.stdout.strip() == "ca-current", f"ca placement: rot_setup_ca does not name the drive's CA pair: {p.stdout!r} {p.stderr.strip()[-200:]}")


def role_core_commits_ca_root_checks():
    """With FE2E_CORE=role, lib/engine.sh's start_core_role puts the CA root where the
    goat-zenoh role reads it, ops/enrollment/ca/<site>/root-cert.pem, which a deployment
    commits (.gitignore keeps it). It reaches the controller's checkout through its trunk
    (core_declare: commit in the clone, push to origin, fast-forward the driver), so the
    checkout stays clean and a two-driver phase 1 can pin the edge driver to its commit
    (GB-266)."""
    eng = read_text(os.path.join(ROOT, "lib", "engine.sh"))
    m = re.search(r"^start_core_role\(\) \{.*?^\}$", eng, re.S | re.M)
    body = m.group(0) if m else ""
    check(m is not None, "engine.sh defines no start_core_role()")
    check('core_declare "$s" "ops/enrollment/ca/$s/root-cert.pem"' in body,
          "engine.sh: start_core_role does not declare the CA root through the trunk (core_declare)")
    check("/opt/goat/ops/enrollment" not in body,
          "engine.sh: start_core_role writes the CA root into the controller's checkout uncommitted (GB-266)")


prepare_only_runs_no_docker_checks()
backout_edge_check()
srctree_checks()
srcclone_checks()
verdict_checks()
fwdeclared_checks()
hostfw_checks()
launcher_key_mode_checks()
accept_far_ca_checks()
accept_runs_a_given_command_checks()
launcher_far_ca_checks()
handoff_checks()
samples_checks()
burst_checks()
drive_rotate_checks()
rotation_confirmed_checks()
gbrelease_checks()
joinsite_checks()
twodriver_phase_14_checks()
joinsite_lab_checks()
refused_marks_checks()
rotation_key_steps_checks()
refused_changed_nothing_checks()
rotate_refusal_checks()
rotation_leaves_leg_checks()
flow_reader_checks()
live_images_checks()
live_reset_and_docker_ce_checks()
live_clone_gc_checks()
live_collect_step_logs_checks()
twodriver_end_state_checks()
rest_relay_checks()
acceptance_level_checks()
old_retired_leaves_checks()
rotation_carrier_by_goatbuilder_checks()
samples_loss_decided_checks()
rotation_goatbuilder_route_checks()
rotation_windows_checks()
rotation_route_in_child_shells_checks()
role_core_commits_ca_root_checks()
rotation_ca_checks()
rotation_ca_leg_follows_the_phase_5_stop_checks()
driver_pull_meets_staged_copy_checks()
distrust_recovery_moves_site_ca_checks()
ca_gap_both_sides_move_together_checks()
ca_admissions_owe_core_restart_checks()
probe_leaves_from_agreed_issuer_checks()
rotation_cores_admitted_before_flows_checks()
readmit_core_may_be_unchanged_checks()
rotation_ca_placement_checks()
rotation_partner_fps_checks()
rotation_kept_reads_every_key_checks()
rotation_signing_checks()


def lab_lock_host_wide_checks():
    """Lab names (fe2e-l<N>-*) and the 10.<230+N> networks are host-wide in docker, so the lab
    locks are too: two runs with their own FE2E_HOME on one host take different labs. The locks
    live in FE2E_LABS, by default a directory under /var/tmp, never under FE2E_HOME."""
    env = os.path.join(ROOT, "env")
    src = read_text(env)
    check(re.search(r'^FE2E_LABS="\$\{FE2E_LABS:-/var/tmp/[^}]+\}"', src, re.M) is not None,
          "lab lock: env does not default FE2E_LABS to a host-wide directory under /var/tmp")
    check("$FE2E_HOME/labs" not in src, "lab lock: env still keeps lab locks under FE2E_HOME")
    with tempfile.TemporaryDirectory() as d:
        script = ('set -u; MAX_LAB=3; docker() { :; }; '
                  'eval "$(sed -n \'/^stale()/,/^lab_env()/p\' env | sed \'$d\')"; '
                  'export FE2E_LABS="$1/labs"; '
                  'sleep 300 & p=$!; FE2E_HOME="$1/a"; a="$(lab_take "$p")"; '
                  'export FE2E_HOME="$1/b"; b="$(timeout 20 bash -c "$(declare -f stale lab_take lab_clean docker); MAX_LAB=3; lab_take $$")"; '
                  'kill "$p"; echo "TOOK $a $b"')
        p = subprocess.run(["bash", "-c", script, "x", d], cwd=ROOT, capture_output=True, text=True)
        check("TOOK 1 2" in p.stdout,
              f"lab lock: two runs with their own FE2E_HOME on one host do not take different labs: {p.stdout.strip()!r} {p.stderr.strip()[-300:]}")
    # The directory is shared by every user of the host, so a lab held by another user's live
    # process (here pid 1, which this user cannot signal) is not stale: it is neither cleaned
    # nor taken.
    with tempfile.TemporaryDirectory() as d:
        script = ('set -u; MAX_LAB=3; T="$1"; docker() { echo "DOCKER $*" >> "$T/log"; }; '
                  'eval "$(sed -n \'/^stale()/,/^lab_env()/p\' env | sed \'$d\')"; '
                  'export FE2E_LABS="$1/labs" FE2E_HOME="$1/a"; mkdir -p "$FE2E_LABS/l1"; echo 1 > "$FE2E_LABS/l1/pid"; '
                  'echo "TOOK $(lab_take $$) $(cat "$FE2E_LABS/l1/pid")"')
        p = subprocess.run(["bash", "-c", script, "x", d], cwd=ROOT, capture_output=True, text=True)
        log = read_text(os.path.join(d, "log")) if os.path.exists(os.path.join(d, "log")) else ""
        check("TOOK 2 1" in p.stdout and "fe2e-l1" not in log,
              f"lab lock: a lab held by another user's live process is taken or cleaned: {p.stdout.strip()!r} {log!r} {p.stderr.strip()[-300:]}")


lab_lock_host_wide_checks()
for f in FAIL:
    print(f"FAIL {f}")
print("ok: federation e2e harness checks" if not FAIL else f"{len(FAIL)} harness check(s) failed")
sys.exit(1 if FAIL else 0)
