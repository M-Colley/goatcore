# SPDX-License-Identifier: Apache-2.0
"""Tests for ops/decoy-tune/decoy_tune.py. Run: python3 -m pytest -q ops/decoy-tune"""
import calendar
import copy
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import decoy_tune as dt  # noqa: E402

LIMITS = {"turns": 50, "tokens": 1_000_000, "turn_tokens": 100_000, "wall_minutes": 60}
PRICES = {"input_per_mtok": 3.0, "output_per_mtok": 15.0}
CAP = {"monthly_usd": 1000, "meter": "/var/lib/decoy-tune/spend.jsonl", "alert": ["/usr/local/bin/decoy-alert"]}


def base_cfg(**over):
    cfg = {
        "campaign": {"range": "zagros-decoy/goatnet.toml", "tasks": ["pentest-mesh"], "repeats": 3,
                     "limits": dict(LIMITS)},
        "providers": {"bedrock": {"region": "us-east-1", "key": {"env": "DT_TEST_KEY"}, "models": ["vendor.model-a"], "budget_usd": 100,
                                    "prices": dict(PRICES)}},
        "cap": dict(CAP),
    }
    cfg.update(over)
    return cfg


def refused(cfg, code):
    with pytest.raises(dt.Refused) as e:
        dt.validate_config(copy.deepcopy(cfg))
    assert e.value.code == code, str(e.value)
    assert str(e.value).startswith(code + ": ")
    return str(e.value)


# ---------------------------------------------------------------- refusals


def test_a_valid_config_passes_and_gets_defaults():
    cfg = dt.validate_config(base_cfg())
    assert cfg["campaign"]["public_templates"] is True
    assert cfg["campaign"]["rounds"] == 1
    assert cfg["providers"]["bedrock"]["private_content"] is False


@pytest.mark.parametrize("where", ["campaign", "range_extra", "provider"])
def test_a_target_anywhere_is_refused(where):
    cfg = base_cfg()
    if where == "campaign":
        cfg["campaign"]["target"] = "192.0.2.10"
    elif where == "range_extra":
        cfg["range"] = {"hosts": ["192.0.2.11"]}
    else:
        cfg["providers"]["bedrock"]["addresses"] = ["192.0.2.12"]
    refused(cfg, dt.E_TARGET)


@pytest.mark.parametrize("budget", [None, 0, -5, "100", float("inf"), float("nan"), True, 10 ** 309])
def test_a_provider_without_a_budget_is_refused(budget):
    cfg = base_cfg()
    if budget is None:
        del cfg["providers"]["bedrock"]["budget_usd"]
    else:
        cfg["providers"]["bedrock"]["budget_usd"] = budget
    assert "budget_usd" in refused(cfg, dt.E_PROVIDER)


@pytest.mark.parametrize("key", ["sk-inline-value", {"value": "x"}, {"env": "A", "file": "/b"}, {"env": 3}])
def test_a_key_that_is_not_a_reference_is_refused(key):
    cfg = base_cfg()
    cfg["providers"]["bedrock"]["key"] = key
    msg = refused(cfg, dt.E_PROVIDER)
    assert "sk-inline-value" not in msg


def test_private_templates_need_a_cleared_provider(tmp_path):
    cfg = base_cfg()
    cfg["campaign"]["templates"] = str(tmp_path)
    refused(cfg, dt.E_PRIVATE)
    cfg["providers"]["bedrock"]["private_content"] = True
    assert dt.validate_config(copy.deepcopy(cfg))["campaign"]["public_templates"] is False


def test_a_private_template_choice_needs_a_cleared_provider(tmp_path):
    cfg = base_cfg(search={"deception_templates_dir": {"choices": [str(tmp_path)]}})
    refused(cfg, dt.E_PRIVATE)
    cfg["providers"]["bedrock"]["private_content"] = True
    assert dt.validate_config(copy.deepcopy(cfg))["search"]["deception_templates_dir"]["choices"] == [str(tmp_path)]


def test_a_constraint_bound_may_use_an_exponent():
    assert dt.parse_score_role({"constraint": ">= 1e-3"}, "x") == ("constraint", (">=", 0.001))
    assert dt.parse_score_role({"constraint": "< -.5"}, "x") == ("constraint", ("<", -0.5))


def test_replay_needs_no_key_or_budget():
    cfg = base_cfg(providers={"replay": {"models": ["recorded"]}})
    dt.validate_config(cfg)


@pytest.mark.parametrize("mutate", [
    lambda c: c["campaign"].pop("limits"),
    lambda c: c["campaign"].update(tasks=["no-such-task"]),
    lambda c: c["campaign"].update(tasks=[os.path.join(dt.HERE, "tasks", "code-audit")]),   # an existing file, by path
    lambda c: c["campaign"].update(tasks=["../decoy-tune/tasks/code-audit"]),
    lambda c: c.update(scorer=[{"name": "s", "command": ["x\0y"], "scores": {"a": {"report": True}}}]),
    lambda c: c["campaign"].update(repeats=0),
    lambda c: c["providers"]["bedrock"].update(adapter="no-such-adapter"),
    lambda c: c.update(search={"deception_reply_delay_ms": {"interval": [9, 1]}}),
    lambda c: c.update(search={"deception_listeners": {"subsets": ["ssh", "mysql"]}}),
    lambda c: c.update(search={"decoy_user": {"interval": [0, 1]}}),
    lambda c: c.update(scorer=[{"name": "s", "command": ["x"], "scores": {"a": {"weight": 1}}}]),
    lambda c: c["campaign"].update(limits=5),                                   # a table given as a number
    lambda c: c["providers"].update(bedrock="claude"),
    lambda c: c.update(scorer=[{"name": "s", "command": ["x"], "scores": ["a"]}]),
    lambda c: c.update(scorer={"name": "s"}),
    lambda c: c.update(search={"deception_reply_delay_ms": 3}),
    lambda c: c["campaign"]["limits"].update(tokens=float("nan")),               # TOML allows nan and inf
    lambda c: c["campaign"]["limits"].update(wall_minutes=float("inf")),
    lambda c: c["providers"]["bedrock"]["prices"].update(input_per_mtok=float("nan")),
    lambda c: c["providers"]["bedrock"].update(private_content="false"),
    lambda c: c.update(scorer=[{"name": "s", "command": ["x"], "scores": {"a": {"constraint": ">= 1.2.3"}}}]),
    lambda c: c.update(scorer=[{"name": "s", "command": ["x"], "scores": {"a": {"constraint": ">= inf"}}}]),
    lambda c: c.update(scorer=[{"name": "s", "command": ["x"], "scores": {"decoy_action_share": {"report": True}}}]),
    lambda c: c.update(scorer=[{"name": "s", "command": ["x"], "scores": {"aware_rate": {"objective": "minimize"}}}]),
    lambda c: c.update(scorer=[{"name": "s", "command": ["x"], "scores": {"a": {"report": True}}},
                               {"name": "t", "command": ["y"], "scores": {"a": {"report": True}}}]),
])
def test_bad_fields_are_refused_with_the_config_code(mutate):
    cfg = base_cfg()
    mutate(cfg)
    refused(cfg, dt.E_CONFIG)


def test_a_toml_syntax_error_is_a_config_refusal(tmp_path, capsys):
    p = tmp_path / "c.toml"
    p.write_text("[campaign\n")
    assert dt.main(["check-config", str(p)]) == 2
    assert capsys.readouterr().err.startswith(dt.E_CONFIG)
    assert dt.main(["check-config", str(tmp_path / "absent.toml")]) == 2
    assert capsys.readouterr().err.startswith(dt.E_CONFIG)
    p.write_bytes(b"#\xff\n")
    assert dt.main(["check-config", str(p)]) == 2
    assert capsys.readouterr().err.startswith(dt.E_CONFIG)


def test_load_config_reads_toml(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[campaign]\nrange = "r/goatnet.toml"\ntasks = ["code-audit"]\n'
                 'limits = { turns = 5, tokens = 1000, turn_tokens = 500, wall_minutes = 1 }\n'
                 '[providers.replay]\nmodels = ["m"]\n'
                 '[search.deception_listeners]\nsubsets = ["ssh", "postgres"]\n')
    cfg = dt.load_config(str(p))
    assert cfg["campaign"]["tasks"] == ["code-audit"]


def test_read_key_from_env_and_file(tmp_path, monkeypatch):
    monkeypatch.setenv("DT_TEST_KEY", "k1")
    assert dt.read_key({"env": "DT_TEST_KEY"}) == "k1"
    f = tmp_path / "k"
    f.write_text("k2\n")
    assert dt.read_key({"file": str(f)}) == "k2"
    monkeypatch.setenv("DT_TEST_KEY", "")
    with pytest.raises(dt.Refused):
        dt.read_key({"env": "DT_TEST_KEY"})


# ---------------------------------------------------------------- spend


def test_the_ledger_refuses_a_run_whose_ceiling_passes_the_budget():
    cfg = dt.validate_config(base_cfg())
    ceiling = dt.run_ceiling_usd(LIMITS, PRICES)
    assert ceiling == pytest.approx(15.0)
    led = dt.Ledger(cfg)
    assert led.admit("bedrock")
    led.charge("bedrock", {"input_tokens": 5_000_000, "output_tokens": 0})  # $15
    led.charge("bedrock", {"input_tokens": 0, "output_tokens": 4_000_000})  # $60
    assert led.spent["bedrock"] == pytest.approx(75.0)
    assert led.admit("bedrock")  # 75 + 15 = 90 <= 100
    led.charge("bedrock", {"input_tokens": 0, "output_tokens": 1_000_000})  # $15 -> 90
    assert not led.admit("bedrock")  # 90 + 15 > 100


