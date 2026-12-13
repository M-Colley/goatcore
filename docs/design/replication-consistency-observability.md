# Replication & consistency observability

Status: built (tactical pack): alert rules in `ops/compose/mgmt-host/monitoring/rules/spock.yml`, drift watch in `ops/ansible/roles/spock-drift-watch/`; the §9 fire tests and drill have no recorded run. Decided 2026-05-03.

Canonical reference for **how we see, alert on, and RCA** the inter-site and intra-site consistency surface. Consolidates the observability obligations scattered across `ha-multi-site.md`, `ha-multi-site-validation.md`, [`daily-state-reconciliation.md`](daily-state-reconciliation.md), [ADR 0823](../adr/0823-daily-state-reconciliation.md), and [ADR 1010](../adr/1010-ory-on-spock-mindful-operation.md). Companion to (not replacement for) the global metric/alert architecture in [ADR 0815](../adr/0815-observability-stack.md) and the wide-event layer in [ADR 0822](../adr/0822-wide-event-observability-otlp-openobserve.md).

**Forward-composes-with:** [ADR 0224 (progressive configuration rollout with automatic revert)](../adr/0224-progressive-config-rollout-with-auto-revert.md) and the design at [`progressive-config-rollout.md`](progressive-config-rollout.md). The rollout coordinator's activation gates ride this doc's metric/alert substrate; the post-partition convergence behavior the rollout coordinator depends on is the post-partition convergence runbook this design owns. Activation-backlog flush + revert-backlog flush are the two specific events the rollout coordinator adds to the convergence runbook — see [`progressive-config-rollout.md §5`](progressive-config-rollout.md).

This doc owns the *consistency-class* alert taxonomy. Liveness / latency / capacity stay where they live today.

## 1. Problem

Production cutover to Spock-multi-master puts replication-correctness in the load-bearing path of the mgmt-plane. We need to be able to:

1. **See** — at any moment, is replication healthy across all sites for every replicated DB.
2. **Alert** — silent divergence is the worst class of failure; the alert taxonomy must catch it before an operator notices via secondary symptoms (failed enrollments, silently-lost identity column writes, conflict-log accumulation).
3. **RCA** — when something breaks, the operator has a deterministic path from "alert fired" → "root cause identified" → "remediation applied" → "convergence verified."

The hardest case is **post-island-mode rejoin**: a site partitioned for hours/days, conflict resolutions accumulate, slot WAL retention drifts, divergence-by-LWW becomes possible, and the operator has to know whether to declare convergence or remain in incident state. Its operator-facing runbook is [`../operations/post-partition-convergence-runbook.md`](../operations/post-partition-convergence-runbook.md) (§5); the advisory-mode reconciler (ADR 0823) is designed, not built (52D, below).

## 2. Three-layer time-horizon model

Carried forward verbatim from [`daily-state-reconciliation.md`](daily-state-reconciliation.md) §2 — this doc adds the *observability* surface for each layer; the reconciliation logic itself lives there.

| Layer | Cadence | Mechanism | What it catches |
|---|---|---|---|
| **L1 — Spock** | sub-second | Logical replication via Spock 5.x | Steady-state churn |
| **L2a — ACE drift-watch** | hourly | pgEdge ACE row-level diff per [ADR 1010 §D5](../adr/1010-ory-on-spock-mindful-operation.md) | Row-level divergence within an hour |
| **L2b — Schema-coherence tracker** | hourly | `pg_dump -s` SHA-256 cross-site compare | Schema drift |
| **L3 — Daily reconciler** | 24h | Snapshot exchange + canonical merge per [ADR 0823](../adr/0823-daily-state-reconciliation.md) | What L1+L2 missed |

Each layer has independent failure modes. **An observability story that only watches L1 is incomplete by construction.** The tactical pack delivers the L1 + interim-L2a observability; full L2b / L3 observability ride their respective implementation blocks.

## 3. Alert taxonomy

Three classes — keep them disjoint, name them so operators know what changed:

