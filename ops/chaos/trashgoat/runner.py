#!/usr/bin/env python3
"""Headless trashgoat scenario runner for the nightly chaos run (ADR 1322 decision 3).

Plays the portal's part for trashgoat, goat's own chaos publisher (goatstuff
ops/goat-trashgoat): for each scenario file it publishes the spec on
ops/trashgoat/control/<spec-id>/v1, activates it, waits for its cadence, pauses
and cleanses it, and checks the fabric against the scenario's invariants. The
fabric is the one fabric.sh starts; the runner reaches the router on a tcp
endpoint and the containers through docker.

A scenario is scenarios/<name>.json:
  {"description": "...",
   "payload_spec": {...}, "cadence_spec": {...},   (trashgoat's spec shapes)
   "checks": ["no_silent_drop", "no_starvation", "storage_bounded", "fabric_up"],
   "slow_subscriber_s": 1.0,                         (optional)
   "key_suffix": "/a?b"}                             (optional)
With slow_subscriber_s, a subscriber on the scenario's keys, on its own
session, takes that many seconds over each sample while the scenario runs:
the canary shows whether it slows anyone else.
Its topic pattern is trashgoat/<name>/v1/{seq}, then key_suffix if given (a
malformed key); its cadence fixes how many keys trashgoat publishes, so the
runner knows each key, and for 'bytes' its size ('json_shape' sizes are not
known in advance, so those keys are checked for presence).

Writes, into --out: results.tsv (scenario, PASS/FAIL, first failure),
fails.tsv (scenario, every failure as "<check>: <detail>"), measures.tsv
(scenario, measure, value) and summary.md. Exits 1 when any failure is not
listed in scenarios/known.tsv (scenario, check, why), or when a scenario could
not run; 0 otherwise.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time

CHECKS = ("no_silent_drop", "no_starvation", "storage_bounded", "fabric_up", "audit_sees_every_publish")
CANARY_KEY = "chaos/canary/v1"
CANARY_HZ = 10
CANARY_BOUND_S = 1.0
STORAGE_SLACK = 1024 * 1024
STORAGE_PER_KEY = 4096
CADENCE_GRACE_S = 120.0
FIRST_SPEC_ID = 9000


class ScenarioError(ValueError):
    """A scenario file this runner cannot run."""


def load_scenario(path):
    name = os.path.splitext(os.path.basename(path))[0]
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
        raise ScenarioError(f"{path}: the name must be lowercase kebab-case, it is the trashgoat slug")
    with open(path, encoding="utf-8") as f:
        sc = json.load(f)
    for k in ("description", "payload_spec", "cadence_spec", "checks"):
        if k not in sc:
            raise ScenarioError(f"{path}: no {k}")
    bad = [c for c in sc["checks"] if c not in CHECKS]
    if bad or not sc["checks"]:
        raise ScenarioError(f"{path}: checks must be a non-empty list of {', '.join(CHECKS)}; not {bad}")
    slow = sc.get("slow_subscriber_s")
    if slow is not None and (not isinstance(slow, (int, float)) or isinstance(slow, bool) or not 0 < slow <= 10):
        raise ScenarioError(f"{path}: slow_subscriber_s must be a number of seconds above 0, at most 10")
    suffix = sc.get("key_suffix", "")
    if not isinstance(suffix, str) or (suffix and not suffix.startswith("/")):
        raise ScenarioError(f"{path}: key_suffix must be a string that starts with /")
    sc["name"] = name
    sc["topic_pattern"] = f"trashgoat/{name}/v1/{{seq}}{suffix}"
    sc["keys"] = expected_keys(name, sc["payload_spec"], sc["cadence_spec"], suffix)
    return sc


def expected_keys(name, payload_spec, cadence_spec, suffix=""):
    """[(key, size)] trashgoat publishes for this spec: {seq} counts from 0; size None when not known."""
    kind = payload_spec.get("kind")
    if kind == "bytes":
        size = payload_spec.get("size_bytes")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise ScenarioError(f"{name}: size_bytes must be a whole number")
    elif kind == "json_shape":
        if "template" not in payload_spec:
            raise ScenarioError(f"{name}: json_shape needs a template")
        size = None
    else:
        raise ScenarioError(f"{name}: payload kind {kind!r}: this runner checks 'bytes' and 'json_shape'")
    ck = cadence_spec.get("kind")
    if ck == "oneshot":
        count = 1
    elif ck == "burst":
        count = cadence_spec.get("count")
        if not isinstance(count, int) or count < 1:
            raise ScenarioError(f"{name}: a burst needs a count of at least 1")
    else:
        raise ScenarioError(f"{name}: cadence {ck!r}: a scenario needs a fixed count (oneshot or burst)")
    return [(f"trashgoat/{name}/v1/{seq}{suffix}", size) for seq in range(count)]


def cadence_seconds(cadence_spec):
    if cadence_spec.get("kind") == "burst":
        return cadence_spec["count"] * cadence_spec.get("spacing_ms", 0) / 1000.0
    return 0.0


def control_message(spec_id, sc, command):
    spec = {
        "id": spec_id,
        "slug": sc["name"],
        "description": sc["description"],
        "topic_pattern": sc.get("topic_pattern", f"trashgoat/{sc['name']}/v1/{{seq}}"),
        "payload_spec": sc["payload_spec"],
        "cadence_spec": sc["cadence_spec"],
        "state": "active" if command in ("activate", "cleanse") else "paused",
    }
    return {"spec_id": spec_id, "spec": spec, "command": command,
            "issued_by": "chaos-nightly", "issued_at": int(time.time())}


ANSI = re.compile(r"\x1b\[[0-9;]*m")


def cadence_exhausted(log_text, spec_id):
    """True when trashgoat logged that the spec's cadence is done ('cadence exhausted')."""
    for line in ANSI.sub("", log_text).splitlines():
        if "cadence exhausted" in line and re.search(rf"\bspec_id={spec_id}\b", line):
            return True
    return False


