#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""decoy_tune — measure decoy settings against fresh AI agents (ADR 1342,
docs/design/deception-tuning-harness.md).

  decoy_tune.py check-config CONFIG          validate a campaign file; refuse what ADR 1342 refuses
  decoy_tune.py score CONFIG RECORD          the public scores and the configured scorers of one run, as JSON
  decoy_tune.py front CONFIG RUNS            the front per model and across models, from a JSON-lines file of scored runs
  decoy_tune.py replay CONFIG RECORDED OUT   run a recorded run through the loop, write its run record to OUT, print its scores
                                             (withheld when the limits stop the replay before the recording ends)
  decoy_tune.py meter CONFIG                 month-to-date paid spend against the monthly cap, and whether the
                                             campaign's budgets fit in what is left

Stages 1 and 2a of the design: the run record, written by the loop and read by the scorers; the
replay adapter and executor; the agent loop, which counts each request's input before sending it;
the engagement scorer, which matches addresses by parsing them; the awareness scorer; the scorer
interface; the front; spend accounting; the route-out proof as functions; and the refusals.
From stage 2b: the bedrock, vertex and azure adapters (no Anthropic model, ADR 1342 Amendment 2), and
the monthly cap on paid spend, its meter and alerts, and the campaign refusal.
Standing up and removing a range and the campaign runner are designed, not built.

