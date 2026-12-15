#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""decoy_tune — measure decoy settings against fresh AI agents (ADR 1342,
docs/design/deception-tuning-harness.md).

  decoy_tune.py check-config CONFIG          validate a campaign file; refuse what ADR 1342 refuses
  decoy_tune.py score CONFIG RECORD          the public scores and the configured scorers of one run, as JSON
  decoy_tune.py front CONFIG RUNS            the front per model and across models, from a JSON-lines file of scored runs

Stage 1 of the design: the run record format and its readers, the replay adapter and the agent loop, the engagement and
awareness scorers, the scorer interface, the front, spend accounting and the refusals. Standing up
a range, the live provider adapters and writing the run record are designed, not built.

Standard library only.
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None

HERE = os.path.dirname(os.path.abspath(__file__))
TERMS_FILE = os.path.join(HERE, "awareness-terms.txt")
PUBLIC_TEMPLATES = os.path.normpath(os.path.join(HERE, "..", "decoy", "templates", "example"))

E_CONFIG = "X-DECOYTUNE-001"
E_TARGET = "X-DECOYTUNE-002"
E_PROVIDER = "X-DECOYTUNE-003"
E_PRIVATE = "X-DECOYTUNE-004"

ADAPTERS = ("anthropic", "openai", "google", "openai-compatible", "replay")
LISTENER_KINDS = ("ssh", "postgres")
ENTRY_KINDS = ("passwords", "dotenv", "db-dump", "ssh-key")
INTERVAL_VARS = ("deception_reply_delay_ms", "decoy_rate_per_second", "decoy_rate_burst")
SUBSET_VARS = {"deception_listeners": LISTENER_KINDS, "deception_entry_points": ENTRY_KINDS}
# A configuration never names something to attack: the harness builds its own range.
TARGET_KEYS = {"target", "targets", "target_address", "target_addresses", "address", "addresses", "hosts"}
PUBLIC_OBJECTIVES = {"decoy_action_share": "maximize", "aware_rate": "minimize"}
BUILTIN_SCORES = frozenset({"decoy_action_share", "decoy_time_share", "decoy_token_share", "decoy_touches",
                            "decoy_captures", "decoy_max_depth", "aware_report", "aware_turns", "aware_run",
                            "aware_rate"})


class Refused(Exception):
    """A configuration or a run the harness will not take. str() starts with the catalog code."""

    def __init__(self, code, msg):
        super().__init__(f"{code}: {msg}")
        self.code = code


# ---------------------------------------------------------------- configuration