def failed_publish_keys(log_text, name):
    """Keys trashgoat logged as 'publish failed' for this scenario."""
    out = set()
    prefix = f"trashgoat/{name}/"
    for line in ANSI.sub("", log_text).splitlines():
        if "publish failed" not in line:
            continue
        m = re.search(r'key="?([^"\s]+)"?', line)
        if m and m.group(1).startswith(prefix):
            out.add(m.group(1))
    return out


# ---- checks: each returns a list of failure details (empty = pass) and its measures


def check_no_silent_drop(keys, stored, reported):
    """keys [(key, size)]; stored {key: size returned by get}; reported {keys trashgoat logged as failed}."""
    fails, dropped, short = [], [], []
    for key, size in keys:
        if key in reported:
            continue
        if key not in stored:
            dropped.append(key)
        elif size is not None and stored[key] != size:
            short.append(f"{key} ({stored[key]} of {size} bytes)")
    if dropped:
        fails.append(f"{len(dropped)} of {len(keys)} keys neither stored nor reported, first {dropped[0]}")
    if short:
        fails.append(f"{len(short)} keys stored at the wrong size, first {short[0]}")
    measures = {"keys": len(keys), "stored": sum(1 for k, s in keys if k in stored and (s is None or stored[k] == s)),
                "reported_failed": len(reported), "silently_dropped": len(dropped)}
    return fails, measures


def check_no_starvation(sent, received, bound_s=CANARY_BOUND_S):
    """sent {seq: publish time}; received {seq: arrival time}, for the scenario's window."""
    missed = sorted(s for s in sent if s not in received)
    delays = [received[s] - sent[s] for s in sent if s in received]
    worst = max(delays) if delays else 0.0
    fails = []
    if not sent:
        fails.append("no canary sample was published in the window")
    if missed:
        fails.append(f"{len(missed)} of {len(sent)} canary samples missed, first seq {missed[0]}")
    late = [d for d in delays if d > bound_s]
    if late:
        fails.append(f"{len(late)} canary samples later than {bound_s:.0f} s, worst {worst:.2f} s")
    return fails, {"canary_sent": len(sent), "canary_missed": len(missed), "canary_worst_s": round(worst, 3)}


def check_storage_bounded(before, after, published_bytes, keys, leftover):
    """Sizes in bytes of the storage directory; keys published; leftover: keys get still returns after the cleanse.

    The bound is the bytes published, plus STORAGE_PER_KEY for each key (RocksDB's own
    record per key), plus STORAGE_SLACK; RocksDB keeps deleted values until it compacts."""
    fails = []
    growth = after - before
    bound = published_bytes + STORAGE_PER_KEY * keys + STORAGE_SLACK
    if leftover:
        fails.append(f"{len(leftover)} keys still returned after the cleanse, first {sorted(leftover)[0]}")
    if growth > bound:
        fails.append(f"storage grew {growth} bytes, more than the {published_bytes} published plus "
                     f"4 KiB for each of {keys} keys plus 1 MiB")
    return fails, {"storage_growth_bytes": growth, "published_bytes": published_bytes, "left_after_cleanse": len(leftover)}