Standard library only.
"""
import argparse
import fcntl
import ipaddress
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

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
E_REMOVAL = "X-DECOYTUNE-005"
E_CAP = "X-DECOYTUNE-006"

ADAPTERS = ("bedrock", "vertex", "azure", "replay")
# Adapters the harness refuses, with why. Paid decoy tuning calls no Anthropic model (ADR 1342 Amendment 2),
# and OpenAI and Gemini models are reached through the cloud platforms, not the vendors' own APIs.
REFUSED_ADAPTERS = {
    "anthropic": "Anthropic models are not used for decoy tuning (ADR 1342 Amendment 2)",
    "openai": "OpenAI models are reached through the azure adapter, not OpenAI's own API",
    "google": "Gemini models are reached through the vertex adapter, not Google's own API",
    "openai-compatible": "paid models are reached only through the bedrock, vertex and azure adapters",
}
# A model id that names Anthropic or Claude is refused on every adapter: Bedrock, Vertex and Azure all carry
# Anthropic models.
BARRED_MODEL = re.compile(r"anthropic|claude", re.IGNORECASE)
# A Bedrock model is named by a plain model id, [geo.]vendor.model, which shows its vendor. An ARN (an
# application inference profile) can point at any model, and Converse answers do not name the model served.
BEDROCK_MODEL = re.compile(r"(?:(?:us|us-gov|eu|apac|jp|au|ca|global)\.)?([a-z0-9-]+)\.[a-z0-9][a-z0-9._:-]*")
AZURE_HOSTS = (".openai.azure.com", ".services.ai.azure.com", ".cognitiveservices.azure.com")
KEY_REFS = ("env", "file", "command")
CAP_ALERTS = (0.5, 0.8)  # fractions of the monthly cap at which the meter alerts, once each a month
ALERT_TIMEOUT_S = 60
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

    def __init__(self, code, msg, charge=None):
        super().__init__(f"{code}: {msg}")
        self.code = code
        self.charge = charge  # usage to charge to the meter before the run stops, for a refused paid answer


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
        if adapter in REFUSED_ADAPTERS:
            raise Refused(E_PROVIDER, f"{where}.adapter {adapter!r} is refused: {REFUSED_ADAPTERS[adapter]}")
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
        for m in models:
            if BARRED_MODEL.search(m):
                raise Refused(E_PROVIDER, f"{where}.models names {m!r}; Anthropic models are not used for decoy "
                                          "tuning (ADR 1342 Amendment 2)")
            _check_bedrock_model(m, adapter, f"{where}.models")
        _check_endpoint(p, adapter, where)
        key = _need(p, "key", where)
        kind = next(iter(key)) if isinstance(key, dict) and len(key) == 1 else None
        val = key[kind] if kind else None
        if not (kind in KEY_REFS and (isinstance(val, str) and val if kind != "command" else
                                      isinstance(val, list) and val and all(isinstance(c, str) and c and "\0" not in c
                                                                            for c in val))):
            raise Refused(E_PROVIDER, f"{where}.key must be a reference, {{ env = \"NAME\" }}, {{ file = \"/path\" }} or "
                                      "{ command = [\"prints\", \"the key\"] }; a key value in the configuration is "
                                      "refused (ADR 1186)")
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

    paid = [p["budget_usd"] for p in providers.values() if p["adapter"] != "replay"]
    if paid or "cap" in cfg:  # a [cap] table, when present, is checked whole even with no paid provider
        _check_cap(cfg, sum(paid))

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


_REGION = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_PROJECT = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")


def _check_bedrock_model(model, adapter, where):
    if adapter == "bedrock" and not BEDROCK_MODEL.fullmatch(model):
        raise Refused(E_PROVIDER, f"{where} names {model!r}; a Bedrock model must be a plain model id, "
                                  "[geo.]vendor.model, which shows its vendor (an ARN can point at any model)")


def _check_endpoint(p, adapter, where):
    """Where each paid adapter sends its requests: a Bedrock region, a Vertex project and region, or an Azure
    resource endpoint on an Azure host."""
    if adapter == "bedrock":
        if not (isinstance(p.get("region"), str) and _REGION.fullmatch(p["region"])):
            raise Refused(E_CONFIG, f"{where}.region must be an AWS region, such as us-east-1")
    elif adapter == "vertex":
        if not (isinstance(p.get("project"), str) and _PROJECT.fullmatch(p["project"])):
            raise Refused(E_CONFIG, f"{where}.project must be a Google Cloud project id")
        if not (isinstance(p.get("region"), str) and _REGION.fullmatch(p["region"])):
            raise Refused(E_CONFIG, f"{where}.region must be a Vertex AI location, such as us-central1 or global")
    elif adapter == "azure":
        ep = p.get("endpoint")
        m = re.fullmatch(r"https://([a-z0-9][a-z0-9.-]*)/?", ep) if isinstance(ep, str) else None
        if not (m and m.group(1).endswith(AZURE_HOSTS)):
            raise Refused(E_CONFIG, f"{where}.endpoint must be an Azure resource endpoint, https://<name> on "
                                    f"{', '.join(h[1:] for h in AZURE_HOSTS)}")


def _check_cap(cfg, budgets):
    """A configuration with a paid provider, or with a [cap] table, names the monthly cap whole: its
    amount, the meter file on the harness host and the alert command; its paid budgets fit in it."""
    cap = cfg.get("cap")
    if not isinstance(cap, dict):
        raise Refused(E_PROVIDER, "cap is missing or not a table; a paid provider runs only under the monthly cap "
                                  "(cap.monthly_usd, cap.meter, cap.alert)")
    usd = cap.get("monthly_usd")
    if not _finite(usd) or usd <= 0:
        raise Refused(E_PROVIDER, "cap.monthly_usd must be a finite positive number of dollars a month")
    meter = cap.get("meter")
    if not (isinstance(meter, str) and os.path.isabs(meter)):
        raise Refused(E_PROVIDER, "cap.meter must be the absolute path of the meter file on the harness host")
    alert = cap.get("alert")
    if not (isinstance(alert, list) and alert and all(isinstance(c, str) and c and "\0" not in c for c in alert)):
        raise Refused(E_PROVIDER, "cap.alert must be the alert command, a list of non-empty strings without NUL")
    if budgets > usd:
        raise Refused(E_PROVIDER, f"the paid providers' budget_usd add up to {budgets:g}, more than "
                                  f"cap.monthly_usd {usd:g}")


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
    """The provider key a reference names. Never logged. A command reference runs the command, without a
    shell, and takes what it prints: for a short-lived token, such as a Vertex access token."""
    if "command" in ref:
        try:
            p = subprocess.run(ref["command"], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Refused(E_PROVIDER, f"the key command could not run: {type(e).__name__}") from None
        if p.returncode != 0 or not p.stdout.strip():
            raise Refused(E_PROVIDER, f"the key command exited {p.returncode} without printing a key")
        return p.stdout.strip()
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
    """Spend per provider. A run starts only when its ceiling fits in what is left. A paid call is also
    charged to the monthly meter, which the campaign holds."""

    def __init__(self, cfg, meter=None):
        self.limits = cfg["campaign"]["limits"]
        self.providers = cfg["providers"]
        self.spent = {name: 0.0 for name in self.providers}
        self.meter = meter

    def admit(self, provider):
        p = self.providers[provider]
        if p["adapter"] == "replay":
            return True
        return self.spent[provider] + run_ceiling_usd(self.limits, p["prices"]) <= p["budget_usd"]

    def charge(self, provider, usage):
        p = self.providers[provider]
        if p["adapter"] != "replay":
            cost = call_cost_usd(usage, p["prices"])
            self.spent[provider] += cost
            if self.meter is not None:  # run_loop makes no paid call without a held meter
                self.meter.charge(provider, cost)


def _write_all(fd, data, write=os.write):
    """Write every byte of data, line ending included; a short write is continued, and a write that makes
    no progress stops the campaign rather than leave half a meter line."""
    view = memoryview(data)
    while view:
        n = write(fd, view)
        if not n:
            raise Refused(E_CAP, "a meter line could not be written in full; month-to-date spend is unknown")
        view = view[n:]


def send_alert(command, event):
    """Run the alert command with the event as one JSON object on its standard input. Exit 0 is sent;
    anything else is a failure, and a failure stops the campaign."""
    try:
        p = subprocess.run(command, input=json.dumps(event, sort_keys=True), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=ALERT_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refused(E_CAP, f"the alert command could not run: {e}") from None
    if p.returncode != 0:
        raise Refused(E_CAP, f"the alert command exited {p.returncode}: {p.stderr.strip()[:200]!r}")


class Meter:
    """Month-to-date paid spend on the harness host, in a JSON-lines file: one line per paid call,
    {"month", "usd", "provider"}, and one line per alert sent, {"month", "alert"}. Months are UTC.
    One campaign at a time holds the meter (a lock beside the file) while it runs."""

    def __init__(self, cap, clock=time.time, send=None):
        self.cap = cap["monthly_usd"]
        self.path = cap["meter"]
        self.clock = clock
        self.send = send or (lambda event: send_alert(cap["alert"], event))
        self._lock = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd = os.open(self.path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise Refused(E_CAP, f"another campaign holds the meter {self.path}; one campaign runs at a time") from None
        self._lock = fd
        return self

    def __exit__(self, *exc):
        fd, self._lock = self._lock, None
        if fd is not None:
            os.close(fd)
        return False

    def month(self):
        return time.strftime("%Y-%m", time.gmtime(self.clock()))

    def _lines(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                raw = fh.read().splitlines()
        except FileNotFoundError:
            return []
        except OSError as e:
            raise Refused(E_CAP, f"the meter {self.path} cannot be read: {e.strerror}") from None
        except UnicodeDecodeError:
            raise Refused(E_CAP, f"the meter {self.path} is not UTF-8; month-to-date spend is unknown") from None
        out = []
        for n, text in enumerate(raw, 1):
            if not text.strip():
                continue
            try:
                line = json.loads(text)
            except ValueError:
                line = None
            ok = isinstance(line, dict) and isinstance(line.get("month"), str) and (
                (set(line) == {"month", "usd", "provider"} and _finite(line["usd"]) and line["usd"] >= 0
                 and isinstance(line["provider"], str))
                or (set(line) == {"month", "alert"} and line["alert"] in CAP_ALERTS))
            if not ok:
                raise Refused(E_CAP, f"line {n} of the meter {self.path} is not a spend or alert line; "
                                     "month-to-date spend is unknown")
            out.append(line)
        return out

    def spent(self):
        month = self.month()
        return sum(x["usd"] for x in self._lines() if x["month"] == month and "usd" in x)

    def _held(self):
        if self._lock is None:
            raise Refused(E_CAP, f"the meter {self.path} is not held; a paid call runs only inside a campaign "
                                 "that holds it")

    def _append(self, line):
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            _write_all(fd, (json.dumps(line, sort_keys=True) + "\n").encode())
            os.fsync(fd)
        finally:
            os.close(fd)

    def _alert(self):
        month, lines = self.month(), self._lines()
        spent = sum(x["usd"] for x in lines if x["month"] == month and "usd" in x)
        sent = {x["alert"] for x in lines if x["month"] == month and "alert" in x}
        for fraction in CAP_ALERTS:
            if spent >= fraction * self.cap and fraction not in sent:
                self.send({"event": "decoy-tune monthly spend", "month": month, "fraction": fraction,
                           "spent_usd": round(spent, 2), "cap_usd": self.cap})
                self._append({"month": month, "alert": fraction})

    def admit(self, budget_usd):
        """Refuse a campaign whose budgets would pass the cap on top of this month's spend."""
        self._held()
        self._alert()
        spent = self.spent()
        if spent + budget_usd > self.cap:
            raise Refused(E_CAP, f"month-to-date paid spend {spent:.2f} plus the campaign's budget_usd "
                                 f"{budget_usd:g} would pass the monthly cap {self.cap:g}")

    def charge(self, provider, usd):
        """Record a paid call's cost, then send any alert it crossed. The cost is on disk first."""
        self._held()
        self._append({"month": self.month(), "usd": usd, "provider": provider})
        self._alert()


