# Nightly chaos, axis 2: trashgoat scenarios on a CI fabric

[ADR 1322](../adr/1322-the-partition-harness-runs-every-night-under-injected-faults-and-reports.md) decision 3. The `fabric` job of `.github/workflows/chaos-nightly.yml` runs trashgoat, goat's own chaos publisher ([goatstuff `docs/design/trashgoat.md`](https://github.com/usareur-af/goatstuff/blob/main/docs/design/trashgoat.md)), headless against a fabric the job starts, and checks what the fabric did with its traffic against stated invariants. Axis 1, faults on the replicated stores, is in [`island-mode-multi-writer.md`](island-mode-multi-writer.md) §6.

## The fabric

`ops/chaos/trashgoat/fabric.sh up` starts, on a Docker network of its own:

| Container | Image | Role |
|---|---|---|
| `chaos-fabric-router` | `zenoh-pqc-fips`, the fleet digest in `ops/pins/fleet-pins.yaml` (zenohd 1.10.2) | router; plain tcp inside the network, published on `127.0.0.1:27447`; a RocksDB storage for `trashgoat/**` in the volume `chaos-fabric-data` (`fabric/router.json5`) |
| `chaos-fabric-trashgoat` | `goat-trashgoat`, pinned by digest, as goatstuff's `goat-trashgoat-image.yml` publishes it | subscribes to `ops/trashgoat/control/**`, publishes specs under `trashgoat/<slug>/...` |
| `chaos-fabric-audit` | `goat-audit-subscriber`, pinned by digest, as goatstuff's `audit-subscriber-image.yml` publishes it | subscribes to `**`; writes one NDJSON record per sample (`key_expr`, `sample_kind`, `payload_len`, ...) into `FABRIC_AUDIT_DIR` (`AUDIT_SUBSCRIBER_LOCAL_NDJSON_DIR`), batches flushed every second; no S3. The image runs as a non-root user with no shell, so the directory is a host directory it may write, and its batch state is initialized once for an empty stream (`--initialize-state-after 0`) |

Built.

## The runner

`ops/chaos/trashgoat/runner.py` plays the portal's part. For each `scenarios/<name>.json` (a description, trashgoat's `payload_spec` (`bytes`, or `json_shape`, whose keys are checked for presence since their size is not known in advance) and `cadence_spec`, the checks to run, and optionally `slow_subscriber_s` and `key_suffix`), it:
1. publishes the spec on `ops/trashgoat/control/<spec-id>/v1` with `activate`;
2. waits until trashgoat logs that the spec's cadence is exhausted (it publishes below its nominal rate under load), then a settle time, then sends `pause`;
3. reads every key back with `session.get`, then sends `cleanse` and reads again.

The topic pattern is `trashgoat/<name>/v1/{seq}` and the cadence fixes the count (`oneshot` or `burst`), so the runner knows each key trashgoat publishes and its size. trashgoat logs only the publishes that fail (`publish failed`, with the key). A canary publisher and subscriber at 10 Hz on `chaos/canary/v1` run beside every scenario, each on its own session. Built.

| Check | Measured by | Passes when | Status |
|---|---|---|---|
| `no_silent_drop` | `session.get` of each key after the cadence; trashgoat's `publish failed` lines | every key is stored at its published size, or reported as failed | built |
| `no_starvation` | the canary's publish and arrival times over the scenario's window | every canary sample arrives, each within 1 s | built |
| `storage_bounded` | `du -sb /var/zenoh` in the router before the scenario and after its cleanse; `session.get` after the cleanse | nothing is returned after the cleanse, and the directory grew by no more than the bytes published plus 4 KiB per key plus 1 MiB (RocksDB keeps deleted values until compaction, so the directory does not shrink at once) | built |
| `fabric_up` | `docker inspect` of both containers; a canary published after the scenario | both run and the canary arrives | built |
| `audit_sees_every_publish` | the audit subscriber's `put` records under `trashgoat/<name>/` (its NDJSON), against the keys published less those trashgoat logged as failed | every published key has a record, and a `bytes` key's record gives its size | built |

Outputs, in `--out`: `results.tsv`, `fails.tsv` (every failure as `<check>: <detail>`), `measures.tsv`, `summary.md`. The job fails when a failure's check is not listed for its scenario in `scenarios/known.tsv` (scenario, check, why), or a scenario could not run. `test_runner.py` tests the loader, the checks and the verdict with no containers.

## Scenarios

| Scenario files | What | Status |
|---|---|---|
| `oversize-above-64k`, `oversize-above-1m`, `oversize-above-2m`, `oversize-above-16m`, `oversize-12500000` | one sample 1 byte above each threshold of [`pubsub-best-practices.md`](pubsub-best-practices.md) §5's sizing table, and the 12.5 MB that found it | built |
| `malformed-empty-payload`, `malformed-json-nesting-100`, `malformed-json-wide-5000`, `malformed-key-forbidden-char`, `malformed-key-wildcard` | an empty payload; a `json_shape` nested 100 objects deep (under serde_json's recursion limit of 128, past which trashgoat refuses the spec itself); one JSON object of 5000 fields; a key with `?`, which Zenoh refuses and trashgoat logs as failed; a key ending in the wildcard `**` (`key_suffix`) | built |
| `rate-spike-100hz-60s` | a burst at trashgoat's 100 Hz cap for 60 s, 6000 samples of 1 KiB | built |
| `slow-subscriber-burst` | a subscriber on the scenario's keys, on its own session, that takes 1 s over each sample (`slow_subscriber_s`), during a 100 Hz burst of 1000 samples; the runner reports how many it took (`slow_subscriber_received`) | built |

## Measured

The first local run of the five oversize scenarios on this fabric passed all four checks. Every sample was stored at its full size, including 16 MiB + 1 byte: this fabric's storage does not drop the sizes where the trial fabric's sizing table records a silent drop. The canary missed no sample, and its worst delay was 2 ms. Storage grew by 227 bytes to 3.7 KiB more than the bytes published, and nothing was returned after the cleanse.

A planted defect, a router whose storage covers `elsewhere/**` instead of `trashgoat/**` (`FABRIC_ROUTER_CONFIG`), fails `oversize-12500000` with `no_silent_drop: 1 of 1 keys neither stored nor reported`.

The malformed scenarios, locally: the empty payload, the 100-deep and the 5000-field JSON are stored and pass. The key with `?` is refused by Zenoh and logged by trashgoat as `publish failed`, so it counts as reported and passes. The key ending in `**` fails `no_silent_drop`: the put returns success, the storage does not store a sample on a wildcard key, and nothing reports it. It is listed in `known.tsv` with its tracking issue (usareur-af/goatstuff#203: trashgoat refuses wildcard keys), so the `fabric` job stays green on it and a red night means a failure not yet explained; the runner reports the scenario as known and as stale once it passes.