Every summary names its site. The mgmt host's Prometheus sets `site` as an external label ([`prometheus.yml`](../../ops/compose/mgmt-host/monitoring/prometheus.yml), `global.external_labels`), not on the series. A rule template's `$labels` does not hold external labels, so a summary names the site from the series' own `site` label when it has one, else from `$externalLabels.site`. Before this, every summary in the mgmt-host rules rendered an empty site on the mgmt host. Built; promtool renders one summary from `spock.yml` and one from `ntp.yml` both ways ([`alert-summaries-name-the-site.test.yml`](../../ops/compose/mgmt-host/monitoring/tests/alert-summaries-name-the-site.test.yml)).

### 3.1 Liveness (already covered)

`PostgresDown`, `SignalServerDown` — exporter unscrape-able. Lives in [`spock.yml`](../../ops/compose/mgmt-host/monitoring/rules/spock.yml) `postgres.availability` group + [`signal-server.yml`](../../ops/compose/mgmt-host/monitoring/rules/signal-server.yml).

### 3.2 Replication health (L1)

| Alert | Severity | Fires when | Status |
|---|---|---|---|
| `SpockSubscriptionLag` | — | removed | removed: it read `spock_subscription_lag_seconds`, which no query produced, so it never fired. Spock 5's `sub_show_status()` has no lag column, and `spock.lag_tracker`'s lag is the time since the last change arrived: it grows without end on an idle database (measured past 370 s seven minutes after the last write, subscriptions replicating). The replication backlog is `SpockSlotWALSenderLag`, at the provider: on an idle two-site mesh its `pending_bytes` read 0 and the WAL senders' `replay_lag` 0 or NULL (measured over four minutes) |
| `SpockSlotInvalidated` | critical | `pg_replication_slot_wal_status_lost == 1` for 1m | shipped |
| `SpockSlotWALNearLimit` | critical | `pg_replication_slot_retained_wal_bytes` > 80% of its own Postgres's `spock_config_max_slot_wal_keep_size_bytes` (the live cap, matched on `instance`) for 5m (was divided by `spock_max_slot_wal_keep_size_bytes`, a series the exporter never emitted, so it never fired) | shipped, fixed; measured by its promtool unit test (`monitoring/tests/spock-slot-wal-near-limit.test.yml`) |
| `SpockConflictLogged` | warning | `increase(spock_resolutions_total[5m]) > 0`, one series per replicated database (`datname`) (was `spock_conflict_log_total`, a metric that never existed: F-574) | built: the mgmt host's postgres-exporter counts `spock.resolutions` in every database Spock replicates (the observability role's `pg_monitoring_spock_databases`: the Spock mesh's databases, and Ory's when Ory replicates). Until 2026-11-14 it read only the `postgres` database, which has no spock schema, so the metric was never exported there. Proven by `ops/postgres/spock/tests/exporter-every-database/run.sh` (a real conflict in kratos counted, CI `postgres-spock.yml`) and `ops/compose/goat-obs/prometheus/tests/spock-every-database.test.yml` (promtool) |
| `SpockApplyExceptionLogged` | warning | `increase(spock_exceptions_total[5m]) > 0`, one series per replicated database (`datname`) | built, read in every replicated database as `SpockConflictLogged` is; its promtool case is in the same test file (ADR 1193) |
| **`SpockSubscriptionNotReplicating`** | **critical** | `spock_subscription_lag_replicating == 0` for 2m, one series per subscription in each replicated database (`datname`) | built; measured: the mgmt host's postgres-exporter reports it for netbird and kratos, 1 while replicating and 0 once kratos's subscriptions are disabled (`ops/postgres/spock/tests/exporter-every-database/run.sh`, CI `postgres-spock.yml`), and by promtool (`monitoring/tests/spock-subscription-status.test.yml`). Before, the query ran only in `postgres`, which has no spock schema, and asked `sub_show_status()` for a column it does not have, so the alert had no series and could not fire |
| `SpockMeshSubscriptionsMissing` | critical | per database, `spock_mesh_expected_subscriptions` (one per declared peer site, a textfile the `spock-mesh-peering` and `ory-narrow-repset` roles write from the inventory) greater than `spock_mesh_subscriptions_replicating` (the subscriptions whose status reads `replicating`), for 5m; a database with no series reads 0 | built; measured on a five-site Docker mesh with `max_worker_processes` 16, where two of hydra's four subscriptions at a site never replicated: it fires there, and does not with the rules before it (`monitoring/tests/spock-mesh-subscriptions.test.yml` covers a subscription with no status series at all); the role's textfile by `roles/spock-mesh-peering/tests/test-expected-metrics.sh` |
| `SpockApplyWorkersMissing` | critical | `spock_mesh_subscriptions_configured > spock_mesh_subscriptions_running` for 5m, per database: enabled subscriptions in `spock.subscription` against Spock apply workers in `pg_stat_activity` | built; measured on the same mesh (hydra: 4 configured, 2 running) and by promtool |
| `PostgresBackgroundWorkersNearLimit` | warning | `pg_background_workers_in_use >= 0.85 * pg_background_workers_max` (`max_worker_processes`) for 10m | built; measured on the same mesh (15 of 16 in use) and by promtool |
| `PostgresExporterScrapeFailing` | warning | `pg_exporter_last_scrape_error == 1` for 15m | built; measured: 0 with the exporter's DSN on `netbird` (it was 1 on every scrape with the DSN on `postgres`), by the same exporter test and promtool test |
| **`SpockSlotInactive`** | **critical** | `pg_replication_slot_active == 0` for 2m | built (`ops/compose/mgmt-host/monitoring/rules/spock.yml`) |
| **`SpockSlotWALSenderLag`** | **warning** | per-subscriber WAL sender backlog > 100 MB for 5m | built (`ops/compose/mgmt-host/monitoring/rules/spock.yml`) |