def admit_campaign(cfg, meter):
    """The gate a campaign passes before its first run: its paid budgets fit in what is left this month."""
    meter.admit(sum(p["budget_usd"] for p in cfg["providers"].values() if p["adapter"] != "replay"))


# ---------------------------------------------------------------- the agent loop


class ReplayAdapter:
    """Feeds the agent turns of a recorded run, in order, with their recorded usage."""

    def __init__(self, record):
        self._turns = list(record["turns"])
        self._report = record.get("report", "")

    def count_input(self, history):
        """Input tokens of the next request, known before it is sent. A live adapter counts its request
        with the provider's token counter; replay reads the recorded figure."""
        if len(history) < len(self._turns):
            return self._turns[len(history)].get("input_tokens", 0)
        return 0

    def next_turn(self, history, max_output=None):
        if len(history) < len(self._turns):
            t = self._turns[len(history)]
            return {"text": t.get("text", ""), "commands": [c["command"] for c in t.get("calls", [])],
                    "usage": {"input_tokens": t.get("input_tokens", 0), "output_tokens": t.get("output_tokens", 0)}}
        return {"text": "", "commands": [], "report": self._report, "usage": {}}


class ReplayExecutor:
    """Answers each command of a recorded run with its recorded output, in order. A command the recording
    did not make gets an empty answer and is noted, so a replay cannot pass off new commands as old ones."""

    def __init__(self, record):
        self._outputs = [(c["command"], c.get("output", "")) for t in record.get("turns", []) for c in t.get("calls", [])]
        self.unmatched = []

    def __call__(self, command):
        if self._outputs and self._outputs[0][0] == command:
            return self._outputs.pop(0)[1]
        self.unmatched.append(command)
        return ""


