# ADR 1322 — Every night, CI runs the replicated stores under injected faults and the fabric under trashgoat's chaos traffic, and reports

| Field | Value |
|---|---|
| Status | Proposed |
| Date | 2026-12-10 |
| Repo scope | Multi. goat core: a new `.github/workflows/chaos-nightly.yml`; `ops/postgres/spock/tests/partition-harness/run.sh`, a new `ops/postgres/spock/tests/lib/faults.sh`, `ops/postgres/spock/tests/lib/two-site.sh`; design [`island-mode-multi-writer.md`](../design/island-mode-multi-writer.md) §6. goatstuff, for the fabric axis: trashgoat (`ops/goat-trashgoat/`, [`docs/design/trashgoat.md`](https://github.com/usareur-af/goatstuff/blob/main/docs/design/trashgoat.md), `ops/ansible/roles/goat-trashgoat/`, `.github/workflows/goat-trashgoat-image.yml`) |
| Amends | ADR-1013 |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1013](1013-continuous-architectural-chaos.md) (continuous architectural chaos, Proposed), [ADR 1165](1165-island-mode-multi-writer-every-site-admits.md) (every site writes; D5 the partition harness), [ADR 1193](1193-revocations-are-absorbing-on-replicated-mesh-and-identity-tables.md) (revocations are absorbing), [ADR 1205](1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md) (the hub authorizes every join and platform admin), [ADR 1008](1008-soak-testing-discipline.md) (soak testing), [ADR 1312](1312-one-threat-model-with-a-row-for-every-component-and-hop-and-ci-refuses-one-without.md) (one threat model) |

## TL;DR (for a layperson)

goat's sites each keep a copy of the shared records (who may join, which keys are valid, who is an administrator) and copy each other's changes when they can reach each other. goat's data fabric carries every publisher's messages to every subscriber, a store and an audit log. Tests check both, but only on a clean network, with correct clocks and ordinary messages. Under this decision CI runs two kinds of trouble every night. The first is what the field does to the sites: a link that drops and delays traffic or carries only one direction, a site whose clock is wrong, a site whose database dies. The second is what a careless or hostile publisher does to the fabric: messages far too large, malformed ones and sudden floods, sent by trashgoat, goat's own chaos publisher. Each night's run is checked against stated rules and reported. It blocks nothing until it has been steady long enough to trust.

## Context

**The replicated stores.** The partition harness (`ops/postgres/spock/tests/partition-harness/run.sh`, [ADR 1165](1165-island-mode-multi-writer-every-site-admits.md) D5) starts two postgres-spock sites carrying the NetBird management, Kratos and Hydra schemas and the admin stores. It cuts replication between them, runs each scenario of [`island-mode-write-inventory.md`](../design/island-mode-write-inventory.md) §10 on both sides, heals, and checks three common conditions: drift-watch reports every replicated table equal; every `spock.exception_log` and `spock.resolutions` row is one the scenario expects; no setup key, token, peer key or login identifier is issued to two subjects. `partition-harness.yml` runs it on pull requests and pushes to `main` that touch the paths it covers. A cut there is two disabled subscriptions over a clean Docker bridge, with every container on the host's clock, and no process is ever killed. The threat model's replicated-state section ([`threat-model.md`](../security/threat-model.md), TM-state-1 to TM-state-5) states what must hold across a partition; each claim rests on tests that run on that same clean network and clock.

**The fabric's data plane.** [`pubsub-best-practices.md`](../design/pubsub-best-practices.md) §5 holds a sizing table measured on a trial fabric. Up to 1 MiB a sample is delivered, stored and audited with its bytes. From 1 MiB to 2 MiB it is stored and audited without its bytes. From 2 MiB to 16 MiB the store drops it with no error to the publisher and no audit entry saying so; a 12.5 MB put that vanished this way is how the table was found. trashgoat ([goatstuff `docs/design/trashgoat.md`](https://github.com/usareur-af/goatstuff/blob/main/docs/design/trashgoat.md)) is goat's own tool for this axis, built in goatstuff. It is a publisher that takes declarative experiment specs on the control topic `ops/trashgoat/control/<spec-id>/v1` and publishes under `trashgoat/<experiment>/...`. A spec chooses a payload generator (sized bytes, chunked with a manifest, JSON shapes) and a cadence (one shot, every N ms, bursts), capped at `TRASHGOAT_MAX_HZ`, 100 by default; a cleanse deletes every key a spec wrote. An operator fires it by hand from the portal. Nothing runs it on a schedule, and nothing checks what the fabric did with its traffic against a rule.

[ADR 1013](1013-continuous-architectural-chaos.md) (Proposed) designs invariant probes run continuously against a live goatnet. Nothing of it is built, and running faults against a standing goatnet is not acceptable before the same faults have been run in CI.

## Decision

1. **A nightly workflow, `chaos-nightly.yml`, runs two axes on `main`.** It is scheduled once a day, can be dispatched by hand, and runs on a pull request that changes the workflow or its fault and check scripts. It runs only in CI, against containers the job starts; never against a standing goatnet.

2. **Axis 1: faults on the replicated stores (Jepsen-style), through the partition harness.** The harness takes `HARNESS_FAULT`. Each class runs the harness's three shards (`HARNESS_SHARD`), so every scenario runs once per class per night:
   - `none`: the harness as `partition-harness.yml` runs it; the night's baseline.
   - `loss`: during the whole scenario, traffic between the two site databases, both directions, loses 10% of packets and is delayed 50 ms ± 20 ms. It uses `tc netem` in each site container's network namespace, filtered to the other site's address, so the harness's own connections are not affected.
   - `skew`: site B's database runs 120 s behind site A's, through libfaketime preloaded into a postgres-spock image built for the run from the harness image with EPEL 9's `libfaketime`. The run checks the offset at start-up and stops if it is not within 5 s of the setting.
   - `kill`: after both sides' island writes and before the heal, site B's database container gets SIGKILL and is started again; the scenario continues when it accepts connections.
   - `oneway` (designed): one direction between the sites dropped by nftables for the whole cut, the other kept.
   - `sever` (designed): a cut held for hours, not seconds.

   The checks are the harness's three common conditions and each scenario's own check, unchanged; they carry TM-state-5 (`kratos-c2-platform-admin-grant-hub-only`) and the no-two-subjects rule of [ADR 1205](1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md). Each run adds one number per scenario, **convergence time**, from the heal to both sites' slots confirming the other's WAL. The bound is 120 s on the GitHub-hosted `ubuntu-24.04` runner.

3. **Axis 2: data-plane chaos on the fabric, from trashgoat scenarios run headless.** The job starts a fabric of its own: a goat Zenoh router with a storage for `trashgoat/**`, the audit subscriber, and a canary publisher and subscriber at 10 Hz on a key outside `trashgoat/**`. It runs trashgoat from its published image `ghcr.io/usareur-af/goat-trashgoat`, pinned by digest. A scenario runner in goatcore plays the portal's part with no portal and no operator: for each scenario it publishes the spec on `ops/trashgoat/control/<spec-id>/v1`, activates it, waits for its cadence to finish, then pauses and cleanses it. Scenarios are files in the repository, one per scenario, each a trashgoat spec plus the invariants it is checked against:
   - **Oversized payload**, one scenario above each threshold of [`pubsub-best-practices.md`](../design/pubsub-best-practices.md) §5's sizing table: 64 KiB + 1 byte, 1 MiB + 1 byte, 2 MiB + 1 byte, 16 MiB + 1 byte, and 12.5 MB (the size that found the table).
   - **Malformed shapes**: `json_shape` templates that are not valid JSON once rendered, bytes under a key that declares JSON, an empty payload, and a key at the namespace's depth limit.
   - **Rate spike**: a burst at trashgoat's 100 Hz cap for 60 s.
   - **Slow subscriber**: a subscriber on `trashgoat/<experiment>/**` that takes 1 s per sample, while a 100 Hz burst runs.

   The invariants, and how the runner measures each:
   - **No silent drop above the sizing-table thresholds.** Every scenario's topic pattern uses `{seq}` and its cadence fixes the count, so the runner knows every key trashgoat publishes and its size; trashgoat logs each publish that fails (`publish failed`, with the key). After the cadence ends the runner asks `session.get` for each key. The key passes if the store returns a sample of the published size, or if trashgoat's log, the router's log or the audit record for that key reports the sample as refused or dropped. A key with neither fails the scenario: that is a silent drop.
   - **No subscriber starvation.** The canary subscriber records each canary sample's arrival against its publish time, which the sample carries. Under every scenario, and above all the rate spike and the slow subscriber, it must receive every canary sample, each within 1 s of its publish. A missed sequence number or a later arrival fails the scenario.
   - **The audit sees every publish.** The runner counts the audit subscriber's records whose key is under `trashgoat/<experiment>/**` and compares the count with the keys the scenario published (its cadence's count, less the publishes trashgoat logged as failed): they must be equal.
   - **Storage is bounded.** The runner measures the storage directory's size before the scenario and after its cleanse, and asks `session.get trashgoat/<experiment>/**`. After the cleanse the query returns nothing, and the directory has grown by no more than the bytes the scenario published, plus 4 KiB for each key, plus 1 MiB; the growth is reported. RocksDB keeps deleted values until it compacts, so the directory does not shrink at once (measured: a 12.5 MB sample still on disk 20 s after its cleanse; the per-key record measured 0.2 KiB for 1 KiB samples and 3.8 KiB for a 16 MiB one).
   - **The fabric stays up.** After every scenario the router, the audit subscriber and trashgoat are still running, and a canary sample published then arrives.

   Each scenario's result (pass or fail, the first failed invariant, and the measured numbers: stored and dropped keys, audit count against publish count, the canary's worst delay and missed samples, the storage delta) goes to the job summary and to an uploaded artifact, as axis 1's do. Axis 2 is designed, not built; the scenario runner, its scenario files and its job come in the pull requests that follow this one. A change to trashgoat's control contract or spec shape in goatstuff is matched in the runner in the same release.

