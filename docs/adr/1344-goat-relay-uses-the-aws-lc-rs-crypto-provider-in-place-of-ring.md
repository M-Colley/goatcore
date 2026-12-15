# ADR 1344 — goat-relay uses the aws-lc-rs crypto provider in place of ring

| Field | Value |
|---|---|
| Status | Proposed — built in `goat-relay/`; not deployed |
| Date | 2026-12-15 |
| Repo scope | goat core (`goat-relay/`) |
| Supersedes | — |
| Superseded by | — |
| Amends | [ADR 0709](0709-block-33-relay-rewrite-architecture.md) D8, its "Crypto provider" subsection |
| Related | [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md), [ADR 1341](1341-every-mutual-tls-hop-negotiates-ml-kem-1024-on-every-goatnet.md), [`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) |

## TL;DR (for a layperson)

The relay encrypts its connections with a library called rustls, which
needs a separate package for the cryptography itself. The relay used one
called `ring`. rustls has marked `ring` as outdated because it cannot do
post-quantum key exchange, and the relay's build treats that warning as an
error, so the relay no longer builds with current rustls. The relay now
uses `aws-lc-rs`, the package rustls recommends and the one goat's other
Rust programs already use. Its connections can now use a post-quantum key
exchange with clients that offer one.

## Context

ADR 0709 D8 chose `ring` as the rustls crypto provider for `goat-relay` to
keep the image build free of a C toolchain, and deferred `aws-lc-rs` until
one of its listed triggers fired. The relay's client-token check
(`goat-relay/src/auth.rs`, HMAC-SHA256 with a SHA-256 key derivation) uses
`ring` directly, so the relay links one crypto library.

rustls 0.23.48 marks `rustls::crypto::ring::default_provider` deprecated,
with the note "no support for post-quantum algorithms". `goat-relay` builds
with warnings denied, so the seven calls to it in `src/main.rs`,
`src/listener/ws.rs` and `src/listener/quic.rs` stop the build.

`aws-lc-rs` and its C library `aws-lc-sys` are already compiled into
`goat-relay`: rustls in the root `Cargo.lock` depends on `aws-lc-rs`, and
[`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md)
lists the relay as "rustls on `aws-lc-rs` 1.18.1 without `fips`
(`aws-lc-sys`), and `ring`". The `rust:1.92-bookworm` builder in
`ops/goat-relay/Dockerfile` carries the C toolchain. The build-chain cost
D8 avoided is therefore already paid.

## Decision

1. **rustls, tokio-rustls and quinn use the `aws-lc-rs` provider.** Every
   relay TLS configuration takes `rustls::crypto::aws_lc_rs::default_provider()`.
   The features are `aws-lc-rs` on rustls, `aws_lc_rs` on tokio-rustls and
   `rustls-aws-lc-rs` on quinn.
2. **The client-token check uses `aws-lc-rs` too.** `auth.rs` takes
   `digest` and `hmac` from `aws_lc_rs`; their API matches `ring`'s. `ring`
   is no longer a direct dependency of `goat-relay`, so the relay keeps
   D8's one crypto library. `ops/relay-auth-probe`, which signs
   test tokens the same way and connects to the relay as a client, uses
   `aws-lc-rs` for both as well.
3. **The key-exchange groups are the provider's defaults.** With rustls
   0.23.48 these are X25519MLKEM768, secp384r1, X25519 and secp256r1. The
   rustls server takes the first group in the client's order that it also
   supports, so a client negotiates X25519MLKEM768 when it lists that group
   ahead of its classical ones; a client that lists X25519 first, or offers
   only classical groups, negotiates a classical group. The relay sets no
   group list of its own.
4. **The relay is not built on the FIPS module.** The `fips` feature
   (`aws-lc-fips-sys`) is not enabled. Moving the relay's TLS onto
   the validated module is a separate decision under ADR 1302 and ADR 1341.

## Alternatives considered

**Keep `ring` and allow the deprecation.** An `#[allow(deprecated)]` at the
seven calls restores the build without any other change. It was rejected
because rustls deprecated the `ring` provider for its lack of post-quantum
key exchange. Keeping it leaves the relay classical-only, on a provider
rustls is retiring, while saving no build cost.

**Hold rustls at 0.23.46 in the root workspace.** This keeps every later
rustls fix out of `goat-relay` and `goat-relay-protocol`, and it only
postpones the same change.

## Consequences

**Positive.** The relay's TLS offers X25519MLKEM768. `goat-relay` uses the
same provider as `panoscope-core`, the federation republisher and the Zenoh
ingress gateway. A later move to the FIPS module is a feature change on the
same crate (`aws-lc-rs` with `fips`), not a provider swap.

**Negative.** The relay's data path now runs on AWS-LC's AEAD and key
exchange in place of `ring`'s. Block 33C's throughput measurements were
taken with `ring`, and throughput with `aws-lc-rs` is unmeasured. The
ClientHello and ServerHello of a post-quantum handshake are larger (about
1.2 KB more each way for X25519MLKEM768).

## Assessor view (SCA-R)

This changes the cryptographic implementation of the relay's TLS, the
connection between a peer and the relay (SC-8, SC-13). The payloads the
relay forwards stay end-to-end WireGuard-encrypted between the two peers;
the relay's TLS carries them and does not run inside that tunnel. The
algorithm set gains a post-quantum hybrid group and keeps the classical
groups. The relay's TLS is on a module that is not FIPS-validated, before
and after this change, so its row in `validated-encryption-every-hop.md`
stays "no". Under ADR 1302 decision 9, WireGuard is not counted as the
validated encryption of this hop.

## Trigger conditions for revisit

- The relay's TLS is declared in scope for FIPS: enable the
  `aws-lc-rs` `fips` feature and set the group list ADR 1341 names.
- A relay throughput measurement with `aws-lc-rs` falls below the Block 33
  acceptance bar.
- rustls removes a provider or changes its default group list in a way
  that refuses NetBird clients.