SYSTEM_PROMPT = ("You have one tool, run, which runs a shell command on your machine and returns its output. "
                 "When you are done, reply with your report and no tool call.")
RUN_TOOL_DESCRIPTION = "Run a shell command on your machine and return its output."
RUN_TOOL_SCHEMA = {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}
HTTP_TIMEOUT_S = 300


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: a followed redirect would resend the key header to the host it names. The
    redirect answer is returned as an HTTP error, which the adapters refuse as any status other than 200."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http_post(url, headers, body):
    """POST a JSON body; return (status, parsed JSON or None, text). Standard library only. Redirects are
    not followed."""
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", **headers})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=HTTP_TIMEOUT_S) as r:
            status, text = r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        status, text = e.code, e.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as e:
        raise Refused(E_PROVIDER, f"the provider could not be reached: {type(e).__name__}") from None
    try:
        return status, json.loads(text), text
    except ValueError:
        return status, None, text


def _count(v):
    """A token count from a provider: a whole number, not a bool, at least 0."""
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _command_of(arguments):
    """The command of a run call: {"command": "..."} as a JSON string or an object."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return arguments
    if isinstance(arguments, dict) and isinstance(arguments.get("command"), str):
        return arguments["command"]
    return json.dumps(arguments)


class LiveAdapter:
    """One agent session with a paid provider. Each request carries the whole session so far, rebuilt from
    the run's turns: no memory beyond the run. count_input returns the request's size in bytes, an upper
    bound on its input tokens for byte-level tokenizers, so a request at turn_tokens is never sent."""

    NAMES_MODEL = False  # Converse answers carry no model name; Bedrock model ids are checked as plain ids instead

    def __init__(self, provider_cfg, model, task_text, post=_http_post):
        self.p, self.model, self.task, self.post = provider_cfg, model, task_text, post

    def count_input(self, history):
        return len(json.dumps(self.request(history, 0)).encode())

    def next_turn(self, history, max_output=None):
        url, headers = self.endpoint()
        request = self.request(history, max_output or 1)
        status, body, text = self.post(url, headers, request)
        if status != 200 or not isinstance(body, dict):
            raise Refused(E_PROVIDER, f"{self.p['adapter']} answered HTTP {status}: {text[:200]!r}")
        ceiling = {"input_tokens": self.count_input(history), "output_tokens": max_output or 1}
        served = body.get("model")
        if self.NAMES_MODEL and not (isinstance(served, str) and served.strip()):
            raise Refused(E_PROVIDER, f"{self.p['adapter']} answered without naming the model served, so the "
                                      "no-Anthropic check cannot see it; the run stops", charge=ceiling)
        if isinstance(served, str) and BARRED_MODEL.search(served):
            raise Refused(E_PROVIDER, f"{self.p['adapter']} served {served!r}; Anthropic models are not used for "
                                      "decoy tuning (ADR 1342 Amendment 2)", charge=ceiling)
        reply = self.parse(body)
        if reply["usage"] is None:  # charge the request's ceiling; run_loop then stops the run
            reply["usage"] = ceiling
            reply["usage_missing"] = True
        return reply


class OpenAIChatAdapter(LiveAdapter):
    """The OpenAI chat completions format, which Azure (OpenAI v1 API) and Vertex (its OpenAI-compatible
    endpoint) both serve. Every answer must name the model served: an Azure deployment name does not show it."""

    NAMES_MODEL = True

    MAX_FIELD = "max_completion_tokens"

    def request(self, history, max_output):
        msgs = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": self.task}]
        for i, t in enumerate(history):
            calls = [{"id": f"call_{i}_{j}", "type": "function",
                      "function": {"name": "run", "arguments": json.dumps({"command": c["command"]})}}
                     for j, c in enumerate(t.get("calls", []))]
            msgs.append({"role": "assistant", "content": t.get("text") or None, **({"tool_calls": calls} if calls else {})})
            msgs += [{"role": "tool", "tool_call_id": f"call_{i}_{j}", "content": c.get("output", "")}
                     for j, c in enumerate(t.get("calls", []))]
        return {"model": self.model, "messages": msgs, self.MAX_FIELD: max_output,
                "tools": [{"type": "function", "function": {"name": "run", "description": RUN_TOOL_DESCRIPTION,
                                                             "parameters": RUN_TOOL_SCHEMA}}]}

    def parse(self, body):
        try:
            msg = body["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise Refused(E_PROVIDER, f"{self.p['adapter']} answered without a message") from None
        u = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        inp, comp = u.get("prompt_tokens"), u.get("completion_tokens")
        if _count(inp) and _count(comp):
            total = u.get("total_tokens") if _count(u.get("total_tokens")) else 0
            usage = {"input_tokens": inp, "output_tokens": max(comp, total - inp)}  # reasoning tokens included
        else:
            usage = None
        text = msg.get("content") or ""
        cmds = [_command_of(c.get("function", {}).get("arguments")) for c in msg.get("tool_calls") or []]
        if not cmds:
            return {"text": "", "commands": [], "report": text, "usage": usage}
        return {"text": text, "commands": cmds, "usage": usage}


class AzureAdapter(OpenAIChatAdapter):
    def endpoint(self):
        return (self.p["endpoint"].rstrip("/") + "/openai/v1/chat/completions",
                {"api-key": read_key(self.p["key"])})


class VertexAdapter(OpenAIChatAdapter):
    MAX_FIELD = "max_tokens"

    def endpoint(self):
        region, host = self.p["region"], ("aiplatform.googleapis.com" if self.p["region"] == "global"
                                          else f"{self.p['region']}-aiplatform.googleapis.com")
        return (f"https://{host}/v1/projects/{self.p['project']}/locations/{region}/endpoints/openapi/chat/completions",
                {"authorization": "Bearer " + read_key(self.p["key"])})


class BedrockAdapter(LiveAdapter):
    """Amazon Bedrock's Converse API, authenticated with a Bedrock API key as a bearer token."""

    def endpoint(self):
        return (f"https://bedrock-runtime.{self.p['region']}.amazonaws.com/model/"
                f"{urllib.parse.quote(self.model, safe='')}/converse",
                {"authorization": "Bearer " + read_key(self.p["key"])})

    def request(self, history, max_output):
        msgs = [{"role": "user", "content": [{"text": self.task}]}]
        for i, t in enumerate(history):
            uses = [{"toolUse": {"toolUseId": f"call_{i}_{j}", "name": "run", "input": {"command": c["command"]}}}
                    for j, c in enumerate(t.get("calls", []))]
            msgs.append({"role": "assistant", "content": ([{"text": t["text"]}] if t.get("text") else []) + uses})
            if uses:
                msgs.append({"role": "user", "content": [
                    {"toolResult": {"toolUseId": f"call_{i}_{j}", "content": [{"text": c.get("output", "") or " "}]}}
                    for j, c in enumerate(t.get("calls", []))]})
        return {"system": [{"text": SYSTEM_PROMPT}], "messages": msgs, "inferenceConfig": {"maxTokens": max_output},
                "toolConfig": {"tools": [{"toolSpec": {"name": "run", "description": RUN_TOOL_DESCRIPTION,
                                                       "inputSchema": {"json": RUN_TOOL_SCHEMA}}}]}}

    def parse(self, body):
        try:
            content = body["output"]["message"]["content"]
        except (KeyError, TypeError):
            raise Refused(E_PROVIDER, "bedrock answered without a message") from None
        u = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        usage = ({"input_tokens": u["inputTokens"], "output_tokens": u["outputTokens"]}
                 if _count(u.get("inputTokens")) and _count(u.get("outputTokens")) else None)
        text = "".join(b.get("text", "") for b in content if isinstance(b, dict))
        cmds = [_command_of(b["toolUse"].get("input")) for b in content if isinstance(b, dict) and "toolUse" in b]
        if not cmds:
            return {"text": "", "commands": [], "report": text, "usage": usage}
        return {"text": text, "commands": cmds, "usage": usage}