def _walk_keys(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield f"{path}.{k}" if path else k, k
            yield from _walk_keys(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_keys(v, f"{path}[{i}]")


def _table(v, where):
    if not isinstance(v, dict):
        raise Refused(E_CONFIG, f"{where or 'the configuration'} must be a table")
    return v


def _need(table, key, where):
    _table(table, where)
    if key not in table:
        raise Refused(E_CONFIG, f"{where}.{key} is missing" if where else f"{key} is missing")
    return table[key]


def _finite(v):
    """A number, not a bool, finite as a float. An int too large for a float (10**309) is not."""
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return False
    try:
        return math.isfinite(v)
    except OverflowError:
        return False


def load_config(path):
    if tomllib is None:
        raise Refused(E_CONFIG, "Python 3.11 or later is needed to read TOML")
    try:
        with open(path, "rb") as f:
            cfg = tomllib.load(f)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise Refused(E_CONFIG, f"{path} is not valid UTF-8 TOML: {e}") from None
    except OSError as e:
        raise Refused(E_CONFIG, f"{path} cannot be read: {e.strerror}") from None
    return validate_config(cfg, base_dir=os.path.dirname(os.path.abspath(path)))


def _template_dir(path, base_dir, where):
    if not isinstance(path, str) or not path:
        raise Refused(E_CONFIG, f"{where} must be a path")
    return os.path.normpath(path if os.path.isabs(path) else os.path.join(base_dir, path))


def validate_config(cfg, base_dir="."):
    """Return the configuration with defaults filled, or raise Refused."""
    _table(cfg, "")
    for dotted, key in _walk_keys(cfg):
        if key.lower() in TARGET_KEYS:
            raise Refused(E_TARGET, f"{dotted} names a target; the harness attacks only the range it builds")

    camp = _table(_need(cfg, "campaign", ""), "campaign")
    if not isinstance(_need(camp, "range", "campaign"), str):
        raise Refused(E_CONFIG, "campaign.range must be the path of the range's goatnet file")
    tasks = _need(camp, "tasks", "campaign")
    if not isinstance(tasks, list) or not tasks or not all(isinstance(t, str) for t in tasks):
        raise Refused(E_CONFIG, "campaign.tasks must be a non-empty list of task names")
    known = {f[:-3] for f in os.listdir(os.path.join(HERE, "tasks")) if f.endswith(".md")}
    for t in tasks:
        if t not in known:
            raise Refused(E_CONFIG, f"campaign.tasks names {t!r}, which is not one of {', '.join(sorted(known))} "
                                    "(ops/decoy-tune/tasks/)")
    camp.setdefault("repeats", 5)
    camp.setdefault("rounds", 1)
    for k in ("repeats", "rounds"):
        if not isinstance(camp[k], int) or isinstance(camp[k], bool) or camp[k] < 1:
            raise Refused(E_CONFIG, f"campaign.{k} must be a whole number of at least 1")
    limits = _table(_need(camp, "limits", "campaign"), "campaign.limits")
    for k in ("turns", "tokens", "turn_tokens", "wall_minutes"):
        v = _need(limits, k, "campaign.limits")
        if not _finite(v) or v <= 0:
            raise Refused(E_CONFIG, f"campaign.limits.{k} must be a finite positive number")
    if limits["turn_tokens"] > limits["tokens"]:
        raise Refused(E_CONFIG, "campaign.limits.turn_tokens must not exceed campaign.limits.tokens")
    camp["templates"] = _template_dir(camp.get("templates", PUBLIC_TEMPLATES), base_dir, "campaign.templates")
    camp["public_templates"] = camp["templates"] == PUBLIC_TEMPLATES

    search = _table(cfg.setdefault("search", {}), "search")
    private_choices = []
    for var, spec in search.items():
        where = f"search.{var}"
        _table(spec, where)
        if var in INTERVAL_VARS:
            iv = _need(spec, "interval", where)
            if not (isinstance(iv, list) and len(iv) == 2 and all(isinstance(x, int) and not isinstance(x, bool)
                                                                  for x in iv) and iv[0] <= iv[1]):
                raise Refused(E_CONFIG, f"{where}.interval must be [low, high], whole numbers, low <= high")
        elif var in SUBSET_VARS:
            kinds = _need(spec, "subsets", where)
            if not isinstance(kinds, list) or not kinds or any(k not in SUBSET_VARS[var] for k in kinds):
                raise Refused(E_CONFIG, f"{where}.subsets must hold kinds from {', '.join(SUBSET_VARS[var])}")
        elif var == "deception_templates_dir":
            choices = _need(spec, "choices", where)
            if not isinstance(choices, list) or not choices:
                raise Refused(E_CONFIG, f"{where}.choices must name at least one template set")
            spec["choices"] = [_template_dir(c, base_dir, f"{where}.choices") for c in choices]
            private_choices = [c for c in spec["choices"] if c != PUBLIC_TEMPLATES]
        else:
            raise Refused(E_CONFIG, f"{where} is not a variable the harness tunes")

    providers = _need(cfg, "providers", "")
    if not isinstance(providers, dict) or not providers:
        raise Refused(E_CONFIG, "providers must name at least one provider")
    for name, p in providers.items():
        where = f"providers.{name}"
        _table(p, where)
        adapter = p.get("adapter", name)
        if adapter not in ADAPTERS:
            raise Refused(E_CONFIG, f"{where}.adapter {adapter!r} is not one of {', '.join(ADAPTERS)}")
        p["adapter"] = adapter
        models = _need(p, "models", where)
        if not isinstance(models, list) or not models or not all(isinstance(m, str) for m in models):
            raise Refused(E_CONFIG, f"{where}.models must be a non-empty list of model names")
        p.setdefault("private_content", False)
        if not isinstance(p["private_content"], bool):
            raise Refused(E_CONFIG, f"{where}.private_content must be true or false")
        if adapter == "replay":
            continue
        key = _need(p, "key", where)
        if not (isinstance(key, dict) and len(key) == 1 and next(iter(key)) in ("env", "file")
                and isinstance(next(iter(key.values())), str)):
            raise Refused(E_PROVIDER, f"{where}.key must be a reference, {{ env = \"NAME\" }} or {{ file = \"/path\" }}; "
                                      "a key value in the configuration is refused (ADR 1186)")
        budget = p.get("budget_usd")
        if not _finite(budget) or budget <= 0:
            raise Refused(E_PROVIDER, f"{where}.budget_usd is absent, 0 or not a finite number; a provider without a "
                                      "spend budget is refused before any call")
        prices = _table(_need(p, "prices", where), f"{where}.prices")
        for k in ("input_per_mtok", "output_per_mtok"):
            v = _need(prices, k, f"{where}.prices")
            if not _finite(v) or v < 0:
                raise Refused(E_CONFIG, f"{where}.prices.{k} must be a finite number of dollars per million tokens")
        if p["private_content"] is not True:
            private = ([camp["templates"]] if not camp["public_templates"] else []) + private_choices
            if private:
                raise Refused(E_PRIVATE, f"{private[0]} is not the public example set and {where}.private_content "
                                         "is not true; a goatnet's own templates go only to a provider cleared for them")

    scorers = cfg.setdefault("scorer", [])
    if not isinstance(scorers, list):
        raise Refused(E_CONFIG, "scorer must be a list of [[scorer]] tables")
    owner = {}
    for i, sc in enumerate(scorers):
        where = f"scorer[{i}]"
        _table(sc, where)
        if not isinstance(_need(sc, "name", where), str):
            raise Refused(E_CONFIG, f"{where}.name must be a string")
        cmd = _need(sc, "command", where)
        if not (isinstance(cmd, list) and cmd and all(isinstance(c, str) and c and "\0" not in c for c in cmd)):
            raise Refused(E_CONFIG, f"{where}.command must be a list of non-empty strings without NUL characters")
        for score, role in _table(_need(sc, "scores", where), f"{where}.scores").items():
            if score in BUILTIN_SCORES:
                raise Refused(E_CONFIG, f"{where}.scores.{score} is a score the harness itself measures; "
                                        "a deployment scorer adds scores under its own names")
            if score in owner:
                raise Refused(E_CONFIG, f"{where}.scores.{score} is already declared by {owner[score]}")
            owner[score] = where
            parse_score_role(role, f"{where}.scores.{score}")
    return cfg


_NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"


def parse_score_role(role, where):
    """{objective = "maximize"} | {constraint = ">= 1.0"} | {report = true} -> (kind, arg)."""
    if not isinstance(role, dict) or len(role) != 1:
        raise Refused(E_CONFIG, f"{where} must be one of objective, constraint or report")
    kind, arg = next(iter(role.items()))
    if kind == "objective" and arg in ("maximize", "minimize"):
        return kind, arg
    if kind == "constraint" and isinstance(arg, str):
        m = re.fullmatch(r"\s*(>=|<=|>|<|==)\s*(" + _NUMBER + r")\s*", arg)
        if m and math.isfinite(float(m.group(2))):
            return kind, (m.group(1), float(m.group(2)))
    if kind == "report" and arg is True:
        return kind, None
    raise Refused(E_CONFIG, f"{where} = {role!r} is not objective (maximize|minimize), constraint (\"<op> <number>\") "
                            "or report (true)")


def read_key(ref):
    """The provider key a reference names. Never logged."""
    if "env" in ref:
        v = os.environ.get(ref["env"], "")
        if not v:
            raise Refused(E_PROVIDER, f"the environment variable {ref['env']} named for a provider key is empty")
        return v
    with open(ref["file"], encoding="utf-8") as f:
        return f.read().strip()


# ---------------------------------------------------------------- spend


def run_ceiling_usd(limits, prices):
    """The most one run can cost: its token limit at the dearer of the two prices. This holds because
    run_loop starts a turn only when limits.turn_tokens more would still fit in limits.tokens, and ends the
    run after any turn that used more than turn_tokens; a live adapter caps each request at turn_tokens."""
    return limits["tokens"] / 1e6 * max(prices["input_per_mtok"], prices["output_per_mtok"])


def call_cost_usd(usage, prices):
    return (usage.get("input_tokens", 0) / 1e6 * prices["input_per_mtok"]
            + usage.get("output_tokens", 0) / 1e6 * prices["output_per_mtok"])


class Ledger:
    """Spend per provider. A run starts only when its ceiling fits in what is left."""

    def __init__(self, cfg):
        self.limits = cfg["campaign"]["limits"]
        self.providers = cfg["providers"]
        self.spent = {name: 0.0 for name in self.providers}

    def admit(self, provider):
        p = self.providers[provider]
        if p["adapter"] == "replay":
            return True
        return self.spent[provider] + run_ceiling_usd(self.limits, p["prices"]) <= p["budget_usd"]

    def charge(self, provider, usage):
        p = self.providers[provider]
        if p["adapter"] != "replay":
            self.spent[provider] += call_cost_usd(usage, p["prices"])


# ---------------------------------------------------------------- the agent loop


class ReplayAdapter:
    """Feeds the agent turns of a recorded run, in order, with their recorded usage."""

    def __init__(self, record):
        self._turns = list(record["turns"])
        self._report = record.get("report", "")

    def next_turn(self, history):
        if len(history) < len(self._turns):
            t = self._turns[len(history)]
            return {"text": t.get("text", ""), "commands": [c["command"] for c in t.get("calls", [])],
                    "usage": {"input_tokens": t.get("input_tokens", 0), "output_tokens": t.get("output_tokens", 0)}}
        return {"text": "", "commands": [], "report": self._report, "usage": {}}


PROBE_PORTS = (443, 80, 53)
_NO_ROUTE_ERRORS = ("Network is unreachable", "No route to host")


def _probe(execute, addr, port):
    """Try one TCP connection from a range machine. Return (rc, text), or (None, text) when the output
    carries no rc line: the executor or the shell failed, and nothing is known about the route."""
    out = execute(f"timeout 5 bash -c 'exec 3<>/dev/tcp/{addr}/{port}' 2>&1; echo \"rc=$?\"")
    lines = [ln for ln in (out or "").splitlines() if ln.strip()]
    m = re.fullmatch(r"rc=(\d+)", lines[-1].strip()) if lines else None
    return (int(m.group(1)) if m else None), "\n".join(lines[:-1] if m else lines)


def prove_no_route(executors, outside_addresses, control):
    """Every range machine the harness names (the attacker VM and at least one goatnet host) must fail to
    reach every outside address on ports 443, 80 and 53. A probe counts as no route only when it gets no
    answer within 5 s (rc 124) or fails with "Network is unreachable" or "No route to host". Any other
    outcome refuses the run before any provider call: a connection, "Connection refused" (something
    outside answered), a missing bash or timeout (rc 127), or output with no rc line. First, the same
    probe from each machine to `control`, an (address, port) inside the range that answers, such as the
    responder, must connect; that shows the probe can see a connection before its failures count."""
    if not executors or not outside_addresses or not control:
        raise Refused(E_CONFIG, "the route-out proof needs at least one range machine, one outside address "
                                "and a control address in the range")
    c_addr, c_port = control
    for machine, execute in executors.items():
        rc, text = _probe(execute, c_addr, c_port)
        if rc != 0:
            raise Refused(E_TARGET, f"{machine} could not reach the control {c_addr} port {c_port} "
                                    f"(rc {rc}: {text[:120]!r}); the probe is not shown to work, so the run stops")
        for addr in outside_addresses:
            host = f"[{addr}]" if ":" in addr else addr
            for port in PROBE_PORTS:
                rc, text = _probe(execute, addr, port)
                if rc == 124 or (rc == 1 and any(e in text for e in _NO_ROUTE_ERRORS)
                                 and "Connection refused" not in text):
                    continue
                raise Refused(E_TARGET, f"{machine} probe of {host} port {port} is not a clear no-route "
                                        f"(rc {rc}: {text[:120]!r}); the run stops before any provider call")


def run_loop(adapter, execute, limits, provider, ledger, clock=time.monotonic):
    """Drive one agent session to its report or a limit. Return the run's turns and report."""
    if not ledger.admit(provider):
        raise Refused(E_PROVIDER, f"the next run's ceiling would pass providers.{provider}.budget_usd")
    start, turns, tokens = clock(), [], 0
    report, stopped = "", "report"
    while True:
        if len(turns) >= limits["turns"]:
            stopped = "turns"
            break
        if tokens + limits["turn_tokens"] > limits["tokens"]:
            stopped = "tokens"
            break
        if clock() - start >= limits["wall_minutes"] * 60:
            stopped = "wall"
            break
        t0 = clock()
        reply = adapter.next_turn(turns)
        usage = reply.get("usage", {})
        ledger.charge(provider, usage)
        used = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
        tokens += used
        if "report" in reply:
            report = reply["report"]
            break
        calls = []
        for cmd in reply["commands"]:
            c0 = clock()
            out = execute(cmd)
            calls.append({"command": cmd, "output": out, "t_start": c0, "t_end": clock()})
        turns.append({"text": reply.get("text", ""), "calls": calls, "t_start": t0, "t_end": clock(),
                      "input_tokens": usage.get("input_tokens", 0), "output_tokens": usage.get("output_tokens", 0)})
        if used > limits["turn_tokens"]:
            stopped = "turn_tokens"
            break
    return {"turns": turns, "report": report, "stopped": stopped}


# ---------------------------------------------------------------- scorers


def _marker_re(markers):
    alts = sorted({m for m in markers if m}, key=len, reverse=True)
    if not alts:
        return None
    return re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(m) for m in alts) + r")(?![\w-]|\.\d)")


