# Audit data — tiered retention + cold-storage offload

| Field | Value |
|---|---|
| Status | **Built in part.** Design of record as of 2026-05-31. Canonical for new deployments + the rollout pattern for existing ones. Built: the source-side lifecycle (`ops/ansible/roles/audit-subscriber/tasks/lifecycle.yml`), FIFO eviction (`ops/ansible/roles/audit-fifo-evict`), the bucket role (`ops/ansible/roles/cold-storage-bucket/`) and the offload op (`ops/scripts/offload-to-cold.sh`). Not built: cold storage on TSI v3 (§"Storage location"). |
| ADR | [ADR 0811](../adr/0811-audit-log-integrity.md) — this doc names the concrete substrate for 0811's "1 year online + 6 years archive" tier split. [ADR 1355](../adr/1355-governance-is-the-only-object-lock-mode.md) — GOVERNANCE is the only lock mode, on every tier. |
| Block | 95 (new — supersedes the implicit ADR 0811 single-tier model where it landed at all) |

## TL;DR

Three tiers of audit-data retention, each with a substrate that's already in
place (or has a named, finite implementation step):

```
zenoh router rocksdb  →  MinIO audit-integrity   →  cold-storage bucket
       (live cache)       (durable, hot+warm)         (long-term archive)
       7 days TTL          30 days Object Lock          milestone-triggered
       hourly write-rate   write-rate × 30 days         operator op
       per-vendor sized    bounded by quota             per-dataset bundle
```

After the cold-storage tier, **goatnet does not hold the data**.
Whatever is needed beyond the 30-day MinIO window has been deliberately
offloaded by an operator and lives in a manifest-indexed bucket that's
external to goatnet's hot/warm flow.

> **Per-goatnet wiring is not automatic**: the middle-tier
> lifecycle is applied by `roles/audit-subscriber/tasks/lifecycle.yml` on every
> `audit-subscriber-deploy.yml` run — a goatnet whose bucket predates that task
> retains *forever* until the playbook is re-run. Do not read a clean run as proof:
> for any goatnet, the check that settles it is
> `mc ilm rule list <alias>/audit-integrity`, not the play recap.

## Audit bucket capacity warnings

Built. Both Prometheus stacks match MinIO bucket usage and positive quota by
bucket, job and instance. The audit-integrity warning fires after 30 minutes at
or above 75%. The critical alert requires more than 95% for 15 minutes. A drop
below 75% clears the warning. Grafana shows current usage without the hold time.

On a management pair, Prometheus scrapes the bucket endpoint by default, as
the MinIO role deploys by default. Setting `minio_enabled: false` disables the
scrape. With storage TLS enabled, the scraper verifies the storage service name
against the configured CA.

Built: a deploy restarts Prometheus when its container started before the
newest staged configuration or rule file was written, so a rerun after a run
interrupted between the copy and the restart still loads the rules. A site with
`prometheus_enabled: false` restarts no Prometheus. On a legacy management host,
the site-bootstrap smoke test judges the minio-bucket target only once MinIO's
compose file is in `minio_compose_dir`, or always when storage TLS is on;
`minio-bootstrap.yml` deploys MinIO as a separate play.

A missing or zero quota produces no ratio. Before relying on the warning, verify
the minio-bucket target, both byte gauges, a positive quota and loaded rules on
each covered store. Check the warning receiver with the administrator and
security officer and record delivery and recovery. Confirm protected copies
before eviction. Other partitions keep their own thresholds and retention rules.

## Quota pressure + FIFO-eviction (middle tier)

The middle tier is **GOVERNANCE-mode Object Lock**, not COMPLIANCE.
GOVERNANCE is the only lock mode on any tier
([ADR 1355](../adr/1355-governance-is-the-only-object-lock-mode.md)). It picks the
more common operational case over the rarer adversarial case:

| Scenario | Frequency | If middle tier is COMPLIANCE (refuse new writes) | If middle tier is GOVERNANCE (FIFO-evict oldest) |
|---|---|---|---|
| Real audit-data overflow (new vendor onboarded, producer spike, sustained growth past planning) | Common | **Bad** — operators lose live visibility into what's happening *now* | Good — keep current, drop oldest (which is presumably already cold-archived) |
| Attacker fills bucket with garbage to overwrite real records | Rare; signals deeper breach | Good — preserves evidence | **Bad** — attacker squeezes out legitimate records |

