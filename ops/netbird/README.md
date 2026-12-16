# Netbird build artifacts (multi-master HA + AutoPeerName + offline service-user token)

Patched build of the Netbird management server, from upstream v0.85.0. Three
**management-server** deltas vs upstream, applied in this order by the
[`Dockerfile`](Dockerfile):

1. **`patches/skip-migrations.patch`** — gates schema changes via the
   `NETBIRD_SKIP_MIGRATIONS` env var. Required for multi-master Spock
   replication, where uncoordinated AutoMigrate across sites breaks logical
   replication. It gates the main store's AutoMigrate (`store.NewSqlStore`),
   the Postgres activity store's migration, and, since v0.83.2, the access log
   store's AutoMigrate (`accesslogs/manager.OpenConn`), which moved out of the
   main store's model list but still runs against the main Postgres database
   unless `NB_ACCESS_LOG_POSTGRES_DSN` points elsewhere. SQLite stores are per
   node and always migrate. Context: ADR 0301 and
   [`docs/design/upstream-upgrade-process.md`](../../docs/design/upstream-upgrade-process.md).

2. **`patches/auto-peer-name.patch`** — adds an optional `AutoPeerName` field on
   `SetupKey` so an operator-assigned label is combined with the device-reported
   hostname at registration time: `Name = "<auto_peer_name>-<hostname>"`. Both
   halves of the identity are preserved so operators can match the mint-intent
   label back to the physical device. Origin: merged PR #1 on
   [USAREUR-AF/netbird](https://github.com/USAREUR-AF/netbird/tree/feat/setupkey-auto-peer-name) at commit
   `cb223726` (combined diff of `970d9506a..0e976e85e` scoped to
   `management/` + `shared/management/`, excluding `*_test.go`). Used by
   `goat admin` and the operator-onboard pipeline.

3. **`patches/service-user-token-bootstrap.patch`** — adds `netbird-mgmt
   service-user` with `bootstrap-user`, `bootstrap-token-install` and
   `bootstrap-token-revoke` (ADR 1274): the bootstrap admin service user and its
   token are made directly against the store, with no dashboard and no OIDC
   login, and the token is switched on only with the caller's stored, read-back
   copy. Its `--datadir` flag binds upstream's admin-command variable
   (`adminDatadir`).

**`fips` target only.** `patches/fips-listener-tls.patch` changes the TLS
listener management serves from `HttpConfig.CertFile` and `CertKey` (the HTTP
and gRPC listener and the legacy gRPC port 33073): key exchange
SecP256r1MLKEM768, P-256, P-384 (ADR 1305 decision 1); the certificate and key
are read again when either file's modification time or size changes, keeping
the last good pair (a replacement that keeps both needs a restart); with
`GOAT_TLS_CLIENT_CA_FILE` and `GOAT_TLS_CLIENT_SPIFFE_IDS` (comma-separated)
both set, TLS 1.3 only and a client certificate that chains to the bundle and
carries one listed SPIFFE ID as its only URI SAN; one without the other refuses
start, and so do both when management serves no listener from `CertFile` and
`CertKey` (no certificate, Let's Encrypt or an injected config). Unset, no client certificate is asked for. The fleet image
(`runtime`) does not carry it.

**Not carried since v0.85.0:**

- `peer-id-bound-relay-tokens.patch` (ADR 1021) — dropped. It was off on every
  goatnet, and upstream #8493 (released in v0.84.0) is the upstream form of peer-bound
  relay tokens. `Relay.PeerBoundTokens` in `management.json` is now an unknown
  key that management ignores. The relay-side fuse
  (`ops/ci/check-relay-peer-bound-tokens-gate.sh`) stays: `goat_relay_require_peer_bound`
  must stay false, because this management mints no peer-bound tokens.
- `setupkey-user-id-stamp.patch` (F-237) — dropped. No caller ever set
  `user_id` on a setup key: NetBird validates `peer.UserID` against its own
  `users` table, so the stamp cannot carry an external identity, and person to
  peer attribution is done by name and registry
  ([`docs/design/peer-identity-resolution.md`](../../docs/design/peer-identity-resolution.md)
  Option B). The `setup_keys.user_id` column it added stays on databases that ran
  it; a database created at v0.85.0 does not have it.

**Client patches.** [`client-patches/`](client-patches/) holds the two ADR 1081
Layer 1 client changes (signal backoff jitter, offer circuit breaker), written
against the v0.71.4 client source. No build in this repository applies them: the
management build never compiled client code, so they left it at v0.85.0. They are
the source for a client build (the goat-client fork branch) and are rebased when
that build moves.

## Three-pronged approach

1. **Local patches** (this directory) — applied during `docker build` against
   the pinned upstream commit. **Immediate value; in use until each patch is
   merged upstream or rendered redundant.**
2. **Upstream PRs**:
   - skip-migrations: drafted at `docs/upstream-prs/netbird-skip-migrations.md`.
   - auto-peer-name: currently fork-internal only; pending upstream submission.
3. **Custom entrypoint** (`entrypoint.sh`) — wraps the patched binary with
   marker-file orchestration. Lets Ansible playbooks designate which site is
   the migrator on any given upgrade. **Useful regardless of where the env-var
   support comes from (local patch or upstream merge).**

## Files

- [`Dockerfile`](Dockerfile) — multi-stage build: fetches upstream Netbird at
  the pinned `NETBIRD_REF`, applies the three patches in sequence, builds the
  binary, copies it into a minimal runtime image with our entrypoint. The final
  stage is the fleet image (`netbird-mgmt.yml`). The `fips` target builds the
  same tree with `GOFIPS140=v1.0.0-c2097c7c` (the Go Cryptographic Module, CMVP
  certificate 5247), runs with
  `GODEBUG=fips140=on`, and is published as `netbird-mgmt-fips` by
  `netbird-mgmt-fips-image.yml`
  ([`validated-encryption-every-hop.md`](../../docs/design/validated-encryption-every-hop.md) row 8).
- [`tests/fips-probe.sh`](tests/fips-probe.sh) — the `fips` image's probe: the
  module in the process, the TLS listener's accepted and refused handshakes,
  the key-exchange group a FIPS client ends on, and the client-certificate
  rule of `fips-listener-tls.patch`.
- [`tests/traefik-mtls-probe.sh`](tests/traefik-mtls-probe.sh) — NetBird peers
  through Traefik's SPIFFE `serversTransport` to the `fips` image with the
  client-certificate rule on, with SPIRE SVIDs (row 7). Run it with `bash`.
- [`patches/skip-migrations.patch`](patches/skip-migrations.patch) — unified
  diff against upstream. Defaults preserve upstream behavior (env var unset =
  AutoMigrate runs).
- [`patches/auto-peer-name.patch`](patches/auto-peer-name.patch) — unified diff
  against upstream. Empty `AutoPeerName` preserves upstream behavior
  (`Name = peer.Meta.Hostname`); non-empty triggers the combined naming.
- [`patches/service-user-token-bootstrap.patch`](patches/service-user-token-bootstrap.patch)
  — unified diff against upstream; adds the `service-user` command tree.
- [`client-patches/client-signal-backoff-jitter.patch`](client-patches/client-signal-backoff-jitter.patch)
  and [`client-patches/client-offer-circuit-breaker.patch`](client-patches/client-offer-circuit-breaker.patch)
  — client-scoped (agent build), against the v0.71.4 client source; not applied
  by any build here.
- [`entrypoint.sh`](entrypoint.sh) — wrapper that sets `NETBIRD_SKIP_MIGRATIONS`
  based on a marker file or `NETBIRD_RUN_MIGRATIONS` env var.

## Build

```bash
# Single-arch (host arch). NETBIRD_REF can be a tag, a branch, or a commit SHA.
# The Dockerfile default tracks the SHA the current patches are rebased against.
docker build -t goat/netbird-mgmt:patched \
    --build-arg NETBIRD_REF=1cbd780bbed539a0e8bd2f62b201110f9f81ba8c .

# Multi-arch (push to registry)
docker buildx build --platform linux/amd64,linux/arm64 \
    -t ghcr.io/usareur-af/netbird-mgmt:patched-6d4814d \
    --build-arg NETBIRD_REF=1cbd780bbed539a0e8bd2f62b201110f9f81ba8c --push .
```

## Coordinated upgrade procedure (uses the entrypoint)

The Ansible playbook [`ops/ansible/coordinated-upgrade.yml`](../ansible/coordinated-upgrade.yml)
executes:

1. Stop management servers on **all** sites.
2. Pull the new image on **all** sites.
3. `touch /opt/netbird/migrations.allow` on the **designated migrator** node only.
4. Start the migrator node — entrypoint sees marker → AutoMigrate runs → schema
   updated locally.
5. Verify Spock replication health on the migrator
   (`spock.sub_show_status()`; no recent `CONFLICT:` lines in the Postgres log).
6. `rm /opt/netbird/migrations.allow` on the migrator node.
7. Migrate and start the remaining sites, **one at a time**: on each, touch the
   marker, start management (entrypoint sees marker → AutoMigrate migrates that
   site's own database), wait until it accepts connections, remove the marker,
   and wait until its Spock subscriptions replicate again before the next site
   starts. Spock replicates rows, not schema changes, so the coordinated
   upgrade migrates each site's database in turn before starting its services,
   so a schema change reaches every site and replication resumes. AutoMigrate
   is idempotent: a site whose schema is already current changes nothing.

Any start without the marker, outside this playbook, still exports
`NETBIRD_SKIP_MIGRATIONS=true`.

## When to drop the local patch

When the upstream PR
merges into a `netbirdio/netbird` release:

1. Switch the Dockerfile to use the published `netbirdio/management:<version>`
   image directly.
2. Delete `patches/skip-migrations.patch` and the patch-application step from
   the Dockerfile.
3. Keep `entrypoint.sh` — still useful for marker-file orchestration.

## Pinning policy

The pinned `NETBIRD_REF` in the Dockerfile must point at an upstream commit
**all** patches apply cleanly against. When bumping Netbird:

1. Verify every patch still applies cleanly (`git apply --check`) against the
   target ref. If not, rebase the offending patch in the user's fork and
   regenerate the patch file.
2. Decide repset membership for every table the new release adds
   (`spock_mesh_netbird_mgmt_tables` in `ops/ansible/roles/spock-mesh-peering/defaults/main.yml`,
   recorded in [ADR 1084](../../docs/adr/1084-block-64r-mgmt-repset-and-two-node-federation.md)).
3. Re-run any Phase 2 validation tests.
