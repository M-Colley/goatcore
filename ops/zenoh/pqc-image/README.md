# zenoh-pqc image — PQ hybrid TLS (X25519MLKEM768) zenoh router

Design + measurements: [`docs/design/zenoh-pqc-tls.md`](../../../docs/design/zenoh-pqc-tls.md).
Prototype status + rollout tracking: `docs/project/zenoh-pqc-tls-implementation.md`.

## What this is

The digest-pinned upstream `eclipse/zenoh:1.9.0` image with `/zenohd` rebuilt
from the same 1.9.0 source tag plus three patches:

- [`patches/zenohd-pqc-aws-lc-rs.patch`](patches/zenohd-pqc-aws-lc-rs.patch)
  (confined to the `zenohd` binary crate — no zenoh library crate is
  touched). Installs the rustls **aws-lc-rs** CryptoProvider as the process
  default before any link initializes, which makes every TLS/QUIC link offer
  and prefer the **X25519MLKEM768** hybrid post-quantum key-exchange group
  while still accepting classical groups from unmodified ring-provider peers.
  It also adds **SecP256r1MLKEM768** right after X25519MLKEM768
  ([ADR 1305](../../../docs/adr/1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md)
  decision 5 step 1), so a FIPS router or a goat client that offers it first
  negotiates it here. Group order on this image: X25519MLKEM768,
  SecP256r1MLKEM768, X25519, secp256r1, secp384r1.
- [`patches/zenohd-f253-accept-throttle.patch`](patches/zenohd-f253-accept-throttle.patch)
  (goat F-253). The stock TLS accept loop
  (`zenoh-link-tls/src/unicast.rs`) sleeps 100 ms on **any** `accept()` error,
  including per-connection handshake failures. Under an mTLS reconnect storm
  where peers abandon the handshake mid-flight, that serialized all admission
  to ~10 opens/s and stalled legitimate new sessions past the 10 s
  `open_timeout` (the router "seizes" — see the finding). This patch throttles
  only genuine listener-level (fd-exhaustion) errors and drops failed
  handshakes without delay. It touches the `zenoh-link-tls` **library** crate,
  so unlike the PQC seam it is a small local library patch, not a `main()`
  hook. Root-cause + repro: `docs/findings/F-253-*`
  and the rig at `ops/zenoh/wedge-repro/`.
- Upstream [eclipse-zenoh#2635](https://github.com/eclipse-zenoh/zenoh/pull/2635) (querier/session
  self-deadlock) ships in 1.10.0; its backport was dropped at the 1.10.2 bump.

## What this is NOT

- **Not a zenoh fork.** zenoh's link crates install ring with
  `.install_default().ok()` — first installer wins by upstream design. The
  patch exploits that seam from `main()`; rebasing it onto a future zenoh tag
  is re-applying one `main()` hunk.
- **Not a FIPS claim.** This image builds non-FIPS aws-lc-rs. The upstream
  certificate condition IS now met (CMVP #5298/#5314, June 2026, AWS-LC FIPS
  3.1.0 with ML-KEM in-boundary), and the variant built on the validated
  module now exists (below) — but even that carries "built on the validated
  module" language only; see the design doc §5 before repeating any
  compliance language.

## FIPS variant (`Dockerfile.fips` → `ghcr.io/usareur-af/zenoh-pqc-fips`)

Same `main()` seam, different provider: rustls `fips` → aws-lc-rs `fips` →
**aws-lc-fips-sys =0.13.11**, which vendors exactly the AWS-LC-FIPS-3.1.0
source that CMVP **#5298**/**#5314** validate with ML-KEM in-boundary.
**Never float that pin** — 0.13.12+ vendor 3.2.0/3.3.0/3.4.0, which are
still in the CMVP queue, and the exact version string on the certificate is
what the claim hangs on.

**Coupled pin:** `aws-lc-rs` must be held at `=1.17.1` alongside it.
1.17.3 raised its `aws-lc-fips-sys` floor to `^0.13.16`, which `=0.13.11` can
no longer satisfy — the image build dies at resolution (exit 101). 1.17.1
still floors at `^0.13.1`, so it accepts the validated 0.13.11 module. The
Dockerfile pins `aws-lc-rs` DOWN *before* the `aws-lc-fips-sys` precise pin;
bump the two only in lockstep, and only to a CMVP-validated `aws-lc-fips-sys`.

Differences vs the non-FIPS image, all forced by the module:

- **glibc runtime** (debian:bookworm-slim) — the FIPS build chain
  (cmake + Go + Perl, delocated shared objects) does not fit alpine/musl,
  so the upstream image cannot be reused as the runtime layer.
- **Matched-pair plugins** — rest + storage_manager + the rocksdb backend
  are built from the same tag/toolchain and BAKED into the image
  (`/libzenoh_plugin_*.so`, `/opt/zenoh/plugins-baked/`). Deploying this
  variant requires the role to skip the musl rocksdb bind-mount and point
  `backend_search_dirs` at the baked path.
- **Fail-closed startup** — the patched `main()` asserts
  `try_fips_mode()` before serving and logs
  `goat FIPS: AWS-LC FIPS module active`.
- **SecP256r1MLKEM768 first** ([ADR 1305](../../../docs/adr/1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md)
  decision 5 steps 1 and 2) — `main()` puts rustls's `SECP256R1MLKEM768`
  (ECDH P-256 + ML-KEM-768, both approved, `fips=true` in rustls 0.23.43 on
  aws-lc-fips-sys 0.13.11) ahead of the FIPS provider's defaults. Group
  order: SecP256r1MLKEM768, X25519MLKEM768, secp256r1, secp384r1. The
  listener still accepts every group it accepted before, because a TLS 1.3
  server takes the client's first group it supports; the router's outbound
  router-to-router client offers SecP256r1MLKEM768 first. Against a router
  without the change, that client connects on X25519MLKEM768 after one
  HelloRetryRequest.
- **Mixed-fleet nuance** — the FIPS provider excludes pure X25519, so
  ring clients land on P-256 with one extra HelloRetryRequest
  round trip (the non-FIPS image accepts X25519 directly).

[`fips-probe/`](fips-probe/) is the verification gate. Inside the image
build (loopback): the module enters FIPS mode; the router's provider offers
SecP256r1MLKEM768 first, `fips=true`; router to router negotiates it with no
HelloRetryRequest; X25519MLKEM768-first and classical ring clients still
connect. In the CI smoke ([`smoke-fips.sh`](smoke-fips.sh)) the router boots
with a listener that requires a client certificate and an outbound `connect`
that presents its own, the shape the `goat-zenoh` and `goat-zenoh-edge` roles
render. `--connect` dials the listener: an approved handshake (TLS 1.3,
TLS_AES_256_GCM_SHA384, P-256, client certificate) must be accepted; a
ChaCha20-only offer (TLS 1.3 and TLS 1.2), an X25519-only offer and a
handshake with no client certificate must be refused with an alert; a FIPS
client offering SecP256r1MLKEM768 first must negotiate it (and an
X25519MLKEM768-first client must still get X25519MLKEM768). `--serve` takes
the router's own outbound handshake through its `connect` endpoint, requires
the router's client certificate and must see SecP256r1MLKEM768 offered
first. Both print the shared probe format, one PASS or FAIL line per check.

The smoke then boots the router again with `GOAT_ZENOH_KX_PQ_ONLY=true`
(ADR 1305 decision 5 step 3; the roles set it from `goat_zenoh_kx_pq_only`
and `goat_zenoh_edge_kx_pq_only`, both off by default). The boot marker must
read "SecP256r1MLKEM768 only key exchange"; `--connect --pq-only` must see the
approved handshake made on SecP256r1MLKEM768 and a P-256-only and an
X25519MLKEM768-first FIPS client refused; `--serve --pq-only` must see the
outbound client offer SecP256r1MLKEM768 and no other group. A third start with
any other value of the variable must exit before it serves. A build that
cannot prove these does not publish.

## Bench harness

[`bench/`](bench/) is the M-081 driver: a zenoh-free rustls client that
drives full mTLS handshakes against a router's TLS listener with the
provider selectable per run (`pq` = aws-lc-rs with X25519MLKEM768
preferred, `classical` = ring), counting every
socket byte and reporting the negotiated group + latency percentiles.
Session resumption is disabled so every iteration is a full handshake.

## Maintenance cost (the fork ledger)

Per zenoh version bump: re-apply the patch to the new tag (expected clean;
`git apply` fails loudly if upstream moves `main()`), bump `ZENOH_TAG` +
`UPSTREAM_IMAGE` digest here, and let CI's smoke step prove plugin-ABI
compatibility (rest + storage_manager from the upstream layer + the
bind-mounted rocksdb backend `.so`). zenohd refuses to start on plugin
mismatch, so a toolchain drift fails the build, not the fleet.
