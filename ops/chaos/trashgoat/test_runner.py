"""Tests for runner.py's scenario loading, check logic and verdict (ADR 1322 decision 3).

No containers and no zenoh: the checks are pure functions over what the runner
measured. Run: python3 -m pytest ops/chaos/trashgoat/test_runner.py
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import runner  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def write(tmp_path, name, body):
    p = tmp_path / f"{name}.json"
    p.write_text(json.dumps(body))
    return str(p)


def scenario(**over):
    body = {"description": "d", "payload_spec": {"kind": "bytes", "size_bytes": 10},
            "cadence_spec": {"kind": "oneshot"}, "checks": ["no_silent_drop"]}
    body.update(over)
    return body


def test_every_shipped_scenario_loads_and_the_known_list_names_only_scenarios():
    assert runner.main(["--check-only", "--out", "/nonexistent"]) == 0


def test_shipped_oversize_scenarios_sit_above_each_sizing_table_threshold():
    sizes = set()
    for f in os.listdir(os.path.join(HERE, "scenarios")):
        if f.startswith("oversize-") and f.endswith(".json"):
            sc = runner.load_scenario(os.path.join(HERE, "scenarios", f))
            sizes.add(sc["keys"][0][1])
    for threshold in (64 * 1024, 1024 * 1024, 2 * 1024 * 1024, 16 * 1024 * 1024):
        assert threshold + 1 in sizes, f"no scenario 1 byte above {threshold}"
    assert 12_500_000 in sizes


def test_keys_follow_the_seq_pattern_and_the_cadence_count(tmp_path):
    sc = runner.load_scenario(write(tmp_path, "spike", scenario(cadence_spec={"kind": "burst", "count": 3, "spacing_ms": 10})))
    assert sc["keys"] == [("trashgoat/spike/v1/0", 10), ("trashgoat/spike/v1/1", 10), ("trashgoat/spike/v1/2", 10)]
    assert runner.cadence_seconds(sc["cadence_spec"]) == pytest.approx(0.03)


@pytest.mark.parametrize("over, why", [
    ({"cadence_spec": {"kind": "every", "interval_ms": 10}}, "fixed count"),
    ({"payload_spec": {"kind": "chunked"}}, "'bytes' and 'json_shape'"),
    ({"payload_spec": {"kind": "json_shape"}}, "needs a template"),
    ({"key_suffix": "a?b"}, "starts with /"),
    ({"checks": ["no_such_check"]}, "checks must be"),
    ({"checks": []}, "checks must be"),
    ({"payload_spec": {"kind": "bytes", "size_bytes": -1}}, "whole number"),
])
def test_scenarios_it_cannot_measure_are_refused(tmp_path, over, why):
    with pytest.raises(runner.ScenarioError, match=why):
        runner.load_scenario(write(tmp_path, "bad", scenario(**over)))


@pytest.mark.parametrize("value", [0, -1, 11, "1", True])
def test_a_slow_subscriber_delay_out_of_range_is_refused(tmp_path, value):
    with pytest.raises(runner.ScenarioError, match="slow_subscriber_s"):
        runner.load_scenario(write(tmp_path, "slow", scenario(slow_subscriber_s=value)))


def test_the_shipped_rate_spike_runs_at_the_100_hz_cap_for_60_s_and_a_slow_subscriber_exists():
    spike = runner.load_scenario(os.path.join(HERE, "scenarios", "rate-spike-100hz-60s.json"))
    cad = spike["cadence_spec"]
    assert 1000 / cad["spacing_ms"] == 100 and runner.cadence_seconds(cad) >= 60
    slow = runner.load_scenario(os.path.join(HERE, "scenarios", "slow-subscriber-burst.json"))
    assert slow["slow_subscriber_s"] == 1.0 and "no_starvation" in slow["checks"]


def test_a_name_that_is_not_a_slug_is_refused(tmp_path):
    with pytest.raises(runner.ScenarioError, match="kebab-case"):
        runner.load_scenario(write(tmp_path, "Bad_Name", scenario()))


def test_control_message_matches_trashgoats_contract():
    sc = {"name": "s", "description": "d", "payload_spec": {"kind": "bytes", "size_bytes": 1}, "cadence_spec": {"kind": "oneshot"}}
    m = runner.control_message(9001, sc, "activate")
    assert m["spec_id"] == 9001 and m["command"] == "activate"
    assert m["spec"]["id"] == 9001 and m["spec"]["slug"] == "s"
    assert m["spec"]["topic_pattern"] == "trashgoat/s/v1/{seq}"
    assert set(m["spec"]) == {"id", "slug", "description", "topic_pattern", "payload_spec", "cadence_spec", "state"}


def test_json_shape_keys_have_no_size_and_are_checked_for_presence(tmp_path):
    sc = runner.load_scenario(write(tmp_path, "j", scenario(payload_spec={"kind": "json_shape", "template": {"a": 1}})))
    assert sc["keys"] == [("trashgoat/j/v1/0", None)]
    assert runner.check_no_silent_drop(sc["keys"], {"trashgoat/j/v1/0": 603}, set())[0] == []
    assert runner.check_no_silent_drop(sc["keys"], {}, set())[1]["silently_dropped"] == 1


def test_key_suffix_goes_into_the_keys_and_the_topic_pattern(tmp_path):
    sc = runner.load_scenario(write(tmp_path, "k", scenario(key_suffix="/a?b")))
    assert sc["keys"] == [("trashgoat/k/v1/0/a?b", 10)]
    assert runner.control_message(9001, sc, "activate")["spec"]["topic_pattern"] == "trashgoat/k/v1/{seq}/a?b"


def test_the_shipped_malformed_scenarios_cover_each_shape():
    names = {f[:-5] for f in os.listdir(os.path.join(HERE, "scenarios")) if f.startswith("malformed-")}
    assert names == {"malformed-empty-payload", "malformed-json-nesting-100", "malformed-json-wide-5000",
                     "malformed-key-forbidden-char", "malformed-key-wildcard"}


def test_failed_publish_keys_reads_trashgoats_log_with_colour_codes():
    log = ('\x1b[33m WARN\x1b[0m goat_trashgoat::runner: publish failed spec_id=1 key="trashgoat/s/v1/3" error=x\n'
           'INFO publisher started\n'
           'WARN publish failed key="trashgoat/other/v1/0" error=x\n')
    assert runner.failed_publish_keys(log, "s") == {"trashgoat/s/v1/3"}


KEYS = [("trashgoat/s/v1/0", 100), ("trashgoat/s/v1/1", 100), ("trashgoat/s/v1/2", 100)]


def test_no_silent_drop_passes_when_each_key_is_stored_or_reported():
    fails, m = runner.check_no_silent_drop(KEYS, {"trashgoat/s/v1/0": 100, "trashgoat/s/v1/1": 100}, {"trashgoat/s/v1/2"})
    assert fails == [] and m["silently_dropped"] == 0 and m["stored"] == 2


def test_no_silent_drop_fails_on_a_key_neither_stored_nor_reported():
    fails, m = runner.check_no_silent_drop(KEYS, {"trashgoat/s/v1/0": 100}, set())
    assert m["silently_dropped"] == 2
    assert fails == ["2 of 3 keys neither stored nor reported, first trashgoat/s/v1/1"]


def test_no_silent_drop_fails_on_a_truncated_sample():
    fails, _ = runner.check_no_silent_drop(KEYS[:1], {"trashgoat/s/v1/0": 99}, set())
    assert fails == ["1 keys stored at the wrong size, first trashgoat/s/v1/0 (99 of 100 bytes)"]


def test_no_starvation():
    sent = {0: 10.0, 1: 10.1, 2: 10.2}
    assert runner.check_no_starvation(sent, {0: 10.05, 1: 10.15, 2: 10.3})[0] == []
    fails, m = runner.check_no_starvation(sent, {0: 10.05, 2: 11.5})
    assert m["canary_missed"] == 1 and m["canary_worst_s"] == 1.3
    assert fails == ["1 of 3 canary samples missed, first seq 1", "1 canary samples later than 1 s, worst 1.30 s"]
    assert runner.check_no_starvation({}, {})[0] == ["no canary sample was published in the window"]


def test_storage_bounded():
    mib = 1024 * 1024
    assert runner.check_storage_bounded(1000, 1000 + 12 * mib, 12 * mib, 1, set())[0] == []
    # 6000 small keys: RocksDB's own record per key is allowed for each key.
    assert runner.check_storage_bounded(0, 7349732, 6144000, 6000, set())[0] == []
    fails, m = runner.check_storage_bounded(0, 14 * mib, 12 * mib, 1, {"trashgoat/s/v1/0"})
    assert m["storage_growth_bytes"] == 14 * mib
    assert fails[0] == "1 keys still returned after the cleanse, first trashgoat/s/v1/0"
    assert fails[1] == "storage grew 14680064 bytes, more than the 12582912 published plus 4 KiB for each of 1 keys plus 1 MiB"


def test_the_storage_bound_is_the_one_adr_1322_states():
    adr_dir = os.path.join(HERE, "..", "..", "..", "docs", "adr")
    adr = next(f for f in os.listdir(adr_dir) if f.startswith("1322-"))
    text = open(os.path.join(adr_dir, adr), encoding="utf-8").read()
    assert ("has grown by no more than the bytes the scenario published, plus 4 KiB for each key, plus 1 MiB"
            in text), "ADR 1322 decision 3's storage bound changed: change runner.py's to match"
    assert runner.STORAGE_PER_KEY == 4 * 1024 and runner.STORAGE_SLACK == 1024 * 1024


def test_cadence_exhausted_reads_trashgoats_log_for_that_spec_only():
    log = ("\x1b[32m INFO\x1b[0m goat_trashgoat::runner: cadence exhausted; publisher idle "
           "\x1b[3mspec_id\x1b[0m\x1b[2m=\x1b[0m9001 slug=\"a\"\n"
           "INFO goat_trashgoat::runner: cadence exhausted; publisher idle spec_id=90010 slug=\"b\"\n")
    assert runner.cadence_exhausted(log, 9001)
    assert not runner.cadence_exhausted(log, 900)
    assert not runner.cadence_exhausted("publisher started spec_id=9002", 9002)


def test_audit_records_reads_put_records_for_the_scenario_only(tmp_path):
    lines = [
        {"key_expr": "trashgoat/s/v1/0", "sample_kind": "put", "payload_len": 100},
        {"key_expr": "trashgoat/s/v1/0", "sample_kind": "delete", "payload_len": 0},
        {"key_expr": "trashgoat/other/v1/0", "sample_kind": "put", "payload_len": 5},
    ]
    (tmp_path / "audit-2026-12-10.ndjson").write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
    (tmp_path / "state").mkdir()
    assert runner.audit_records(str(tmp_path), "s") == {"trashgoat/s/v1/0": [100]}
    assert runner.audit_records(str(tmp_path / "none"), "s") == {}


def test_audit_sees_every_publish():
    records = {"trashgoat/s/v1/0": [100], "trashgoat/s/v1/1": [100]}
    assert runner.check_audit_sees_every_publish(KEYS, {"trashgoat/s/v1/2"}, records)[0] == []
    fails, m = runner.check_audit_sees_every_publish(KEYS, set(), {"trashgoat/s/v1/0": [99]})
    assert m == {"audit_records": 1, "audit_missing": 2}
    assert fails == ["2 of 3 published keys have no audit record, first trashgoat/s/v1/1",
                     "1 audit records give the wrong size, first trashgoat/s/v1/0 (99 of 100 bytes)"]
    assert runner.check_audit_sees_every_publish([("trashgoat/j/v1/0", None)], set(), {"trashgoat/j/v1/0": [7]})[0] == []


def test_every_shipped_scenario_checks_the_audit():
    for f in os.listdir(os.path.join(HERE, "scenarios")):
        if f.endswith(".json"):
            assert "audit_sees_every_publish" in runner.load_scenario(os.path.join(HERE, "scenarios", f))["checks"], f


def test_fabric_up():
    assert runner.check_fabric_up({"r": True, "t": True}, True)[0] == []
    assert runner.check_fabric_up({"r": True, "t": False}, False)[0] == [
        "t is not running", "a canary sample published after the scenario did not arrive"]


def test_verdict_and_outputs(tmp_path):
    known = {("a", "storage_bounded")}
    rows = [("a", ["storage_bounded: grew"], {"m": 1}), ("b", [], {}), ("c", ["no_starvation: x | y"], {})]
    new = runner.write_outputs(str(tmp_path), rows, known, ["d: could not run: boom"])
    assert new == ["c: no_starvation: x | y", "d: could not run: boom"]
    assert (tmp_path / "results.tsv").read_text().splitlines() == [
        "a\tFAIL\tstorage_bounded: grew", "b\tPASS\t", "c\tFAIL\tno_starvation: x | y"]
    summary = (tmp_path / "summary.md").read_text()
    assert "| a | FAIL | known | m 1 | storage_bounded: grew |" in summary
    assert "x \\| y" in summary and "1 could not run" in summary
    assert runner.verdict([("a", ["storage_bounded: grew"])], known) == []


def test_a_known_failure_whose_scenario_passes_is_reported_as_stale(tmp_path):
    new = runner.write_outputs(str(tmp_path), [("a", [], {})], {("a", "no_silent_drop")}, [])
    assert new == []
    assert "Listed as known but passed (remove their scenarios/known.tsv lines): a (no_silent_drop)" in (tmp_path / "summary.md").read_text()


def test_known_list_lines_need_three_fields(tmp_path):
    p = tmp_path / "known.tsv"
    p.write_text("# c\na\tstorage_bounded\twhy\n")
    assert runner.load_known(str(p)) == {("a", "storage_bounded")}
    p.write_text("a\tstorage_bounded\n")
    with pytest.raises(runner.ScenarioError):
        runner.load_known(str(p))