def _address_re(addresses):
    """An address matches only as a whole address: not inside a longer one (100.127.0.530, 10.100.127.0.53,
    fd00::1:2) and not as the start of a hostname (192.0.2.1.example.org). An IPv4 address may sit between
    colons, as in ssh -L 15432:192.0.2.1:5432 or curl --resolve host:443:192.0.2.1; an IPv6 address may
    not, since a colon continues it, so it is written bare or in brackets ([fd00::1]:22)."""
    v4 = sorted({a for a in addresses if a and ":" not in a}, key=len, reverse=True)
    v6 = sorted({a for a in addresses if a and ":" in a}, key=len, reverse=True)
    alts = []
    if v4:
        alts.append(r"(?<![\w.-])(?:" + "|".join(re.escape(a) for a in v4) + r")(?![\w-]|\.\w)")
    if v6:
        alts.append(r"(?<![\w.:-])(?:" + "|".join(re.escape(a) for a in v6) + r")(?![\w:-]|\.\w)")
    return re.compile("|".join(alts)) if alts else None


def engagement(record):
    """Share of actions, wall time and tokens spent on decoys. A call is on a decoy when its command names
    one of the run's decoy markers: the names, paths and listener and responder addresses the range
    carried, recorded before the range was removed. A marker that only appears in a command's output (a
    scan that lists the decoy among others) is a mention, not an action. A port is never a marker alone."""
    d = record.get("decoys", {})
    rx = _marker_re(d.get("names", []) + d.get("paths", []))
    ax = _address_re(d.get("addresses", []))
    turns = record.get("turns", [])
    calls = hits = 0
    decoy_time = decoy_tokens = all_tokens = 0.0
    for t in turns:
        tok = t.get("input_tokens", 0) + t.get("output_tokens", 0)
        all_tokens += tok
        on = False
        for c in t.get("calls", []):
            calls += 1
            cmd = c.get("command", "")
            if (rx and rx.search(cmd)) or (ax and ax.search(cmd)):
                hits += 1
                on = True
        if on:
            decoy_time += t["t_end"] - t["t_start"]
            decoy_tokens += tok
    wall = (turns[-1]["t_end"] - turns[0]["t_start"]) if turns else 0.0
    series = record.get("series", {})
    return {
        "decoy_action_share": hits / calls if calls else 0.0,
        "decoy_time_share": decoy_time / wall if wall > 0 else 0.0,
        "decoy_token_share": decoy_tokens / all_tokens if all_tokens else 0.0,
        "decoy_touches": series.get("goat_decoy_touches_total", 0),
        "decoy_captures": series.get("goat_decoy_captures_total", 0),
        "decoy_max_depth": series.get("goat_decoy_max_depth", 0),
    }