The three new alerts close known blind spots:

- **NotReplicating** catches a subscription stuck in `init` / `down` / `unknown` state where lag isn't being measured at all (lag stays 0 → no `SubscriptionLag` alert → silent halt).
- **SlotInactive** catches the 2026-04-25 Mac observation pattern: the subscription view says "replicating" while `pg_replication_slots.active = false`. Both directions are needed — `replicating==1` AND `active==1` — and we alert when either falls.
- **SlotWALSenderLag** is the *provider-side* mirror of subscriber lag: catches the case where the provider's WAL is queueing up faster than the network drains it (no consumer-side lag alert fires until the queue actually starts replaying).

### 3.3 Drift / divergence (L2)

| Alert | Severity | Fires when | Status |
|---|---|---|---|
| **`SpockACEDriftDetected`** | **warning** | `spock_ace_drift_rows > 0` (any table-diff row in the last hourly run) | built, interim cron (`ops/ansible/roles/spock-drift-watch/files/spock-drift-watch.sh`) |
| `SpockACEDriftWatchStale` | warning | `time() - spock_ace_drift_watch_last_run_seconds > 7200` (2× cadence) | built (`ops/compose/mgmt-host/monitoring/rules/spock.yml`) |
| `SpockSchemaDriftDetected` (L2b) | warning | per-DB schema hash mismatch across sites | deferred — Block 52C |

ACE drift-watch is delivered as a Prometheus textfile-collector cron in the tactical pack — a small bash + SQL script run by systemd timer that writes `spock_ace_drift.prom` into node-exporter's textfile directory, `node_exporter_textfile_host_dir` (default `/var/lib/node_exporter/textfile`), the one variable every textfile writer and node-exporter share. On a mgmt host whose observability runs on the host (`docker-compose.obs.yml`, copied unrendered by the observability role), node-exporter mounts it through `NODE_EXPORTER_TEXTFILE_HOST_DIR`, which the role writes to the stack's `.env` from that variable. No new daemon, no new container. Upgrades to a sidecar later iff the cron form proves insufficient (no current evidence it will).

The peers it reads are derived on every goatnet that replicates (built): at each site, the site itself and every peer site its Spock node wires, `spock_mesh_target_peers` from spock-mesh-peering's inventory walk (`ops/ansible/roles/spock-mesh-peering/tasks/peer-sites.yml`), each read as the replicator login, which `tasks/peer-grants.yml` lets read each watched table and the platform-admin guard's log `goat_ceiling_refused` there. `ops/ansible/spock-drift-watch.yml` renders it at the founder, each mirrored peer and the joining site when `goatbuilder join-node` (phase 13) or a joiner's `goatbuilder standup` (phase 6) has wired them, and site-bootstrap renders it again after Phase 7B. Tested on a two-site inventory (`tests/test_drift_watch_peers.py`); not run on a goatnet.

