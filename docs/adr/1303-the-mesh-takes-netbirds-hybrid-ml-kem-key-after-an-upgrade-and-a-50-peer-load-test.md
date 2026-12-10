# ADR 1303 — The mesh takes NetBird's hybrid ML-KEM key in place of Rosenpass, after an upgrade and a 50-peer load test

| Field | Value |
|---|---|
| Status | Accepted (2026-12-10), read as follows. Decision 8's tie to goatbuilder 1.0 does not apply: each goatnet's rollout goes up the ladder, the development goatnet first, and a goatnet moves only when its own per-peer probe (decision 5) passes on it; the rollout does not wait for goatbuilder 1.0 to close, and none of this work blocks a goatbuilder 1.0 merge. Upstream tagged v0.85.0, the first stable release carrying #7098, on 2026-12-07; it is the version of record and the release decisions 1 and 3 name, so no canary build is used. ADR 0602 is Superseded and ADR 1134 Deprecated by this ADR. [`netbird-upgrade-and-mlkem.md`](../design/netbird-upgrade-and-mlkem.md) holds the five steps, one pull request each, and each step's state; [goatcore #2699](https://github.com/USAREUR-AF/goatcore/issues/2699) links every pull request |
| Date | 2026-12-07 |
| Repo scope | goat core: `ops/upstream/deps/netbird.yaml`, `ops/netbird/`, `ops/ansible/group_vars/all.yml`, `ops/ansible/roles/netbird-mgmt/`, `crates/goat-cli/src/cmd/admin.rs` (`goat admin pqc`), `goat client pqc`, the join bundles and onboard-runner; the NetBird fork (USAREUR-AF/netbird); design [`netbird-upgrade-and-mlkem.md`](../design/netbird-upgrade-and-mlkem.md) |
| Supersedes | [ADR 0602](0602-rosenpass-hybrid-rekey.md) (Rosenpass hybrid rekey), [ADR 1134](1134-rosenpass-key-distribution-by-digest.md) (Rosenpass key distribution by digest; Proposed, so it becomes Deprecated) |
| Superseded by | — |
| Related | [ADR 0607](0607-wireguard-fips-waiver.md) (WireGuard FIPS waiver), [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) decisions 8 and 9, [ADR 0302](0302-custom-federated-signal-server.md) (federated signal server), [ADR 1081](1081-control-plane-storm-resilience.md) (signal storm resilience), [ADR 1262](1262-one-upgrade-process-for-load-bearing-upstream-dependencies.md) (upstream upgrade process), [ADR 0301](0301-patched-netbird-management-image.md) (patched management image), [`pqc-kill-switch.md`](../design/pqc-kill-switch.md), watch row 5 of [`upstream-netbird-wireguard-watch.md`](../design/upstream-netbird-wireguard-watch.md) |

## TL;DR (for a layperson)

The private network that links goat's machines uses WireGuard, whose key exchange a future quantum computer could break, so traffic recorded today could be read later. goat first tried to add quantum-resistant protection with a tool called Rosenpass, but its keys are half a megabyte and NetBird sends one in every connection message, which flooded the network, so it was switched off everywhere. NetBird now has its own quantum-resistant option whose messages are about 1.6 KB, a few hundred times smaller. goat will upgrade NetBird, build a 50-machine test network that first shows the old Rosenpass failure happening, then shows whether the new option avoids it, and only then turn it on, one goatnet at a time, each with a check that proves it is really in use. Had we turned it on without the test, we could repeat the outage Rosenpass caused.

## Context

Every goatnet runs WireGuard with an X25519 key exchange only. Rosenpass ([ADR 0602](0602-rosenpass-hybrid-rekey.md)) has been off on every goatnet since 2026-08-15 (`rosenpass_enabled: false` in `ops/ansible/group_vars/all.yml`): Rosenpass v1 uses Classic McEliece, whose 524,160-byte public key NetBird puts in every Signal offer and answer, and at fleet scale that traffic saturated client uplinks and starved the small messages that set up links. [ADR 1134](1134-rosenpass-key-distribution-by-digest.md) proposed sending a digest of the key in its place; it was never adopted. Upstream deprecated Rosenpass in netbirdio/netbird#8372 (merged 2026-10-27).