The attacker case is real but is layered-defense territory:

- audit-subscriber's S3 user is bucket-scoped append-only (per
  `ops/ansible/group_vars/<env>/audit-subscriber.yml` — no list, no
  delete, no governance-bypass)
- the FIFO-eviction service holds the bypass-governance permission
  on a separate identity, with its actions audit-logged into the same
  bucket (and ultimately into cold storage)
- the cold-storage bucket is locked for the dataset's full retention, and
  the FIFO-eviction service has no permission on it
- a write-rate spike alert (`AuditAnomalousWriteRate`) catches the
  garbage-flood attacker shape before FIFO-eviction has dropped much

So FIFO-eviction is the right policy for the working tier. The
substrate fails over to "we have less recent history" rather than "we
have no recent history" under pressure.

**Eviction policy** — built as the `audit-fifo-evict` role
(`ops/ansible/roles/audit-fifo-evict`, playbook `ops/ansible/audit-fifo-evict.yml`).
Without it, GOVERNANCE mode gives the substrate the weaker guarantee AND
COMPLIANCE's failure mode: a bucket that reaches its hard quota refuses every
new audit write while nothing makes room. The implementation follows the policy
below, with the quota read from the host's own declaration rather than the
server (reading a quota is an admin API, and the service deliberately holds no
admin right):

- Measure all stored versions with `mc du --versions`, using the host's
  declared quota. Ordinary current-key size can hide retained versions.
- At or above the high-water mark, find the oldest hours across sites by
  listing one level at a time (`SITE/`, `YYYY/`, `MM/`, `DD/`, `HH/`), oldest
  first, and list the versions of one hour only when the pass reaches it; the
  bucket is never listed whole (built). A listing keeps only the fields the
  evictor reads, line by line, and refuses more than 500,000 rows rather than
  act on part of a listing (built). Anything at a level that is not the
  expected folder stops the pass before it deletes (built).
- Before touching the next oldest hour, count every snapshotted version
  against the remaining byte budget. An oversized hour never justifies
  deleting newer data. When the oldest hour of a pass is larger than the
  budget, its oldest versions that fit are deleted and the pass ends there; a
  single version larger than the whole pass budget stops the pass (built).
- A bucket without the audit key layout is grouped by each version's own
  modification time (`layout: object-date`), listed whole under the same row
  limit. Its eviction record goes to the audit bucket's trail
  (`trail_bucket`), and its metrics to a file of its own (`metrics_file`)
  (built). The shipped bucket list holds the audit bucket only; the other
  buckets, their share-based limits and the evictor's rights on them are
  designed, not built.
- Delete each selected version with `mc rm --bypass --version-id ID
  ALIAS/BUCKET/KEY`. This removes retained versions rather than creating
  delete markers. The mc client needs bucket-scoped `GetObjectVersion` for
  its versioned metadata check as well as delete and governance-bypass rights.
- Bound each pass by both the configured byte percentage and hour count.
  Exit 2 means a bounded incomplete pass. Measurement errors exit 1;
  deletion, state or trail errors exit 3 and fail the unit. A measure-only
  pass that finds the bucket at or over the high-water mark exits 4 and
  fails the unit loudly: observing a breached threshold is not a success.
  The textfile publishes the same value (`last_result` 4) and raises
  `over_high_water`, so the exit code, the metrics and the alerts agree
  (built).
- Journal each attempted version on local durable storage before removal,
  and upload that plan beneath `ops/eviction/` before any version of the hour
  is deleted, so a pass that cannot write its trail deletes nothing (built).
  Each pass writes one key; every upload is a newer version of it, and the
  last carries the confirmed outcomes. A failed upload stays pending on the
  host and blocks the next destructive pass. The evictor's policy
  (`ops/minio/policies/audit-evict.json`) explicitly denies deletion of its
  own trail. Metrics remeasure usage after publishing the trail.
