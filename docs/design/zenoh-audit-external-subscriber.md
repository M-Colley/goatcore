# Zenoh fabric audit — external subscriber, Rust

| Field | Value |
|---|---|
| Status | Built (designed 2026-05-17): crate goatstuff `ops/zenoh-trial-peers/audit-subscriber/` with its image workflow, role `ops/ansible/roles/audit-subscriber/`, pin `audit-subscriber` in `ops/pins/fleet-pins.yaml`; the V2 metadata-only records are not deployed by that change (§Metadata and Replay Separation). Replaces the in-process `audit-logger` plugin pattern for both trial-fabric (nova-a) and production deployments. |
| Anchor ADRs | [ADR 0858](../adr/0858-zenoh-image-upstream-pivot.md) (image pivot enabled by this move), [ADR 0844](../adr/0844-zenoh-deployment-topology-and-acl-v1.md) (production posture), [ADR 0811](../adr/0811-audit-log-integrity.md) (Object-Lock storage), [ADR 0112](../adr/0112-tech-strategy-workload-shape-language-boundary.md) (Rust on the data path), [ADR 0822](../adr/0822-wide-event-observability-otlp-openobserve.md) (wide-event observability) |
| Findings driving this | F-092 + F-122 + F-136 (the ABI-coupling tax we'd stop paying) |

## Metadata and Replay Separation (2026-10-26)

The local V2 implementation records metadata only. It has not been deployed by
this change. Existing site pins and enable flags remain unchanged. Finding 0344
identified a conflict between the legacy body capture and ADR 0811's exclusion
of Zenoh payloads. The contract here supersedes the legacy capture statements
below. No requirement cited here authorizes universal body retention.

Each record includes schema version 2, event ID, namespace labels, observation
time, `sample_kind` (`put` or `delete`), explicit `receiving_site`, subscriber ID,
body length and SHA-256. `outcome: observed` describes receipt by the subscriber;
it does not assert delivery to an application or success of its operation. New
audit objects and local NDJSON tails never contain `payload_bytes_b64`.

`src_zid` is a publisher assertion from Zenoh SourceInfo, labelled
`source_provenance: publisher_asserted`; absent SourceInfo is `unavailable`.
For an exclusive slot namespace, `namespace_slot` may name the slot whose
rendered ACL permits the write. This is `namespace_acl_inferred`, with a SHA-256
of the inspected router configuration and `policy_evidence: rendered_configuration`.
It does not attest the installed router configuration or authenticate the
publisher. Missing evidence, forwarding connections, insecure listeners,
shared namespaces and overlapping grants produce unknown attribution. Inference
also requires multicast and gossip scouting to be explicitly disabled. Router-local
publishers and plugins are outside this ingress-policy inference; the namespace
label does not attest their origin.
[Issue 1955](https://github.com/usareur-af/goatcore/issues/1955) owns stronger binding.

Replay capture and ordinary body reads are gated in the binary, portal and all
three deployment roles on every tier. Replay code and synthetic tests remain
available for future governed work, but no configuration switch enables them.
Enabling body capture requires a separate owner-approved purpose, scope, access,
retention and deletion design. No replay offload is authorized by this design.
The retained inline cap applies only to the bounded hello classifier and the
inactive replay implementation. Classification inspects bytes in memory without
retaining them. Only V2 `put` records advance publish/onboarding observations;
newly processed legacy rows and deletes cannot do so. Existing registry progress
is preserved.

The audit writer allocates chronological object keys using durable state and an
exclusive file lock. Keys end in `-v2-meta.ndjson`; retained synthetic replay
fixtures also exercise `-v2-replay.ndjson`. Each subscriber ID belongs to one
writer and state directory. Queues and retries are bounded; drop, upload and
local-tail error counters expose losses. This is not a delivery guarantee.

Historical metadata is served through operator-authenticated portal projection.
`/api/audit/presign?projection=1` returns relative `/api/audit/object` links and an
explicit projection source; old clients receive upgrade-required. The server
accepts only keys under its configured subscriber, reads its fixed bucket over
verified HTTPS, logs access before storage reads, and emits bounded, scalar,
allowlisted metadata. It buffers the entire projection before success so a bad
final row cannot yield a successful partial response. Legacy kind/site/outcome
and attribution are unknown. Original objects and their locks are unchanged.
Readers reject redirects and foreign origins, never fall back to raw objects,
and report object, row and byte limit failures.

MinIO uses native HTTPS with an organization-issued leaf certificate whose SAN
matches an explicit service hostname. Subscriber and portal use explicit CA
trust. Initialization, lifecycle, cold offload, state snapshots, health probes,
console proxy and metrics clients use HTTPS when TLS is enabled. OpenObserve
uses a combined public and organization trust bundle to retain its other HTTPS
integrations. Site activation requires coordinated storage and client cutover;
see the [cutover procedure](../operations/audit-replay-cutover.md).

Audit retention is an environment/owner decision. This implementation does not
change existing retention or locks. Historical bodies need an owner-led inventory
and handling decision before further archival; existing locks must be respected.

## The metadata-only writer as the default

| Part | Status |
|---|---|
| Metadata-only writer, its role settings, the image-label gate and GB-612; the load test with either writer; storage certificate and name | built |
| Fleet pin, role default, new-site start, existing-site refusal, storage TLS turned on in the example site | designed, not built |

goatcore's fleet pin moves to the metadata-only writer (`cutover: v2`), at goatstuff `1c02551d68` or a later
build. A new site starts with it. A site that already ran the older writer is refused until a person has followed
[the cutover procedure](../operations/audit-replay-cutover.md); nothing switches it. This settles
[issue 3859](https://github.com/usareur-af/goatcore/issues/3859).

### Which sites are new

The role decides from what it finds, because a variable set wrong would start a new key sequence over stored
history. It runs these checks after the image-label gate and before it renders or restarts anything.

| Found | The role |
|---|---|
| `watermark.json` in `audit_subscriber_state_dir` | deploys: the site already runs this writer |
| no watermark, and any trace of an earlier writer | refuses, names each trace it found, and points to `docs/operations/audit-replay-cutover.md` |
| no watermark, and the store or Docker cannot be read | refuses, and prints what the store or Docker answered |
| no watermark and no trace | a new site: writes the watermark at zero, then deploys |

A trace is any of: a container named `audit-subscriber`, running or stopped; the role's rendered compose file; a
file in the local NDJSON directory; an object under `<audit_subscriber_id>/` in the audit bucket. The bucket check
uses the MinIO root credential through `docker exec`, as `tasks/lifecycle.yml` does. An observe-only site has no
bucket, so only the first three apply.

The bucket check goes by the store's answer, never by an empty list alone:

| The store answers | Read as |
|---|---|
| the listing succeeds and holds an object under the prefix | a trace; the refusal names the bucket and the first key |
| the listing succeeds and holds none | no trace |
| error code `NoSuchBucket` | no trace: nothing was ever stored there |
| any other error, such as `AccessDenied`, or no answer | unreadable: refused |

The watermark is written by the pinned image itself, run once with `--initialize-state-after 0`. That command
refuses to replace existing state, so a repeated or interrupted run cannot reset a sequence.

### The refusal comes before the node changes

`audit_subscriber_v2_enabled` becomes `true` in the role's defaults. The config preflight reads group_vars only and
cannot see the host, so it stops relying on a default: where the pin is `cutover: v2`, it requires the site to state
`audit_subscriber_v2_enabled` itself.

| Site's group_vars | Pin | Preflight (phase 3) |
|---|---|---|
| `true`, written by the scaffold for a new site | `v2` | passes |
| not set | `v2` | GB-612, which names the cutover procedure |
| `false` | `v2` | GB-612, as today |
| `false` | `none` | passes: the site holds the older image on purpose |
| not set | `none` | GB-612: state `false`, because the default is now `true` |
| `true` | `none` | GB-612, as today |

A play run without the preflight still meets the role's own checks above.

A deviation on the audit-subscriber row that sets `value:` must also set `cutover:`. Today one without it takes the
row's, so moving the row to `v2` would relabel every older image pinned that way. `goatbuilder pins` and
`generate-pins.py` refuse it in the same words. An overlay adds the missing keys before it takes this goatcore
release.

### Storage for a new site

The writer sends only over HTTPS and checks the store's certificate, so a site that keeps audit storage needs a
certificate and a name before the writer starts.

- **Certificate.** The certificate manifest gains a `minio` leaf with `eku: serverAuth` and the storage name as its
  DNS name. `mint-site-certs.sh` mints it with the site's other leaves, and the MinIO role reads it
  from there. The role stops and names the mint command when a file is missing. The leaf is renewed as the others are.
- **Name.** `minio_service_host` is `minio.<site>.<zone>`, the name the site's LAN zone already serves. The MinIO role
  waits for health on the host, and the writers, the portal and Prometheus connect from containers, so one setting,
  `minio_service_host_entry` (`<name>:<address>`), gives them all the address: a marked block in the host's `/etc/hosts`,
  and `extra_hosts` in the compose files. Traefik's route to the MinIO console uses the address, and still checks the
  certificate against the name. It is empty where DNS serves the name to the host and its containers.
- **Settings.** The site file also states `minio_s3_endpoint` and `minio_tls_ca_src`, because plays that do not load
  the MinIO role read them. Change B adds all of these. Change C turns them on, with `minio_tls_enabled: true`, in
  the same step as the new writer, and leaves the writer's endpoint unset so that it follows `minio_s3_endpoint`.
  `audit_subscriber_receiving_site` is the site ID by default.

`goatlite-render.py` writes these into the site files, and the zagros example follows from it. A goatlite, and the
example as shipped, keep `minio_enabled: false` and declare the writer absent, so they gain no service. The settings
take effect on a site that turns storage on.

### The load test

`zenoh-loadtest.yml` runs a second writer. It changes first, so that it works with the default on either side of the
move:

- for an image with the cutover label, its compose file sets the receiving site, a state directory of its own and the
  storage CA; the play first checks that the endpoint is HTTPS and the CA is there, and refuses before it changes
  anything if not;
- an image without the label runs as it does today;
- the second writer keeps a state directory for each writer ID across runs, started at zero the first time, because
  its bucket is its own and is wiped; an ID the writer would not accept is refused with the checks above;
- the bucket denylist in `ops/loadtest/lib-loadtest.sh` stays as it is, so no run writes to or wipes
  `audit-integrity`;
- `probe-minio.sh` reads each record's `ts`, the time the writer saw the sample, in place of the publish time from
  the message body. The result is named observed-to-stored delay. The load generator's own report keeps the
  publish latency.

With an HTTPS endpoint, this compose file carries the store's host entry too.

### Going back

A site goes back to an earlier `v2` image by pin, with its state directory kept. It does not go back to the older
writer: the role refuses that image while `audit_subscriber_v2_enabled` is true, and the cutover procedure says what
to do when the writer cannot run.

### Order

The work is three goatcore pull requests. An overlay change comes before the last one is taken.

| Change | Holds | Waits for |
|---|---|---|
| A | this design; the load test | nothing |
| B | the storage certificate, the storage name, and both in the scaffold and the example site, not yet turned on | nothing |
| Overlays | `cutover:` beside every audit-subscriber `value:`, and `audit_subscriber_v2_enabled` stated per site | nothing: goatcore already accepts both keys |
| C | the role's checks, the preflight and the deviation rule; then the pin, the role default and storage TLS in the example site as its last commit | A and B; an overlay takes it only after its own change |

The changelog entry for C tells overlay owners which two keys to add, with an example of each, and that
`goatbuilder pins`, `generate-pins.py` and the preflight refuse until they are there.

The object store move ([pull request 2603](https://github.com/usareur-af/goatcore/pull/2603)) edits the same role
files. Whichever merges second rebases, and its store selector feeds the bucket check.

### Proof

| Case | Where | Expected |
|---|---|---|
| Each row of "Which sites are new" and "The refusal comes before the node changes" | role fixture and preflight tests | deploys, or refuses with the running container and files unchanged |
| Each trace alone: a stopped container, the compose file, a local record, one stored object | role fixture | refused, and the message names that trace |
| An absent bucket, and an empty bucket | role fixture against a real store | both read as no trace |
| A wrong credential, and a stopped store | the same | both refused as unreadable |
| The initialization run twice | role fixture | the second changes nothing |
| A deviation with `value:` and no `cutover:` | `generate-pins.py` and `goatbuilder pins` parity | both refuse, in the same words |
| A new site with storage on, from the example | throwaway host | the first object's key ends in `-v2-meta.ndjson`, and its certificate verifies by name from the host and both containers |
| The load test's settings and refusals for either image | `tests/test_loadtest_second_writer.py` (built) | the writer's settings, or a refusal with the host unchanged |
| The storage leaf, the name on the host and in each client's compose file | `tests/test_storage_tls_name_and_leaf.py` (built) | found and resolved once, or a refusal that names what to set |
| A load test run | the same throwaway host | every sequence number is stored, and the delay is reported |

## Legacy design history

The older body-capture and retention statements below are superseded by the
metadata-only contract above and are not deployment instructions.

## What's wrong with the in-process audit-logger plugin

The current `zenoh-plugins/audit-logger/` plugin loads into `zenohd` as a `.so` via the zenoh plugin trait. Trial use was reasonable: it sees every sample in-process at zero packet copy, ships with the router image, and surfaces counters on `:9302/metrics` with no extra deployment.

Five problems:

1. **Plugin-ABI fragility.** The plugin trait embeds rustc-version + dep-graph hashes. Every zenoh release bump risks ABI breakage. F-092 (rustc channel) and F-136 (deps graph) are the same recurring tax. Two ABI-class findings in two weeks; the F-122 8-surface coupling is the underlying shape.
2. **Counts-only, not payloads.** Doesn't satisfy compliance "capture every publish" — for an audit trail you need the actual sample body, not just a counter.
3. **In-process = shared-fate with `zenohd`.** Router crash kills the audit stream. Compliance posture wants the audit log INDEPENDENT of the thing being audited.
4. **No tamper-evidence.** Prometheus counters are mutable; ADR 0811 commits to Object-Lock COMPLIANCE 1y, which counters don't produce.
5. **Single-router scope.** Doesn't aggregate across a federation; each router has its own counter.

## What replaces it

A standalone Rust service — `goat-audit-subscriber` — running as a normal zenoh client peer of every router we want audited.

### Shape

- **Repo:** sibling repo `goat-maintainer/goat-audit-subscriber` OR sibling Cargo crate in this monorepo at `ops/zenoh-trial-peers/audit-subscriber/`. Independent CI workflow + image build; zero coupling to the zenoh router image.
- **Language:** **Rust**, per ADR 0112 (per-byte data-path → Rust; consistent with synth-vendor + audit-logger choices). Uses `zenoh = "=1.9.0"` as a normal crate dependency — version coupling is at one surface (the Cargo.toml pin in our crate), not eight (the F-122 multi-axis coupling that hits in-process plugins).
- **Mode:** zenoh client, mTLS-authenticated leaf cert from the offline-CA (same plumbing synth-vendors use), declares a subscriber on `**` (or a per-vendor-prefix list per ACL allowlist).
- **Sink:** writes structured events to a MinIO bucket with Object-Lock retention per ADR 0811 + Block 95, **as the middle tier in a three-tier retention shape** ([`audit-cold-storage-offload.md`](audit-cold-storage-offload.md)). The three tiers are (1) **router rocksdb 7d** (per-vendor live cache at `/var/lib/goat-zenoh/rocksdb/<vendor>/`, `time_to_live: 604800000`, `garbage_collect_period: 86400` — already in place as the trial default and the role's `goat_zenoh_retention_days` knob), (2) **MinIO `audit-integrity` 30d GOVERNANCE** (this sink — GOVERNANCE-mode Object Lock so the substrate can FIFO-evict oldest under quota pressure instead of failing new writes + matching lifecycle Expiration + BOTH of F-171's clauses — `NoncurrentVersionExpiration: 1` to prune noncurrent versions AND a second rule carrying `ExpiredObjectDeleteMarker` to remove the delete markers those leave stranded; with only the first the bucket stops growing in bytes and keeps growing in keys, which costs CPU rather than disk and so never trips a quota alert; canonical for both trial and prod), (3) **cold-storage bucket COMPLIANCE** (operator-triggered offload at deployment milestones via `ops/scripts/offload-to-cold.sh`, 1y trial / 7y prod matching NIST 800-53 AU-11 — this is where evidence-grade preservation lives). The role parameterizes the MinIO-tier knobs (`minio_audit_retention_days: 30` + `minio_audit_object_lock_mode: GOVERNANCE` + `audit_subscriber_minio_expiration_days: 30` + `audit_subscriber_minio_noncurrent_days: 1`) — canonical defaults are the same fleet-wide; per-deployment overrides only change values. Event schema: `{anchor, vendor, identity_model, key_expr, ts, payload_hash, payload_len, payload_bytes?, src_zid, audit_subscriber_id}`. Payload bytes captured up to a size threshold (e.g. ≤16 KiB); larger payloads recorded by hash only with a pointer to MinIO if storage budget allows.

**Dual-shape identity (ADR 1025).** The subscriber is identity-model-aware so one binary/role serves both a per-vendor goatnet (nova-a) and a per-uuid slot-pool goatnet (ZAGROS). The enforced write-anchor is the *first key segment* in both shapes — a human vendor prefix under `per-vendor`, an opaque slot-anchor uuid under `per-uuid-slot-pool` — so capture keys on segment 0 with no per-model branching. Each event records `anchor` (the shape-neutral first segment), `identity_model` (`per-vendor` | `per-uuid-slot-pool`, from the `--identity-model` / `AUDIT_SUBSCRIBER_IDENTITY_MODEL` knob, default `per-vendor`), and a value-identical `vendor` alias kept so nova-a's in-portal audit tailer (which reads `vendor`) is unchanged. A downstream reader uses `identity_model` to decide whether `anchor` is a human name or a uuid to be joined against the portal slot registry's assigned handle. The `volatile/**` exclusion (ADR 1032) holds unchanged — `volatile/<uuid>/**` is dropped, the persisted `<uuid>/**` namespace is kept — so the per-uuid fabric needs no exclude-key change.
- **Metrics:** exposes Prometheus `/metrics` on its own port — `goat_audit_samples_total{vendor,key_pattern}`, `goat_audit_sample_bytes_total{vendor}`, `goat_audit_write_errors_total`, `goat_audit_drop_total`, `goat_audit_batches_uploaded_total`, `goat_audit_batch_size_events{outcome}`, `goat_audit_subscriber_session_state`, the per-producer meter's `goat_audit_producer_over_rate_total{vendor,limit}`, `goat_audit_quota_dropped_total{vendor,limit}` and `goat_audit_quota_dropped_bytes_total{vendor}` (enforcement only), `goat_audit_quota_limit{limit}`, and `goat_audit_queue_dropped_total{vendor}` (sample drops at the writer queue by producer; `goat_audit_drop_total` also counts whole-batch drops at an upload queue, which are not per producer). Scraped by site Prometheus. Alerts: `AuditProducerOverRate` (warning), `AuditProducerMeteringOff` (warning: a production subscriber running with both budget limits 0 for 2 h, typically a forgotten load-test override; the dedicated `-loadtest` subscriber is excluded), `AuditSubscriberQueueDropping` (critical).
- **Per-producer rate metering (GHSA-hq6c), observe-only by default:** before anything is hashed or queued, each producer's audit rate is metered against a token-bucket budget of, on average, `audit_subscriber_producer_quota_records` records (default 30,000) and `audit_subscriber_producer_quota_bytes` charged bytes (default 128 MiB) per `audit_subscriber_producer_quota_window_secs` (default 60), at most `audit_subscriber_producer_quota_burst_secs` (default 4) at once. Bytes are charged at a worst-case upper bound of what is stored for the sample, under the v1 record and the v2 audit + replay records (the JSON-escaped key six times, base64 payload up to the inline cap, a 2,048 B envelope for both records' other fields with configured ids up to 32 characters). The default is 10.8x and ~69x the busiest measured goatnet's WHOLE-fabric rate and audit bytes (the busiest production goatnet: 46.4 msg/s and ~2.7 GiB/day across ~22 producers, 2026-08-20). Excess is KEPT, counted in `goat_audit_producer_over_rate_total` and alerted (`AuditProducerOverRate`). The producer is a key prefix from the router ACL: the first segment for a vendor or slot, the second under `from/`, `release/`, `hello/`, `multipub/<pool>/<topic>`, each infra writer's own `ops/` prefix, one bucket each for `ops/names/claim` and `attest/schema`, and `ops/audit/operator`, `ops/audit/surface`, `ops/audit`. Bucket creation under `from/`, `release/`, `hello/`, `multipub/` is bounded at 256 per namespace, and each of those namespaces also has an aggregate budget, `<namespace>/*` (`audit_subscriber_producer_quota_namespace_factor`, default 4, i.e. 2,000 records/s, 43x the whole measured fabric), so one writer spread over many of its buckets still alerts. **Enforcement is opt-in** (`audit_subscriber_producer_quota_enforce: true`) and drops over-budget samples, with known limits: the subscriber sees keys, not credentials, so in a shared bucket (`ops/names/claim`, `attest/schema`, `ops/consistency/report`, `ops/time/attest`, `ops/net/health`, a multi-publisher topic) any writer can get the others' records refused; a wider overlapping grant (`ops/fabric/**`, a federated router's `ops/**`) can drain a narrower writer's bucket; a vendor registered as `from`, `release`, `hello` or `multipub` chooses its own buckets: at most 256 for the life of the process, then `<namespace>/~other`, which whoever filled the 256 first shares with every later legitimate name and can keep drained, and a sample over the namespace aggregate is dropped too, an aggregate shared across identities (a slot holding several co-publish grants can starve an unrelated multi-publisher topic through `multipub/*`, and `from/*` covers every federated sovereign); `ops/audit/**` is never dropped, so its writers have no rate bound; the 4 s burst is under half the writer queue per bucket only, so `ops/audit/**` or one credential writing several buckets at once can still overflow the shared writer queue and get other producers' records dropped; and a flood faster than the subscriber can receive is dropped at the router, uncounted. Per-credential limits need the writer's identity at the subscriber or limits at the router. **Neither mode bounds total storage**; that is the bucket quota and retention.

### Why Rust (and not Go)

- **ADR 0112:** per-byte data-path workloads in Rust, per-request control in Go. Audit subscriber sees every sample on the router; that's a per-byte workload.
- **Crate-version coupling:** `zenoh = "=1.9.0"` in our crate's Cargo.toml is one surface to update on a zenoh bump. Identical pattern to `synth-vendor` and to the panoscope crate. Operator already knows this rhythm.
- **No CGO / runtime-link complications** at the audit level — the libpcsclite cross-compile dance from the portal cert-sign work was specific to cert-sign's PIV path (piv-go needs PCSC at link time), not zenoh client.
- **Consistency** — every Rust zenoh consumer in the repo (synth-vendor, panoscope, audit-subscriber) shares the same crate pin, same client-mode session pattern, same mTLS knobs. Adding a Go consumer would split that shape.

### Decoupling from zenoh image builds (✅ landed 2026-05-18)

This is the **structural win** beyond just "Rust vs Go." After the in-process plugin retired (Block 82S) + ADR 0858 step 5 landed:

- The in-tree `ops/zenoh/image/Dockerfile` + `ops/zenoh/base-image/Dockerfile` + both image-build workflows are GONE.
- Operator pulls upstream `eclipse/zenoh:1.9.0` directly (digest-pinned; cosign verification is the next-mile gate once Eclipse signs their images). The role downloads the matching upstream `libzenoh_backend_rocksdb.so` (SHA256-pinned per arch) and bind-mounts it from the host plugin dir — see F-139.
- Audit-subscriber ships on its OWN release cadence; an audit-subscriber bug never blocks a zenoh upgrade and vice versa.
- Two completely independent CI pipelines, both small + fast.

### Deployment topology

- **Trial fabric (nova-a):** single audit-subscriber container alongside the router, on the same docker network (`goat-zenoh_default`). One leaf cert. Subscribes to `**`. Writes to per-site MinIO on nova-a standup under [`ops/ansible/minio-bootstrap.yml`](../../ops/ansible/minio-bootstrap.yml) + `ops/ansible/group_vars/nova_hosts/minio.yml`.
- **Production (per-site):** one audit-subscriber per site, leaf cert minted by site offline-CA, subscribes to the site's full namespace. Writes to site-local MinIO with Object-Lock; the audit bucket is a separate one from the data buckets per ADR 0811.

## Decommissioning audit-logger plugin

1. Build audit-subscriber, deploy to nova-a alongside the existing audit-logger plugin (both running).
2. Verify subscriber-side metrics match (or exceed) the in-process plugin's count.
3. Drop `audit-logger` from the role's plugin list; re-deploy router.
4. Once stable on the trial fabric (~1-2 weeks soak), delete the `zenoh-plugins/audit-logger/` crate + its build steps from the zenoh image Dockerfile.
5. Trigger ADR 0858's image-pivot sequencing.

## What this design is NOT

- **Not a replacement for the storage_manager rocksdb backend.** Storage_manager is the router's "last-value cache" for REST GET queries; audit-subscriber is the durable event log for compliance + replay. Separate concerns, separate stores.
- **Not a Block 27 OTel pipeline merger.** Block 27 (wide-event OTLP → OpenObserve) is the operational observability path. Audit-subscriber is the **compliance** path — separate retention, separate access controls, separate storage tier per ADR 0811. They can coexist; an event might flow through both.
- **Not gated on production rollout.** Trial-fabric audit-subscriber lands first (Block 82-cluster); production absorption follows ADR 0844's deployment cadence.

## Open questions

- **Sample-payload capture threshold.** ≤16 KiB inline vs hash-only? Influences MinIO storage budget. Need to characterize trial fabric payload size distribution before committing a number.
- **High-availability subscriber.** Single subscriber per router = SPOF on the audit stream. Multi-subscriber with dedup-on-write? Or accept the SPOF in trial scope and revisit for production?
- **Replay support.** Should audit-subscriber double as the replay source for `goat-rollout-coordinator` (Block 63A) class operations? If yes, the bucket layout has to support time-range queries, not just append-only.

## Tracker

Block 82S — scaffold landed 2026-05-17 on track `audit-subscriber-pivot`; now built (quota, attribution, writer and records in the crate). Crate at [`ops/zenoh-trial-peers/audit-subscriber/`](https://github.com/usareur-af/goatstuff/tree/main/ops/zenoh-trial-peers/audit-subscriber); CI at [`.github/workflows/audit-subscriber-image.yml`](https://github.com/usareur-af/goatstuff/blob/main/.github/workflows/audit-subscriber-image.yml); role at [`ops/ansible/roles/audit-subscriber/`](../../ops/ansible/roles/audit-subscriber/).