Upstream merged netbirdio/netbird#7098 on 2026-12-07 (commit `1cbd780bb`). It derives the WireGuard pre-shared key for each peer pair from a hybrid X25519 + ML-KEM-1024 exchange, combined with HKDF-SHA256 and bound to the transcript and both peer identities. The first exchange rides the Signal offer and answer (about 1.6 KB each way); after that the key rotates inside the tunnel on WireGuard rekeys. It is off by default: client flags `--enable-pq-mlkem` and `--pq-mlkem-strict` (environment `NB_ENABLE_PQ_MLKEM`, `NB_PQ_MLKEM_STRICT`), and a management account setting that sets a floor (off, permissive or strict); each client runs the stricter of the floor and its own setting. Permissive mode forms the tunnel classically and upgrades when the key is ready, with no error if it never is. Strict mode blocks peer traffic until the derived key is in place. Enabling it turns Rosenpass off. It uses Go's standard library (`crypto/mlkem`, `crypto/ecdh`, `crypto/hkdf`). It is in canary pre-releases only (`v0.85.0-canary.pr-7098.*`); the latest stable release is v0.84.1.

goat's NetBird is behind. The version of record is v0.71.4 (`ops/upstream/deps/netbird.yaml`, the source of the patched `netbird-mgmt` image); the stock management image is 0.68.3 and the stock relay 0.82.0. goat-client embeds the fork branch `goat/extra-root-ca` of USAREUR-AF/netbird, and fork pull requests #4 to #9 add signing of the network map. The fork's main does not carry #7098. The ~1.6 KB offer is small, but that is a calculation, not a measurement on goat's federated signal server at fleet scale, and the Rosenpass failure was found in production, not in a test.

## Decision

1. **Upgrade first, without post-quantum.** The fork syncs to the latest stable NetBird release (v0.84.1 today), carrying every departure in the watch doc's "Departures goat carries today" table, the network-map signing of fork #4 to #9 and `goat/extra-root-ca` among them. The management build (`NETBIRD_REF`), the stock management, signal and relay images, the host agents (`netbird_version`) and goat-client's embedded client move together, in one pull request, under [ADR 1262](1262-one-upgrade-process-for-load-bearing-upstream-dependencies.md). It ships only after the load test of decision 2, goat's existing NetBird tests and the acceptance suite pass on it. When the first stable release carrying #7098 is tagged, the fork syncs again to that tag. A canary build is used only inside the load test, never on a goatnet.

2. **A 50-peer load test comes before any post-quantum claim.** The test environment runs a goat management, signal and relay stack under test and about 50 NetBird peers on a dedicated EC2 host set (owner and retire-after tags, least privilege, retired when this work ends), isolated from the relay capacity goatbuilder 1.0 uses. It scripts churn (peers up and down, roaming, restarts) and records Signal message size and rate, management and signal CPU and memory, time to first handshake, rekey success and packet loss. Its first run is the pinned version with Rosenpass on at 50 peers; it must show the Signal saturation. If it does not, the test scales up or the cause is found before any other run counts. Every run is recorded under `docs/measurements/`.

3. **ML-KEM replaces Rosenpass as the mesh's post-quantum mechanism.** Two per-goatnet settings, `pq_mlkem_enabled` and `pq_mlkem_strict`, are added the way `rosenpass_enabled` is today: every enrollment surface reads them (group_vars, join bundles, onboard-runner), the management account floor is set from them, and the goat status line shows the mode. `goat admin pqc` and `goat client pqc` drive ML-KEM. `rosenpass_enabled` stays `false` and is removed once no surface reads it. The ML-KEM runs of the load test use the canary, then the first stable release with #7098, in permissive and strict mode, with mixed client versions, and measure the same things as the Rosenpass run.

4. **A goatnet that claims post-quantum protection runs strict.** Permissive mode falls back to X25519 without an error, so it proves nothing about any tunnel. Permissive is a transition state only (clients being upgraded, mixed versions), and a goatnet in it claims nothing. A claim needs the management floor at strict.

5. **The claim rests on a runtime probe, per peer.** A probe proves for each peer pair that the derived pre-shared key is in place, and fails when it is not. It extends `check-rosenpass-pq-actually-negotiated.sh` and the live-flag check of goatcore #1828. The goatdocs security page says a goatnet has post-quantum protection only when that goatnet has it on and the probe passes there.

6. **No FIPS claim.** In a `GOFIPS140` build ([ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md), component row 8 of its design doc) ML-KEM-1024 and HKDF-SHA256 come from Go's FIPS module, but X25519 is not FIPS-approved and neither are WireGuard's own primitives. The mesh hop stays under the [ADR 0607](0607-wireguard-fips-waiver.md) waiver and is never counted as validated encryption (ADR 1302 decisions 8 and 9).