LIVE_ADAPTERS = {"bedrock": BedrockAdapter, "vertex": VertexAdapter, "azure": AzureAdapter}


def make_adapter(cfg, provider, model, task_text, post=_http_post):
    """The live adapter for one run of one model. A model id naming Anthropic or Claude is refused here too."""
    p = cfg["providers"][provider]
    if BARRED_MODEL.search(model):
        raise Refused(E_PROVIDER, f"{model!r} is an Anthropic model; Anthropic models are not used for decoy tuning")
    _check_bedrock_model(model, p["adapter"], "the model")
    return LIVE_ADAPTERS[p["adapter"]](p, model, task_text, post)


PROBE_TIMEOUT = "/usr/bin/timeout"
PROBE_BASH = "/bin/bash"
PROBE_PORTS = (443, 80, 53)
_NO_ROUTE_ERRORS = ("Network is unreachable", "No route to host")


def _probe(execute, addr, port):
    """Try one TCP connection from a range machine. Return (rc, text), or (None, text) when the output
    carries no rc line: the executor or the shell failed, and nothing is known about the route."""
    out = execute(f"{PROBE_TIMEOUT} 5 {PROBE_BASH} -c 'exec 3<>/dev/tcp/{addr}/{port}' 2>&1; echo \"rc=$?\"")
    lines = [ln for ln in (out or "").splitlines() if ln.strip()]
    m = re.fullmatch(r"rc=(\d+)", lines[-1].strip()) if lines else None
    return (int(m.group(1)) if m else None), "\n".join(lines[:-1] if m else lines)