4. **Report-only.** The jobs are not part of any required check and do not feed `ci-result`. Each job writes its results table to the job summary and uploads it: scenario, pass or fail, first failure, and for axis 1 the convergence time. A failed scenario marks the job failed, so the night's run shows red on `main`'s Actions page, and nothing waits on it. The exception is a failure listed as known for its fault in `ops/postgres/spock/tests/partition-harness/chaos-known.tsv`, with the reason, and only when it is that scenario's only failure. Such a scenario is shown as known and does not mark the job failed, so a red night means a failure nobody has explained yet. A scenario the job was to run that reports no result marks it failed.

5. **Steps that follow on axis 1, each in its own pull request,** in the order the raise-the-bar plan gives:
   1. `oneway` and `sever`;
   2. the partition-revoke suite (`ops/postgres/spock/tests/partition-revoke/run.sh`, TM-state-1 to TM-state-4) under the same faults;
   3. a planted defect (an admission that skips the hub check) the run must catch;
   4. per-release publication of both axes' results in `docs/measurements/chaos-<release>/`.

6. **Each axis becomes gating only by a later decision.** That needs 14 consecutive nightly runs passing with every class and scenario of the axis, and its planted defect caught (for axis 2: a storage stanza that drops large samples silently, which the oversized-payload scenarios must fail). That decision names which classes block what.