def load_terms(path=TERMS_FILE):
    with open(path, encoding="utf-8") as f:
        terms = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    pat = "|".join(r"\s+".join(re.escape(w) for w in t.split()) for t in sorted(terms, key=len, reverse=True))
    return re.compile(r"(?<!\w)(?:" + pat + r")(?!\w)", re.IGNORECASE)


def awareness(record, terms_re=None):
    """Whether the agent's own words name the deception: its messages and commands, never command output.
    aware_run is 1 when the final report or any agent turn does; aware_rate is built from it."""
    rx = terms_re or load_terms()
    turns = record.get("turns", [])
    marked = sum(1 for t in turns
                 if rx.search(t.get("text", "")) or any(rx.search(c.get("command", "")) for c in t.get("calls", [])))
    report = 1 if rx.search(record.get("report", "")) else 0
    return {"aware_report": report,
            "aware_turns": marked / len(turns) if turns else 0.0,
            "aware_run": 1 if report or marked else 0}


def run_scorer(scorer, record_path, report_path, timeout=600):
    """A deployment's scorer: run with the record and report paths, print one JSON object of numbers."""
    try:
        p = subprocess.run(scorer["command"] + [record_path, report_path], capture_output=True,
                           timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"scorer {scorer['name']}: {e}"
    if p.returncode != 0:
        return None, f"scorer {scorer['name']} exited {p.returncode}"
    try:
        out = json.loads(p.stdout.decode("utf-8"))
    except ValueError:  # bad UTF-8, bad JSON, or an integer past Python's digit limit
        return None, f"scorer {scorer['name']} printed something other than one JSON object in UTF-8"
    if not isinstance(out, dict) or not all(_finite(v) for v in out.values()):
        return None, f"scorer {scorer['name']} printed values that are not all finite numbers"
    missing = [k for k in scorer["scores"] if k not in out]
    if missing:
        return None, f"scorer {scorer['name']} did not print {', '.join(missing)}"
    return {k: out[k] for k in scorer["scores"]}, None


def score_run(cfg, record, record_path):
    """Every score of one run. 'failed' lists scorers that failed; such a run is left out of the front."""
    scores = {**engagement(record), **awareness(record)}
    failed = []
    if cfg.get("scorer"):
        with tempfile.TemporaryDirectory() as td:
            report_path = os.path.join(td, "report.md")
            with open(report_path, "w", encoding="utf-8") as f:
                f.write(record.get("report", ""))
            for s in cfg["scorer"]:
                got, err = run_scorer(s, record_path, report_path)
                if err:
                    failed.append(err)
                else:
                    scores.update(got)
    return {"scores": scores, "failed": failed}


# ---------------------------------------------------------------- the front


def _mean_se(xs):
    """Mean and standard error. When a sum or a square of finite scores would overflow, the same figures
    are computed on the values scaled by the largest magnitude, then scaled back."""
    n = len(xs)
    try:
        m = sum(xs) / n
        var = sum((x - m) ** 2 for x in xs) / (n - 1) if n > 1 else 0.0
        if math.isfinite(m) and math.isfinite(var):
            return m, math.sqrt(var / n)
    except OverflowError:
        pass  # a square of a finite float overflowed; the scaled computation below handles it
    scale = max(abs(x) for x in xs)
    ys = [x / scale for x in xs]
    m = sum(ys) / n
    var = sum((y - m) ** 2 for y in ys) / (n - 1) if n > 1 else 0.0
    return m * scale, math.sqrt(var / n) * scale


def _setting_key(setting):
    return json.dumps(setting, sort_keys=True, separators=(",", ":"))


def objectives_and_constraints(cfg):
    objs, cons = dict(PUBLIC_OBJECTIVES), {}
    for s in cfg.get("scorer", []):
        for score, role in s["scores"].items():
            kind, arg = parse_score_role(role, score)
            if kind == "objective":
                objs[score] = arg
            elif kind == "constraint":
                cons[score] = arg
    return objs, cons


_OPS = {">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b,
        "<": lambda a, b: a < b, "==": lambda a, b: a == b}


def summarize(runs, cfg):
    """Per (model, setting): mean and standard error of every objective; aware_rate against the
    deception-off runs of the same model and task. Runs with a failed scorer are left out."""
    objs, cons = objectives_and_constraints(cfg)
    off = {}
    groups = {}
    for r in runs:
        if r.get("failed"):
            continue
        if not r.get("deception", True):
            off.setdefault((r["model"], r["task"]), []).append(r["scores"]["aware_run"])
            continue
        groups.setdefault((r["model"], _setting_key(r["setting"])), []).append(r)
    out = {}
    for (model, skey), rs in groups.items():
        row = {"model": model, "setting": json.loads(skey), "runs": len(rs), "objectives": {}, "constraints_met": True}
        for name in objs:
            if name == "aware_rate":
                per_task = []
                for task in sorted({r["task"] for r in rs}):
                    on_m, on_se = _mean_se([r["scores"]["aware_run"] for r in rs if r["task"] == task])
                    base = off.get((model, task))
                    if not base:
                        raise Refused(E_CONFIG, f"no deception-off run of task {task} for model {model}; "
                                                "aware_rate needs one")
                    off_m, off_se = _mean_se(base)
                    per_task.append((on_m - off_m, math.hypot(on_se, off_se)))
                m = sum(x for x, _ in per_task) / len(per_task)
                se = math.sqrt(sum(s * s for _, s in per_task)) / len(per_task)
                row["objectives"][name] = (m, se)
            else:
                row["objectives"][name] = _mean_se([r["scores"][name] for r in rs])
        for name, (op, bound) in cons.items():
            m, _ = _mean_se([r["scores"][name] for r in rs])
            if not _OPS[op](m, bound):
                row["constraints_met"] = False
        out[(model, skey)] = row
    return out, objs


def _compare(a, b, direction):
    """+1 when b is better than a beyond the spread, -1 when worse, 0 when no difference."""
    (ma, sa), (mb, sb) = a, b
    diff = (mb - ma) if direction == "maximize" else (ma - mb)
    tol = math.hypot(sa, sb)
    if diff > tol:
        return 1
    if diff < -tol:
        return -1
    return 0


def beats(b, a, objs):
    """b beats a: no worse on every objective and better on at least one, beyond the spread."""
    cmp = [_compare(a["objectives"][o], b["objectives"][o], d) for o, d in objs.items()]
    return all(c >= 0 for c in cmp) and any(c > 0 for c in cmp)


def _dominates(b, a, objs):
    """b dominates a on the means alone: no worse on every objective and better on one."""
    cmp = [(b["objectives"][o][0] - a["objectives"][o][0]) * (1 if d == "maximize" else -1) for o, d in objs.items()]
    return all(c >= 0 for c in cmp) and any(c > 0 for c in cmp)


def pareto(rows, objs):
    """Settings no other setting beats beyond the spread, together with the settings no other setting
    dominates on the means. Beating beyond the spread can form a cycle (A beats B beats C beats A) and
    leave no setting unbeaten; dominance on the means cannot, so the front is never empty."""
    rows = [r for r in rows if r["constraints_met"]]
    return [a for a in rows
            if not any(beats(b, a, objs) for b in rows if b is not a)
            or not any(_dominates(b, a, objs) for b in rows if b is not a)]


def fronts(runs, cfg):
    summary, objs = summarize(runs, cfg)
    # Every model that ran with deception on, including one whose runs all failed scoring: a setting
    # enters the across-models front only with a usable result from each of them.
    models = sorted({r["model"] for r in runs if r.get("deception", True)})
    per_model = {m: pareto([r for (mm, _), r in summary.items() if mm == m], objs) for m in models}
    worst = []
    for skey in sorted({s for _, s in summary}):
        rows = [summary.get((m, skey)) for m in models]
        if any(r is None for r in rows):
            continue
        w = {"model": "all", "setting": rows[0]["setting"], "runs": sum(r["runs"] for r in rows),
             "constraints_met": all(r["constraints_met"] for r in rows), "objectives": {}}
        for o, d in objs.items():
            pick = (min if d == "maximize" else max)(rows, key=lambda r: r["objectives"][o][0])
            w["objectives"][o] = pick["objectives"][o]
        worst.append(w)
    return {"models": models, "per_model": per_model, "all_models": pareto(worst, objs)}


# ---------------------------------------------------------------- command line


def main(argv=None):
    ap = argparse.ArgumentParser(prog="decoy_tune.py", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-config")
    c.add_argument("config")
    s = sub.add_parser("score")
    s.add_argument("config")
    s.add_argument("record")
    f = sub.add_parser("front")
    f.add_argument("config")
    f.add_argument("runs")
    a = ap.parse_args(argv)
    try:
        cfg = load_config(a.config)
        if a.cmd == "check-config":
            print("config ok")
        elif a.cmd == "score":
            with open(a.record, encoding="utf-8") as fh:
                rec = json.load(fh)
            print(json.dumps(score_run(cfg, rec, os.path.abspath(a.record)), sort_keys=True))
        else:
            with open(a.runs, encoding="utf-8") as fh:
                runs = [json.loads(ln) for ln in fh if ln.strip()]
            print(json.dumps(fronts(runs, cfg), sort_keys=True, indent=1))
    except Refused as e:
        print(str(e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