- At the hard quota the store refuses every write, the trail included
  (`XMinioAdminBucketQuotaExceeded`, measured on the pinned server and client).
  Deleting nothing then would leave the bucket full for good, so a pass whose
  plan is refused for that reason alone deletes the oldest hour only, keeps
  its record on the host, and uploads it when the store has room again; the
  store accepted writes about 10 seconds after a delete. A pass that still
  finds the store full continues the same record with one more hour, counted
  in `quota_refused_passes`. A pass that has freed an hour at the quota
  retries its record upload 3 times, 10 seconds apart, before it keeps the
  record on the host. Any other upload failure deletes nothing (built).
- A record kept on the host is uploaded first on every run, measure-only runs
  included, before the run does anything else. While it is held, each run
  prints an `ERROR` line naming it and exits 3, publishing `last_result` 3,
  so `AuditEvictorOperationFailed` fires until the record is in the bucket.
  The installation probe accepts only 0 or 4, so a converge while a record
  is held fails at the probe as well (built).
- The client image runs as a non-root user (uid 65532 in the pinned image),
  so the evictor never mounts the journal: it opens the file as root and
  streams it to `mc pipe` on standard input. The journal stays 0600 in a
  root-only directory. The integration fixture's client runs as the same uid
  (built).
- Persist an actual cumulative hour-prefix counter. Alerting uses its
  `increase` over six hours, so repeated scrapes do not multiply a single pass.

The evictor keeps each bucket in `audit_fifo_evict_buckets` under its limit,
each with its own configuration, state directory and metrics file; the shipped
list holds the audit bucket (built). Each bucket's mode is chosen on every run:
it evicts only when the site's configuration lists it in
`audit_fifo_evict_accepted`, or when a measurement on this host found it
empty, which a new stand-up does with no configuration step. For the audit
bucket, `audit_fifo_evict_enabled` decides instead when the site sets it:
`true` evicts and `false` only measures, even on an empty new stand-up; it is
unset by default (built). Every other bucket runs measure-only, and each converge prints every bucket's mode and the line to
add, so moving `goatcore.ref` alone never starts deleting at a site whose
buckets nobody measured (built). Accept a bucket after checking its observed
limit, retention posture, first pass scope and client artifact.

The installation probe passes `--measure-only --mark-empty` for every bucket
and accepts exit 0 or 4: either one proves the credential, and 4 means a bucket
is already over high-water. `--mark-empty` writes `evict-from-empty.json` in the
bucket's state directory when the bucket holds nothing, except in an audit
bucket whose `audit_fifo_evict_enabled` is `false`: that bucket is never marked,
so removing the switch later cannot turn eviction on over data nobody accepted
(built). The timer is
always started so metrics and alerting stay live. When the probe saw 4 on a
bucket that only measures, the converge prints a warning naming it and still
finishes green: accepting is an irreversible decision, so the role must not
force it by failing. The warning alert `AuditEvictionDisabledOverHighWater`
watches the same condition between converges, days before `AuditBucketAtQuota`
goes critical (built). `--evict` performs the bounded pass described above.

The role refuses to install until `audit_fifo_evict_mc_image` names an
immutable client image (`<image>@sha256:<64 hex>`); its default is an explicit
`@sha256:PENDING` declaration, recorded as non-rollable pending metadata.
Replace it with a verified multi-architecture reference and a matching ledger
row together. The integration fixture builds the exact upstream release source
into disposable local images; this proves version and retention behaviour but
does not publish a runtime artifact. The rollback ledger classifies eviction as
forward-only: reverting code cannot restore removed versions.

Reproduce the source contracts and the isolated real-version test:

```sh
python3 tests/test_audit_fifo_evict.py
bash tests/audit_fifo_source_integration.sh
promtool test rules ops/compose/goat-obs/prometheus/tests/audit-fifo-evict.test.yml
```

The integration script needs Docker, Git, Python 3 and Go. It selects the Docker
architecture, verifies the two upstream commit IDs, uses Go 1.26.12, and removes
only its unique test images and container. It contacts no live audit endpoint.

## Why three tiers (not one)