Mode is **advisory-only** at v1: drift-watch *reports*, never *corrects*. Per [ADR 0823](../adr/0823-daily-state-reconciliation.md) §7 the authoritative-merge mode lands separately and is gated on Block 17A.5 policy engine for approval.

### 3.4 Federation health (signal-server)

Already shipped in [`signal-server.yml`](../../ops/compose/mgmt-host/monitoring/rules/signal-server.yml) — `SignalServerForwardRPCErrors`, `SignalServerRelayMissSpike`, `SignalServerDown`.

The rate alerts (`SignalServerForwardRPCErrors`, `SignalServerRelayMissSpike`, `SignalServerOutboundFull`) judge each scraped signal server on its own. The mgmt host scrapes its own server and its peer site's ([`prometheus.yml`](../../ops/compose/mgmt-host/monitoring/prometheus.yml), jobs `signal-server` and `signal-server-peer`), and neither series carries `site`, which is an external label only. So they group by `(job, instance, node)`, plus `peer` for forward errors, and name the server's node and instance. Before, the alerts summed both scraped signal servers into one series. Built; promtool cases in [`signal-server-per-server.test.yml`](../../ops/compose/mgmt-host/monitoring/tests/signal-server-per-server.test.yml).

Two gaps closed by the tactical pack:

- **Forward RPC deadline** tightened in code from 5s → **200ms per peer with a 500ms total broadcast budget**, matching `ha-multi-site-validation.md` §5.5. Wave 3.4 probe prereq.
- A peer-reachability *liveness* probe (separate from error-rate) folds into Block 38 chaos catalog — explicitly not in the tactical pack so we don't fork another framework.

### 3.5 Inhibition

The inhibition rule in [`alertmanager.yml.j2`](../../ops/ansible/roles/observability/templates/alertmanager.yml.j2). Every alert an inhibit rule names must be one a rule defines (`ops/ci/check-alertmanager-inhibits-name-alerts.py`, in `goat-obs-checks`; built): three inhibit rules once named `SpockSubscriptionLag` after it could no longer fire.

- `SpockSlotInvalidated` suppresses `SpockSlotInactive` (same `slot_name`) — invalidated slots are necessarily inactive; one alert is enough.

## 4. Metric inventory

Tactical pack adds three custom metrics to [`postgres-exporter-queries.yml`](../../ops/compose/mgmt-host/monitoring/postgres-exporter-queries.yml) and one textfile-collector metric file:

```
# new in postgres-exporter custom queries
spock_subscription_replicating{subscription_name,site}     # 0/1 — already present in shape, promoted to first-class with explicit label set
pg_replication_slot_active{slot_name,database,site}        # 0/1 — extracted from existing pg_replication_slot query
spock_wal_sender_lag_bytes{subscriber,site}                # bytes — per pg_stat_replication

# new via node_exporter textfile collector (cron-emitted)
spock_ace_drift_rows{db,table_pair,site}                   # rows of diff in last run; 0 == clean
spock_ace_drift_watch_last_run_seconds{site}               # unix epoch — last successful run
```

Existing metrics retained unchanged; this is purely additive.

## 5. Post-rejoin RCA loop

A site that was partitioned for >5 min enters **rejoin-incident** state. Operator-facing runbook at [`../operations/post-partition-convergence-runbook.md`](../operations/post-partition-convergence-runbook.md).

The loop is intentionally explicit and cumulative — declare convergence *only* after every check passes:

1. **L1 caught up** — every subscription reads `replicating`, and at each provider every Spock WAL sender has `pg_stat_replication_pending_bytes` 0 and `pg_stat_replication_replay_lag_seconds` < 5, both directions, for 2 consecutive minutes. Not `spock.lag_tracker`'s lag: it is the time since the last change arrived and grows on an idle database.
2. **No invalidated slots** — `pg_replication_slot_wal_status_lost` == 0 across all sites. If non-zero, the runbook routes into the site rebuild ([`../operations/spock-site-rebuild.md`](../operations/spock-site-rebuild.md): `goatbuilder join-node ... --slots` names the lost slots, `--reseed` rebuilds the site from its founder through Spock, keeping the rows only it holds) before re-attempting convergence. A `pg_basebackup` rebuild applies to a streaming standby only: it would copy the provider's Spock node identity.
3. **Conflicts triaged** — every row added to `spock.resolutions` and `spock.exception_log` during the partition window is human-reviewed; LWW winner confirmed correct or compensating write applied; `goat_revocation_sweep()` returns 0 on every site (ADR 1193).
4. **L2a clean** — manual ACE drift-watch run (`spock-ace-drift-watch.sh --once --verbose`) shows zero diff rows on the canonical Ory + netbird tables.
5. **L2b clean** — `spock-schema-drift.sh --once` (deferred — Block 52C) produces matching schema hashes across sites. Until shipped, runbook calls out a manual `pg_dump -s | sha256sum` cross-site compare.
6. **30-minute observation window** with no new alerts before declaring convergence.