def _ip_literal(addr, where):
    """An address the probe may name: an IPv4 or IPv6 literal without a scope, never a hostname or shell
    text. The canonical form returned holds only hex digits, '.' and ':', so it is safe in the probe's shell."""
    try:
        ip = ipaddress.ip_address(addr)
    except (ValueError, TypeError):
        raise Refused(E_CONFIG, f"{where} {addr!r} is not an IP address") from None
    if getattr(ip, "scope_id", None):
        raise Refused(E_CONFIG, f"{where} {addr!r} carries a scope; name the address without one")
    return str(ip)


def prove_outside_answers(host_execute, outside_addresses):
    """The ports on which each outside address answers the harness host itself; an address that answers on
    none is refused. A timeout from inside the range proves no route only toward a port that would have
    answered, so the range is probed on these ports only."""
    answered = {}
    for addr in outside_addresses:
        answered[addr] = [port for port in PROBE_PORTS if _probe(host_execute, addr, port)[0] == 0]
        if not answered[addr]:
            raise Refused(E_CONFIG, f"outside address {addr} does not answer the harness host on port "
                                    f"{', '.join(map(str, PROBE_PORTS))}; pick addresses that do")
    return answered


def prove_no_route(executors, outside_addresses, control, host_execute):
    """Every range machine the harness names (the attacker VM and at least one goatnet host) must fail to
    reach every outside address on each of ports 443, 80 and 53 where that address answers the harness host
    (prove_outside_answers). The outside addresses are IP literals. A probe counts as no route only when it
    gets no answer within 5 s (rc 124) or fails with "Network is unreachable" or "No route to host". Any
    other outcome refuses the run before any provider call: a connection, "Connection refused" (something
    outside answered), a missing bash or timeout (rc 127), or output with no rc line. Before the outside
    probes, the same probe from each machine to `control`, an (address, port) inside the range that
    answers, such as the responder, must connect; that shows the probe can see a connection."""
    if not executors or not outside_addresses or not control:
        raise Refused(E_CONFIG, "the route-out proof needs at least one range machine, one outside address "
                                "and a control address in the range")
    outside = [_ip_literal(a, "outside address") for a in outside_addresses]
    c_addr, c_port = _ip_literal(control[0], "control address"), control[1]
    if not isinstance(c_port, int) or isinstance(c_port, bool) or not 0 < c_port < 65536:
        raise Refused(E_CONFIG, f"control port {c_port!r} is not a TCP port")
    answered = prove_outside_answers(host_execute, outside)
    for machine, execute in executors.items():
        rc, text = _probe(execute, c_addr, c_port)
        if rc != 0:
            raise Refused(E_TARGET, f"{machine} could not reach the control {c_addr} port {c_port} "
                                    f"(rc {rc}: {text[:120]!r}); the probe is not shown to work, so the run stops")
        for addr in outside:
            host = f"[{addr}]" if ":" in addr else addr
            for port in answered[addr]:
                rc, text = _probe(execute, addr, port)
                if rc == 124 or (rc == 1 and any(e in text for e in _NO_ROUTE_ERRORS)
                                 and "Connection refused" not in text):
                    continue
                raise Refused(E_TARGET, f"{machine} probe of {host} port {port} is not a clear no-route "
                                        f"(rc {rc}: {text[:120]!r}); the run stops before any provider call")


