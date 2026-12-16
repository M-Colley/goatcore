"""Tests for ops/ci/perf_compare.py (ADR 1321)."""

import csv
import importlib.util
import json
import os

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("perf_compare", os.path.join(HERE, "perf_compare.py"))
pc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pc)


def result(t1=1000.0, t8=4000.0, rss=10000, tls="user"):
    return {
        "transport": "ws-tls",
        "tls_mode": tls,
        "results": [
            {"flows": 1, "mbit_s_median": t1, "peak_rss_kib_max": 5000},
            {"flows": 8, "mbit_s_median": t8, "peak_rss_kib_max": rss},
        ],
    }


def run(tmp_path, res, history_rows=None, append=True, runner="ubuntu-24.04", cpu="Example CPU"):
    rpath = tmp_path / "result.json"
    rpath.write_text(json.dumps(res))
    hpath = tmp_path / "relay.csv"
    if history_rows is not None:
        with open(hpath, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=pc.COLUMNS, lineterminator="\n")
            w.writeheader()
            w.writerows(history_rows)
    spath = tmp_path / "summary.md"
    args = [
        "--result", str(rpath), "--history", str(hpath), "--commit", "a" * 40,
        "--trigger", "push", "--runner", runner, "--cpu-model", cpu,
        "--summary", str(spath),
    ]
    if append:
        args.append("--append")
    assert pc.main(args) == 0
    return hpath, spath


def history(n, t1=1000.0, t8=4000.0, rss=10000, runner="ubuntu-24.04", cpu="Example CPU"):
    meta = {"utc": "2026-12-10T00:00:00Z", "commit": "b" * 40, "trigger": "push",
            "runner": runner, "cpu_model": cpu}
    rows = []
    for _ in range(n):
        rows += pc.rows_for(result(t1, t8, rss), [], meta)
    return rows


def new_rows(hpath, n_old):
    with open(hpath, newline="") as f:
        return list(csv.DictReader(f))[n_old:]


def by(rows, flows, metric):
    return next(r for r in rows if r["flows"] == str(flows) and r["metric"] == metric)


def test_first_run_writes_header_and_baseline_count(tmp_path):
    hpath, spath = run(tmp_path, result(), history_rows=None)
    rows = new_rows(hpath, 0)
    assert [r["metric"] for r in rows] == ["throughput", "throughput", "peak_rss"]
    assert all(r["verdict"] == "baseline 0/10" for r in rows)
    assert by(rows, 8, "peak_rss")["value"] == "10000.0"
    assert "baseline 0/10" in spath.read_text()


def test_memory_is_recorded_for_the_largest_flow_count_only(tmp_path):
    hpath, _ = run(tmp_path, result())
    rows = new_rows(hpath, 0)
    assert [r["flows"] for r in rows if r["metric"] == "peak_rss"] == ["8"]


def test_nine_rows_is_still_building(tmp_path):
    old = history(9)
    hpath, _ = run(tmp_path, result(t8=1.0), old)
    assert by(new_rows(hpath, len(old)), 8, "throughput")["verdict"] == "baseline 9/10"


def test_throughput_inside_the_margin_is_ok(tmp_path, capsys):
    old = history(10)
    hpath, _ = run(tmp_path, result(t8=4000 * 0.91), old)
    r = by(new_rows(hpath, len(old)), 8, "throughput")
    assert r["verdict"] == "ok"
    assert r["baseline"] == "4000.0" and r["change_pct"] == "-9.0"
    assert "::warning" not in capsys.readouterr().out


def test_planted_20_percent_throughput_drop_is_a_regression(tmp_path, capsys):
    old = history(10)
    hpath, spath = run(tmp_path, result(t8=4000 * 0.80), old)
    assert by(new_rows(hpath, len(old)), 8, "throughput")["verdict"] == "regression"
    out = capsys.readouterr().out
    assert "::warning title=relay throughput regression::8 flow(s)" in out
    assert "| 8 | throughput | 3200.0 Mbit/s | 4000.0 | -20.0% | regression |" in spath.read_text()


def test_memory_past_15_percent_is_a_regression_and_inside_is_ok(tmp_path):
    old = history(10)
    hpath, _ = run(tmp_path, result(rss=11600), old)
    assert by(new_rows(hpath, len(old)), 8, "peak_rss")["verdict"] == "regression"
    (tmp_path / "relay.csv").unlink()
    hpath, _ = run(tmp_path, result(rss=11400), old)
    assert by(new_rows(hpath, len(old)), 8, "peak_rss")["verdict"] == "ok"


def test_baseline_is_the_median_of_the_last_ten_only(tmp_path):
    # Ten old rows at 100 then ten at 4000: only the last ten count.
    old = history(10, t8=100.0) + history(10)
    hpath, _ = run(tmp_path, result(t8=3700.0), old)
    r = by(new_rows(hpath, len(old)), 8, "throughput")
    assert r["baseline"] == "4000.0" and r["verdict"] == "ok"


def test_one_outlier_in_the_history_does_not_move_the_median(tmp_path):
    old = history(9) + history(1, t8=40000.0)
    hpath, _ = run(tmp_path, result(t8=3700.0), old)
    assert by(new_rows(hpath, len(old)), 8, "throughput")["baseline"] == "4000.0"


def test_rows_of_another_runner_label_are_not_a_baseline(tmp_path):
    old = history(10, runner="ubuntu-24.04-arm")
    hpath, _ = run(tmp_path, result(t8=1.0), old)
    assert by(new_rows(hpath, len(old)), 8, "throughput")["verdict"] == "baseline 0/10"


def test_rows_of_another_cpu_model_are_not_a_baseline(tmp_path):
    # Measured: one label ran on two EPYC models whose 8-flow medians differ by 25%.
    old = history(10, t8=4000.0, cpu="Model A") + history(3, t8=3000.0, cpu="Model B")
    hpath, _ = run(tmp_path, result(t8=3000.0), old, cpu="Model B")
    assert by(new_rows(hpath, len(old)), 8, "throughput")["verdict"] == "baseline 3/10"
    old += history(7, t8=3000.0, cpu="Model B")
    hpath, _ = run(tmp_path, result(t8=3000.0), old, cpu="Model B")
    r = by(new_rows(hpath, len(old)), 8, "throughput")
    assert r["baseline"] == "3000.0" and r["verdict"] == "ok"


def test_rows_of_another_tls_mode_are_not_a_baseline(tmp_path):
    # Measured: kernel TLS ~200 Mbit/s on the runner, user-space TLS several Gbit/s locally.
    old = history(10, t8=200.0)  # history() rows carry tls_mode "user"
    hpath, _ = run(tmp_path, result(t8=6000.0, tls="kernel"), old)
    assert by(new_rows(hpath, len(old)), 8, "throughput")["verdict"] == "baseline 0/10"


def test_without_append_the_history_is_unchanged(tmp_path):
    old = history(10)
    hpath, spath = run(tmp_path, result(t8=1.0), old, append=False)
    assert len(new_rows(hpath, 0)) == len(old)
    assert "regression" in spath.read_text()


def test_a_history_with_other_columns_is_refused(tmp_path):
    (tmp_path / "relay.csv").write_text("a,b\n1,2\n")
    with pytest.raises(ValueError):
        pc.read_history(str(tmp_path / "relay.csv"))


def test_a_result_with_no_flows_is_refused():
    with pytest.raises(ValueError):
        pc.measurements({"transport": "ws-tls", "results": []})