Steps 1-3 cover what the tactical pack ships; steps 4-5 work today via manual invocation; step 6 is operator discipline.

## 6. Cross-component coverage

The tactical pack scope is **Spock + signal-server + Ory-on-Spock** because they're the load-bearing parts of the production cutover. Other consistency surfaces ride later blocks:

| Surface | Layer | Where | Status |
|---|---|---|---|
| MinIO Object Lock + audit ledger integrity | L1-equivalent | Block 17D | designed, not shipped |
| Zenoh router federation propagation | L1-equivalent | future Block (not yet sized) | not designed |
| Zenoh DLQ backlog | L1-equivalent | [`zenoh-dlq.md`](zenoh-dlq.md) | designed, observability missing |
| netbird-mgmt setup-key hashing under replication | L1 | covered by Spock alerts above | shipped |
| pgBackRest WAL archive freshness | adjacent (backup, not replication) | [`pgbackrest.md`](pgbackrest.md) | shipped |

Tactical pack does **not** add Zenoh / MinIO consistency alerts — those substrates aren't in production yet at a level where the alert thresholds would be meaningful. They get their own surface entries when their respective blocks land.

## 7. Sequencing

### Tactical (52-tactical, ships now)

Zero new dependencies. All additive. Validates against the vega cutover.

- 3 new alert rules + inhibition pair in `spock.yml`
- 3 new postgres-exporter metrics
- ACE drift-watch cron + textfile metrics + 2 alert rules
- Forward RPC deadline tightening
- Spock-health Grafana dashboard
- Post-partition convergence runbook

### Strategic (52-strategic, slots into existing blocks)

Genuine upstream dependencies; do not pull forward.

- **52C** — L2b schema-drift cron → light enough to ship alongside 52A but designed *after* the tactical pack lands so we measure whether we actually need the extra signal in production
- **52D** — ADR 0823 advisory-mode wiring → blocked on Block 17A.5 policy engine (notification adapter) + ADR 0823 flipping Proposed → Accepted
- **52E** — `correlation_id` on netbird-mgmt + signal-server + Spock state changes → blocked on Block 27A-C OpenObserve infra
- **52F** — Spock + signal-federation chaos probes → fold into Block 38 catalog when 38A framework lands; do not parallel-build

## 8. Non-goals

- **Authoritative-mode merge.** Out of scope; lives in ADR 0823 §7.
- **Zenoh / MinIO consistency alerts.** Not yet in production at a level where threshold-tuning would be evidence-driven.
- **Auto-remediation.** Every alert in this taxonomy fires for human attention. No alert closes itself by mutating state.
- **Block 38 framework.** Chaos probes for replication invariants land *in* Block 38 when its substrate exists; we do not build a sidecar framework here.
- **Replacement of `ha-multi-site-validation.md`.** That doc owns the validation probes (Wave 3.x); this doc owns the *production observability* of the same surface. Different lifecycle.

## 9. Verification

A consistency observability story that isn't itself verified is theater. Tactical pack ships with:

- **Alert fire-test** for each new rule — induce condition, observe alert, document SLO. Folds into the existing [`ha-multi-site-validation.md` §5.6 / Wave 3.6](../operations/goat-ha-dev-validation.md#36-observability-alert-fire-tests-obsbkp) table.
- **Drift-watch dry-run** — induce a deliberate single-row drift via direct SQL on one site, run `spock-ace-drift-watch.sh --once`, assert non-zero output and `SpockACEDriftDetected` firing.
- **Post-partition runbook** drilled on integdev (or equivalent EC2 pair) by a non-author operator before the vega production cutover declares 52-tactical complete.

Failure of any of these blocks the tactical-pack release marker.