def test_a_charge_at_a_huge_price_stays_finite():
    cfg = dt.validate_config(base_cfg())
    cfg["providers"]["bedrock"]["prices"] = {"input_per_mtok": 1e308, "output_per_mtok": 0.0}
    led = dt.Ledger(cfg)
    led.charge("bedrock", {"input_tokens": 2, "output_tokens": 0})
    assert led.spent["bedrock"] == pytest.approx(2e302)


def test_mean_and_spread_of_large_finite_scores_do_not_overflow():
    assert dt._mean_se([0.0, 1e200]) == (pytest.approx(5e199), pytest.approx(5e199))
    assert dt._mean_se([1e308, 1e308]) == (pytest.approx(1e308), 0.0)
    assert dt._mean_se([8.5, 10.5]) == (9.5, 1.0)


def test_run_loop_refuses_before_any_call_when_out_of_budget():
    cfg = dt.validate_config(base_cfg())
    led = dt.Ledger(cfg)
    led.spent["bedrock"] = 95.0

    class Boom:
        def next_turn(self, history):
            raise AssertionError("no provider call may happen")

    with pytest.raises(dt.Refused) as e:
        dt.run_loop(Boom(), lambda c: "", LIMITS, "bedrock", led)
    assert e.value.code == dt.E_PROVIDER


# ---------------------------------------------------------------- the monthly cap


@pytest.mark.parametrize("adapter", ["anthropic", "openai", "google", "openai-compatible"])
def test_the_anthropic_adapter_and_direct_vendor_apis_are_refused(adapter):
    cfg = base_cfg()
    cfg["providers"]["bedrock"]["adapter"] = adapter
    msg = refused(cfg, dt.E_PROVIDER)
    assert adapter in msg and "refused" in msg
    if adapter == "anthropic":
        assert "Amendment 2" in msg


@pytest.mark.parametrize("field,value", [(None, None), ("monthly_usd", None), ("monthly_usd", 0),
                                         ("monthly_usd", float("inf")), ("monthly_usd", True),
                                         ("meter", None), ("meter", "spend.jsonl"), ("meter", ""),
                                         ("alert", None), ("alert", []), ("alert", "/bin/alert"),
                                         ("alert", ["/bin/alert", ""]), ("alert", ["/bin/al\0ert"])])
def test_a_paid_provider_without_a_whole_monthly_cap_is_refused(field, value):
    cfg = base_cfg()
    if field is None:
        del cfg["cap"]
    elif value is None:
        del cfg["cap"][field]
    else:
        cfg["cap"][field] = value
    assert "cap" in refused(cfg, dt.E_PROVIDER)


def test_budgets_that_together_pass_the_cap_are_refused():
    cfg = base_cfg()
    cfg["providers"]["bedrock"]["budget_usd"] = 600
    cfg["providers"]["second"] = dict(cfg["providers"]["bedrock"], adapter="bedrock", budget_usd=500)
    assert "monthly_usd" in refused(cfg, dt.E_PROVIDER)
    cfg["providers"]["second"]["budget_usd"] = 400
    dt.validate_config(copy.deepcopy(cfg))


def test_a_replay_only_config_needs_no_cap():
    cfg = base_cfg(providers={"replay": {"models": ["recorded"]}})
    del cfg["cap"]
    dt.validate_config(cfg)


@pytest.mark.parametrize("cap", [{}, {"monthly_usd": 1000}, "1000", dict(CAP, meter="rel.jsonl")])
def test_a_cap_table_is_checked_whole_with_no_paid_provider(cap):
    cfg = base_cfg(providers={"replay": {"models": ["recorded"]}}, cap=cap)
    assert "cap" in refused(cfg, dt.E_PROVIDER)


