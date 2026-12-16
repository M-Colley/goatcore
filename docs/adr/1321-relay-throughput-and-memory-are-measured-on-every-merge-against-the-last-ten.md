# ADR 1321 — Relay throughput and memory are measured on every merge against the last ten

| Field | Value |
|---|---|
| Status | Accepted (2026-12-10), with the report-only benchmark job: built in `.github/workflows/perf-relay.yml`, `goat-relay/benches/loopback_throughput.rs` and `ops/ci/perf_compare.py`; blocking (decision 5) and the further metrics (decision 6) are designed, not built ([`performance-regression-gates.md`](../design/performance-regression-gates.md)) |
| Date | 2026-12-10 |
| Repo scope | goat core: a new workflow `.github/workflows/perf-relay.yml`, a new load driver in `goat-relay/benches/`, a new comparison script in `ops/ci/`, the data branch `perf-results`; design [`performance-regression-gates.md`](../design/performance-regression-gates.md) |
| Supersedes | [ADR 1012](1012-load-testing-discipline.md) |
| Superseded by | — |
| Related | [ADR 1008](1008-soak-testing-discipline.md) (soak testing), [ADR 0709](0709-block-33-relay-rewrite-architecture.md) (goat-relay architecture), [ADR 1013](1013-continuous-architectural-chaos.md) (continuous chaos), [ADR 1314](1314-parsers-an-outside-actor-reaches-are-fuzzed-and-state-machines-property-tested.md) (fuzzing and property tests) |

## TL;DR (for a layperson)

goat's relay carries mesh traffic between machines that cannot reach each other directly, so how fast it moves data and how much memory it needs matter to every goatnet. Today those numbers are measured by hand now and then, so a change that makes the relay 20% slower could be merged and nobody would know until a goatnet felt it. Under this decision, every merge that can change the relay runs the same benchmark on the same kind of machine, writes the result to a file in the repository, and compares it with the last ten results. At first the comparison only reports; once there is enough history to trust it, a slowdown past the stated margin stops the merge unless the change says why it is accepted.

## Context

[ADR 1012](1012-load-testing-discipline.md) (Proposed since 2026-04-28) made load testing a required pre-production test class: four measured answers per component (throughput ceiling, latency under load, density ceiling, behaviour past saturation) before any production-ready claim, in four tiers from a per-PR smoke run to a multi-hour sustained run. Its status says what happened: the Zenoh load harness `ops/loadtest/` was built, and no gate enforces any of it. Ceilings have been measured as dated, one-off runs in `docs/measurements/` (the goat-relay and NetBird relay comparison, the NetBird load test, Spock process cost, the front-door mutual-TLS runs). Each answers its question on the day it ran; none is repeated.

What the project lacks is not a ceiling but a trend. `goat-relay` and `goat-relay-protocol` have criterion benches (`goat-relay/benches/routing_dispatch.rs`, `goat-relay-protocol/benches/wire_format.rs`). The `bench` job in `goat-relay.yml` runs one of them on pull requests that touch the relay and prints the result to the log; nothing keeps the number, so nothing can say whether a merge made the relay slower. A regression is found only if someone repeats a dated measurement by hand.

A per-merge comparison needs three things a dated measurement does not: the same machine type every time, a stored history, and a margin wide enough that runner noise does not block ordinary merges. GitHub-hosted runners of one label are the same type but not the same machine; the margin and the median of several past results absorb that.

## Decision

1. **A per-merge relay benchmark.** The workflow `perf-relay.yml` runs on every push to `main` that changes the relay workspace (`goat-relay/**`, `goat-relay-protocol/**`, the root `Cargo.toml` and `Cargo.lock`), its driver, its comparison script or itself; on manual dispatch on `main`, which the weekly run of path-filtered workflows (`ops/ci/weekly-path-filtered.py`) makes once a week with no change, so the history also records runner drift. It runs on one fixed runner label, `ubuntu-24.04` (GitHub-hosted, x86_64). It builds `goat-relay` with the release profile, starts it with one shard on loopback with a self-signed certificate and a synthetic relay secret generated in the job, and drives it with the in-tree load driver: WebSocket over TLS, 1 flow and 8 flows (a flow is one sending peer and one receiving peer), five runs of 10 seconds each. One shard, because with two a flow's connections land on one shard or on both by chance, and the results split in two. It records, per flow count, the median received payload throughput in Mbit/s, and the relay process's peak resident memory (`VmHWM`) over the 8-flow runs.
2. **Results are appended to a file in the repository.** Each run appends one row per metric to `relay.csv` on the branch `perf-results` of goatcore: UTC time, commit, trigger, runner label, the CPU model the runner reports, transport, flows, value, unit, the TLS mode the relay reported (kernel or user space), and the verdict of decision 3. The branch holds only result files and is written only by this workflow's job, which alone has `contents: write`. `main` is not used: its rules require a pull request and a signed commit for every change, and a result row is data, not a change to review.
3. **The comparison.** For each metric, the baseline is the median of the last ten rows on `perf-results` with the same runner label, CPU model, TLS mode (kernel or user space), transport and flow count. The CPU model is part of the key because one hosted label runs on more than one model, and two of them measured 25% apart. A throughput below 90% of its baseline, or a peak memory above 115% of its baseline, is a regression. With fewer than ten earlier rows the verdict is `baseline n/10` and nothing is compared. The margins are the starting values; a change to either is a pull request that changes the design document and the comparison script together.
4. **Report-only first.** The job does not fail on a regression. It writes a warning annotation and a table (value, baseline, change, verdict) to the run summary and keeps the rows. It is not a required check.
5. **Blocking comes later, by a separate change.** After at least 20 merges have been recorded, a further pull request adds the same measurement to the merge queue run of a pull request that changes the relay workspace, compared with the same baseline, and fails it on a regression unless the pull request body carries a line `perf-accepted: <reason>`. Making it a required check is a ruleset change the maintainer makes. The gate is done when it has blocked a planted 20% throughput regression and passed 20 ordinary merges with no false block (release roadmap row 1.5-c).
6. **More metrics use the same mechanism.** The relay-protocol parse benches, the resident memory of each service under the small-computer profile (`ops/goatbuilder/families/small-computer.yaml`) and failover latency (SPIRE and relay failover in the VM harness, nightly rather than per merge) each add their own file on `perf-results` and their own margin in the design document. Each starts report-only.
7. **Ceilings stay measurements.** The four questions of ADR 1012 (throughput ceiling, latency under load, density ceiling, behaviour past saturation) are answered by dated measurements in `docs/measurements/<topic>-<yyyy-mm>/` with their scripts and data, as now. No gate requires one. A claim about a component's capacity cites the measurement it rests on. ADR 1012's per-PR smoke tier, its tier table and its rule that no component is production-ready without all four answers are withdrawn.

