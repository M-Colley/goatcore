# ADR 1325 — Database TLS negotiates the hybrid SecP256r1MLKEM768 from OpenSSL 3.5 now, starting with replication between machines, before a validated module with ML-KEM covers Postgres

| Field | Value |
|---|---|
| Status | Accepted (2026-12-10). Built: the client end, behind `postgres_tls` (off by default): with the switch on or required, `tasks/postgres-a-tls.yml` puts `ops/ansible/files/postgres-a-openssl-pq-groups.cnf` in postgres-a's `/svid` and the image's entrypoint makes it the server's `OPENSSL_CONF`, so libpq in its subscriptions and streaming replication offers SecP256r1MLKEM768 first; measured by `ops/postgres/tls-groups/probe.sh` in `postgres-tls-groups.yml`. Designed: the server end, which needs Postgres 18's `ssl_groups` (decision 4); replication connection strings with `sslmode=verify-full` ([`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) §6.3) |
| Date | 2026-12-10 |
| Repo scope | goat core: `ops/ansible/files/postgres-a-openssl-pq-groups.cnf`, `ops/ansible/tasks/postgres-a-tls.yml`, `ops/postgres/spock/build/goat-pg-local-ident` (the image's entrypoint), `ops/postgres/tls-groups/`; design [`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) |
| Supersedes | — |
| Superseded by | — |
| Amends | [ADR 1305](1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md) (decision 4 no longer covers database hops: they take ML-KEM from OpenSSL 3.5 now rather than staying on P-256 until a validated module has ML-KEM; its rejected alternative "ML-KEM from outside the module" is taken for databases), [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) (decision 3's "on a validated OpenSSL FIPS provider": Postgres's TLS runs on OpenSSL 3.5 with its approved algorithms until a validated module with ML-KEM covers Postgres, decision 5 here), [ADR 1323](1323-hops-on-one-machine-are-kernel-isolated-and-check-the-callers-identity.md) (decision 1, the key exchange of a hop that leaves the machine, and decision 3, replication between machines: ECDH P-256 inside the validated OpenSSL module gives way to SecP256r1MLKEM768 from OpenSSL 3.5, decisions 2 and 3 here; same-machine database connections stay without TLS) |
| Related | [ADR 1303](1303-the-mesh-takes-netbirds-hybrid-ml-kem-key-after-an-upgrade-and-a-50-peer-load-test.md) (ML-KEM on the mesh, the outer layer of hop 9) |

## TL;DR (for a layperson)

When two goat databases copy data to each other across machines, that traffic is wrapped twice: once by the private network between the machines, and once by the database's own encryption. This record makes the database's own encryption resist a future quantum computer now, using the same method the rest of goat's service-to-service connections use, instead of waiting for government-certified code that can do it. The method combines a long-approved classical exchange with a new post-quantum one, so it is never weaker than the classical exchange alone. When certified code with the post-quantum part covers the database, goat swaps the library; nothing else changes.

## Context

Hop 9 on the security page map is database replication between machines: Spock logical replication between sites, and streaming replication from a primary to its standby. ADR 1302 decision 3 and ADR 1323 decision 3 put it on mutual TLS with `sslmode=verify-full` and SPIFFE client certificates, on a validated OpenSSL FIPS provider, inside the mesh's WireGuard; a host switches postgres-a's TLS on with `postgres_tls` (off by default). ADR 1305 decision 4 left every hop on the OpenSSL FIPS Provider 3.1.2 (CMVP 4985) on ECDH P-256, because that module has no ML-KEM, until a certified OpenSSL provider with ML-KEM is available. OpenSSL 3.5's FIPS provider, which has ML-KEM, is in CMVP review.

Two facts about the Postgres image, measured:

- `postgres-spock` (pgEdge Postgres 16.15 on Rocky Linux 9.8) links the system `libssl.so.3`, OpenSSL 3.5.5, whose default provider has ML-KEM and the hybrid TLS groups. Its libpq (`/usr/pgsql-16/lib/libpq.so.5.16`, which the walreceiver and Spock load through their run path) offers the image's crypto policy: X25519 first, then P-256, X448, P-521, P-384 and the FFDHE groups, no hybrid. pgEdge's Postgres 18.7 image links OpenSSL 3.5.9.
- Postgres 16 sets its server's key-exchange groups from `ssl_ecdh_curve`, one classical curve name, after OpenSSL's configuration is read; given `SecP256r1MLKEM768` it refuses to start (`ECDH: unrecognized curve name`). Postgres 18 replaces it with `ssl_groups`, a list passed to OpenSSL, which takes hybrid names. libpq has no group setting in any version; it takes OpenSSL's configuration.

## Decision

1. **Hop 9 has two layers, each standing on its own.** The outer layer is the mesh: WireGuard, with NetBird's ML-KEM pre-shared key once ADR 1303's rollout reaches the goatnet. The inner layer is Postgres's own TLS: mutual, `sslmode=verify-full`, SPIFFE certificates from the site's SPIRE (ADR 1302 decisions 3 and 4), with a hybrid post-quantum key exchange. The inner layer's post-quantum protection does not depend on the outer one: a recorded replication stream stays confidential against a quantum computer whether or not the mesh ran ML-KEM when it was recorded.

2. **The inner layer negotiates SecP256r1MLKEM768, from an OpenSSL 3.5 or later library with ML-KEM.** Both ends offer it first, then P-256 and P-384. It is the group goat's service-to-service mutual TLS and the data routers use (ADR 1305 decision 1). X25519MLKEM768 is not offered: one of its two parts is not an approved key exchange, and both ends of a goat database hop are goat's own image, so no peer needs it. The list is one file, `ops/ansible/files/postgres-a-openssl-pq-groups.cnf`: the image's crypto policy with only the groups changed. With `postgres_tls` on or required, the play copies it into postgres-a's `/svid` and the image's entrypoint makes it `OPENSSL_CONF` for every process the server starts; libpq in each subscription and streaming replication takes the client's list from it.

3. **The FIPS position: approved algorithms, no FIPS 140-3 key-establishment claim.** Both parts of SecP256r1MLKEM768 are approved algorithms: ECDH on P-256 (SP 800-56A) and ML-KEM-768 (FIPS 203). The hybrid is at least as strong as P-256 alone: the TLS 1.3 key schedule derives the session keys from both shared secrets, so an attacker must break both. NIST's guidance on hybrid key establishment (SP 800-56C Rev. 2, which allows a key to be derived from an approved shared secret together with another secret, and SP 800-227) lets the approved P-256 part carry a FIPS claim only when a validated module computes it. Here both shares, the P-256 one included, are computed by OpenSSL 3.5's default provider, which is not a validated module, so the hop makes no FIPS 140-3 claim for its key establishment: it uses approved algorithms only. Where an assessor requires every hop's TLS on a validated module, each database hop on this library is recorded as a deliberate exception, chosen so that the hop is post-quantum now, until decision 5's swap gives it a validated module.

4. **The server end needs Postgres 18 or later.** Postgres 16, the major `postgres-spock` runs, can serve only one classical curve, so against it a client offering SecP256r1MLKEM768 ends on P-256 after a HelloRetryRequest. A server on Postgres 18 sets `ssl_groups = 'SecP256r1MLKEM768:prime256v1:secp384r1'`, and the same clients end on it with no retry. The move of `postgres-spock` to Postgres 18 is its own change, with its own design and migration across every Spock member; this record does not decide it. Until it lands, the client end offers the hybrid and the hop ends on P-256, which is ADR 1305 decision 4's state.

5. **Migration path: a library swap, not a redesign.** When a validated module with ML-KEM covers Postgres (OpenSSL 3.5's FIPS provider once its CMVP certificate issues, or a vendor's build of it), postgres-a loads that provider with `default_properties = fips=yes`. The group list, the certificates, `pg_hba.conf` and the probe stay as they are, and the exception of decision 3 is removed. The same holds for the other database hops: service to database across machines takes the same server list once the server runs Postgres 18.

6. **The probe proves the group on a real subscription.** `ops/postgres/tls-groups/probe.sh` runs a logical-replication subscription from the `postgres-spock` image, with the switch's OpenSSL configuration, through a relay that reads each handshake (`pg_hello_relay.py`): against a Postgres 18 publisher with `ssl_groups`, every connection ends on SecP256r1MLKEM768 with no HelloRetryRequest; against Postgres 16, on P-256 after a HelloRetryRequest, for the subscriber server's own connections (dblink); the entrypoint sets `OPENSSL_CONF` only with the switch on, and with the switch off the client offers the image's crypto policy unchanged; and a client offering only X25519MLKEM768 is refused by the Postgres 18 server. It runs in `postgres-tls-groups.yml`.

## Alternatives considered

- **Wait for a validated module with ML-KEM (ADR 1305 decision 4 as written).** Keeps every database hop validated end to end. Rejected: replication streams carry every site's identity and management data, and a stream recorded before the module is validated could be decrypted later by a quantum computer. The approved P-256 part keeps the classical strength the validated path would have had.
- **Rely on the mesh's ML-KEM alone.** NetBird's ML-KEM pre-shared key protects the tunnel. Rejected as the only layer: it is experimental upstream and off by default, it is not an approved key exchange, and it protects only traffic that rides the mesh; the inner layer protects the stream wherever it travels.
- **X25519MLKEM768.** What most libraries and browsers offer first. Rejected for the same reason as in ADR 1305: X25519 is not an approved key exchange.
- **A shim that rewrites Postgres 16's server group list (`LD_PRELOAD`), or a Postgres 16 patched to take a list.** Gets the server end on the current major. Rejected: a patched or intercepted server is a build goat would carry alone, for a setting Postgres 18 provides.

## Consequences

**Positive.** Database replication becomes post-quantum without waiting for CMVP, on the same group as the rest of goat's mutual TLS. The client end is in place now, behind the switch, so the server end takes effect the day a site's postgres-a runs Postgres 18. The move to a validated module later changes the library only.

**Negative.** Until a validated module with ML-KEM covers Postgres, database hops are not on a validated module; an assessor that requires one sees a recorded exception. Against Postgres 16 each TLS connection pays one HelloRetryRequest round trip. Processes postgres-a starts (pgBackRest's `archive_command` included) read the same OpenSSL configuration, so their TLS offers SecP256r1MLKEM768, P-256 and P-384, which every endpoint they reach accepts through P-256.

## Assessor view (SCA-R)

SC-8 and SC-8(1): replication between machines carries TLS 1.3 with AES-GCM, mutual authentication with SPIFFE certificates, inside the mesh's WireGuard layer. SC-13: key establishment is ECDH P-256 (SP 800-56A) combined with ML-KEM-768 (FIPS 203), both approved algorithms, computed by OpenSSL 3.5's default provider, which is not a validated module, so no FIPS 140-3 claim is made for this key establishment; recorded per hop in the design doc as an exception where a validated module is required, until a validated module with ML-KEM covers Postgres. SC-12: certificates are ECDSA P-256 from the site's SPIRE.

## Trigger conditions for revisit

- A CMVP certificate issues for an OpenSSL FIPS provider with ML-KEM that runs in the Postgres image: decision 5 applies.
- `postgres-spock` moves to Postgres 18: the server sets `ssl_groups` (decision 4).
- NIST guidance changes the standing of hybrid key establishment.
- A goatnet comes under CNSA 2.0: the list becomes SecP384r1MLKEM1024 (ADR 1305 decision 2).