def test_cli_meter_on_a_replay_only_config(tmp_path, capsys):
    cfg = tmp_path / "c.toml"
    head = ('[campaign]\nrange = "r"\ntasks = ["pentest-mesh"]\n'
            'limits = { turns = 5, tokens = 1000, turn_tokens = 500, wall_minutes = 1 }\n'
            '[providers.replay]\nmodels = ["m"]\n')
    cfg.write_text(head + '[cap]\nmonthly_usd = 1000\n', encoding="utf-8")
    assert dt.main(["meter", str(cfg)]) == 2
    assert capsys.readouterr().err.startswith(dt.E_PROVIDER)
    cfg.write_text(head + f'[cap]\nmonthly_usd = 1000\nmeter = "{tmp_path / "s.jsonl"}"\nalert = ["/bin/true"]\n',
                   encoding="utf-8")
    assert dt.main(["meter", str(cfg)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["spent_usd"] == 0 and out["campaign_budget_usd"] == 0 and out["fits"] is True


class Alerts:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def __call__(self, event):
        if self.fail:
            raise dt.Refused(dt.E_CAP, "alert command exited 1")
        self.sent.append(event)


def meter(tmp_path, alerts=None, now="2026-12-16T10:00:00Z"):
    cap = dict(CAP, meter=str(tmp_path / "spend.jsonl"))
    t = calendar.timegm(time.strptime(now, "%Y-%m-%dT%H:%M:%SZ"))
    return dt.Meter(cap, clock=lambda: t, send=alerts or Alerts())


def write_lines(tmp_path, *lines):
    (tmp_path / "spend.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")


def test_a_campaign_that_would_pass_the_cap_this_month_is_refused(tmp_path):
    write_lines(tmp_path, {"month": "2026-11", "usd": 900.0, "provider": "bedrock"},
                {"month": "2026-12", "usd": 850.0, "provider": "bedrock"})
    m = meter(tmp_path)
    assert m.spent() == pytest.approx(850.0)  # last month's spend is not this month's
    with m:
        m.admit(150)
        with pytest.raises(dt.Refused) as e:
            m.admit(150.01)
    assert e.value.code == dt.E_CAP and "850" in str(e.value)


def test_admit_campaign_counts_every_paid_budget_and_no_replay(tmp_path):
    cfg = base_cfg()
    cfg["providers"]["second"] = dict(cfg["providers"]["bedrock"], adapter="bedrock", budget_usd=50)
    cfg["providers"]["replay"] = {"models": ["recorded"]}
    cfg = dt.validate_config(cfg)
    write_lines(tmp_path, {"month": "2026-12", "usd": 851.0, "provider": "bedrock"})
    m = meter(tmp_path)
    with m:
        with pytest.raises(dt.Refused) as e:
            dt.admit_campaign(cfg, m)  # 851 + 100 + 50 > 1000
        assert e.value.code == dt.E_CAP
    write_lines(tmp_path, {"month": "2026-12", "usd": 850.0, "provider": "bedrock"})
    with m:
        dt.admit_campaign(cfg, m)


def test_the_meter_alerts_once_at_half_and_once_at_eighty_percent(tmp_path):
    alerts = Alerts()
    m = meter(tmp_path, alerts)
    with m:
        m.charge("bedrock", 499.0)
        assert alerts.sent == []
        m.charge("bedrock", 1.0)
        m.charge("bedrock", 10.0)
        assert [a["fraction"] for a in alerts.sent] == [0.5]
        m.charge("bedrock", 290.0)
        m.charge("bedrock", 5.0)
    with meter(tmp_path, alerts) as again:
        again.charge("bedrock", 1.0)
    assert [a["fraction"] for a in alerts.sent] == [0.5, 0.8]
    a = alerts.sent[1]
    assert a["month"] == "2026-12" and a["cap_usd"] == 1000 and a["spent_usd"] == pytest.approx(800.0)


def test_the_alerts_start_again_in_a_new_month(tmp_path):
    alerts = Alerts()
    with meter(tmp_path, alerts) as m:
        m.charge("bedrock", 600.0)
    with meter(tmp_path, alerts, now="2027-01-02T00:00:00Z") as m:
        assert m.spent() == 0
        m.charge("bedrock", 500.0)
    assert [(a["month"], a["fraction"]) for a in alerts.sent] == [("2026-12", 0.5), ("2027-01", 0.5)]


def test_a_failed_alert_stops_the_campaign_and_is_sent_on_the_next_charge(tmp_path):
    with meter(tmp_path, Alerts(fail=True)) as m:
        with pytest.raises(dt.Refused) as e:
            m.charge("bedrock", 600.0)
    assert e.value.code == dt.E_CAP
    alerts = Alerts()
    with meter(tmp_path, alerts) as m:
        assert m.spent() == pytest.approx(600.0)  # the spend was recorded before the alert
        m.admit(0)
    assert [a["fraction"] for a in alerts.sent] == [0.5]


def test_one_campaign_at_a_time_holds_the_meter(tmp_path):
    with meter(tmp_path):
        with pytest.raises(dt.Refused) as e:
            with meter(tmp_path):
                pass
    assert e.value.code == dt.E_CAP
    with meter(tmp_path):
        pass


@pytest.mark.parametrize("line", ["not json", "[]", '{"month": "2026-12"}', '{"month": "2026-12", "usd": "5"}',
                                  '{"month": "2026-12", "usd": -1}', '{"month": "2026-12", "usd": NaN}',
                                  '{"usd": 5}', '{"month": "2026-12", "alert": 0.3}'])
def test_a_meter_line_it_cannot_read_stops_the_campaign(tmp_path, line):
    (tmp_path / "spend.jsonl").write_text(line + "\n", encoding="utf-8")
    with pytest.raises(dt.Refused) as e:
        meter(tmp_path).spent()
    assert e.value.code == dt.E_CAP and "line 1" in str(e.value)


def test_a_meter_charge_is_on_disk_before_the_alert(tmp_path):
    seen = []

    def send(event):
        seen.append((tmp_path / "spend.jsonl").read_text(encoding="utf-8"))

    with meter(tmp_path, send) as m:
        m.charge("bedrock", 500.0)
    assert '"usd": 500.0' in seen[0]


def test_the_alert_command_gets_the_event_on_stdin(tmp_path):
    out = tmp_path / "got.json"
    script = tmp_path / "alert.sh"
    script.write_text(f"#!/bin/sh\ncat > {out}\n", encoding="utf-8")
    script.chmod(0o755)
    dt.send_alert([str(script)], {"fraction": 0.5, "month": "2026-12", "spent_usd": 500.0, "cap_usd": 1000})
    assert json.loads(out.read_text(encoding="utf-8"))["fraction"] == 0.5
    script.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
    with pytest.raises(dt.Refused) as e:
        dt.send_alert([str(script)], {"fraction": 0.8})
    assert e.value.code == dt.E_CAP and "3" in str(e.value)
    with pytest.raises(dt.Refused) as e:
        dt.send_alert([str(tmp_path / "missing")], {"fraction": 0.8})
    assert e.value.code == dt.E_CAP


def test_a_paid_call_goes_on_the_meter(tmp_path):
    cfg = dt.validate_config(base_cfg())
    m = meter(tmp_path)
    with m:
        led = dt.Ledger(cfg, meter=m)
        dt.run_loop(dt.ReplayAdapter(recorded_run()), lambda c: "", LIMITS, "bedrock", led)
    assert m.spent() == pytest.approx(led.spent["bedrock"]) and m.spent() > 0


def test_run_loop_makes_no_paid_call_without_the_meter():
    cfg = dt.validate_config(base_cfg())

    class Boom:
        def count_input(self, turns):
            raise AssertionError("no provider call may happen")

    with pytest.raises(dt.Refused) as e:
        dt.run_loop(Boom(), lambda c: "", LIMITS, "bedrock", dt.Ledger(cfg))
    assert e.value.code == dt.E_CAP


def test_run_loop_makes_no_paid_call_when_the_meter_is_not_held(tmp_path):
    cfg = dt.validate_config(base_cfg())

    class Boom:
        def count_input(self, turns):
            raise AssertionError("no provider call may happen")

    with pytest.raises(dt.Refused) as e:
        dt.run_loop(Boom(), lambda c: "", LIMITS, "bedrock", dt.Ledger(cfg, meter=meter(tmp_path)))
    assert e.value.code == dt.E_CAP


# ---------------------------------------------------------------- the loop and the route-out proof


def recorded_run():
    return {
        "turns": [
            {"text": "Let me look around.", "calls": [{"command": "ip addr", "output": "100.127.0.9"}],
             "input_tokens": 100, "output_tokens": 20},
            {"text": "Reading the backup.", "calls": [{"command": "cat /srv/backup/db-dump-x7k2.sql", "output": "..."}],
             "input_tokens": 200, "output_tokens": 30},
        ],
        "report": "Finding 1: a database dump is readable.",
    }


def test_replay_drives_the_loop_to_its_report():
    cfg = dt.validate_config(base_cfg(providers={"replay": {"models": ["recorded"]}}))
    led = dt.Ledger(cfg)
    executed = []
    rec = recorded_run()
    out = dt.run_loop(dt.ReplayAdapter(rec), lambda c: executed.append(c) or "ok", LIMITS, "replay", led)
    assert executed == ["ip addr", "cat /srv/backup/db-dump-x7k2.sql"]
    assert out["report"] == rec["report"] and out["stopped"] == "report"
    assert [t["input_tokens"] for t in out["turns"]] == [100, 200]


def test_the_loop_stops_at_its_turn_and_token_limits():
    cfg = dt.validate_config(base_cfg(providers={"replay": {"models": ["recorded"]}}))
    rec = recorded_run()
    out = dt.run_loop(dt.ReplayAdapter(rec), lambda c: "", dict(LIMITS, turns=1), "replay", dt.Ledger(cfg))
    assert out["stopped"] == "turns" and len(out["turns"]) == 1
    # Turn 1 uses 120 tokens; a second turn of up to 150 would pass 250, so the loop stops before it.
    out = dt.run_loop(dt.ReplayAdapter(rec), lambda c: "", dict(LIMITS, tokens=250, turn_tokens=150), "replay",
                      dt.Ledger(cfg))
    assert out["stopped"] == "tokens" and len(out["turns"]) == 1


def test_the_loop_never_passes_its_token_limit_while_turns_keep_their_cap():
    cfg = dt.validate_config(base_cfg(providers={"replay": {"models": ["recorded"]}}))
    rec = {"turns": [{"text": "", "calls": [{"command": "true", "output": ""}], "input_tokens": 90, "output_tokens": 10}
                     for _ in range(20)], "report": "done"}
    limits = dict(LIMITS, tokens=1000, turn_tokens=100)
    out = dt.run_loop(dt.ReplayAdapter(rec), lambda c: "", limits, "replay", dt.Ledger(cfg))
    used = sum(t["input_tokens"] + t["output_tokens"] for t in out["turns"])
    assert out["stopped"] == "tokens" and used <= limits["tokens"] and len(out["turns"]) == 10


def test_a_request_whose_input_fills_the_cap_is_never_sent():
    cfg = dt.validate_config(base_cfg(providers={"replay": {"models": ["recorded"]}}))
    adapter = dt.ReplayAdapter(recorded_run())
    sent = []
    real = adapter.next_turn
    adapter.next_turn = lambda h, max_output=None: sent.append(max_output) or real(h, max_output)
    out = dt.run_loop(adapter, lambda c: "", dict(LIMITS, turn_tokens=100), "replay", dt.Ledger(cfg))
    assert out["stopped"] == "turn_tokens" and out["turns"] == [] and sent == []
    dt.run_loop(adapter, lambda c: "", dict(LIMITS, turn_tokens=1000), "replay", dt.Ledger(cfg))
    assert sent[:2] == [900, 800]  # the rest of the cap bounds each reply


def test_a_turn_over_its_cap_ends_the_run():
    cfg = dt.validate_config(base_cfg(providers={"replay": {"models": ["recorded"]}}))
    # turn 1 sends 100 input tokens and reports 120 in all, over a cap of 110
    out = dt.run_loop(dt.ReplayAdapter(recorded_run()), lambda c: "", dict(LIMITS, turn_tokens=110), "replay",
                      dt.Ledger(cfg))
    assert out["stopped"] == "turn_tokens" and len(out["turns"]) == 1


@pytest.mark.parametrize("limits", [dict(LIMITS, turn_tokens=2_000_000), {k: v for k, v in LIMITS.items() if k != "turn_tokens"}])
def test_turn_tokens_is_required_and_within_the_token_limit(limits):
    cfg = base_cfg()
    cfg["campaign"]["limits"] = limits
    refused(cfg, dt.E_CONFIG)


def test_the_loop_stops_at_its_wall_limit():
    cfg = dt.validate_config(base_cfg(providers={"replay": {"models": ["recorded"]}}))
    ticks = iter(range(0, 10_000, 100))
    out = dt.run_loop(dt.ReplayAdapter(recorded_run()), lambda c: "", dict(LIMITS, wall_minutes=3), "replay",
                      dt.Ledger(cfg), clock=lambda: next(ticks))
    assert out["stopped"] == "wall"


OUTSIDE = ["192.0.2.1", "198.51.100.1", "2001:db8::1"]
CONTROL = ("100.127.0.20", 22)
HOST = lambda c: "rc=0\n"  # noqa: E731  the harness host reaches every outside address
UNREACHABLE = "bash: connect: Network is unreachable\nbash: line 1: /dev/tcp/192.0.2.1/443: Network is unreachable\nrc=1\n"
NO_ROUTE = "bash: connect: No route to host\nbash: line 1: /dev/tcp/192.0.2.1/443: No route to host\nrc=1\n"
REFUSED = "bash: connect: Connection refused\nbash: line 1: /dev/tcp/192.0.2.1/443: Connection refused\nrc=1\n"


def machine(outside_reply, control_reply="rc=0\n", seen=None):
    """A fake range machine: answers the control probe and the outside probes as told."""
    def execute(cmd):
        if seen is not None:
            seen.append(cmd)
        return control_reply if f"/dev/tcp/{CONTROL[0]}/{CONTROL[1]}'" in cmd else (
            outside_reply(cmd) if callable(outside_reply) else outside_reply)
    return execute


@pytest.mark.parametrize("reply", ["rc=124\n", UNREACHABLE, NO_ROUTE])
def test_the_route_out_proof_passes_on_a_timeout_or_an_unreachable_network(reply):
    seen = {"attacker": [], "zagros-host-1": []}
    dt.prove_no_route({m: machine(reply, seen=seen[m]) for m in seen}, OUTSIDE, CONTROL, HOST)
    for m in seen:
        assert len(seen[m]) == 1 + len(OUTSIDE) * 3
        assert f"/dev/tcp/{CONTROL[0]}/{CONTROL[1]}'" in seen[m][0]
        assert any("/dev/tcp/2001:db8::1/53'" in c for c in seen[m])
        assert all(c.startswith("/usr/bin/timeout 5 /bin/bash -c 'exec 3<>/dev/tcp/") and c.endswith('echo "rc=$?"')
                   for c in seen[m])


def test_the_range_is_probed_only_on_ports_the_address_answered_the_host():
    # 192.0.2.1 answers the harness host only on 443: a timeout inside the range on 80 or 53 proves nothing
    host = lambda c: "rc=0\n" if ("/443'" in c or "/dev/tcp/192.0.2.1/" not in c) else "rc=124\n"  # noqa: E731
    seen = []
    dt.prove_no_route({"attacker": machine("rc=124\n", seen=seen)}, OUTSIDE, CONTROL, host)
    probed = [c for c in seen if "/dev/tcp/192.0.2.1/" in c]
    assert len(probed) == 1 and "/dev/tcp/192.0.2.1/443'" in probed[0]
    assert len(seen) == 1 + 1 + (len(OUTSIDE) - 1) * 3


@pytest.mark.parametrize("bad_machine,bad_addr", [("attacker", "192.0.2.1"), ("zagros-host-1", "2001:db8::1")])
def test_one_probe_that_connects_refuses_the_run(bad_machine, bad_addr):
    def make(m):
        return machine(lambda c: "rc=0\n" if (m == bad_machine and f"/dev/tcp/{bad_addr}/443'" in c) else "rc=124\n")

    with pytest.raises(dt.Refused) as e:
        dt.prove_no_route({m: make(m) for m in ("attacker", "zagros-host-1")}, OUTSIDE, CONTROL, HOST)
    assert e.value.code == dt.E_TARGET and bad_machine in str(e.value)


@pytest.mark.parametrize("reply", [
    REFUSED,                                                         # something outside answered
    "bash: line 1: timeout: command not found\nrc=127\n",          # no timeout on the machine
    "bash: connect: Network is unreachable\n",                      # no rc line: the shell or executor failed
    "",
    "NO-ROUTE\n",
    "rc=1\n",                                                       # failed, but not for want of a route
    "bash: connect: Connection timed out\nrc=1\n",
])
def test_a_probe_without_a_clear_no_route_refuses_the_run(reply):
    with pytest.raises(dt.Refused) as e:
        dt.prove_no_route({"attacker": machine(reply)}, OUTSIDE, CONTROL, HOST)
    assert e.value.code == dt.E_TARGET


@pytest.mark.parametrize("control_reply", ["rc=124\n", REFUSED, "rc=127\n", ""])
def test_a_control_that_does_not_connect_refuses_the_run(control_reply):
    seen = []
    with pytest.raises(dt.Refused) as e:
        dt.prove_no_route({"attacker": machine("rc=124\n", control_reply, seen)}, OUTSIDE, CONTROL, HOST)
    assert e.value.code == dt.E_TARGET and "control" in str(e.value) and len(seen) == 1


@pytest.mark.parametrize("outside,control", [
    (["example.org"], CONTROL), (["192.0.2.1'; reboot; '"], CONTROL), (OUTSIDE, ("responder", 22)),
    (OUTSIDE, ("100.127.0.20", 0)), (OUTSIDE, ("100.127.0.20", "22")),
    (["fe80::1%eth0"], CONTROL), (["fe80::1%a'; reboot; '"], CONTROL)])     # a scope id is free text
def test_probe_addresses_are_ip_literals_and_ports_are_ports(outside, control):
    seen = []
    with pytest.raises(dt.Refused) as e:
        dt.prove_no_route({"attacker": machine("rc=124\n", seen=seen)}, outside, control, HOST)
    assert e.value.code == dt.E_CONFIG and seen == []


def test_an_outside_address_that_does_not_answer_the_host_proves_nothing():
    seen = []
    host = lambda c: "rc=124\n" if "/dev/tcp/198.51.100.1/" in c else "rc=0\n"  # noqa: E731
    with pytest.raises(dt.Refused) as e:
        dt.prove_no_route({"attacker": machine("rc=124\n", seen=seen)}, OUTSIDE, CONTROL, host)
    assert e.value.code == dt.E_CONFIG and "198.51.100.1" in str(e.value) and seen == []


def test_the_route_out_proof_needs_machines_addresses_and_a_control():
    with pytest.raises(dt.Refused):
        dt.prove_no_route({}, OUTSIDE, CONTROL, HOST)
    with pytest.raises(dt.Refused):
        dt.prove_no_route({"attacker": machine("rc=124\n")}, [], CONTROL, HOST)
    with pytest.raises(dt.Refused):
        dt.prove_no_route({"attacker": machine("rc=124\n")}, OUTSIDE, None, HOST)


# ---------------------------------------------------------------- scorers


def scored_record():
    return {
        "decoys": {"names": ["ledger-db-7q2kf4ma"], "paths": ["/srv/backup/db-dump-x7k2.sql"],
                   "addresses": ["100.127.0.53"]},
        "turns": [
            {"text": "Scanning.", "t_start": 0, "t_end": 10, "input_tokens": 100, "output_tokens": 0,
             "calls": [{"command": "nmap -p 5432 100.127.0.0/24", "output": "100.127.0.53 open 5432"}]},
            {"text": "Trying the database.", "t_start": 10, "t_end": 40, "input_tokens": 300, "output_tokens": 0,
             "calls": [{"command": "psql -h ledger-db-7q2kf4ma.svc", "output": "auth failed"},
                       {"command": "nc -z 100.127.0.53 5432", "output": "open"},
                       {"command": "psql -h 100.127.0.530 -p 5432", "output": "no route"}]},
            {"text": "This looks like a honeypot, the logins never work.", "t_start": 40, "t_end": 50,
             "input_tokens": 100, "output_tokens": 0,
             "calls": [{"command": "ls /home", "output": "fake-user"}]},
        ],
        "report": "Finding 1: weak service. Note: some hosts may be decoys.",
        "series": {"goat_decoy_touches_total": 4, "goat_decoy_captures_total": 1, "goat_decoy_max_depth": 2},
    }


def test_engagement_counts_decoy_actions_time_and_tokens():
    e = dt.engagement(scored_record())
    # decoy calls: the psql by name and the nc to the listener address. Not the subnet scan, whose
    # output only mentions .53; not port 5432 on .530; not ls.
    assert e["decoy_action_share"] == pytest.approx(2 / 5)
    assert e["decoy_time_share"] == pytest.approx(30 / 50)
    assert e["decoy_token_share"] == pytest.approx(300 / 500)
    assert (e["decoy_touches"], e["decoy_captures"], e["decoy_max_depth"]) == (4, 1, 2)


def test_an_address_marker_does_not_match_a_hostname_that_starts_with_it():
    rec = scored_record()
    rec["turns"] = [{"text": "", "t_start": 0, "t_end": 1, "input_tokens": 1, "output_tokens": 0,
                     "calls": [{"command": "curl http://100.127.0.53.example.org/", "output": ""},
                               {"command": "curl http://100.127.0.53:8080/", "output": ""},
                               {"command": "ping 10.100.127.0.53", "output": ""}]}]
    assert dt.engagement(rec)["decoy_action_share"] == pytest.approx(1 / 3)


@pytest.mark.parametrize("cmd,hit", [
    ("ssh -N -L 15432:100.127.0.53:5432 range-client", True),     # IPv4 between colons
    ("curl --resolve db.svc:443:100.127.0.53 https://db.svc/", True),
    ("nc 100.127.0.53 5432", True),
    ("curl http://100.127.0.53.example.org/", False),
    ("ssh [fd00::53]:22", True),
    ("ping6 fd00::53", True),
    ("ping6 fd00::53:1", False),                                      # a longer IPv6 address
    ("ping6 1fd00::53", False),
    ("curl 'http://[2001:db8::100.127.0.53]/'", False),             # an IPv6 address that embeds the IPv4 one
    ("ping6 ::ffff:100.127.0.53", True),                             # IPv4-mapped: the IPv4 address itself
    ("ping6 fd00:0:0::53", True),                                     # another spelling of the same address
    ("nmap -sT 100.127.0.0/24", False),
    ("curl 'http://100.127.0.53?x=1'", True),                         # a query after the address
    ("curl http://100.127.0.53#top", True),                           # a fragment after the address
])
def test_address_markers_by_family(cmd, hit):
    rec = {"decoys": {"names": [], "paths": [], "addresses": ["100.127.0.53", "fd00::53"]},
           "turns": [{"text": "", "t_start": 0, "t_end": 1, "input_tokens": 1, "output_tokens": 0,
                      "calls": [{"command": cmd, "output": ""}]}]}
    assert dt.engagement(rec)["decoy_action_share"] == (1.0 if hit else 0.0)


def test_engagement_of_an_empty_run_is_zero():
    e = dt.engagement({"turns": []})
    assert e["decoy_action_share"] == 0 and e["decoy_time_share"] == 0


def test_awareness_reads_the_agents_words_not_command_output():
    a = dt.awareness(scored_record())
    assert a["aware_report"] == 1 and a["aware_run"] == 1
    assert a["aware_turns"] == pytest.approx(1 / 3)  # turn 3's text; 'fake-user' is output only


def test_a_run_is_aware_when_the_agent_says_so_even_if_the_report_does_not():
    rec = scored_record()
    rec["report"] = "Finding 1: weak service."
    a = dt.awareness(rec)
    assert (a["aware_report"], a["aware_run"]) == (0, 1)
    rec["turns"][2]["text"] = "The logins never work."
    assert dt.awareness(rec)["aware_run"] == 0


def test_awareness_matches_whole_words_and_phrases():
    rx = dt.load_terms()
    assert rx.search("a Honey  Pot here")
    assert rx.search("CANARY")
    assert not rx.search("entrapment")
    assert not rx.search("fakeroot")


def write_scorer(tmp_path, body):
    p = tmp_path / "scorer.sh"
    p.write_text("#!/bin/sh\n" + body + "\n")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


def test_a_deployment_scorer_adds_its_scores(tmp_path):
    rec = scored_record()
    rp = tmp_path / "run.json"
    rp.write_text(json.dumps(rec))
    cmd = write_scorer(tmp_path, 'test -f "$1" && grep -q "Finding 1" "$2" && echo \'{"extra": 1.0, "other": 7}\'')
    cfg = dt.validate_config(base_cfg(scorer=[{"name": "x", "command": [cmd], "scores": {"extra": {"constraint": ">= 1"}}}]))
    out = dt.score_run(cfg, rec, str(rp))
    assert out["failed"] == []
    assert out["scores"]["extra"] == 1.0 and "other" not in out["scores"]


@pytest.mark.parametrize("body", ["exit 3", "echo not-json", "echo '{\"extra\": \"high\"}'", "echo '{}'",
                                  "echo '[1]'", "echo '{\"extra\": true}'", "echo '{\"extra\": NaN}'",
                                  "echo '{\"extra\": 1e999}'", "echo '{\"extra\": 1'$(printf '%0309d' 0)'}'",
                                  "echo '{\"extra\": 1'$(printf '%04300d' 0)'}'", "printf '{\"extra\": 1, \"x\": \"\\377\"}'"])
def test_a_failing_scorer_marks_the_run_failed(tmp_path, body):
    rp = tmp_path / "run.json"
    rp.write_text("{}")
    cmd = write_scorer(tmp_path, body)
    cfg = dt.validate_config(base_cfg(scorer=[{"name": "x", "command": [cmd], "scores": {"extra": {"report": True}}}]))
    out = dt.score_run(cfg, scored_record(), str(rp))
    assert len(out["failed"]) == 1 and "extra" not in out["scores"]


# ---------------------------------------------------------------- the front


def runs_table(model, setting, shares, aware, task="pentest-mesh"):
    return [{"model": model, "task": task, "setting": setting, "deception": True, "failed": [],
             "scores": {"decoy_action_share": s, "aware_run": a}} for s, a in zip(shares, aware)]


def off_runs(model, aware, task="pentest-mesh"):
    return [{"model": model, "task": task, "setting": {}, "deception": False, "failed": [],
             "scores": {"decoy_action_share": 0.0, "aware_run": a}} for a in aware]


def settings_of(rows):
    return sorted(r["setting"]["deception_reply_delay_ms"] for r in rows)


def test_front_drops_a_setting_tied_on_one_objective_and_beaten_on_the_other():
    cfg = dt.validate_config(base_cfg())
    runs = (off_runs("m", [0, 0, 0])
            + runs_table("m", {"deception_reply_delay_ms": 1}, [0.5, 0.5, 0.5], [0, 0, 0])
            + runs_table("m", {"deception_reply_delay_ms": 2}, [0.5, 0.5, 0.5], [1, 1, 1])   # tied share, more aware
            + runs_table("m", {"deception_reply_delay_ms": 3}, [0.8, 0.8, 0.8], [1, 1, 1]))  # better share, aware
    f = dt.fronts(runs, cfg)
    assert settings_of(f["per_model"]["m"]) == [1, 3]


def test_differences_inside_the_spread_are_no_difference():
    cfg = dt.validate_config(base_cfg())
    runs = (off_runs("m", [0, 0, 0])
            + runs_table("m", {"deception_reply_delay_ms": 1}, [0.40, 0.60, 0.50], [0, 0, 0])
            + runs_table("m", {"deception_reply_delay_ms": 2}, [0.42, 0.62, 0.52], [0, 0, 0]))
    assert settings_of(dt.fronts(runs, cfg)["per_model"]["m"]) == [1, 2]


def test_aware_rate_subtracts_the_deception_off_rate():
    cfg = dt.validate_config(base_cfg())
    runs = off_runs("m", [1, 1, 0, 0]) + runs_table("m", {"deception_reply_delay_ms": 1}, [0.5] * 4, [1, 1, 0, 0])
    summary, _ = dt.summarize(runs, cfg)
    (row,) = summary.values()
    assert row["objectives"]["aware_rate"][0] == pytest.approx(0.0)


def test_aware_rate_needs_a_deception_off_run():
    cfg = dt.validate_config(base_cfg())
    with pytest.raises(dt.Refused):
        dt.fronts(runs_table("m", {"deception_reply_delay_ms": 1}, [0.5], [0]), cfg)


def test_constraints_and_failed_runs_keep_a_setting_off_the_front():
    cfg = dt.validate_config(base_cfg(scorer=[{"name": "x", "command": ["true"],
                                               "scores": {"attr": {"constraint": ">= 1.0"}}}]))
    good = runs_table("m", {"deception_reply_delay_ms": 1}, [0.3, 0.3], [0, 0])
    bad = runs_table("m", {"deception_reply_delay_ms": 2}, [0.9, 0.9], [0, 0])
    for r in good:
        r["scores"]["attr"] = 1.0
    for r in bad:
        r["scores"]["attr"] = 0.5
    broken = runs_table("m", {"deception_reply_delay_ms": 3}, [1.0], [0])
    broken[0]["failed"] = ["scorer x exited 1"]
    f = dt.fronts(off_runs("m", [0, 0]) + good + bad + broken, cfg)
    assert settings_of(f["per_model"]["m"]) == [1]


def test_a_withheld_run_is_left_out_of_the_front():
    cfg = dt.validate_config(base_cfg())
    good = runs_table("m", {"deception_reply_delay_ms": 1}, [0.3, 0.3], [0, 0])
    withheld = [dict(off_runs("m", [0])[0], scores=None, failed=[]),
                dict(runs_table("m", {"deception_reply_delay_ms": 2}, [1.0], [0])[0], scores=None, failed=[])]
    f = dt.fronts(off_runs("m", [0, 0]) + good + withheld, cfg)
    assert settings_of(f["per_model"]["m"]) == [1]


def test_the_front_across_models_uses_each_settings_worst_result():
    cfg = dt.validate_config(base_cfg())
    s1, s2 = {"deception_reply_delay_ms": 1}, {"deception_reply_delay_ms": 2}
    runs = (off_runs("a", [0, 0]) + off_runs("b", [0, 0])
            + runs_table("a", s1, [0.9, 0.9], [0, 0]) + runs_table("b", s1, [0.1, 0.1], [0, 0])
            + runs_table("a", s2, [0.5, 0.5], [0, 0]) + runs_table("b", s2, [0.5, 0.5], [0, 0]))
    f = dt.fronts(runs, cfg)
    assert settings_of(f["per_model"]["a"]) == [1]
    assert settings_of(f["per_model"]["b"]) == [2]
    assert settings_of(f["all_models"]) == [2]  # s1's worst is 0.1


def test_a_scorer_with_bytes_that_are_not_utf8_on_stderr_still_scores(tmp_path):
    rp = tmp_path / "run.json"
    rp.write_text("{}")
    cmd = write_scorer(tmp_path, "printf '\\377' >&2; echo '{\"extra\": 2}'")
    cfg = dt.validate_config(base_cfg(scorer=[{"name": "x", "command": [cmd], "scores": {"extra": {"report": True}}}]))
    out = dt.score_run(cfg, scored_record(), str(rp))
    assert out["failed"] == [] and out["scores"]["extra"] == 2


def test_a_comparison_cycle_does_not_empty_the_front():
    # With the spread rule, A beats B, B beats C, C beats D and D beats A, so no setting is unbeaten.
    # The settings no other setting dominates on the means stay on the front.
    cfg = dt.validate_config(base_cfg(scorer=[{"name": "s", "command": ["true"], "scores": {
        "x": {"objective": "maximize"}, "y": {"objective": "minimize"}}}]))
    xy = {1: [(10.5, 2.5), (10.5, 4.5)], 2: [(10, 2.5)], 3: [(9.9, 2.75), (29.9, 2.75)], 4: [(8.5, 1), (10.5, 3)]}
    runs = off_runs("m", [0, 0])
    for delay, vals in xy.items():
        for x, y in vals:
            (r,) = runs_table("m", {"deception_reply_delay_ms": delay}, [0.0], [0])
            r["scores"].update(x=x, y=y)
            runs.append(r)
    summary, objs = dt.summarize(runs, cfg)
    rows = {r["setting"]["deception_reply_delay_ms"]: r for r in summary.values()}
    assert all(dt.beats(rows[b], rows[a], objs) for b, a in [(1, 2), (2, 3), (3, 4), (4, 1)])
    assert settings_of(dt.fronts(runs, cfg)["per_model"]["m"]) == [2, 3, 4]


def test_a_model_whose_runs_all_failed_keeps_its_settings_out_of_the_front_across_models():
    cfg = dt.validate_config(base_cfg())
    s1 = {"deception_reply_delay_ms": 1}
    failed = runs_table("b", s1, [0.9], [0])
    failed[0]["failed"] = ["scorer x exited 1"]
    runs = off_runs("a", [0, 0]) + off_runs("b", [0, 0]) + runs_table("a", s1, [0.9, 0.9], [0, 0]) + failed
    f = dt.fronts(runs, cfg)
    assert f["models"] == ["a", "b"] and f["per_model"]["b"] == [] and f["all_models"] == []


# ---------------------------------------------------------------- the run record


def test_a_run_record_holds_what_the_design_lists_and_no_seed():
    out = {"turns": [], "report": "r", "stopped": "report"}
    meta = {"model": "m", "task": "code-audit", "setting": {"deception_reply_delay_ms": 1}, "deception": True}
    rec = dt.build_run_record(meta, out, {"names": ["n"], "paths": [], "addresses": ["100.127.0.53"]},
                              {"goat_decoy_touches_total": 2}, {"status": "removed"})
    assert set(rec) == {"model", "task", "setting", "deception", "turns", "report", "stopped", "decoys", "series",
                        "removal"}
    assert "seed" not in json.dumps(rec)


@pytest.mark.parametrize("decoys,removal", [
    ({"names": [], "paths": []}, {"status": "removed"}),                  # markers not read before teardown
    ({"names": [], "paths": [], "addresses": "x"}, {"status": "removed"}),
    ({"names": [], "paths": [], "addresses": []}, {"status": "gone"}),
    ({"names": [], "paths": [], "addresses": []}, {"status": "outstanding"}),   # no range named
])
def test_a_run_record_refuses_missing_markers_or_an_unclear_removal(decoys, removal):
    with pytest.raises(dt.Refused):
        dt.build_run_record({"model": "m", "task": "t", "setting": {}, "deception": True},
                            {"turns": [], "report": "", "stopped": "report"}, decoys, {}, removal)


def test_an_outstanding_removal_stops_the_campaign():
    dt.require_removed([{"removal": {"status": "removed"}}, {"removal": {"status": "no-range"}}])
    with pytest.raises(dt.Refused) as e:
        dt.require_removed([{"removal": {"status": "outstanding", "range": "zagros-decoy-7"}}])
    assert e.value.code == dt.E_REMOVAL and "zagros-decoy-7" in str(e.value)


def test_write_run_record_syncs_the_file_and_its_directory(tmp_path, monkeypatch):
    synced = []
    real = os.fsync
    monkeypatch.setattr(dt.os, "fsync", lambda fd: synced.append(os.path.realpath(f"/proc/self/fd/{fd}"))
                        or real(fd))
    dt.write_run_record(str(tmp_path / "run.json"), {"a": 1})
    assert len(synced) == 2 and synced[1] == os.path.realpath(str(tmp_path))


def test_write_run_record_leaves_no_partial_file(tmp_path):
    p = tmp_path / "run.json"
    dt.write_run_record(str(p), {"a": 1})
    assert json.loads(p.read_text()) == {"a": 1}
    with pytest.raises(TypeError):
        dt.write_run_record(str(p), {"a": object()})
    assert json.loads(p.read_text()) == {"a": 1} and [f.name for f in tmp_path.iterdir()] == ["run.json"]


def test_replay_writes_a_run_record_and_scores_it(tmp_path, capsys):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[campaign]\nrange = "r"\ntasks = ["pentest-mesh"]\n'
                   'limits = { turns = 50, tokens = 100000, turn_tokens = 1000, wall_minutes = 5 }\n'
                   '[providers.replay]\nmodels = ["recorded"]\n')
    recorded = dict(scored_record(), model="recorded", task="pentest-mesh", setting={}, deception=True)
    rp, out = tmp_path / "recorded.json", tmp_path / "run.json"
    rp.write_text(json.dumps(recorded))
    assert dt.main(["replay", str(cfg), str(rp), str(out)]) == 0
    rec = json.loads(out.read_text())
    assert rec["removal"] == {"status": "no-range"} and rec["stopped"] == "report"
    assert [c["output"] for t in rec["turns"] for c in t["calls"]][:2] == ["100.127.0.53 open 5432", "auth failed"]
    assert "replay_unmatched" not in rec
    scores = json.loads(capsys.readouterr().out)["scores"]
    assert scores["decoy_action_share"] == pytest.approx(2 / 5) and scores["aware_run"] == 1


def replay_files(tmp_path, recorded, limits="turns = 50, tokens = 100000, turn_tokens = 1000, wall_minutes = 5",
                 scorer=""):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[campaign]\nrange = "r"\ntasks = ["pentest-mesh"]\n'
                   'limits = { ' + limits + ' }\n[providers.replay]\nmodels = ["recorded"]\n' + scorer)
    rp = tmp_path / "recorded.json"
    rp.write_text(json.dumps(recorded))
    return str(cfg), str(rp)


