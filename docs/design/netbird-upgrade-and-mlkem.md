# NetBird upgrade and hybrid ML-KEM pre-shared key for the mesh

Decision: [ADR 1303](../adr/1303-the-mesh-takes-netbirds-hybrid-ml-kem-key-after-an-upgrade-and-a-50-peer-load-test.md) (Accepted 2026-12-10; each goatnet's rollout follows the ladder and its own per-peer probe, not goatbuilder 1.0). Tracking: [goatcore #2699](https://github.com/USAREUR-AF/goatcore/issues/2699), which links every pull request. Upstream: [netbirdio/netbird#7098](https://github.com/netbirdio/netbird/pull/7098), watch row 5 of [`upstream-netbird-wireguard-watch.md`](upstream-netbird-wireguard-watch.md).

Status: built in part, measured in part. The version of record is v0.85.0; the development goatnet's management and signal server run it with ML-KEM off (a pin change in that goatnet's overlay, step 3). The ML-KEM settings are built on every enrollment surface, and the load test is measured (steps 2 to 4). No goatnet has ML-KEM on (step 5, not built).

## What exists today

| Part | Today |
|---|---|
| NetBird version of record | v0.85.0 (`ops/upstream/deps/netbird.yaml`, `NETBIRD_REF` of the `netbird-mgmt` build). Each goatnet moves its management and signal server by its own pin; host agents are pinned per goatnet (`netbird_version` in its overlay) and goat-client embeds the fork branch below, and both move in step 3 |
| Stock images | management 0.68.3, relay 0.82.0 (same file, `facts`) |
| goat-client's embedded client | fork branch `goat/extra-root-ca` of USAREUR-AF/netbird; fork pull requests #4 to #9 sign the network map |
| Mesh key exchange | X25519 only, on every goatnet |
| Rosenpass | off on every goatnet (`rosenpass_enabled: false`, `ops/ansible/group_vars/all.yml`) |
| Post-quantum probe | `ops/ci/check-rosenpass-pq-actually-negotiated.sh` (Rosenpass only) |
| Latest upstream | stable v0.85.0 (`1cbd780b`, the #7098 merge), ML-KEM experimental and off by default |

## Steps

One pull request per step. Each step's record (pull request, measurement file) is added to its row and to #2699 when it exists.

| # | Step | Gate to finish | State |
|---|---|---|---|
| 1 | Tracking: watch row 5, #2699 owning the whole effort, ADR 1303, this document | Merged on green main | built: merged; ADR 1303 Accepted |
| 2 | Load-test environment of about 50 peers; first run reproduces the Rosenpass Signal saturation at the pinned version | A recorded run under `docs/measurements/` that shows the saturation | measured: run 1 reproduces the saturation (0 of 50 peers reach the full mesh, every uplink at its cap; [`netbird-load-test-2026-12`](../measurements/netbird-load-test-2026-12/README.md)) |
| 3 | Upgrade without post-quantum: fork sync to the latest stable release, management, signal, relay, host agents and goat-client together | Load test, goat's NetBird tests and acceptance pass on the upgrade | built in part, measured in part: the `netbird-mgmt` build at v0.85.0 with three patches is built, and run 2 measures it with 50 v0.85.0 clients, ML-KEM off, forming the full mesh as v0.71.4 did; the development goatnet's management and signal server run v0.85.0 with ML-KEM off (its overlay's pin change); fork sync, host agents and goat-client not built; goat's NetBird tests and acceptance on the upgrade not measured |
| 4 | ML-KEM: `pq_mlkem_enabled` and `pq_mlkem_strict` plumbed like `rosenpass_enabled`; `goat admin pqc` and `goat client pqc` drive ML-KEM; per-peer runtime probe | Load test on v0.85.0 (the first stable release with #7098), permissive and strict, mixed client versions, measured against the Rosenpass run | measured in part: runs 3 and 4 (permissive, strict), run 5 (mixed v0.71.4 and v0.85.0 clients), the 12-hour permissive soak and run 6 (the 128-message signal-server queue) form the full mesh at 50 peers, every connected v0.85.0 pair holding the ML-KEM-1024 pre-shared key, no rekey failed; built: the `pq_mlkem_enabled` and `pq_mlkem_strict` settings on every enrollment surface (see Settings); built: the management floor (`ops/ansible/netbird-pq-mlkem-floor.yml`); built: `goat admin pqc` and `goat client pqc` `on`, `strict`, `off` drive ML-KEM on a NetBird client (`crates/goat-cli/src/cmd/admin.rs`); built: the per-peer probe (acceptance rows `mlkem-pq-negotiated`, `mlkem-pq-strict`); not built: the same `pqc` states on goat-clientd |
| 5 | Rollout up the ladder, the development goatnet first; it does not wait for goatbuilder 1.0 | The probe passes on each goatnet before the next | not built |

## Load-test environment (step 2)

| Item | Design |
|---|---|
| Hosts | A dedicated EC2 host set with owner and retire-after tags and least-privilege access, separate from the relay capacity goatbuilder 1.0 uses; the smallest count that runs 50 peers and the stack under test; retired when this work ends |
| Stack under test | goat management (patched netbird-mgmt), signal-server, NetBird relay and postgres-spock at the pins of record, with the fleet's 1 CPU / 512 MiB limits on signal and management; scratch account, group, policy and setup key made per run (built: `ops/netbird-loadtest/stack/`) |
| Peers | about 50 NetBird clients, one network namespace and one systemd unit each, kernel WireGuard, uplink shaped with `tc` (built: `ops/netbird-loadtest/peers/`) |
| Churn | scripted: peers up and down, roaming between addresses, client restarts |
| Metrics | Signal message size and rate; management and signal CPU and memory; time to first WireGuard handshake; rekey success; packet loss |
| Runs | 1. pinned version, Rosenpass on (must show saturation); 2. v0.85.0, ML-KEM off; 3. v0.85.0, ML-KEM permissive; 4. v0.85.0, strict; 5. mixed v0.71.4 and v0.85.0 clients; then a 12-hour soak on v0.85.0 with ML-KEM permissive, started as soon as runs 3 to 5 pass. v0.85.0 is the first stable release with #7098, so no canary run is needed |
| Records | one file per run under `docs/measurements/`, with versions, peer count, churn script and the metrics above |
| Logs | every process the environment starts logs to a size-capped journal or rotates at 10 MB × 5; the clients' journal is exported from a cursor every 600 s during a run, so a run of hours keeps its first hours past the cap (built: `ops/netbird-loadtest/peers/run.sh`) |

If run 1 does not show the saturation at 50 peers, the peer count or offer rate rises, or the difference from the production failure is found, before runs 2 to 5 count.

## Settings (step 4)

| Setting | Where | Effect |
|---|---|---|
| `pq_mlkem_enabled` | group_vars, read by every enrollment surface that reads `rosenpass_enabled` today | adds `--enable-pq-mlkem` to `netbird up`; sets the management account floor to at least permissive |
| `pq_mlkem_strict` | same | adds `--pq-mlkem-strict`, and implies `pq_mlkem_enabled`; sets the management floor to strict |

Both default to `false` in `ops/ansible/group_vars/all.yml`; `ops/ansible/group_vars/_examples/mesh-post-quantum.example.yml` shows a goatnet's values. A goatnet sets `rosenpass_enabled` or ML-KEM, never both. `mesh-enroll-host.yml`, `ops/preflight-enrollment.sh`, the enrollment bundle and the onboarding console refuse both; the operator onboarding bundle and `goat admin onboard` print the flags of each setting, and a NetBird client given both runs ML-KEM and turns Rosenpass off.

| Surface | Reads the settings as | State |
|---|---|---|
| `ops/ansible/mesh-enroll-host.yml` (standup phase 8, join-node) | `pq_mlkem_up_flags` on `netbird up`; refuses `rosenpass_enabled` with either | built |
| Operator onboarding bundle (`ops/ansible/templates/operator-onboard/bundle.md.j2`) | `pq_mlkem_up_flags` on each join command | built |
| goat-get goatnet facts and the onboard-runner's goat profile | `netbird_pq_mlkem` = `off`, `permissive` or `strict` (`NETBIRD_PQ_MLKEM` for the runner) | built |
| `goat admin onboard` join command (`crates/goat-cli/src/cmd/admin.rs`) | the profile's `netbird_pq_mlkem`; absent or unparseable is off | built |
| Enrollment bundle for goat-client (`ops/enrollment`) | `--inner-mesh-enable-pq-mlkem`, `--inner-mesh-pq-mlkem-strict`; CBOR `pq_mlkem_enabled`, `pq_mlkem_strict` | built; goat-client reading them not built |
| `ops/preflight-enrollment.sh` | `PQ_MLKEM` = `off`, `permissive` or `strict` | built |
| Onboarding console and its emails (`ops/goat-id-console`) | `NOTIFY_PQ_MLKEM` = `off`, `permissive` or `strict`, from `id_admin_console_notify_pq_mlkem`; refused with `NOTIFY_ROSENPASS` | built |
| Parity report (`ops/pins/parity-capabilities.yaml`) | both settings as capability rows | built |

### Management floor

The floor is NetBird's account setting `pq_mlkem_mode` (`off`, `permissive` or `strict`, management v0.85.0 and later). Each client runs the stricter of the floor and its own flags; management gives a peer whose client lacks ML-KEM no requirement, and an embedded proxy peer at most permissive. Built: `ops/ansible/netbird-pq-mlkem-floor.yml`, run from the operator's machine with the site's NetBird access token:

| Step | What the play does |
|---|---|
| Mode | `strict` when `pq_mlkem_strict`, `permissive` when `pq_mlkem_enabled`, `off` otherwise; Rosenpass on with either is refused |
| Management | reads the account through the management API; settings without `pq_mlkem_mode` stop the play with GB-669 |
| Peers, strict only | reads every peer; a client older than v0.85.0, or one reporting no version, stops the play with GB-670 and names the peers, because a strict peer passes no traffic to them |
| Write | `PUT /api/accounts/{id}` with the account's other settings unchanged, only when the mode differs; through the API, so management pushes the new floor to connected peers |

Rollback runs the same play with the settings lowered, before peers are re-enrolled with fewer flags (ADR 1303 decision 7). The play is tested against a stand-in management API (`ops/ansible/tests/netbird-pq-mlkem-floor/`).

### Per-peer probe

The claim of ADR 1303 decision 5 rests on two acceptance rows in `ops/validation/acceptance-tests.yaml`, run from the site's first management host by the acceptance suite. Built.

| Row | Applies when | Passes when `netbird status --json` shows |
|---|---|---|
| `mlkem-pq-negotiated` | `pq_mlkem_enabled` | `mlkemEnabled`, at least one connected peer, and `quantumResistance` true on every connected peer |
| `mlkem-pq-strict` | `pq_mlkem_strict` | the same, and `mlkemStrict` |

A peer's `quantumResistance` is true once that tunnel's derived pre-shared key is in place (NetBird v0.85.0); load-test runs 3 to 6 read the same field. One classical tunnel fails the row. The rows read every link of the probing host, not every pair of the mesh. `ops/ci/check-rosenpass-pq-actually-negotiated.sh` is their static twin: it fails while any goatnet's group_vars set the ML-KEM settings and the suite lacks the matching row, or while `pq_mlkem_up_flags` is decoupled from the settings or overridden in a scope. `tests/test_acceptance_mlkem_rows.py` runs both rows' `jq` over status documents shaped like v0.85.0's.

### Signal-server outbound queue

goat's signal-server queues each registered peer's incoming messages and drops a message when the queue is full, counted as `outbound_full`. A peer that joins a mesh of N peers receives about N-1 offers at once, and with ML-KEM each offer carries the hybrid key: about 3.1 KB against about 0.8 KB without. The queue is bounded at 128 messages and 256 KiB per peer (`SIGNAL_PEER_QUEUE_MESSAGES`, `SIGNAL_PEER_QUEUE_BYTES`), which holds that burst for about 80 peers and keeps a slow peer's queue under 256 KiB. Built: `signal-server/internal/server/registry.go`. Measured at 50 peers with ML-KEM permissive ([run 6](../measurements/netbird-load-test-2026-12/README.md)): 160 messages dropped for a full queue, against 5,887 with the 16-message queue (run 3) and 6 with ML-KEM off (run 2).

A goatnet that claims post-quantum protection has both set and the probe passing on every peer pair (ADR 1303 decisions 4 and 5). `goat status` names the mechanism the local client runs (`ML-KEM strict`, `ML-KEM permissive`, `Rosenpass` or off) and counts connected peers whose tunnel has the post-quantum key, from `netbird status --json` (`crates/goat-cli/src/cmd/status.rs`); built. Rollback lowers the management floor before the client setting (ADR 1303 decision 7).

## FIPS

No FIPS claim. The mesh hop stays under the [ADR 0607](../adr/0607-wireguard-fips-waiver.md) waiver ([ADR 1302](../adr/1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) decisions 8 and 9); ADR 1303 decision 6 says why.