7. **Rollback.** Post-quantum: lower the management floor first (strict to permissive to off), then the client setting, because each client runs the stricter of the two; a permissive tunnel already carries traffic classically. Upgrade: the client, relay and signal pins revert; management schema migrations are forward-only, so management rolls back by a database restore per `coordinated-upgrade.yml`.

8. **Rollout after goatbuilder 1.0 closes, up the ladder.** The first development goatnet first, then each goatnet in ladder order, each step with the probe of decision 5. No live goatnet changes before goatbuilder 1.0 closes, and none of this work blocks a goatbuilder 1.0 merge.

9. **ADR 1134 retires.** The digest scheme exists to shrink a 524 KB key; the ML-KEM offer is about 1.6 KB, so its departure leaves the fork at the sync of decision 1. Its D5 (the signal client must tell a delivered message from a silently dropped one, so the offer breaker reads truth) and D7 (do not enable `SIGNAL_SENDER_RATE_LIMIT` as a mitigation) do not depend on Rosenpass and stand, carried into this ADR as written there.

## Alternatives considered

**Re-enable Rosenpass with ADR 1134's digest.** It cuts the per-offer cost to a digest, but every peer pair still fetches a 524 KB key once, the code is a fork departure with no upstream pull request, and upstream has deprecated Rosenpass. Rejected: it keeps goat on a path upstream is leaving.

**Turn on ML-KEM at v0.71.4 by backporting #7098 into the fork.** Fewer moving parts at once, but #7098 touches the client engine, signalling, the Signal protobuf and management, on a base thirteen releases older than the one it was written against, and the result would match no upstream release. Rejected: upgrade first, then take #7098 from a stable tag.

**Ship ML-KEM without a load test, since 1.6 KB is small.** The size is a calculation; rotation traffic, the controller-replies-with-its-own-offer step and behaviour under churn are not measured on goat's signal server. Rosenpass also looked acceptable on paper. Rejected.

**Run the load test on the existing cloud hosts.** No new spend, but it shares relay capacity with goatbuilder 1.0 work and 50 peers plus a stack under test would contend with it. Rejected for a dedicated host set that is retired when the effort ends.

**Permissive mode as the end state.** Nothing breaks when a peer lacks the key, but nothing shows a tunnel is protected either. Rejected for strict on any goatnet that claims protection.

## Consequences

**Positive.** Mesh tunnels gain a post-quantum pre-shared key from upstream code, with no fork departure for it. goat's NetBird moves from v0.71.4 to a current release, which also retires watch row 8's version gap. A reusable 50-peer load test exists for later NetBird upgrades. Two Rosenpass ADRs and one fork departure retire.

**Negative.** The upgrade spans thirteen upstream releases and every carried departure must be re-applied and re-tested. Strict mode blocks traffic between a strict peer and a peer that cannot derive the key, so every client on a strict goatnet must run a release with #7098 first. The load-test host set costs money until it is retired. The mesh still has no FIPS standing.

## Assessor view (SCA-R)

This adds post-quantum confidentiality to the mesh layer against recorded-traffic attacks (SC-8, SC-12, SC-13) and claims no FIPS validation: the mesh hop remains under the [ADR 0607](0607-wireguard-fips-waiver.md) waiver and ADR 1302 decision 9, and validated encryption of each hop comes from the TLS layer of ADR 1302. The upgrade follows the change-control path of [ADR 1262](1262-one-upgrade-process-for-load-bearing-upstream-dependencies.md) (CM-3, CM-4), with a recorded load test and acceptance run before change. The post-quantum claim on a goatnet is backed by a per-peer runtime probe (CA-7) and strict mode fails closed (SC-24). Residual risk: a defect in the hybrid combiner or its transcript binding; the X25519 half keeps classical strength if ML-KEM is broken, and the ML-KEM half keeps post-quantum strength if X25519 is.

## Trigger conditions for revisit

- The load test shows Signal saturation, handshake delay or rekey failure with ML-KEM on at 50 peers.
- Upstream removes or changes the ML-KEM exchange, its flags or the management floor.
- WireGuard or X25519 gains FIPS approval, or a FIPS-validated mesh option exists (watch row 7).
- A goatnet needs peers that cannot run a NetBird release with #7098 while it claims post-quantum protection.