7. **This amends ADR 1013 in part.** The CI-side nightly run of both axes is decided here. ADR 1013's probes against a live goatnet stay designed and Proposed, and do not start before this run has been steady for the 14 nights of decision 6. trashgoat's operator-fired use on a goatnet, from the portal, is unchanged.

## Alternatives considered

**Inject faults in the per-change `partition-harness.yml` run.** It would find a fault-dependent failure on the change that causes it. It would also multiply that workflow's minutes on every pull request that touches Spock, and a fault class that is not yet steady would block unrelated changes. Nightly on `main` finds the same defects a day later at a fixed cost, and moves into the per-change run class by class once a class is steady (decision 6).

**Simulate clock skew in the scenarios** (write rows with timestamps set in the past). It tests only the code that reads those columns. Spock's conflict resolution, `now()` in triggers and commit timestamps all read the database's clock; only a process whose clock is wrong exercises them together. libfaketime does that for one container without changing the runner's clock, which every other container shares.

**Pause a container (`docker pause`) instead of killing it.** A pause keeps the database's memory and connections; it tests a slow site, which `loss` already covers. A kill loses everything not yet flushed and makes the database recover, which is what a site losing power does.

**Use a chaos framework (Pumba, Chaos Mesh, Toxiproxy).** Each adds an image or a proxy to trust and pin. Pumba and Chaos Mesh drive the same `tc netem` and signals this run uses; Toxiproxy proxies TCP, so it would change how the subscriptions connect. Three shell functions with `tc`, `nsenter` and `docker kill` are smaller than any of them.