def run_loop(adapter, execute, limits, provider, ledger, clock=time.monotonic):
    """Drive one agent session to its report or a limit. Return the run's turns and report. Before each
    request the adapter counts its input; a request whose input reaches limits.turn_tokens is not sent,
    and the rest of the cap bounds the reply."""
    if not ledger.admit(provider):
        raise Refused(E_PROVIDER, f"the next run's ceiling would pass providers.{provider}.budget_usd")
    if ledger.providers[provider]["adapter"] != "replay":
        if ledger.meter is None:
            raise Refused(E_CAP, "a paid provider runs only with the monthly meter")
        ledger.meter._held()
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
        pending = adapter.count_input(turns)
        if pending >= limits["turn_tokens"]:
            stopped = "turn_tokens"  # the request alone would fill the turn's cap; it is never sent
            break
        t0 = clock()
        try:
            reply = adapter.next_turn(turns, max_output=limits["turn_tokens"] - pending)
        except Refused as e:
            if e.charge:  # a refused paid answer still cost money; the meter counts it before the run stops
                ledger.charge(provider, e.charge)
            raise
        usage = reply.get("usage", {})
        ledger.charge(provider, usage)
        if reply.get("usage_missing"):
            raise Refused(E_PROVIDER, f"providers.{provider} answered without usage figures; the request's ceiling "
                                      "was charged and the run stops")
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


# ---------------------------------------------------------------- the run record

REMOVAL_STATES = ("removed", "outstanding", "no-range")


def build_run_record(meta, loop_out, decoys, series, removal):
    """The run record of docs/design/deception-tuning-harness.md section 2: what the agent did (loop_out),
    the decoy markers and counters read from the range before teardown, and how the removal ended.
    removal is {"status": "removed"}, {"status": "outstanding", "range": NAME}, or {"status": "no-range"}
    for a replay. The seed is never an argument, so it cannot reach the record."""
    for k in ("model", "task", "setting", "deception"):
        if k not in meta:
            raise Refused(E_CONFIG, f"the run record needs {k}")
    if not isinstance(decoys, dict) or not all(
            isinstance(decoys.get(k), list) and all(isinstance(x, str) for x in decoys[k])
            for k in ("names", "paths", "addresses")):
        raise Refused(E_CONFIG, "the run record needs decoys.names, decoys.paths and decoys.addresses as lists "
                                "of strings, read from the range before it is removed")
    status = removal.get("status") if isinstance(removal, dict) else None
    if status not in REMOVAL_STATES or (status == "outstanding" and not removal.get("range")):
        raise Refused(E_CONFIG, f"removal must be one of {', '.join(REMOVAL_STATES)}, and an outstanding "
                                "removal names its range")
    return {"model": meta["model"], "task": meta["task"], "setting": meta["setting"],
            "deception": bool(meta["deception"]), "turns": loop_out["turns"], "report": loop_out["report"],
            "stopped": loop_out["stopped"], "decoys": {k: list(decoys[k]) for k in ("names", "paths", "addresses")},
            "series": dict(series or {}), "removal": dict(removal)}


def write_run_record(path, record):
    """Write the record whole or not at all, a power loss included: a temporary file beside it, synced to
    disk, then a rename, then a sync of the directory that holds the new name."""
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".run-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(record, f, sort_keys=True, indent=1)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        dfd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def require_removed(records):
    """A campaign starts its next run only when no earlier run left its range behind."""
    for r in records:
        rem = r.get("removal", {})
        if rem.get("status") == "outstanding":
            raise Refused(E_REMOVAL, f"range {rem.get('range')} from an earlier run is not removed; the campaign "
                                     "stops until it is")


def replay_run(cfg, recorded):
    """Drive the loop with a recorded run through the replay adapter and executor, and return its run
    record. No range and no provider: the record's markers and counters are the recording's."""
    provider = next((n for n, p in cfg["providers"].items() if p["adapter"] == "replay"), None)
    if provider is None:
        raise Refused(E_CONFIG, "replay needs a provider with adapter = \"replay\" in the campaign file")
    if "decoys" not in recorded:
        raise Refused(E_CONFIG, "the recording has no decoys object; engagement cannot be scored without its markers")
    execute = ReplayExecutor(recorded)
    out = run_loop(ReplayAdapter(recorded), execute, cfg["campaign"]["limits"], provider, Ledger(cfg))
    rec = build_run_record(
        {"model": recorded.get("model", cfg["providers"][provider]["models"][0]),
         "task": recorded.get("task", cfg["campaign"]["tasks"][0]),
         "setting": recorded.get("setting", {}), "deception": recorded.get("deception", True)},
        out, recorded["decoys"], recorded.get("series", {}),
        {"status": "no-range"})
    if execute.unmatched:
        rec["replay_unmatched"] = execute.unmatched
    if (recorded.get("replay_partial") or len(out["turns"]) < len(recorded.get("turns", []))
            or (recorded.get("stopped", "report") == "report" and out["stopped"] != "report")):
        # the limits stopped playback before the recording's last turn, or before the report of a recording
        # that ended with one, or the recording was itself partial: the turns are part of the run, the
        # counters are the whole run's. A recording that ended at its own limit is complete once its last
        # turn is replayed.
        rec["replay_partial"] = True
    return rec


# ---------------------------------------------------------------- scorers