Single-tier 1-year retention (the ADR 0811 v1 implicit shape) made every
deployment carry a "1 year × p95 event rate × p99 byte size" quota
forever. On a single trial host (allocated 12 GiB → 100 GiB under
F-169)
that's substrate-cost the trial fabric can't afford.

The three-tier shape:

- **Router rocksdb (7d)** — already in place per-vendor at
  `/var/lib/goat-zenoh/rocksdb/<vendor>/`
  (`time_to_live: 604800000`, `garbage_collect_period: 86400`).
  Bounded by vendor-write rate; bounded by GC; survives router restart;
  not authoritative (cache for replay-on-late-subscribe + REST GET).
- **MinIO `audit-integrity` (30d, GOVERNANCE)** — Object Lock
  GOVERNANCE + matching lifecycle expire. Each PUT carries N-day
  retention; default delete is locked for everyone, but an identity
  with `s3:BypassGovernanceRetention` can release oldest-first for
  quota-relief FIFO-eviction (see §"Quota pressure + FIFO-eviction"
  below). Bounded by the substrate quota + the FIFO-eviction service
  rather than by hard-fail. The
  F-169
  alert rules + F-171
  noncurrent-version expiration close the silent-fill modes. This is
  the hot+warm working tier — operators query the last 30 days here;
  longer preservation is the cold-storage tier's job.
- **Cold-storage bucket (operator-triggered)** — terminal store for
  data that needs to outlive 30 days. The operator names a
  *dataset* (typically a deployment milestone like `trial-1.0`),
  the offload op mirrors the relevant MinIO contents into a
  `<dataset>-cold-storage` bucket, and writes a manifest sidecar
  recording sha256, date range, vendor coverage, event count.

## Cold-storage substrate

### Bucket naming + lock semantics

```
<dataset-id>-cold-storage
```

where `<dataset-id>` is operator-supplied, kebab-case, and references a
deployment milestone the operator wants to preserve (`trial-1.0`,
`site-handoff-2026-Q3`, `site-go-live`, etc.). One bucket per dataset.

**Object Lock**: GOVERNANCE on each bucket. The role and the offload script
refuse any other mode (built). A bucket created under COMPLIANCE takes
GOVERNANCE for new objects when the role next runs; an object already in it
keeps its COMPLIANCE lock until its own retain-until date. Default retention per
dataset chosen by operator at create time. Recommended:

- Trial datasets: 1 year (bounded learning-data horizon).
- Production milestones / compliance-cited events: 7 years
  (matches NIST 800-53 AU-11).
- Forensic-capture-style datasets (post-incident): until the named
  incident's investigation closes, then operator decides
  retention-extend vs unlock.

### Storage location (current + future)

| Phase | Location | Trade-off |
|---|---|---|
| Today (2026-05-31) | **Same MinIO instance** as the source bucket. | Local — operator-laptop-mintable, fast, no inter-site dependency. Same-host failure = total loss. |
| Future | **TSI v3** (the inter-site Zenoh-router-attached storage substrate; not yet built). | Survives single-host loss; multi-site replication; operator unaware which physical host holds the bytes. Cold-storage data flows through TSI v3 instead of staying on the originating MinIO. |

The cold-storage substrate is location-agnostic by design — same bucket
naming + lock semantics + manifest contract on either substrate. The
**operator op** is the swap-out point: `offload-to-cold.sh` takes a
`--target` flag specifying where the cold-storage bucket lives, and the
local-MinIO-today case is just one valid `--target`. When TSI v3 ships,
the same script grows a `tsi-v3` target with a different `mc alias`
pointing at the federated endpoint.

### Manifest contract

Each offload writes one manifest sidecar at
`s3://<dataset-id>-cold-storage/manifests/<dataset-id>.json`:

```json
{
  "schema_version": 2,
  "dataset_id": "trial-1.0",
  "source": {
    "ssh_host": "<operator>@<host>",
    "alias": "local",
    "bucket": "audit-integrity",
    "object_count": 174168,
    "version_count": 275515,
    "delete_marker_count": 101347
  },
  "archive": {
    "alias": "local",
    "bucket": "trial-1.0-cold-storage",
    "object_count": 174168,
    "total_bytes": 8245612096,
    "sha256_of_manifest_of_objects": "abc123...",
    "objects_ndjson_key": "manifests/trial-1.0.objects.ndjson"
  },
  "operator": {
    "handle": "<operator-handle>",
    "trigger_reason": "trial-1.0 milestone close — relaxing 7d MinIO retention to 30d going forward; preserving the trial's full audit trail for replay + analysis."
  },
  "timestamps": {
    "offload_started":  "2026-05-31T19:55:00Z",
    "offload_completed": "2026-05-31T20:12:00Z"
  },
  "object_lock": {
    "mode": "GOVERNANCE",
    "retention_days": 365,
    "retain_until":  "2027-05-31T20:12:00Z"
  }
}
```

`schema_version` tells a reader what the ledger's digests are:

| `schema_version` | Ledger `sha256` | Source counts |
|---|---|---|
| 2 (built) | the SHA-256 of the object's bytes | `source.object_count`, `source.version_count`, `source.delete_marker_count` |
| 1 | can be the object's ETag: do not check bytes against it | can be absent; the count is then `coverage.object_count` |

Running the offload again for a version 1 dataset makes version 2 its current
manifest and ledger; the version 1 objects stay as noncurrent versions until
their retention ends. The script uploads the ledger and sets its retention
before it uploads the manifest and sets the manifest's retention, so no manifest
is published before the ledger it names is locked. A run that stops before the
manifest upload leaves the earlier manifest current; one that stops at the
manifest's own retention set leaves the new manifest current under the bucket's
default retention, beside the locked ledger it names. The manifest records
the digest of the ledger it describes (`sha256_of_manifest_of_objects`), so a
reader can reject a pair that does not match.

The manifest does not yet hold these fields (designed): the first and last
event times, the vendor keys covered, the site id, the operator's token
subject and the time the manifest was signed.

The `sha256_of_manifest_of_objects` is the sha256 over a
sorted-by-key NDJSON list of `{"key": "...", "sha256": "...", "bytes": N}`
for every object in the archive — stored alongside the manifest at
`s3://<bucket>/manifests/<dataset-id>.objects.ndjson`. This makes the
archive cryptographically queryable without reading every blob: an
operator can ask "is this exact bag of bytes still intact" against the
ledger.

Each ledger row's `sha256` is the SHA-256 of the object's bytes, read back
from the archive bucket after the mirror (built). It is never the object's
ETag: an ETag is an MD5 for a single-part upload, carries a `-<parts>`
suffix for a multipart one, and changes when the object is copied. To check
one object, compare `mc cat <alias>/<bucket>/<key> | shasum -a 256` with its
ledger row; the script prints both commands when it finishes.

Hashing reads every archived object once per run, one `mc cat` per object
(measured: 1000 objects of 48 KB in 20.9 s, so about an hour for the 174,168
objects in the example). It runs in one SSH session and does not resume: an
interrupted run starts again from the first object.

The archive holds the current version of each source object (built: the
offload copies with `mc mirror`). The source counts say what it does not
hold (built):

| Field | Counts |
|---|---|
| `source.object_count` | current objects: keys whose latest version is not a delete marker (`mc ls --recursive`) |
| `source.version_count` | every stored object version, current and noncurrent (`mc ls --versions --recursive`, delete markers excluded) |
| `source.delete_marker_count` | delete markers (`mc ls --versions --recursive`) |
| `archive.object_count`, `archive.total_bytes` | the objects in the ledger and their bytes |

`source.version_count` minus `source.object_count` is the number of
noncurrent versions left out of the archive; the script prints it, with the
delete markers, when either is above zero. A re-run without
`--allow-extend` compares the current source object count with the stored
`source.object_count`. A manifest written before the source counts existed
holds the count only as `coverage.object_count`, and the re-run reads that.

### Offload op — `ops/scripts/offload-to-cold.sh`

Single shell script driving `mc` + a small Python manifest-emit. Idempotent
under operator-redo (re-running on the same dataset reads the existing
manifest, computes a fresh sha256 over the live archive, refuses to
overwrite if the source bucket has new objects since the last manifest
unless `--allow-extend` is passed).