def audit_records(audit_dir, name):
    """{key: [payload_len, ...]} of the audit subscriber's put records under trashgoat/<name>/."""
    out = {}
    prefix = f"trashgoat/{name}/"
    for f in sorted(os.listdir(audit_dir)) if os.path.isdir(audit_dir) else []:
        if not (f.startswith("audit-") and f.endswith(".ndjson")):
            continue
        with open(os.path.join(audit_dir, f), encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                key = rec.get("key_expr", "")
                if key.startswith(prefix) and str(rec.get("sample_kind", "")).lower() == "put":
                    out.setdefault(key, []).append(rec.get("payload_len"))
    return out


def check_audit_sees_every_publish(keys, reported, records):
    """keys [(key, size)]; reported {keys trashgoat logged as failed}; records {key: [payload_len]}."""
    published = [(k, s) for k, s in keys if k not in reported]
    missing = [k for k, _ in published if k not in records]
    wrong = [f"{k} ({records[k][0]} of {s} bytes)" for k, s in published
             if k in records and s is not None and records[k][0] != s]
    fails = []
    if missing:
        fails.append(f"{len(missing)} of {len(published)} published keys have no audit record, first {missing[0]}")
    if wrong:
        fails.append(f"{len(wrong)} audit records give the wrong size, first {wrong[0]}")
    return fails, {"audit_records": sum(len(v) for v in records.values()), "audit_missing": len(missing)}


def check_fabric_up(running, canary_after):
    """running {container: bool}; canary_after: a canary published after the scenario arrived."""
    fails = [f"{c} is not running" for c, up in sorted(running.items()) if not up]
    if not canary_after:
        fails.append("a canary sample published after the scenario did not arrive")
    return fails, {}


# ---- fabric access


def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=False)


def storage_bytes(router):
    r = docker("exec", router, "du", "-sb", "/var/zenoh")
    if r.returncode != 0:
        raise RuntimeError(f"du in {router}: {r.stderr.strip()}")
    return int(r.stdout.split()[0])


def running(container):
    r = docker("inspect", "-f", "{{.State.Running}}", container)
    return r.returncode == 0 and r.stdout.strip() == "true"


class Canary:
    """A publisher at CANARY_HZ on CANARY_KEY and a subscriber, each its own session."""

    def __init__(self, zenoh, endpoint):
        self.zenoh = zenoh
        self.pub_s = open_session(zenoh, endpoint)
        self.sub_s = open_session(zenoh, endpoint)
        self.sent, self.received = {}, {}
        self.lock = threading.Lock()
        self.seq = 0
        self.stop = threading.Event()
        self.sub = self.sub_s.declare_subscriber(CANARY_KEY, self._on)
        self.pub = self.pub_s.declare_publisher(CANARY_KEY)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _on(self, sample):
        now = time.time()
        try:
            seq = json.loads(sample.payload.to_bytes())["seq"]
        except (ValueError, KeyError):
            return
        with self.lock:
            self.received.setdefault(seq, now)

    def _run(self):
        while not self.stop.is_set():
            with self.lock:
                seq = self.seq
                self.seq += 1
                self.sent[seq] = time.time()
            self.pub.put(json.dumps({"seq": seq}).encode())
            self.stop.wait(1.0 / CANARY_HZ)

    def mark(self):
        with self.lock:
            return self.seq

    def window(self, start, end):
        with self.lock:
            sent = {s: t for s, t in self.sent.items() if start <= s < end}
            recv = {s: t for s, t in self.received.items() if start <= s < end}
        return sent, recv

    def close(self):
        self.stop.set()
        self.thread.join(timeout=2)
        self.pub_s.close()
        self.sub_s.close()


def open_session(zenoh, endpoint):
    conf = zenoh.Config()
    conf.insert_json5("mode", '"client"')
    conf.insert_json5("connect/endpoints", json.dumps([endpoint]))
    return zenoh.open(conf)