## Alternatives considered

**Keep ADR 1012 and add the gate beside it.** ADR 1012's central rule, no production claim without four measured ceilings per component, is enforced by no gate, and a per-merge gate could not enforce it: a ceiling is a multi-hour run on dedicated machines. Leaving it Proposed beside a working gate leaves two statements of the project's performance discipline, only one of them checked.

**criterion's own saved baselines.** criterion compares a run with a baseline saved on the same machine. A hosted runner is a new machine each time, so the saved baseline is lost with it, and one earlier run is a noisier baseline than the median of ten.

**A third-party benchmark-tracking action or service.** These keep history on a pages branch or an outside server and draw charts. They add an action from outside the organisation with write access to the repository, or send results to a service. A CSV file and a short script in `ops/ci/` do what the comparison needs and are read with any tool.

**A self-hosted runner on one fixed machine.** A single machine gives less noise than a hosted runner. goatcore is a public repository; a self-hosted runner that runs pull-request code is a standing risk, and the machine becomes one more thing to keep. The hosted label with a median and a margin is the starting point; trigger conditions below say when to revisit.

**Commit result rows to `main`.** Each merge would need a bot pull request through the merge queue, or a bypass of `main`'s rules for a bot. Either costs more than a data branch and adds nothing a reviewer would read.

**Measure on every pull request now.** Doubles the runner time before the measurement has shown how noisy it is. Report-only on `main` first gives the noise figures that decide whether the margins hold.

## Consequences

**Positive.** A relay throughput or memory regression is visible on the merge that caused it, with the commit named in the row. The history of `relay.csv` is a record of relay performance per commit that any dated measurement can be checked against. The mechanism carries the other metrics in decision 6 without new tooling.

**Negative.** Hosted runners differ in CPU model within one label, so each model builds its own baseline, and a model seen rarely stays at `baseline n/10` for longer. The single-flow result is bimodal on these runners; the median of five runs and the report-only period show how often that moves a verdict before anything blocks. The data branch has no ruleset; a person with write access could edit its history. While the comparison only reports, that changes no outcome; before it blocks (decision 5) the branch gets a rule that only the workflow writes to it. Loopback throughput is not network throughput: it tracks the relay's own processing cost, not what a goatnet's links carry. The weekly run and the per-merge runs use runner minutes; the design document records the measured minutes per run.

## Assessor view (SCA-R)

This supports SA-11 (developer testing and evaluation) and CM-3 (configuration change control) by making a measured effect of each change to the relay part of the record of that change, and CM-4 (impact analysis) by comparing it with a stated baseline. It does not bear on any access or cryptographic control: the benchmark runs in CI only, with a self-signed certificate and a secret generated in the job, and touches no goatnet. The residual risk is a regression smaller than the margin, or one hidden by runner noise during the report-only period; the compensating control is the dated ceiling measurements of decision 7 and the per-commit history that lets any later measurement be traced back to the merge that moved it.

## Trigger conditions for revisit

- In the report-only period, more than one of 20 ordinary merges shows a throughput regression past 10% or a memory regression past 15%: widen the margin, add runs, or move to a fixed self-hosted machine.
- GitHub retires or changes the hardware behind the `ubuntu-24.04` label: start a new baseline under the new label.
- The relay's default transport moves to QUIC, or WebSocket is withdrawn: the benchmark follows the default transport.
- A goatnet reports a relay throughput or memory problem that the per-merge history did not show.