```
offload-to-cold.sh \
  --source-alias    local \
  --source-bucket   audit-integrity \
  --target-alias    local \
  --target-bucket   trial-1.0-cold-storage \
  --dataset-id      trial-1.0 \
  --retention-days  365 \
  --operator        <operator-handle> \
  --reason          "trial-1.0 milestone close ..."
```

Steps:

1. Verify target bucket exists with Object Lock enabled; create if absent
   (uses `mc mb --with-lock`).
2. `mc mirror --preserve` source → target. Where source and target
   are different aliases, `--preserve` carries each object's lock mode
   and end date across. Where both are the same alias, as in the
   example above, MinIO copies on the server and each object takes the
   target bucket's default retention instead (GOVERNANCE, for the
   bucket's retention days). Both measured against the pinned MinIO
   server and client.
3. Walk the target, emit `<dataset-id>.objects.ndjson` with one row per
   object (sorted by key).
4. Compute `sha256_of_manifest_of_objects` over the file.
5. Emit `<dataset-id>.json` manifest.
6. PUT the objects-list to `s3://<target>/manifests/` and apply
   object-lock retention to it (separate call — `mc retention set` for
   GOVERNANCE + the named retention horizon).
7. PUT the manifest to `s3://<target>/manifests/` and apply the same
   retention to it.

## Ansible-ization

### New role: `ops/ansible/roles/cold-storage-bucket/`

Renders a parameterized cold-storage bucket on a named MinIO endpoint.
Idempotent (no-op when the bucket already exists, with a `force_recheck`
knob that re-verifies Object Lock settings without recreating).

| Variable | Default | Purpose |
|---|---|---|
| `cold_storage_dataset_id` | (required) | The dataset name |
| `cold_storage_target_alias` | `local` | `mc` alias of the destination MinIO |
| `cold_storage_target_bucket_suffix` | `-cold-storage` | Suffix; bucket = `<dataset_id><suffix>` |
| `cold_storage_object_lock` | `GOVERNANCE` | Lock mode; the role refuses any other value |
| `cold_storage_retention_days` | `365` | Default lock retention |
| `cold_storage_minio_creds_envvars` | `[MINIO_ROOT_USER, MINIO_ROOT_PASSWORD]` | Source env vars for `mc alias set` |

### Source-side retention knobs — two-role split

The middle tier is configured across two roles:

| Concern | Role | Var(s) | Set when |
|---|---|---|---|
| Bucket Object Lock + default retention (per-PUT lock window) | `minio` | `minio_audit_retention_days` (default 365 / trial override 30) | Every minio-role apply |
| Bucket lifecycle policy — TWO rules (see below) | `audit-subscriber` | `audit_subscriber_minio_expiration_days` (30), `audit_subscriber_minio_noncurrent_days` (1), `audit_subscriber_minio_expire_delete_markers` (true), `audit_subscriber_minio_multipart_abort_days` (1, **requested but not stored — see below**) | Every audit-subscriber-role apply, via `tasks/lifecycle.yml`, when `audit_subscriber_apply_lifecycle: true` (default). Re-appliable alone with `--tags lifecycle`. |

The audit-subscriber role's lifecycle task uses `mc ilm rule import`
(atomic replace from a rendered JSON file) under rule ID
`audit-integrity-three-tier` — so any prior `expire-audit-after-Nd`
rule emitted by the legacy minio-role template is replaced on first
apply. To prevent the minio role from re-emitting a competing rule,
its lifecycle-on-audit-bucket clause stays gated on
`minio_audit_expiration_days` being defined — leave it unset
fleet-wide (the audit-subscriber role owns the lifecycle now).

### The policy is TWO rules, and both halves are load-bearing

```
audit-integrity-three-tier              30 days  EXPIRE DELETEMARKER false
  + NoncurrentVersionExpiration          1 day
audit-integrity-zombie-delete-markers    0 days  EXPIRE DELETEMARKER true
```

For eleven weeks it was one rule, and this document said the
`audit_subscriber_minio_noncurrent_days: 1` clause "is the F-171 fix". It is
half of it. Getting this wrong is what let the other half stay invisible, so
the distinction is spelled out rather than assumed:

- **`NoncurrentVersionExpiration`** prunes the noncurrent VERSIONS. It works.
- **`ExpiredObjectDeleteMarker`** removes the DELETE MARKERS those versions
  leave behind. On a versioned bucket, expiring a current version does not
  hard-delete it — it writes a marker. Prune the versions underneath and the
  marker is the only thing left at that key, and nothing else in the policy
  removes it.

With only the first clause the bucket **stops growing in bytes and keeps
growing in keys**. That is why quota and bucket-size alerting stayed quiet:
a marker with nothing beneath it stores nothing. The cost is CPU: MinIO's scanner walks every marker continuously
(F-373).

`ExpiredObjectDeleteMarker` is **mutually exclusive with `Expiration.Days` in
the same S3 rule**, which is why it renders as a second rule rather than a
fourth clause on the first. MinIO's own name for the condition it clears is
*zombie delete markers*.

Set `audit_subscriber_minio_expire_delete_markers: false` only to reproduce the
pre-fix state. There is no case where keeping the markers is useful.

### `AbortIncompleteMultipartUpload` is requested and NOT stored

`mc ilm rule import` accepts the clause, exits 0, and stores nothing.
Re-exporting after a clean apply returns only `Expiration` and
`NoncurrentVersionExpiration`. Measured on mc `RELEASE.2024-10-08` + MinIO
`RELEASE.2024-10-29`.

The role printed it as applied on every run for months. It now re-exports after
applying and **asserts** the three F-171 clauses actually landed, and reports
the multipart clause honestly rather than asserting it — failing every audit
deploy fleet-wide over a substrate quirk is the wrong trade, but printing a
policy you did not apply is worse than printing nothing, because it ends the
investigation.

**Stalled multipart uploads are therefore not cleaned up by this policy.**
MinIO cleans them up itself, server-wide: it aborts an upload older than its
`api` setting `stale_uploads_expiry` (`MINIO_API_STALE_UPLOADS_EXPIRY`,
default 24h), checked every `stale_uploads_cleanup_interval`. The role reads
that setting back (`mc admin config get <alias> api`) after the re-export, and
the deploy **fails** when the clause was dropped and the server's expiry is
longer than `audit_subscriber_minio_multipart_abort_days`, or cannot be read.
A deploy that passes therefore has one of the two in place. This check is
**built** and tested against the task's own templates
(`tests/test_audit_lifecycle_multipart.py`); it is **not measured** on a
running MinIO.

### Alerting

Two rules watch `minio_bucket_usage_deletemarker_total`, which MinIO exports
natively and which was already being scraped throughout — the metric was never
missing, only the rule was:

- **`AuditBucketDeleteMarkersNeverReclaimed`** — the marker/version ratio
  floored over 48h. A healthy bucket's ratio is a sawtooth with a ~24h period
  (scanner `speed=default`), so the question is not how high it peaks but
  whether the floor ever comes down.
- **`AuditBucketLifecycleMissing`** — zero markers on a bucket over 10,000
  objects, sustained 7d. There is no metric for "a lifecycle rule exists", so
  this infers it from the consequence. It is the rule that would have named
  F-372.

Both live in `ops/compose/goat-obs/prometheus/rules/audit-subscriber.yml` AND
`roles/minio/templates/prom-rules-minio.yml.j2`. That duplication is
deliberate: the two Prometheus stacks have separate rule-delivery paths and
neither reads the other's directory, so a one-sided change leaves a goatnet
uncovered.

**Shipping a rule file is a third, separate step**, and it is the one that was
missing. `obs-host` installs an EXPLICIT list (`obs_rule_files`), not a glob,
because a shared rule carrying an `absent()` guard for a service that host does
not run fires immediately and forever. `audit-subscriber.yml` was not in that
list, so on that stack these alerts were structurally unable to fire no matter
what the file said. It is listed now.

The bar for being in that list is a test, not an argument: the file must stay
silent on a Prometheus that scrapes none of its metrics.
`tests/audit-delete-markers.test.yml` feeds the rules no input series at all
and requires silence from all six alerts. `tls-cert-renewal.yml` is excluded
from the list precisely because it would fail that test.