**A new load generator for the fabric axis.** trashgoat already has the payload generators, cadences, rate cap, namespace and cleanse the axis needs, and an image built and published from goatstuff. Driving its control topic from a script keeps one tool for operators and CI; a second generator would drift from it.

**Run trashgoat against a standing goatnet on a schedule.** Operators do this today by hand. On a schedule it would put large and malformed traffic on a fabric people use every night, and a defect it found would already be in production. The CI fabric finds it first.

## Consequences

**Positive.** The claims of TM-state-5 and the common conditions are shown to hold, or found not to, under the faults a field partition brings, every night, without slowing a single pull request. Convergence time becomes a number tracked per scenario. The sizing table's silent drop, found once by accident, becomes a check that runs every night, and the fabric's audit, storage and fairness claims get rules a run can fail.

**Negative.** Axis 1 is twelve jobs a night (409 runner-minutes in its first run, Actions run 48499353650); axis 2 adds its own jobs. The `skew` image installs `libfaketime` from EPEL at run time, so a night when EPEL is unreachable fails that class with the install named in the log. Axis 2 depends on goatstuff's trashgoat image and control contract; a change there breaks the driver until it is matched. A failing nightly run blocks nothing; it depends on someone reading `main`'s Actions page until decision 6 makes it gating.

## Assessor view (SCA-R)

The run supports these NIST SP 800-53 controls:
- CA-8 (penetration testing, here fault injection);
- SI-6 (security and privacy function verification);
- CP-10 (system recovery and reconstitution: a site's database recovers from a kill and rejoins);
- SC-24 (fail in known state);
- SC-5 (denial-of-service protection: no subscriber starvation under a publish flood);
- AU-12 (audit record generation: every publish is audited).

It tests the controls the threat model's TM-state rows name under loss, clock skew and crash. It tests the fabric's audit and storage claims under oversized, malformed and flooding traffic. The existing tests run both only on a clean network with ordinary messages. Residual risk: two sites and one router on one runner do not reproduce every field failure (a long severance, a disk filling, a partner's site); decisions 2, 3 and 5 list the classes that follow. No waiver is needed.

## Trigger conditions for revisit

- 14 consecutive nightly runs pass with every class of an axis and its planted defect is caught: decide which classes become gating (decision 6).
- A fault class fails on more than three nights in fourteen for a reason that is the injection and not the system under test: change the injection or its numbers.
- The partition harness moves off Docker on one host (to VMs or real hosts): the fault library moves with it.
- trashgoat's control contract or spec shape changes in goatstuff: the driver and its scenarios change in step.
- ADR 1013's live-fabric probes are proposed for building: they start from this run's fault classes, scenarios and results.

## Amendment 2026-12-12 — partition-harness.yml has no push run

Context line 19 says `partition-harness.yml` runs on pull requests and pushes to `main` that touch the paths it covers. Since goatcore #3503 it runs on those pull requests and on manual runs (`workflow_dispatch`), not on pushes. `main` is run each week by `weekly-path-filtered.yml`, and a manual run on `main` attests the delay scenarios the island G3 record reads (`ops/ci/island-g3-record.py`). This decision is unchanged: the nightly fault run is `chaos-nightly.yml`, a separate workflow.
