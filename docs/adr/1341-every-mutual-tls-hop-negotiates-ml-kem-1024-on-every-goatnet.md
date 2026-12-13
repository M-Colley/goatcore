# ADR 1341 — Every mutual-TLS hop negotiates ML-KEM-1024 on every goatnet: SecP384r1MLKEM1024 where the stack has it

| Field | Value |
|---|---|
| Status | Accepted (2026-12-12), in the pull request that changes the first hop. Built for SPIRE: `ops/spire-fips/tls-groups.patch` sets SecP384r1MLKEM1024, P-384 and P-256 on the server's two listeners and on the agent's connections, checked by `ops/spire-fips/tests/probe.sh`; the images are not deployed. Designed: every other hop. [`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) §7 holds each hop's key exchange today, its target and its state |
| Date | 2026-12-12 |
| Repo scope | goat core: `ops/spire-fips/`, and for the hops that follow `ops/zenoh/pqc-image/`, `crates/panoscope-core/src/tls.rs`, `ops/ory-fips/`, `ops/door-admit/`, `ops/netbird/`, `ops/ansible/roles/` (Traefik, Postgres, every role that starts a TLS service); design [`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) |
| Supersedes | — |
| Superseded by | — |
| Amends | [ADR 1305](1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md) (decision 1's group and decision 2's per-goatnet setting; see Decision) |
| Related | [ADR 1325](1325-database-tls-negotiates-secp256r1mlkem768-from-openssl-3-5-starting-with-replication.md) (the database group list, which moves in a later record), [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) (every hop on a validated module), [ADR 1303](1303-the-mesh-takes-netbirds-hybrid-ml-kem-key-after-an-upgrade-and-a-50-peer-load-test.md) (post-quantum key for the WireGuard mesh) |

## TL;DR (for a layperson)

Connections between goat services agree a fresh key each time they start, using a method a future quantum computer cannot break. That method comes in strengths. goat used the middle strength by default and planned the highest strength as a setting for goatnets that are required to have it. This record makes the highest strength the rule for every goatnet, with no setting, so that every goatnet meets the strictest published requirement and there is one configuration to build, test and review.

## Context

[ADR 1305](1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md) decision 1 puts every mutual-TLS hop that claims FIPS on SecP256r1MLKEM768: ECDH on P-256 combined with ML-KEM-768. Its decision 2 reserves ML-KEM-1024 for goatnets under CNSA 2.0, as a per-goatnet setting that is designed and not built.

CNSA 2.0 names ML-KEM-1024 as its key-establishment algorithm, and P-384 as its classical curve. A goatnet built to decision 1 would have to change every hop's group before it could carry data under that suite.

What each stack provides for ML-KEM-1024:

| Stack | Group |
|---|---|
| Go 1.26 `crypto/tls` on the Go Cryptographic Module v1.0.0 (certificate 5247), `fips140=only` | SecP384r1MLKEM1024 negotiates ([`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) §7.3) |
| rustls on the AWS-LC 3 Cryptographic Module (certificates 5298, 5314) | pure ML-KEM-1024; no P-384 hybrid |
| OpenSSL 3.5 default provider (databases, [ADR 1325](1325-database-tls-negotiates-secp256r1mlkem768-from-openssl-3-5-starting-with-replication.md)) | SecP384r1MLKEM1024 |
| OpenSSL FIPS Provider 3.1.2 (certificate 4985) | no ML-KEM |

In Go 1.26 the group list chooses which groups an end offers or accepts, not their order: Go places X25519MLKEM768 and SecP256r1MLKEM768 ahead of SecP384r1MLKEM1024 whenever they are in the list. A Go end therefore lands on SecP384r1MLKEM1024 only when its list leaves both ML-KEM-768 hybrids out.

The larger group costs bytes in the handshake, once per connection. An ML-KEM-1024 key share is 1,568 bytes against 1,184 for ML-KEM-768, the reply is 1,568 against 1,088, and a P-384 share is 97 bytes against 65 for P-256.

## Decision

1. **A mutual-TLS hop that claims FIPS negotiates ML-KEM-1024, computed entirely inside its validated module, on every goatnet.** The group is SecP384r1MLKEM1024 where the stack provides it (Go, OpenSSL 3.5) and pure ML-KEM-1024 where only that is provided (rustls). This replaces SecP256r1MLKEM768 in ADR 1305 decision 1; that decision's hops and its exclusion of X25519MLKEM768 and X25519 stand.
2. **There is no per-goatnet setting.** ADR 1305 decision 2's setting is withdrawn. Every goatnet runs the same group list from the same build.
3. **A hop's list leaves SecP256r1MLKEM768 out once both of its ends have ML-KEM-1024.** Rollout per hop keeps ADR 1305 decision 5's three steps with the new group: the server accepts the ML-KEM-1024 group beside its current groups; every client offers it and no ML-KEM-768 hybrid; the server drops the other groups. A hop that already negotiates SecP256r1MLKEM768 moves by the same three steps.
4. **Each hop's probe asserts the ML-KEM-1024 group at runtime** (ADR 1305 decision 7): a handshake from a client in FIPS mode reports SecP384r1MLKEM1024 or ML-KEM-1024, and at the end state a client offering only SecP256r1MLKEM768, X25519MLKEM768 or classical groups is refused.
5. **SPIRE is the first hop.** `ops/spire-fips/tls-groups.patch` sets SecP384r1MLKEM1024, P-384 and P-256 on the server's agent API, on its federation bundle endpoint and on every agent connection to the server. No goatnet runs the images built with the earlier list, so SPIRE takes the new list in one step. P-384 and P-256 stay in the list while a goatnet moves from the upstream images, and leave it at the end state.
6. **The database group list moves to SecP384r1MLKEM1024, P-384, P-256 in a later record** that amends [ADR 1325](1325-database-tls-negotiates-secp256r1mlkem768-from-openssl-3-5-starting-with-replication.md). Designed. Until then the database hops keep ADR 1325's list.
7. **ADR 1305 decisions 3, 4 and 6 are unchanged.** The browser to front door hop keeps X25519MLKEM768; a hop whose validated module has no ML-KEM stays on classical ECDH inside the module and is listed as validated, not post-quantum; certificates stay ECDSA P-256 or P-384 until ML-DSA is available at both ends.

## Alternatives considered

- **Keep SecP256r1MLKEM768 as the default and build the per-goatnet setting.** Smaller handshakes for goatnets with no CNSA 2.0 requirement. Rejected: two group lists double the builds, probes and review, and a goatnet that later comes under the requirement changes every hop at once.
- **Accept both hybrids on every hop.** A client that offers both ends on SecP256r1MLKEM768 against a Go server, because Go orders the groups itself, so the hop would not reach ML-KEM-1024 while both are listed.
- **Pure ML-KEM-1024 on every stack.** One group name everywhere. Rejected where a hybrid is available: a flaw found in ML-KEM or its implementation would then expose the hop.

## Consequences

**Positive.** Every validated mutual-TLS hop meets the strictest published key-establishment requirement on every goatnet. One group list per stack is built, probed and reviewed.

**Negative.** Each handshake carries about 900 more bytes than with SecP256r1MLKEM768. The hops built for SecP256r1MLKEM768 (the data fabric, sign-in, door-admit, goat-id-console, NetBird management) each owe a change of group and a new probe record. Rust hops run ML-KEM-1024 without a classical part until rustls provides a P-384 hybrid. A client that offers only SecP256r1MLKEM768 loses its connection at the end state of each hop.

## Assessor view (SCA-R)

SC-8 and SC-13: mutual-TLS hops use FIPS 140-3 validated modules in approved mode, with key establishment by ML-KEM-1024 (FIPS 203), combined with ECDH P-384 (SP 800-56A) where the stack provides the hybrid, all inside the module. SC-12 is unchanged from ADR 1305. Hops whose module has no ML-KEM are listed per hop in the design doc as validated with classical key establishment.

## Trigger conditions for revisit

- rustls provides SecP384r1MLKEM1024 on a validated module: the Rust hops move from pure ML-KEM-1024 to the hybrid.
- A certified OpenSSL FIPS provider with ML-KEM becomes available: the ADR 1305 decision 4 hops move to SecP384r1MLKEM1024.
- A measured link cannot carry the larger handshake.
- NIST or CNSA guidance changes the required parameter set.