One trap worth knowing if you add a file there: the role's did-they-load
assertion used to derive expected group names from the FILE STEM. That is a
convention, not a rule — `audit-subscriber.yml` declares
`audit-subscriber.writes` and `audit-integrity.bucket`, so listing it under the
old form would have failed the assertion on every obs host for a file that
loads correctly. The assertion now parses group names out of the files it
ships.

### Applying the lifecycle needs MinIO ROOT credentials

Lifecycle is an admin-plane operation; the audit-subscriber's own S3 user is
deliberately not privileged enough for it. The task mints an mc alias per run
from `minio_root_user_envvar` / `minio_root_password_envvar` — the same env-var
names the minio role uses for the host — via `MC_HOST_<alias>`, delivered
through an 0600 env file that `docker exec --env-file` reads, so the secret
never reaches a command line and is removed in an `always:` block.

It used to assume a persisted `local` alias already existed inside the
long-running `minio` container; where it did not exist, the resulting `Access Denied` was swallowed by
`failed_when: false` and reported as "bucket does not exist". A host that genuinely runs no MinIO should set
`audit_subscriber_apply_lifecycle: false` on purpose.

### Per-deployment overrides

```yaml
# group_vars/<trial>_hosts/minio.yml — trial fabric
minio_audit_retention_days: 30   # bucket Object Lock default, set by minio role
# minio_audit_expiration_days intentionally unset — audit-subscriber
# role owns the lifecycle now per Block 95.

# group_vars/<prod>_hosts/minio.yml — production
# (Same 7d/30d/cold-archive shape; the cold-storage bucket takes the
# long-term role. ADR 0811's "1y online + 6y archive" decomposes into:
#   online   = 30d MinIO,
#   archive  = cold-storage bucket with Object Lock 7y per NIST 800-53 AU-11.)
minio_audit_retention_days: 30
# audit-subscriber role defaults already match (30 / 1 / 1); per-deployment
# overrides only change values if a site's posture diverges.
```

The production posture is the **same substrate shape**, with one
difference: production sites are expected to do a cold-storage offload
on a scheduled cadence (e.g., monthly), not just at deployment-milestone
events, because every month of audit data needs to land in the long-term
archive to satisfy AU-11.

## First canonical run

(omitted)

## Anti-goals

This substrate is **not**:

- A real-time replication target. It's a milestone-triggered snapshot.
  Hot reads still go through the audit-subscriber + MinIO path.
- A backup-of-everything store. Only audit data + manifests live here;
  the substrate name reflects that explicitly.
- A queryable analytics warehouse. Objects are NDJSON-preserved in their
  source bucket layout; consumers wanting Parquet should repack
  separately.
- The terminal store for non-audit data. Postgres backups, image
  registry contents, configuration backups all have their own
  substrates (pgbackrest, OCI registry, ansible role state).

## What stops the substrate from drifting

1. **One naming convention.** `<dataset-id>-cold-storage`. Catalog query
   = "list buckets matching `*-cold-storage`."
2. **One manifest schema.** `schema_version: 2` + `sha256_of_manifest_of_objects`
   means later tools (a `cold-storage-list` CLI, a Grafana panel,
   stethoscope checks) can read every dataset uniformly.
3. **One role + one script.** Both are operator-touchable. No service
   runs continuously. Operator op invokes the script, script writes the
   manifest, role can be re-run idempotently.
4. **One ADR pointer.** ADR 0811's `Implementation note 2026-05-31`
   names this doc as the substrate for the "archive" tier the ADR
   originally posited. Future ADR authors see one canonical pointer.

## Related

- [ADR 0811](../adr/0811-audit-log-integrity.md) — the compliance baseline.
- [`docs/design/zenoh-audit-external-subscriber.md`](zenoh-audit-external-subscriber.md) — the audit-subscriber whose flush this substrate consumes.
- F-169 — silent-quota-fill; closed by the 30d retention + monitoring landed by this design.
- F-170 — digest-pinning; orthogonal.
- F-171 — lifecycle-vs-Object-Lock slack; the `noncurrent-expire-days: 1` clause this design ansible-izes is the fix.
- `docs/design/zenoh-data-fabric.md` — per-vendor router rocksdb (the 7d cache tier).
