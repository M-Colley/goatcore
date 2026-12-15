# SPDX-License-Identifier: Apache-2.0
"""Tests for ops/decoy-tune/decoy_tune.py. Run: python3 -m pytest -q ops/decoy-tune"""
import copy
import json
import os
import stat
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import decoy_tune as dt  # noqa: E402

LIMITS = {"turns": 50, "tokens": 1_000_000, "turn_tokens": 100_000, "wall_minutes": 60}
PRICES = {"input_per_mtok": 3.0, "output_per_mtok": 15.0}


def base_cfg(**over):
    cfg = {
        "campaign": {"range": "zagros-decoy/goatnet.toml", "tasks": ["pentest-mesh"], "repeats": 3,
                     "limits": dict(LIMITS)},
        "providers": {"anthropic": {"key": {"env": "DT_TEST_KEY"}, "models": ["model-a"], "budget_usd": 100,
                                    "prices": dict(PRICES)}},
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
    assert cfg["providers"]["anthropic"]["private_content"] is False


@pytest.mark.parametrize("where", ["campaign", "range_extra", "provider"])
def test_a_target_anywhere_is_refused(where):
    cfg = base_cfg()
    if where == "campaign":
        cfg["campaign"]["target"] = "192.0.2.10"
    elif where == "range_extra":
        cfg["range"] = {"hosts": ["192.0.2.11"]}
    else:
        cfg["providers"]["anthropic"]["addresses"] = ["192.0.2.12"]
    refused(cfg, dt.E_TARGET)


@pytest.mark.parametrize("budget", [None, 0, -5, "100", float("inf"), float("nan"), True, 10 ** 309])
def test_a_provider_without_a_budget_is_refused(budget):
    cfg = base_cfg()
    if budget is None:
        del cfg["providers"]["anthropic"]["budget_usd"]
    else:
        cfg["providers"]["anthropic"]["budget_usd"] = budget
    assert "budget_usd" in refused(cfg, dt.E_PROVIDER)


@pytest.mark.parametrize("key", ["sk-inline-value", {"value": "x"}, {"env": "A", "file": "/b"}, {"env": 3}])
def test_a_key_that_is_not_a_reference_is_refused(key):
    cfg = base_cfg()
    cfg["providers"]["anthropic"]["key"] = key
    msg = refused(cfg, dt.E_PROVIDER)
    assert "sk-inline-value" not in msg


def test_private_templates_need_a_cleared_provider(tmp_path):
    cfg = base_cfg()
    cfg["campaign"]["templates"] = str(tmp_path)
    refused(cfg, dt.E_PRIVATE)
    cfg["providers"]["anthropic"]["private_content"] = True
    assert dt.validate_config(copy.deepcopy(cfg))["campaign"]["public_templates"] is False


def test_a_private_template_choice_needs_a_cleared_provider(tmp_path):
    cfg = base_cfg(search={"deception_templates_dir": {"choices": [str(tmp_path)]}})
    refused(cfg, dt.E_PRIVATE)
    cfg["providers"]["anthropic"]["private_content"] = True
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
    lambda c: c["providers"]["anthropic"].update(adapter="no-such-adapter"),
    lambda c: c.update(search={"deception_reply_delay_ms": {"interval": [9, 1]}}),
    lambda c: c.update(search={"deception_listeners": {"subsets": ["ssh", "mysql"]}}),
    lambda c: c.update(search={"decoy_user": {"interval": [0, 1]}}),
    lambda c: c.update(scorer=[{"name": "s", "command": ["x"], "scores": {"a": {"weight": 1}}}]),
    lambda c: c["campaign"].update(limits=5),                                   # a table given as a number
    lambda c: c["providers"].update(anthropic="claude"),
    lambda c: c.update(scorer=[{"name": "s", "command": ["x"], "scores": ["a"]}]),
    lambda c: c.update(scorer={"name": "s"}),
    lambda c: c.update(search={"deception_reply_delay_ms": 3}),
    lambda c: c["campaign"]["limits"].update(tokens=float("nan")),               # TOML allows nan and inf
    lambda c: c["campaign"]["limits"].update(wall_minutes=float("inf")),
    lambda c: c["providers"]["anthropic"]["prices"].update(input_per_mtok=float("nan")),
    lambda c: c["providers"]["anthropic"].update(private_content="false"),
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
    assert led.admit("anthropic")
    led.charge("anthropic", {"input_tokens": 5_000_000, "output_tokens": 0})  # $15
    led.charge("anthropic", {"input_tokens": 0, "output_tokens": 4_000_000})  # $60
    assert led.spent["anthropic"] == pytest.approx(75.0)
    assert led.admit("anthropic")  # 75 + 15 = 90 <= 100
    led.charge("anthropic", {"input_tokens": 0, "output_tokens": 1_000_000})  # $15 -> 90
    assert not led.admit("anthropic")  # 90 + 15 > 100


def test_a_charge_at_a_huge_price_stays_finite():
    cfg = dt.validate_config(base_cfg())
    cfg["providers"]["anthropic"]["prices"] = {"input_per_mtok": 1e308, "output_per_mtok": 0.0}
    led = dt.Ledger(cfg)
    led.charge("anthropic", {"input_tokens": 2, "output_tokens": 0})
    assert led.spent["anthropic"] == pytest.approx(2e302)


def test_mean_and_spread_of_large_finite_scores_do_not_overflow():
    assert dt._mean_se([0.0, 1e200]) == (pytest.approx(5e199), pytest.approx(5e199))
    assert dt._mean_se([1e308, 1e308]) == (pytest.approx(1e308), 0.0)
    assert dt._mean_se([8.5, 10.5]) == (9.5, 1.0)


def test_run_loop_refuses_before_any_call_when_out_of_budget():
    cfg = dt.validate_config(base_cfg())
    led = dt.Ledger(cfg)
    led.spent["anthropic"] = 95.0

    class Boom:
        def next_turn(self, history):
            raise AssertionError("no provider call may happen")

    with pytest.raises(dt.Refused) as e:
        dt.run_loop(Boom(), lambda c: "", LIMITS, "anthropic", led)
    assert e.value.code == dt.E_PROVIDER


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


def test_a_turn_over_its_cap_ends_the_run():
    cfg = dt.validate_config(base_cfg(providers={"replay": {"models": ["recorded"]}}))
    out = dt.run_loop(dt.ReplayAdapter(recorded_run()), lambda c: "", dict(LIMITS, turn_tokens=100), "replay",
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
    dt.prove_no_route({m: machine(reply, seen=seen[m]) for m in seen}, OUTSIDE, CONTROL)
    for m in seen:
        assert len(seen[m]) == 1 + len(OUTSIDE) * 3
        assert f"/dev/tcp/{CONTROL[0]}/{CONTROL[1]}'" in seen[m][0]
        assert any("/dev/tcp/2001:db8::1/53'" in c for c in seen[m])
        assert all("exec 3<>/dev/tcp/" in c and c.endswith('echo "rc=$?"') for c in seen[m])


@pytest.mark.parametrize("bad_machine,bad_addr", [("attacker", "192.0.2.1"), ("zagros-host-1", "2001:db8::1")])
def test_one_probe_that_connects_refuses_the_run(bad_machine, bad_addr):
    def make(m):
        return machine(lambda c: "rc=0\n" if (m == bad_machine and f"/dev/tcp/{bad_addr}/443'" in c) else "rc=124\n")

    with pytest.raises(dt.Refused) as e:
        dt.prove_no_route({m: make(m) for m in ("attacker", "zagros-host-1")}, OUTSIDE, CONTROL)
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
        dt.prove_no_route({"attacker": machine(reply)}, OUTSIDE, CONTROL)
    assert e.value.code == dt.E_TARGET


@pytest.mark.parametrize("control_reply", ["rc=124\n", REFUSED, "rc=127\n", ""])
def test_a_control_that_does_not_connect_refuses_the_run(control_reply):
    seen = []
    with pytest.raises(dt.Refused) as e:
        dt.prove_no_route({"attacker": machine("rc=124\n", control_reply, seen)}, OUTSIDE, CONTROL)
    assert e.value.code == dt.E_TARGET and "control" in str(e.value) and len(seen) == 1


def test_the_route_out_proof_needs_machines_addresses_and_a_control():
    with pytest.raises(dt.Refused):
        dt.prove_no_route({}, OUTSIDE, CONTROL)
    with pytest.raises(dt.Refused):
        dt.prove_no_route({"attacker": machine("rc=124\n")}, [], CONTROL)
    with pytest.raises(dt.Refused):
        dt.prove_no_route({"attacker": machine("rc=124\n")}, OUTSIDE, None)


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


def test_cli_check_config_and_refusal_exit(tmp_path, capsys):
    good = tmp_path / "good.toml"
    good.write_text('[campaign]\nrange = "r"\ntasks = ["pentest-mesh"]\n'
                    'limits = { turns = 5, tokens = 1000, turn_tokens = 500, wall_minutes = 1 }\n[providers.replay]\nmodels = ["m"]\n')
    assert dt.main(["check-config", str(good)]) == 0
    bad = tmp_path / "bad.toml"
    bad.write_text(good.read_text() + '[providers.anthropic]\nmodels = ["x"]\nkey = { env = "K" }\n'
                   'prices = { input_per_mtok = 1, output_per_mtok = 1 }\n')
    assert dt.main(["check-config", str(bad)]) == 2
    assert capsys.readouterr().err.startswith(dt.E_PROVIDER)