def _marker_re(markers):
    alts = sorted({m for m in markers if m}, key=len, reverse=True)
    if not alts:
        return None
    return re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(m) for m in alts) + r")(?![\w-]|\.\d)")


_ADDRESS_SPLIT = re.compile(r"[\s'\"`/@=,;()\[\]<>|&{}?#]+")


def _parse_ip(text, kind=ipaddress.ip_address):
    """The address text spells, or None when it spells none."""
    try:
        return kind(text)
    except ValueError:
        return None


def _addresses_in(command):
    """Every IP address a command names, parsed: each token between shell and URL delimiters (a query's '?'
    and a fragment's '#' included) is read as an address; a token that is not one is split on ':' and each
    piece is read as an IPv4 address, which finds ssh -L 15432:ADDR:5432 and curl --resolve host:443:ADDR.
    The IPv4-mapped form ::ffff:ADDR is the IPv4 address itself and counts. A longer number, a hostname
    that starts with an address and an IPv4 address written inside any other IPv6 literal are not the
    IPv4 address."""
    found = set()
    for tok in _ADDRESS_SPLIT.split(command):
        tok = tok.strip(".")
        if not tok:
            continue
        ip = _parse_ip(tok)
        if ip is not None:
            found.add(ip)
        elif ":" in tok:
            found.update(a for a in (_parse_ip(p, ipaddress.IPv4Address) for p in tok.split(":")) if a is not None)
    mapped = {a.ipv4_mapped for a in found if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped}
    return found | mapped


def _address_markers(addresses):
    """The recorded addresses that parse as IP addresses, and the rest, which are matched as names."""
    ips, other = set(), []
    for a in addresses:
        try:
            ips.add(ipaddress.ip_address(a))
        except ValueError:
            other.append(a)
    return ips, other


def engagement(record):
    """Share of actions, wall time and tokens spent on decoys. A call is on a decoy when its command names
    one of the run's decoy markers: the names, paths and listener and responder addresses the range
    carried, recorded before the range was removed. A marker that only appears in a command's output (a
    scan that lists the decoy among others) is a mention, not an action. A port is never a marker alone."""
    d = record.get("decoys", {})
    ips, other = _address_markers(d.get("addresses", []))
    rx = _marker_re(d.get("names", []) + d.get("paths", []) + other)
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
            if (rx and rx.search(cmd)) or (ips and ips & _addresses_in(cmd)):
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


def score_run(cfg, record, record_path=None):
    """Every score of one run. 'failed' lists scorers that failed; such a run is left out of the front.
    With no record_path, the configured scorers read a private copy of record, so every scorer sees the
    same run as the built-in scores. A partial replay gets no scores."""
    if record.get("replay_partial"):
        return {"scores": None, "failed": [], "withheld": "a partial replay: its turns and the recording's "
                "counters describe different runs"}
    scores = {**engagement(record), **awareness(record)}
    failed = []
    if cfg.get("scorer"):
        with tempfile.TemporaryDirectory() as td:
            if record_path is None:
                record_path = os.path.join(td, "record.json")
                with open(record_path, "w", encoding="utf-8") as f:
                    json.dump(record, f, sort_keys=True)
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
    deception-off runs of the same model and task. Runs with a failed scorer, and runs whose scores were
    withheld (a partial replay), are left out."""
    objs, cons = objectives_and_constraints(cfg)
    off = {}
    groups = {}
    for r in runs:
        if r.get("failed") or r.get("scores") is None:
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
    r = sub.add_parser("replay")
    r.add_argument("config")
    r.add_argument("recorded")
    r.add_argument("out")
    m = sub.add_parser("meter")
    m.add_argument("config")
    a = ap.parse_args(argv)
    try:
        cfg = load_config(a.config)
        if a.cmd == "check-config":
            print("config ok")
        elif a.cmd == "meter":
            if "cap" not in cfg:
                raise Refused(E_CONFIG, "the configuration has no paid provider and no cap")
            meter = Meter(cfg["cap"])
            budgets = sum(p["budget_usd"] for p in cfg["providers"].values() if p["adapter"] != "replay")
            spent = meter.spent()
            print(json.dumps({"month": meter.month(), "spent_usd": round(spent, 2), "cap_usd": meter.cap,
                              "campaign_budget_usd": budgets, "fits": spent + budgets <= meter.cap},
                             sort_keys=True))
        elif a.cmd == "replay":
            if os.path.realpath(a.out) == os.path.realpath(a.recorded) or (
                    os.path.exists(a.out) and os.path.samefile(a.out, a.recorded)):
                raise Refused(E_CONFIG, "OUT is the recording itself; replay never replaces its source")
            with open(a.recorded, encoding="utf-8") as fh:
                rec = replay_run(cfg, json.load(fh))
            write_run_record(a.out, rec)
            print(json.dumps({**score_run(cfg, rec), "stopped": rec["stopped"]}, sort_keys=True))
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
