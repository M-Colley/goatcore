#!/usr/bin/env python3
"""Turn one relay benchmark result into result rows and a verdict (ADR 1321).

Reads the JSON that `goat-relay/benches/loopback_throughput.rs` prints and the
history file `relay.csv` (kept on the `perf-results` branch), compares each
metric with the median of the last ten history rows of the same runner label,
CPU model, TLS mode, transport, flow count and metric (hosted runners of one
label run on more than one CPU model, and the models differ by more than the
margin; kernel and user-space TLS differ by more than ten times), and writes:

- the new rows, appended to the history file when --append is given;
- a Markdown table to --summary (the job's GITHUB_STEP_SUMMARY);
- one `::warning::` line per regression on stdout.

A regression is a throughput below 90% of its baseline or a peak memory above
115% of it. With fewer than ten earlier rows the verdict is `baseline n/10`.
The script exits 0 on a regression: the job is report-only (ADR 1321
decision 4). It exits non-zero only on bad input.

usage: perf_compare.py --result result.json --history relay.csv --commit SHA
                       --trigger push|schedule|workflow_dispatch|pull_request
                       --runner LABEL --cpu-model MODEL [--append] [--summary FILE]
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import statistics
import sys

BASELINE_ROWS = 10
THROUGHPUT_FLOOR = 0.90  # a throughput under 90% of its baseline is a regression
MEMORY_CEILING = 1.15  # a peak memory over 115% of its baseline is a regression

COLUMNS = [
    "utc",
    "commit",
    "trigger",
    "runner",
    "cpu_model",
    "transport",
    "flows",
    "metric",
    "value",
    "unit",
    "tls_mode",
    "baseline",
    "change_pct",
    "verdict",
]

METRICS = {
    # metric: (unit, worse when the value is ..., margin)
    "throughput": ("Mbit/s", "lower", THROUGHPUT_FLOOR),
    "peak_rss": ("KiB", "higher", MEMORY_CEILING),
}


def measurements(result: dict) -> list[tuple[int, str, float]]:
    """(flows, metric, value) for every metric the result carries.

    Throughput for every flow count; peak memory for the largest flow count
    only, the run that loads the relay most (ADR 1321 decision 1).
    """
    out = []
    by_flows = sorted(result["results"], key=lambda r: r["flows"])
    if not by_flows:
        raise ValueError("result holds no flow counts")
    for r in by_flows:
        out.append((int(r["flows"]), "throughput", float(r["mbit_s_median"])))
    top = by_flows[-1]
    if top.get("peak_rss_kib_max") is not None:
        out.append((int(top["flows"]), "peak_rss", float(top["peak_rss_kib_max"])))
    return out


def read_history(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if rows and set(rows[0]) != set(COLUMNS):
        raise ValueError(f"{path}: columns {sorted(rows[0])} are not {sorted(COLUMNS)}")
    return rows


def verdict(value: float, history: list[dict], metric: str) -> tuple[str, str, str]:
    """(baseline, change_pct, verdict) for one value against its history rows."""
    past = [float(r["value"]) for r in history][-BASELINE_ROWS:]
    if len(past) < BASELINE_ROWS:
        return "", "", f"baseline {len(past)}/{BASELINE_ROWS}"
    base = statistics.median(past)
    change = (value - base) / base * 100.0
    _, worse, margin = METRICS[metric]
    if worse == "lower":
        bad = value < base * margin
    else:
        bad = value > base * margin
    return f"{base:.1f}", f"{change:+.1f}", "regression" if bad else "ok"


def rows_for(result: dict, history: list[dict], meta: dict) -> list[dict]:
    rows = []
    transport = result["transport"]
    for flows, metric, value in measurements(result):
        same = [
            r
            for r in history
            if r["runner"] == meta["runner"]
            and r["cpu_model"] == meta["cpu_model"]
            and r["tls_mode"] == result.get("tls_mode", "")
            and r["transport"] == transport
            and r["flows"] == str(flows)
            and r["metric"] == metric
        ]
        base, change, v = verdict(value, same, metric)
        rows.append(
            {
                "utc": meta["utc"],
                "commit": meta["commit"],
                "trigger": meta["trigger"],
                "runner": meta["runner"],
                "cpu_model": meta["cpu_model"],
                "transport": transport,
                "flows": str(flows),
                "metric": metric,
                "value": f"{value:.1f}",
                "unit": METRICS[metric][0],
                "tls_mode": result.get("tls_mode", ""),
                "baseline": base,
                "change_pct": change,
                "verdict": v,
            }
        )
    return rows


def summary(rows: list[dict]) -> str:
    lines = [
        "### goat-relay loopback benchmark (ADR 1321, report-only)",
        "",
        f"Runner `{rows[0]['runner']}`, CPU `{rows[0]['cpu_model']}`, TLS `{rows[0]['tls_mode']}`, "
        f"commit `{rows[0]['commit'][:12]}`. Baseline: median of the last {BASELINE_ROWS} rows of this runner label, CPU model and TLS mode; "
        f"regression: throughput under {THROUGHPUT_FLOOR:.0%} or memory over {MEMORY_CEILING:.0%} of it.",
        "",
        "| Flows | Metric | Value | Baseline | Change | Verdict |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        change = f"{r['change_pct']}%" if r["change_pct"] else ""
        lines.append(
            f"| {r['flows']} | {r['metric']} | {r['value']} {r['unit']} | {r['baseline']} | {change} | {r['verdict']} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--result", required=True)
    p.add_argument("--history", required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--trigger", required=True)
    p.add_argument("--runner", required=True)
    p.add_argument("--cpu-model", required=True)
    p.add_argument("--append", action="store_true")
    p.add_argument("--summary")
    a = p.parse_args(argv)

    with open(a.result, encoding="utf-8") as f:
        result = json.load(f)
    history = read_history(a.history)
    meta = {
        "utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "commit": a.commit,
        "trigger": a.trigger,
        "runner": a.runner,
        "cpu_model": a.cpu_model,
    }
    rows = rows_for(result, history, meta)

    if a.append:
        new_file = not os.path.exists(a.history) or os.path.getsize(a.history) == 0
        with open(a.history, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
            if new_file:
                w.writeheader()
            w.writerows(rows)
    text = summary(rows)
    if a.summary:
        with open(a.summary, "a", encoding="utf-8") as f:
            f.write(text)
    sys.stdout.write(text)
    for r in rows:
        if r["verdict"] == "regression":
            print(
                f"::warning title=relay {r['metric']} regression::{r['flows']} flow(s): "
                f"{r['value']} {r['unit']} against a baseline of {r['baseline']} ({r['change_pct']}%)"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
