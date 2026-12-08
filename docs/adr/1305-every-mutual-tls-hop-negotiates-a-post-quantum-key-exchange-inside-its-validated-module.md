# ADR 1305 — Every mutual-TLS hop negotiates a post-quantum key exchange inside its validated module: SecP256r1MLKEM768 by default

| Field | Value |
|---|---|
| Status | Accepted (2026-12-08), in the first pull request that changes a hop's key exchange. Built for the data fabric, decision 5 steps 1 and 2: the FIPS router image offers SecP256r1MLKEM768 first and still accepts its other groups, the non-FIPS router image accepts it, and `crates/panoscope-core/src/tls.rs` offers it first; measured by fips-probe against the FIPS router. Built for the data fabric, step 3 behind a switch that is off by default (`GOAT_ZENOH_KX_PQ_ONLY` in the FIPS router image; `goat_zenoh_kx_pq_only` and `goat_zenoh_edge_kx_pq_only` in the roles), measured by `smoke-fips.sh`. Designed: every other hop, step 3 on them, and the switch on for a goatnet. [`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) §7 holds each hop's key exchange today, its target and its state |
| Date | 2026-12-07 |
| Repo scope | goat core: `ops/zenoh/pqc-image/`, `crates/panoscope-core/src/tls.rs`, `ops/ory-fips/`, `ops/simple-bn/`, `ops/ansible/roles/` (Traefik, Postgres, every role that starts a TLS service); design [`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) |
| Supersedes | — |
| Superseded by | — |
| Amends | [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) (adds a key-exchange rule to decision 1 and a negotiated-group check to decision 10's probe; nothing in 1302 is withdrawn), [ADR 1079](1079-zenoh-pqc-hybrid-tls.md) (on a FIPS router, SecP256r1MLKEM768 is offered before X25519MLKEM768) |
| Related | [ADR 1303](1303-the-mesh-takes-netbirds-hybrid-ml-kem-key-after-an-upgrade-and-a-50-peer-load-test.md) (post-quantum key for the WireGuard mesh), [ADR 1304](./1304-the-partner-ipsec-edge-runs-strongswan-on-the-openssl-fips-provider-3-1-2-and-fips-updates-is-not-validated.md) (partner IPsec edge module), [ADR 0407](0407-internal-x509-ca-for-service-tls.md) (site CA) |

## TL;DR (for a layperson)

goat's position: every layer of goat moves to post-quantum cryptography, and goat keeps pace with industry by adopting open-source post-quantum capabilities as they ship. For the connections where both ends prove who they are with certificates, this record sets the rule: the encryption runs in government-certified code (FIPS 140-3), and the key that protects the connection is agreed with a method that resists a future quantum computer, using only methods that certified code is approved to run. Data recorded today cannot then be decrypted later by a quantum computer. Where the certified code a connection uses cannot yet do post-quantum key agreement, the connection keeps its certified status and is listed as not yet post-quantum until a certified module that can do it is available.

## Context

[ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) puts every hop on TLS in a validated module. It does not say which key exchange a hop negotiates. A hybrid key exchange combines a classical method with ML-KEM (FIPS 203), so the session key stays secret if either holds.

The validated modules goat uses differ in what they provide:

| Module | CMVP certificate | ML-KEM | ML-DSA |
|---|---|---|---|
| Go Cryptographic Module v1.0.0 | 5247 | yes | no |
| Go Cryptographic Module v1.26.0 | 5581 | yes | yes |
| AWS-LC Cryptographic Module (static) | 4816 | no | no |
| AWS-LC 3 Cryptographic Module (data router FIPS image) | 5298 (dynamic), 5314 (static) | ML-KEM-512, 768, 1024 | no |
| AWS-LC 4 Cryptographic Module | 5595 (dynamic), 5596 (static) | yes | yes |
| OpenSSL FIPS Provider 3.1.2 (Pi base image; boundary host and partner edge, designed) | 4985 | no | no |

Both TLS stacks goat runs in FIPS mode accept X25519MLKEM768: Go 1.26 under `GODEBUG=fips140=only` negotiates it by default, and rustls's FIPS provider marks it `fips=true`, because the ML-KEM part is approved. X25519 is not an approved key-agreement curve, so one of its two parts is outside the approved set. SecP256r1MLKEM768 combines ECDH on P-256 (SP 800-56A) with ML-KEM-768, and both parts are approved.

## Decision

1. **A mutual-TLS hop that claims FIPS negotiates SecP256r1MLKEM768, computed entirely inside its validated module.** Both ends offer it first. The hop does not offer X25519MLKEM768 or X25519. This applies to the data routers (program to router, router to router, partner to edge router), Traefik to each backend, every database connection, and the boundary host's TLS endpoints.
2. **Where CNSA 2.0 applies, the hop uses ML-KEM-1024**: SecP384r1MLKEM1024 where the stack provides it (Go), pure ML-KEM-1024 where only that is provided (rustls). Which goatnets CNSA 2.0 applies to is a per-goatnet setting: designed, not built.
3. **X25519MLKEM768 is used only on a hop that makes no FIPS claim.** The browser to front door hop is one: the browser's end is not a validated module, so the hop is never counted as validated, and current browsers offer X25519MLKEM768 by default. Traefik keeps accepting it there.
4. **A hop whose validated module has no ML-KEM keeps its FIPS claim and negotiates ECDH on P-256 inside the module.** It is listed as "validated, not post-quantum" until a certified module with ML-KEM replaces it. It never takes ML-KEM from code outside the module while claiming FIPS. Today this covers every hop on the OpenSSL FIPS Provider 3.1.2: databases, the boundary host and the partner IPsec edge.
5. **No classical fallback between two goat components at the end state.** Rollout per hop runs in three steps, each a design-doc state change: the server accepts SecP256r1MLKEM768 beside its current groups; every client offers it first; the server drops the other groups.
6. **Certificates are ECDSA P-256 or P-384 now.** ML-DSA (FIPS 204) certificates replace them on internal mutual-TLS hops when three things hold for both ends of a hop: the validated module has ML-DSA in its approved list, the TLS stack signs and verifies ML-DSA certificates, and the issuer (SPIRE or the site CA) issues them. The browser hop keeps classical certificates while browsers do not accept ML-DSA ones.
7. **Each hop's probe asserts the negotiated group at runtime**, as a fourth part of [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) decision 10's probe: a handshake from a client in FIPS mode reports SecP256r1MLKEM768 (or the decision 4 group, with the reason), and at the end state a client offering only X25519MLKEM768 or classical groups is refused.

## Alternatives considered

- **X25519MLKEM768 everywhere.** One group for every hop, the one browsers and most libraries offer first, and accepted by both FIPS-mode stacks goat uses. Rejected for FIPS-claiming hops: one of its two parts is not an approved algorithm, so the claim rests on a reading of the hybrid allowance rather than on every part being approved.
- **ML-KEM from outside the module on hops whose module lacks it.** Gives databases and the partner edge post-quantum key exchange now. Rejected: the hop would no longer be validated end to end, which [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) requires.
- **Pure ML-KEM-768 with no classical part.** Simpler key schedule. Rejected as the default: a flaw found in ML-KEM or its implementation would then expose the hop, and hybrid groups are what TLS stacks and browsers ship today.

## Consequences

**Positive.** Every validated mutual-TLS hop gets post-quantum key exchange in which every part is an approved algorithm. The negotiated group is checked by a probe, not inferred from configuration.

**Negative.** Go programs must set their group list explicitly, because Go's default under `fips140=only` is X25519MLKEM768. Hops on the OpenSSL FIPS Provider 3.1.2 stay classical until a certified OpenSSL provider with ML-KEM is available. A client that offers only X25519MLKEM768 or classical groups loses its connection at the end state of each hop.

## Assessor view (SCA-R)

SC-8 and SC-13: mutual-TLS hops use FIPS 140-3 validated modules in approved mode, with key establishment by ECDH P-256 (SP 800-56A) combined with ML-KEM (FIPS 203), both approved and both inside the module. SC-12: certificates are ECDSA P-256/P-384 from SPIRE or the site CA; ML-DSA follows the conditions in decision 6. Hops whose module has no ML-KEM are listed per hop in the design doc as validated with classical key establishment. The browser hop is not counted as validated and negotiates a hybrid with X25519.

## Trigger conditions for revisit

- A certified OpenSSL FIPS provider with ML-KEM becomes available (OpenSSL 3.5's provider is in CMVP review): the decision 4 hops move to SecP256r1MLKEM768.
- NIST guidance changes the approved status of hybrid key establishment with X25519.
- The TLS stack on both ends of a hop supports ML-DSA certificates and its validated module approves ML-DSA.
- A goatnet comes under CNSA 2.0.