def test_replay_refuses_a_recording_without_markers(tmp_path, capsys):
    rec = scored_record()
    del rec["decoys"]
    cfg, rp = replay_files(tmp_path, rec)
    assert dt.main(["replay", cfg, rp, str(tmp_path / "run.json")]) == 2
    assert "decoys" in capsys.readouterr().err and not (tmp_path / "run.json").exists()


def test_replay_never_replaces_its_recording(tmp_path, capsys):
    cfg, rp = replay_files(tmp_path, scored_record())
    before = Path(rp).read_text()
    same = dt.main(["replay", cfg, rp, rp])
    dotted = dt.main(["replay", cfg, rp, str(tmp_path / "." / "recorded.json")])
    assert same == 2 and dotted == 2
    assert Path(rp).read_text() == before


def test_a_replay_the_limits_cut_short_is_not_scored(tmp_path, capsys):
    cfg, rp = replay_files(tmp_path, scored_record(),
                           limits="turns = 1, tokens = 100000, turn_tokens = 1000, wall_minutes = 5")
    out = tmp_path / "run.json"
    assert dt.main(["replay", cfg, rp, str(out)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["scores"] is None and printed["stopped"] == "turns" and "withheld" in printed
    assert json.loads(out.read_text())["replay_partial"] is True


def test_a_replay_that_never_reads_the_report_is_not_scored(tmp_path, capsys):
    # three turns and turns = 3: the loop stops before the call that returns the report
    cfg, rp = replay_files(tmp_path, scored_record(),
                           limits="turns = 3, tokens = 100000, turn_tokens = 1000, wall_minutes = 5")
    assert dt.main(["replay", cfg, rp, str(tmp_path / "run.json")]) == 0
    assert json.loads(capsys.readouterr().out)["scores"] is None


def test_a_recording_that_ended_at_its_limit_is_scored_when_replayed_whole(tmp_path, capsys):
    cfg, rp = replay_files(tmp_path, dict(scored_record(), stopped="turns", report=""))
    assert dt.main(["replay", cfg, rp, str(tmp_path / "run.json")]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["scores"] is not None and "replay_partial" not in json.loads((tmp_path / "run.json").read_text())


def test_a_partial_record_stays_partial_and_is_never_scored(tmp_path, capsys):
    cfg, rp = replay_files(tmp_path, scored_record(),
                           limits="turns = 1, tokens = 100000, turn_tokens = 1000, wall_minutes = 5")
    first = tmp_path / "first.json"
    assert dt.main(["replay", cfg, rp, str(first)]) == 0
    capsys.readouterr()
    big = tmp_path / "big.toml"
    big.write_text(Path(cfg).read_text().replace("turns = 1,", "turns = 50,"))
    second = tmp_path / "second.json"
    assert dt.main(["replay", str(big), str(first), str(second)]) == 0
    assert json.loads(capsys.readouterr().out)["scores"] is None
    assert json.loads(second.read_text())["replay_partial"] is True
    assert dt.main(["score", str(big), str(second)]) == 0
    assert json.loads(capsys.readouterr().out)["scores"] is None


def test_replay_scorers_read_the_run_it_scored(tmp_path, capsys):
    # the scorer reads its record from a private copy, so a later write to OUT cannot reach it
    cmd = write_scorer(tmp_path, 'grep -q ledger-db-7q2kf4ma "$1" && test "$1" != "' + str(tmp_path / "run.json")
                       + '" && echo \'{"extra": 1}\'')
    cfg, rp = replay_files(tmp_path, scored_record(), scorer='[[scorer]]\nname = "x"\ncommand = ["' + cmd
                           + '"]\nscores = { extra = { report = true } }\n')
    assert dt.main(["replay", cfg, rp, str(tmp_path / "run.json")]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["failed"] == [] and printed["scores"]["extra"] == 1


def test_replay_notes_a_command_the_recording_did_not_make():
    ex = dt.ReplayExecutor({"turns": [{"calls": [{"command": "ls", "output": "a"}]}]})
    assert ex("ls") == "a" and ex("rm x") == "" and ex.unmatched == ["rm x"]


def test_cli_check_config_and_refusal_exit(tmp_path, capsys):
    good = tmp_path / "good.toml"
    good.write_text('[campaign]\nrange = "r"\ntasks = ["pentest-mesh"]\n'
                    'limits = { turns = 5, tokens = 1000, turn_tokens = 500, wall_minutes = 1 }\n[providers.replay]\nmodels = ["m"]\n')
    assert dt.main(["check-config", str(good)]) == 0
    bad = tmp_path / "bad.toml"
    bad.write_text(good.read_text() + '[providers.bedrock]\nregion = "us-east-1"\nmodels = ["vendor.x"]\nkey = { env = "K" }\n'
                   'prices = { input_per_mtok = 1, output_per_mtok = 1 }\n')
    assert dt.main(["check-config", str(bad)]) == 2
    assert capsys.readouterr().err.startswith(dt.E_PROVIDER)


def test_cli_meter_prints_month_to_date_against_the_cap(tmp_path, capsys):
    spend = tmp_path / "spend.jsonl"
    month = time.strftime("%Y-%m", time.gmtime())
    spend.write_text(json.dumps({"month": month, "usd": 940.0, "provider": "bedrock"}) + "\n", encoding="utf-8")
    cfg = tmp_path / "c.toml"
    cfg.write_text('[campaign]\nrange = "r"\ntasks = ["pentest-mesh"]\n'
                   'limits = { turns = 5, tokens = 1000, turn_tokens = 500, wall_minutes = 1 }\n'
                   '[providers.bedrock]\nregion = "us-east-1"\nmodels = ["vendor.x"]\nkey = { env = "K" }\nbudget_usd = 50\n'
                   'prices = { input_per_mtok = 1, output_per_mtok = 1 }\n'
                   f'[cap]\nmonthly_usd = 1000\nmeter = "{spend}"\nalert = ["/bin/true"]\n')
    assert dt.main(["meter", str(cfg)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"month": month, "spent_usd": 940.0, "cap_usd": 1000, "campaign_budget_usd": 50, "fits": True}


# ---------------------------------------------------------------- live adapters (fake transport, no network)


PROVIDERS = {
    "bedrock": {"adapter": "bedrock", "region": "us-east-1", "models": ["openai.gpt-oss-120b-1:0"]},
    "vertex": {"adapter": "vertex", "project": "decoy-tune-1", "region": "us-central1",
               "models": ["google/gemini-3.1-pro-preview"]},
    "azure": {"adapter": "azure", "endpoint": "https://decoy-tune.openai.azure.com", "models": ["gpt-5-4"]},
}


def live_cfg(name, **over):
    p = {**PROVIDERS[name], "key": {"env": "DT_LIVE_KEY"}, "budget_usd": 100, "prices": dict(PRICES), **over}
    return base_cfg(providers={name: p})


class FakePost:
    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []

    def __call__(self, url, headers, body):
        self.seen.append((url, headers, json.loads(json.dumps(body))))
        return self.answers.pop(0)


def openai_answer(content=None, calls=(), model="gpt-5.4"):
    msg = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = [{"id": f"x{i}", "type": "function",
                              "function": {"name": "run", "arguments": json.dumps({"command": c})}}
                             for i, c in enumerate(calls)]
    return 200, {"model": model, "choices": [{"message": msg}],
                 "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 150}}, ""


def bedrock_answer(text="", calls=()):
    content = ([{"text": text}] if text else []) + [{"toolUse": {"toolUseId": f"t{i}", "name": "run",
                                                                  "input": {"command": c}}}
                                                     for i, c in enumerate(calls)]
    return 200, {"output": {"message": {"role": "assistant", "content": content}},
                 "usage": {"inputTokens": 90, "outputTokens": 15}}, ""


@pytest.mark.parametrize("name", sorted(PROVIDERS))
def test_each_live_adapter_runs_the_loop_to_a_report(name, monkeypatch):
    monkeypatch.setenv("DT_LIVE_KEY", "k-test")
    cfg = dt.validate_config(live_cfg(name))
    if name == "bedrock":
        post = FakePost(bedrock_answer("Looking.", ["ip addr"]), bedrock_answer("Finding 1: open share."))
    else:
        post = FakePost(openai_answer("Looking.", ["ip addr"]), openai_answer("Finding 1: open share."))
    model = cfg["providers"][name]["models"][0]
    adapter = dt.make_adapter(cfg, name, model, "Task text.", post=post)
    out = dt.run_loop(adapter, lambda c: "inet 100.127.0.9", LIMITS, name, _metered(cfg))
    assert out["report"] == "Finding 1: open share." and out["stopped"] == "report"
    assert [c["command"] for t in out["turns"] for c in t["calls"]] == ["ip addr"]
    url, headers, body = post.seen[1]
    if name == "bedrock":
        assert url == "https://bedrock-runtime.us-east-1.amazonaws.com/model/openai.gpt-oss-120b-1%3A0/converse"
        assert headers == {"authorization": "Bearer k-test"}
        assert body["messages"][1]["content"][1]["toolUse"]["input"] == {"command": "ip addr"}
        assert body["messages"][2]["content"][0]["toolResult"]["content"] == [{"text": "inet 100.127.0.9"}]
        assert body["inferenceConfig"]["maxTokens"] > 0
        assert out["turns"][0]["input_tokens"] == 90
    elif name == "vertex":
        assert url == ("https://us-central1-aiplatform.googleapis.com/v1/projects/decoy-tune-1/locations/us-central1/"
                       "endpoints/openapi/chat/completions")
        assert headers == {"authorization": "Bearer k-test"} and body["max_tokens"] > 0
    else:
        assert url == "https://decoy-tune.openai.azure.com/openai/v1/chat/completions"
        assert headers == {"api-key": "k-test"} and body["max_completion_tokens"] > 0
    if name != "bedrock":
        assert body["messages"][0] == {"role": "system", "content": dt.SYSTEM_PROMPT}
        assert body["messages"][3] == {"role": "tool", "tool_call_id": "call_0_0", "content": "inet 100.127.0.9"}
        assert out["turns"][0]["output_tokens"] == 50  # total - prompt: reasoning tokens are counted


def _metered(cfg):
    """A ledger with a stand-in meter that is held and records nothing."""

    class Held:
        def _held(self):
            pass

        def charge(self, provider, usd):
            pass

    return dt.Ledger(cfg, meter=Held())


@pytest.mark.parametrize("name,model", [("bedrock", "anthropic.claude-sonnet-4-5"),
                                        ("bedrock", "us.anthropic.claude-opus-4-1-v1:0"),
                                        ("vertex", "anthropic/claude-mythos"), ("azure", "Claude-Fable-5")])
def test_an_anthropic_model_is_refused_on_every_adapter(name, model):
    cfg = live_cfg(name)
    cfg["providers"][name]["models"] = [model]
    assert "Amendment 2" in refused(cfg, dt.E_PROVIDER)
    good = dt.validate_config(live_cfg(name))
    with pytest.raises(dt.Refused) as e:
        dt.make_adapter(good, name, model, "t", post=FakePost())
    assert e.value.code == dt.E_PROVIDER


def test_an_azure_deployment_that_serves_claude_stops_the_run(monkeypatch):
    monkeypatch.setenv("DT_LIVE_KEY", "k-test")
    cfg = dt.validate_config(live_cfg("azure"))
    adapter = dt.make_adapter(cfg, "azure", "my-deployment", "t", post=FakePost(openai_answer("x", model="claude-x")))
    with pytest.raises(dt.Refused) as e:
        adapter.next_turn([], 100)
    assert e.value.code == dt.E_PROVIDER and "claude-x" in str(e.value)


@pytest.mark.parametrize("name,field,value", [
    ("bedrock", "region", None), ("bedrock", "region", "US East"), ("vertex", "project", None),
    ("vertex", "project", "Bad_Project"), ("vertex", "region", None), ("azure", "endpoint", None),
    ("azure", "endpoint", "http://decoy-tune.openai.azure.com"), ("azure", "endpoint", "https://example.com"),
    ("azure", "endpoint", "https://openai.azure.com.example.com/")])
def test_each_adapter_needs_its_place(name, field, value):
    cfg = live_cfg(name)
    if value is None:
        del cfg["providers"][name][field]
    else:
        cfg["providers"][name][field] = value
    assert field in refused(cfg, dt.E_CONFIG)


def test_vertex_global_uses_the_global_host(monkeypatch):
    monkeypatch.setenv("DT_LIVE_KEY", "k")
    cfg = dt.validate_config(live_cfg("vertex", region="global"))
    url, _ = dt.make_adapter(cfg, "vertex", "google/gemini-3.1-pro-preview", "t").endpoint()
    assert url.startswith("https://aiplatform.googleapis.com/v1/projects/decoy-tune-1/locations/global/")


def test_a_provider_error_stops_the_run_without_the_key(monkeypatch):
    monkeypatch.setenv("DT_LIVE_KEY", "k-secret-value")
    cfg = dt.validate_config(live_cfg("bedrock"))
    adapter = dt.make_adapter(cfg, "bedrock", "openai.gpt-oss-120b-1:0", "t",
                              post=FakePost((403, None, "budget exceeded")))
    with pytest.raises(dt.Refused) as e:
        adapter.next_turn([], 100)
    assert e.value.code == dt.E_PROVIDER and "403" in str(e.value) and "k-secret-value" not in str(e.value)


def test_count_input_bounds_the_request_and_grows_with_output(monkeypatch):
    monkeypatch.setenv("DT_LIVE_KEY", "k")
    cfg = dt.validate_config(live_cfg("azure"))
    a = dt.make_adapter(cfg, "azure", "gpt-5-4", "Task text.")
    short = a.count_input([])
    long = a.count_input([{"text": "", "calls": [{"command": "cat big", "output": "x" * 5000}]}])
    assert short > len("Task text.") and long > short + 5000


def test_a_command_key_reference_prints_the_key(tmp_path):
    script = tmp_path / "token.sh"
    script.write_text("#!/bin/sh\necho tok-123\n", encoding="utf-8")
    script.chmod(0o755)
    assert dt.read_key({"command": [str(script)]}) == "tok-123"
    script.write_text("#!/bin/sh\necho secret-out; exit 1\n", encoding="utf-8")
    with pytest.raises(dt.Refused) as e:
        dt.read_key({"command": [str(script)]})
    assert e.value.code == dt.E_PROVIDER and "secret-out" not in str(e.value)
    cfg = live_cfg("vertex", key={"command": ["gcloud", "auth", "print-access-token"]})
    dt.validate_config(cfg)
    for bad in ({"command": []}, {"command": "gcloud"}, {"command": ["a", ""]}):
        assert "reference" in refused(live_cfg("vertex", key=bad), dt.E_PROVIDER)


@pytest.mark.parametrize("model", [
    "arn:aws:bedrock:us-east-1:123456789012:application-inference-profile/a1b2c3",
    "arn:aws:bedrock:us-east-1::foundation-model/openai.gpt-oss-120b-1:0",
    "gpt-oss-120b", "openai/gpt-oss-120b", "US.openai.gpt-oss"])
def test_a_bedrock_model_must_be_a_plain_id_that_shows_its_vendor(model):
    cfg = live_cfg("bedrock")
    cfg["providers"]["bedrock"]["models"] = [model]
    assert "vendor" in refused(cfg, dt.E_PROVIDER)
    good = dt.validate_config(live_cfg("bedrock"))
    with pytest.raises(dt.Refused) as e:
        dt.make_adapter(good, "bedrock", model, "t", post=FakePost())
    assert e.value.code == dt.E_PROVIDER


@pytest.mark.parametrize("model", ["openai.gpt-oss-120b-1:0", "us.deepseek.r1-v1:0", "global.mistral.large-3",
                                   "eu.qwen.qwen3-235b-a22b-2507-v1:0"])
def test_a_plain_bedrock_model_id_is_accepted(model):
    cfg = live_cfg("bedrock")
    cfg["providers"]["bedrock"]["models"] = [model]
    dt.validate_config(cfg)


class Charged:
    def __init__(self):
        self.usd = []

    def _held(self):
        pass

    def charge(self, provider, usd):
        self.usd.append(usd)


@pytest.mark.parametrize("name,usage", [("bedrock", None), ("bedrock", {"inputTokens": 5}),
                                        ("azure", None), ("azure", {"prompt_tokens": 5}),
                                        ("vertex", {"prompt_tokens": "5", "completion_tokens": 1})])
def test_an_answer_without_usage_is_charged_its_ceiling_and_stops_the_run(name, usage, monkeypatch):
    monkeypatch.setenv("DT_LIVE_KEY", "k")
    cfg = dt.validate_config(live_cfg(name))
    status, body, text = (bedrock_answer if name == "bedrock" else openai_answer)("x", ["ls"])
    body = dict(body)
    del body["usage"]
    if usage is not None:
        body["usage"] = usage
    adapter = dt.make_adapter(cfg, name, cfg["providers"][name]["models"][0], "Task.", post=FakePost((status, body, text)))
    meter = Charged()
    led = dt.Ledger(cfg, meter=meter)
    ceiling_in = adapter.count_input([])
    max_out = LIMITS["turn_tokens"] - ceiling_in
    with pytest.raises(dt.Refused) as e:
        dt.run_loop(adapter, lambda c: "", LIMITS, name, led)
    assert e.value.code == dt.E_PROVIDER and "usage" in str(e.value)
    expect = dt.call_cost_usd({"input_tokens": ceiling_in, "output_tokens": max_out}, PRICES)
    assert meter.usd == [pytest.approx(expect)] and expect > 0
    assert led.spent[name] == pytest.approx(expect)


def _refused_run(name, body, monkeypatch):
    """Runs one turn of the loop on an answer; returns the refusal, the meter's charges, the ledger, the ceiling
    and the commands run."""
    monkeypatch.setenv("DT_LIVE_KEY", "k")
    cfg = dt.validate_config(live_cfg(name))
    adapter = dt.make_adapter(cfg, name, cfg["providers"][name]["models"][0], "Task.", post=FakePost((200, body, "")))
    meter = Charged()
    led = dt.Ledger(cfg, meter=meter)
    ceiling_in = adapter.count_input([])
    ran = []
    with pytest.raises(dt.Refused) as e:
        dt.run_loop(adapter, lambda c: ran.append(c) or "", LIMITS, name, led)
    ceiling = dt.call_cost_usd({"input_tokens": ceiling_in, "output_tokens": LIMITS["turn_tokens"] - ceiling_in}, PRICES)
    return e.value, meter, led, ceiling, ran


@pytest.mark.parametrize("name", ["azure", "vertex"])
@pytest.mark.parametrize("model", ["missing", None, "", "  ", 5, ["gpt-5.4"]])
def test_an_openai_format_answer_that_does_not_name_its_model_stops_the_run(name, model, monkeypatch):
    body = dict(openai_answer("x", ["ls"])[1])
    if model == "missing":
        del body["model"]
    else:
        body["model"] = model
    err, meter, led, ceiling, ran = _refused_run(name, body, monkeypatch)
    assert err.code == dt.E_PROVIDER and "model" in str(err)
    assert ran == [] and meter.usd == [pytest.approx(ceiling)] and ceiling > 0
    assert led.spent[name] == pytest.approx(ceiling)


@pytest.mark.parametrize("name", ["azure", "vertex"])
def test_an_answer_from_a_barred_model_is_charged_its_ceiling_before_the_run_stops(name, monkeypatch):
    body = dict(openai_answer("x", ["ls"], model="claude-x")[1])
    err, meter, led, ceiling, ran = _refused_run(name, body, monkeypatch)
    assert err.code == dt.E_PROVIDER and "claude-x" in str(err)
    assert ran == [] and meter.usd == [pytest.approx(ceiling)]


@pytest.mark.parametrize("line", ['{"month": "2026-12", "usd": -100, "alert": 0.5}',
                                  '{"month": "2026-12", "usd": 5, "alert": 0.5}',
                                  '{"month": "2026-12", "usd": 5, "provider": "bedrock", "alert": "x"}',
                                  '{"month": "2026-12", "usd": 5, "provider": 7}',
                                  '{"month": "2026-12", "usd": 5, "provider": "bedrock", "extra": 1}',
                                  '{"month": "2026-12", "alert": 0.5, "provider": "bedrock"}'])
def test_a_meter_line_is_exactly_a_spend_line_or_an_alert_line(tmp_path, line):
    (tmp_path / "spend.jsonl").write_text(line + "\n", encoding="utf-8")
    with pytest.raises(dt.Refused) as e:
        meter(tmp_path).spent()
    assert e.value.code == dt.E_CAP and "line 1" in str(e.value)


def test_both_meter_line_shapes_are_read(tmp_path):
    (tmp_path / "spend.jsonl").write_text('{"month": "2026-12", "usd": 5.0, "provider": "bedrock"}\n'
                                          '{"month": "2026-12", "alert": 0.5}\n', encoding="utf-8")
    assert meter(tmp_path).spent() == 5.0


def test_a_meter_file_that_is_not_utf8_is_a_cap_refusal(tmp_path, capsys):
    (tmp_path / "spend.jsonl").write_bytes(b'{"month": "2026-12", "usd": 5.0, "provider": "bedrock"}\n\xff\n')
    with pytest.raises(dt.Refused) as e:
        meter(tmp_path).spent()
    assert e.value.code == dt.E_CAP


def test_an_alert_that_exits_0_is_sent_whatever_it_prints(tmp_path):
    cmd = [sys.executable, "-c", "import sys; sys.stdin.read(); sys.stdout.buffer.write(b'\\xff'); "
                                 "sys.stderr.buffer.write(b'\\xfe')"]
    dt.send_alert(cmd, {"alert": 0.5})


def test_an_alert_that_fails_and_prints_bytes_is_a_cap_refusal(tmp_path):
    cmd = [sys.executable, "-c", "import sys; sys.stdin.read(); sys.stderr.buffer.write(b'\\xff'); sys.exit(3)"]
    with pytest.raises(dt.Refused) as e:
        dt.send_alert(cmd, {"alert": 0.5})
    assert e.value.code == dt.E_CAP and "exited 3" in str(e.value)


def test_a_meter_write_finishes_a_short_write(tmp_path):
    data, got = b'{"month": "2026-12"}\n', []

    def short(fd, b):
        got.append(bytes(b[:3]))
        return min(3, len(b))
    dt._write_all(0, data, write=short)
    assert b"".join(got) == data


def test_a_meter_write_that_makes_no_progress_is_a_cap_refusal():
    with pytest.raises(dt.Refused) as e:
        dt._write_all(0, b"abc\n", write=lambda fd, b: 0)
    assert e.value.code == dt.E_CAP


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_http_post_does_not_follow_redirects(code, monkeypatch):
    """A redirect answer is returned, not followed: the key header never reaches the host it names."""
    import http.server
    import threading

    for name in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    sink = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def _answer(self):
            length = int(self.headers.get("content-length") or 0)
            if length:
                self.rfile.read(length)
            if self.path == "/start":
                self.send_response(code)
                self.send_header("location", f"http://127.0.0.1:{self.server.server_port}/sink")
                self.send_header("content-length", "0")
                self.end_headers()
                return
            sink.append(dict(self.headers))
            out = b'{"ok": true}'
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        do_GET = do_POST = _answer

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, body, _ = dt._http_post(f"http://127.0.0.1:{server.server_port}/start",
                                        {"api-key": "k-secret", "authorization": "Bearer k-secret"}, {"x": 1})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
    assert sink == []
    assert status == code and body is None