def get_sizes(session, selector, timeout=30.0):
    out = {}
    for reply in session.get(selector, timeout=timeout):
        if reply.ok is not None:
            out[str(reply.ok.key_expr)] = len(reply.ok.payload.to_bytes())
    return out


class SlowSubscriber:
    """A subscriber on its own session that takes `seconds` over each sample, until closed."""

    def __init__(self, zenoh, endpoint, key, seconds):
        self.session = open_session(zenoh, endpoint)
        self.seconds = seconds
        self.done = threading.Event()
        self.count = 0
        self.sub = self.session.declare_subscriber(key, self._on)

    def _on(self, _sample):
        if self.done.is_set():
            return
        self.count += 1
        self.done.wait(self.seconds)

    def close(self):
        self.done.set()
        self.session.close()


def run_scenario(zenoh, session, canary, sc, spec_id, args):
    name = sc["name"]
    control = f"ops/trashgoat/control/{spec_id}/v1"
    before = storage_bytes(args.router)
    slow = None
    if sc.get("slow_subscriber_s"):
        slow = SlowSubscriber(zenoh, args.endpoint, f"trashgoat/{name}/**", sc["slow_subscriber_s"])
    start = canary.mark()
    session.put(control, json.dumps(control_message(spec_id, sc, "activate")))
    # trashgoat publishes below its nominal rate under load, so the cadence is
    # done when trashgoat says so, not when its nominal time has passed.
    deadline = time.time() + cadence_seconds(sc["cadence_spec"]) + CADENCE_GRACE_S
    while not cadence_exhausted(docker("logs", args.trashgoat).stdout + docker("logs", args.trashgoat).stderr, spec_id):
        if time.time() > deadline:
            raise RuntimeError(f"trashgoat did not finish the cadence within its time plus {CADENCE_GRACE_S:.0f} s")
        time.sleep(1)
    time.sleep(args.settle)
    session.put(control, json.dumps(control_message(spec_id, sc, "pause")))
    time.sleep(1)
    end = canary.mark()
    slow_count = None
    if slow is not None:
        slow_count = slow.count
        slow.close()
    stored = get_sizes(session, f"trashgoat/{name}/**")
    session.put(control, json.dumps(control_message(spec_id, sc, "cleanse")))
    time.sleep(args.settle)
    leftover = set(get_sizes(session, f"trashgoat/{name}/**"))
    after = storage_bytes(args.router)
    reported = failed_publish_keys(docker("logs", args.trashgoat).stdout + docker("logs", args.trashgoat).stderr, name)
    after_mark = canary.mark()
    time.sleep(1.0)
    _, recv_after = canary.window(after_mark, after_mark + CANARY_HZ)

    fails, measures = [], {}
    for check in sc["checks"]:
        if check == "no_silent_drop":
            f, m = check_no_silent_drop(sc["keys"], stored, reported)
        elif check == "no_starvation":
            f, m = check_no_starvation(*canary.window(start, end))
        elif check == "storage_bounded":
            published = sum(stored.get(k, 0) if s is None else s for k, s in sc["keys"])
            f, m = check_storage_bounded(before, after, published, len(sc["keys"]), leftover)
        elif check == "audit_sees_every_publish":
            f, m = check_audit_sees_every_publish(sc["keys"], reported, audit_records(args.audit_dir, name))
        else:
            up = {c: running(c) for c in (args.router, args.trashgoat, args.audit)}
            f, m = check_fabric_up(up, bool(recv_after))
        fails += [f"{check}: {d}" for d in f]
        measures.update(m)
    if slow_count is not None:
        measures["slow_subscriber_received"] = slow_count
    return fails, measures


def load_known(path):
    known = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip() and not line.startswith("#"):
                    parts = line.rstrip("\n").split("\t")
                    if len(parts) != 3:
                        raise ScenarioError(f"{path}: a line is scenario<TAB>check<TAB>why: {line!r}")
                    known.add((parts[0], parts[1]))
    return known


def verdict(results, known):
    """results [(name, fails)]; a run passes when every failure's check is known for its scenario."""
    new = []
    for name, fails in results:
        for f in fails:
            if (name, f.split(":", 1)[0]) not in known:
                new.append(f"{name}: {f}")
    return new


