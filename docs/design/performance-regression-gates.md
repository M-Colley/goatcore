# Performance regression gates

Decision: [ADR 1321](../adr/1321-relay-throughput-and-memory-are-measured-on-every-merge-against-the-last-ten.md). Release roadmap row 1.5-c.

Every merge that can change goat-relay measures the relay's loopback throughput and peak memory on one runner label, appends the result to a file in the repository, and compares it with the median of the last ten results. The comparison reports; it does not block yet.

## Status

| Part | Status |
|---|---|
| Load driver `goat-relay/benches/loopback_throughput.rs` | built |
| Comparison `ops/ci/perf_compare.py`, tests `ops/ci/test_perf_compare.py` | built |
| Workflow `.github/workflows/perf-relay.yml`, report-only | built |
| History `relay.csv` on branch `perf-results` | built; the first row is written by the first run on `main` |
| Runner noise across hosted runners of the label | measured on the pull request that added the workflow, see §4; measured again over the first 20 merges |
| Blocking in the merge queue with a `perf-accepted:` override | designed, not built (ADR 1321 decision 5) |
| A rule that only this workflow writes `perf-results` | designed, not built; needed before blocking |
| Relay-protocol parse benches, service memory under the small-computer profile, failover latency | designed, not built (ADR 1321 decision 6) |

## 1. What is measured

The driver starts the release-built `goat-relay` binary as its own process, on `127.0.0.1` with `--shards 1`, a self-signed certificate and a 32-byte relay secret made for the run. It connects peers over WebSocket with TLS and authenticates each with a peer-bound token (ADR 1021). A flow is one sending peer and one receiving peer; each flow runs on its own thread and current-thread runtime. Senders write `Transport` frames of 1280 payload bytes as fast as the relay takes them; the relay drops a frame when its receiver's queue is full, as in production.

| Quantity | How |
|---|---|
| Throughput, Mbit/s | payload bytes received inside a 10-second window that opens 2 seconds after the senders start, times 8, over 10 s; the median of 5 runs, each with a fresh relay |
| Peak memory, KiB | `VmHWM` from `/proc/<pid>/status` of the relay, read before it is stopped; the largest of the 8-flow runs |
| TLS mode | `kernel` or `user`, from the line the relay prints at start |

One shard: with two, a flow's sender and receiver land on the same shard or on different shards by chance (`SO_REUSEPORT` hashing), and the results split into two groups. With one, every run measures the same path: one core's cost to carry the traffic.

Run it locally:

```bash
cargo bench -p goat-relay --bench loopback_throughput
PERF_FLOWS=1 PERF_RUNS=1 PERF_SECONDS=3 cargo bench -p goat-relay --bench loopback_throughput
```

The variables and their defaults are in the driver's header.

## 2. When it runs and what it writes

| Trigger | Measures | Writes |
|---|---|---|
| push to `main` changing `goat-relay/**`, `goat-relay-protocol/**`, `Cargo.toml`, `Cargo.lock`, `ops/ci/perf_compare.py` or the workflow | yes | rows on `perf-results` |
| the weekly schedule (Mondays 05:43 UTC), or `workflow_dispatch` on `main`, on the public repository | yes | rows on `perf-results` |
| pull request changing the driver, the comparison, its tests or the workflow | yes | the run summary only |

Job `measure` has `contents: read`. Job `record` runs only on `main` outside pull requests and is the only job with `contents: write`. It fetches `perf-results`, runs the comparison against that history, appends, and pushes without force; a refused push starts again from the new head, up to five times.

`relay.csv` columns: `utc, commit, trigger, runner, cpu_model, transport, flows, metric, value, unit, tls_mode, baseline, change_pct, verdict`. One row per metric: `throughput` for 1 and 8 flows, `peak_rss` for 8 flows.

## 3. The comparison

| Rule | Value |
|---|---|
| Baseline | median of the last 10 rows with the same runner label, CPU model, TLS mode, transport, flow count and metric |
| Throughput regression | below 90% of the baseline |
| Memory regression | above 115% of the baseline |
| Fewer than 10 earlier rows | verdict `baseline n/10`, no comparison |
| On a regression | a `::warning::` annotation and the row; the job passes |

The margins are constants at the top of `ops/ci/perf_compare.py`; a change to them changes this section in the same pull request.

## 4. Measurements

Local, on a shared 48-core build host under other load, `--shards 1`, 5 runs of 5 s: 1 flow 5950 to 7522 Mbit/s, 8 flows 4335 to 6680 Mbit/s; relay peak 4812 to 5432 KiB at 1 flow, 8592 to 9136 KiB at 8 flows. The same host with `--shards 2` and 3 runs of 10 s gave 2244 to 6521 Mbit/s for 1 flow, which is why the driver uses one shard.

On `ubuntu-24.04` hosted runners, run 48499027270 on this design's pull request, `--shards 1`, 5 runs x 10 s. The relay used kernel TLS on both runners.

| Runner CPU (4 CPUs) | 1 flow, Mbit/s per run | median | 8 flows, Mbit/s per run | median | Relay peak, 8 flows |
|---|---|---|---|---|---|
| AMD EPYC 9V74 (attempt 1) | 257.7, 256.1, 4802.7, 232.8, 208.1 | 256.1 | 228.6, 230.7, 224.4, 226.5, 224.4 | 226.5 | 10352-10632 KiB |
| AMD EPYC 7763 (attempt 2) | 164.4, 183.2, 3182.7, 159.9, 3541.3 | 183.2 | 174.1, 169.9, 167.8, 172.0, 167.8 | 169.9 | 10396-10576 KiB |

What follows from these numbers:

- One runner label runs on more than one CPU model, and the 8-flow medians of the two differ by 25%, more than the margin. The baseline is therefore taken per CPU model as well as per label (§3), and per TLS mode, since kernel and user-space TLS differ by more than ten times. The first ten rows of each model build that model's baseline.
- Within one runner, 8 flows vary by under 3% across runs and peak memory by under 3%: inside the 10% and 15% margins.
- One flow is bimodal: most runs carry 160 to 260 Mbit/s, and one or two of five carry 3200 to 4800. The median of five keeps the lower group while at most two runs are high; three high runs would move it. This is the relay's behaviour over WebSocket with kernel TLS (the slow, variable single flow also seen in [`relay-same-machine-comparison-2026-11`](../measurements/relay-same-machine-comparison-2026-11/README.md)), and it is the most likely source of a false regression in the report-only period.
- With kernel TLS on loopback the relay carries about the same at 8 flows as at 1, around 170 to 230 Mbit/s; with user-space TLS on the local host it carried several Gbit/s. The benchmark measures the path the relay takes by default.
- The `measure` job took 3 min 42 s, 1 min 29 s of it the release build.

## 5. Blocking (designed)

After at least 20 rows from merges, a pull request adds the measurement to the merge queue run of a pull request that changes the relay workspace, compares it with the same baseline, and fails on a regression unless the pull request body carries a line `perf-accepted: <reason>`. Before that, `perf-results` gets a ruleset that lets only this workflow write it. The gate is done when it has blocked a planted 20% throughput regression and passed 20 ordinary merges with no false block. Making it a required check is the maintainer's ruleset change.