def write_outputs(out, rows, known, errors):
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "results.tsv"), "w", encoding="utf-8") as r, \
         open(os.path.join(out, "fails.tsv"), "w", encoding="utf-8") as fl, \
         open(os.path.join(out, "measures.tsv"), "w", encoding="utf-8") as ms:
        for name, fails, measures in rows:
            r.write(f"{name}\t{'FAIL' if fails else 'PASS'}\t{fails[0] if fails else ''}\n")
            for f in fails:
                fl.write(f"{name}\t{f}\n")
            for k, v in measures.items():
                ms.write(f"{name}\t{k}\t{v}\n")
    new = verdict([(n, f) for n, f, _ in rows], known) + errors
    lines = ["### trashgoat fabric scenarios (ADR 1322 axis 2)", "",
             f"{sum(1 for _, f, _ in rows if not f)} passed, {sum(1 for _, f, _ in rows if f)} failed, "
             f"{len(errors)} could not run.", "",
             "| Scenario | Result | Known | Measures | First failure |", "|---|---|---|---|---|"]
    for name, fails, measures in rows:
        is_known = fails and all((name, f.split(':', 1)[0]) in known for f in fails)
        m = ", ".join(f"{k} {v}" for k, v in measures.items())
        first = (fails[0] if fails else "").replace("|", "\\|")
        lines.append(f"| {name} | {'FAIL' if fails else 'PASS'} | {'known' if is_known else ''} | {m} | {first} |")
    if new:
        lines += ["", "Not known: " + "; ".join(x.replace("|", "\\|") for x in new)]
    passed = {n for n, f, _ in rows if not f}
    stale = sorted(f"{n} ({c})" for n, c in known if n in passed)
    if stale:
        lines += ["", "Listed as known but passed (remove their scenarios/known.tsv lines): " + ", ".join(stale)]
    with open(os.path.join(out, "summary.md"), "w", encoding="utf-8") as s:
        s.write("\n".join(lines) + "\n")
    return new


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--scenarios", default=os.path.join(here, "scenarios"))
    ap.add_argument("--endpoint", default="tcp/127.0.0.1:27447")
    ap.add_argument("--router", default="chaos-fabric-router")
    ap.add_argument("--trashgoat", default="chaos-fabric-trashgoat")
    ap.add_argument("--audit", default="chaos-fabric-audit", help="the audit subscriber's container")
    ap.add_argument("--audit-dir", default="", help="the host directory the audit subscriber writes NDJSON into")
    ap.add_argument("--settle", type=float, default=5.0, help="seconds to wait after a cadence and a cleanse")
    ap.add_argument("--out", required=True)
    ap.add_argument("--check-only", action="store_true", help="load every scenario and the known list; run nothing")
    args = ap.parse_args(argv)

    files = sorted(f for f in os.listdir(args.scenarios) if f.endswith(".json"))
    scenarios = [load_scenario(os.path.join(args.scenarios, f)) for f in files]
    known = load_known(os.path.join(args.scenarios, "known.tsv"))
    names = {sc["name"] for sc in scenarios}
    stale = sorted(n for n, _ in known if n not in names)
    if stale:
        raise ScenarioError(f"known.tsv names scenarios that do not exist: {', '.join(stale)}")
    if not args.check_only and any("audit_sees_every_publish" in sc["checks"] for sc in scenarios) and not args.audit_dir:
        raise ScenarioError("a scenario checks audit_sees_every_publish: give --audit-dir")
    if args.check_only:
        print(f"{len(scenarios)} scenarios, {len(known)} known failures: ok")
        return 0

    import zenoh  # pylint: disable=import-outside-toplevel
    session = open_session(zenoh, args.endpoint)
    canary = Canary(zenoh, args.endpoint)
    time.sleep(2)
    rows, errors = [], []
    try:
        for i, sc in enumerate(scenarios):
            print(f"== {sc['name']}", flush=True)
            try:
                fails, measures = run_scenario(zenoh, session, canary, sc, FIRST_SPEC_ID + i, args)
            except Exception as e:  # a scenario that cannot run is reported and fails the run
                errors.append(f"{sc['name']}: could not run: {e}")
                print(f"   could not run: {e}", flush=True)
                continue
            for f in fails:
                print(f"   FAIL {f}", flush=True)
            print("   " + ", ".join(f"{k} {v}" for k, v in measures.items()), flush=True)
            rows.append((sc["name"], fails, measures))
    finally:
        canary.close()
        session.close()
    new = write_outputs(args.out, rows, known, errors)
    return 1 if new else 0


if __name__ == "__main__":
    sys.exit(main())
