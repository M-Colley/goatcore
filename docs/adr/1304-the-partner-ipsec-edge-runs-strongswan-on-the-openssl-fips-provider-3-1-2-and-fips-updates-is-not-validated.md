# ADR 1304 — The partner IPsec edge runs strongSwan on the OpenSSL FIPS Provider 3.1.2, and Ubuntu Pro `fips-updates` is not validated

| Field | Value |
|---|---|
| Status | Proposed. Designed, not built: merging this record changes no role, pin or goatnet. The partner IPsec edge is row 13 of [`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) (added by goatcore #2708), and the pull request that builds it moves that row's state. Deployment follows goatbuilder 1.0, with the rest of the line in [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) |
| Date | 2026-12-07 |
| Repo scope | goat core: `ops/ansible/roles/goat-peering-edge/`, `ops/ansible/roles/ubuntu-pro-fips/`; design [`validated-encryption-every-hop.md`](../design/validated-encryption-every-hop.md) row 13 |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) decision 7 (C programs on OpenSSL take a validated FIPS provider, enforced), [ADR 1263](1263-simple-boundary-node-partner-ipsec-gateway-fails-closed-and-real-data-needs-a-validated-module.md) decision 8 (the boundary host's strongSwan on a validated module, built the same way), [ADR 1219](1219-peering-edge-on-the-mesh-reaches-only-the-core-router.md) (the peering edge), [ADR 0103](0103-crypto-boundary-discipline.md) (the partner edge is a crypto boundary), [ADR 0607](0607-wireguard-fips-waiver.md) (WireGuard) |

## TL;DR (for a layperson)

When two organizations link their goatnets, the link runs through an encrypted IPsec tunnel between two "edge" machines. For that encryption to count as certified (FIPS 140-3), it has to run in the exact code the US government tested. Today the edge uses Ubuntu Pro's `fips-updates`, which is the certified code plus later security fixes, so it is no longer the certified code and does not count. Ubuntu's certified-as-is version is not offered for the Ubuntu release goat uses. So the edge will instead use OpenSSL's own certified FIPS module, built exactly as its certificate describes, and refuse to use anything else for the tunnel's key exchange and authentication. The part of the tunnel that encrypts each packet runs in the Linux kernel, and that part stays uncertified until Ubuntu ships a certified kernel for this release; this record says so rather than counting it.

## Context

The partner IPsec edge (`ops/ansible/roles/goat-peering-edge/`) is one strongSwan tunnel between two edge hosts of different sovereigns, AES-256-GCM / SHA-384 / ECDSA P-384 with certificates. Its FIPS gate proceeds as "claimed" when the kernel reports `fips_enabled=1`, an OpenSSL FIPS provider is loaded, and an operator has recorded a CMVP certificate number. The host gets its FIPS packages from the `ubuntu-pro-fips` role, which runs `pro enable fips-updates`.

`fips-updates` is the certified module plus security patches, so it is not bit-identical to what CMVP validated ([`os-release-cadence.md`](../design/os-release-cadence.md), "`fips` and `fips-updates` are not the same claim"). Ubuntu Pro's certified `fips` stream is not offered on 24.04, the release every host with a compliance claim runs (certification pending, measured in the same document), and 26.04 offers no FIPS stream at all. A certificate number recorded against a `fips-updates` host names a module that host does not run. The gate cannot tell the difference today.

The boundary host (`simple-bn`, row 2 of the design doc) faced the same choice, and its build ([goatcore #2703](https://github.com/USAREUR-AF/goatcore/pull/2703), in review) uses OpenSSL's own validated release: the OpenSSL FIPS Provider 3.1.2, CMVP certificate 4985, built from source by its security policy, loaded with `default_properties = fips=yes` and the default provider not loaded, with strongSwan's non-OpenSSL crypto plugins not loaded so that charon takes every algorithm from the provider. That pull request's probe checks this at runtime. The edge runs the same daemon on the same release.

## Decision

1. **Ubuntu Pro `fips-updates` is not validated.** No document, panel, state file or gate counts a host on `fips-updates` as running a validated module, whatever the kernel reports. The `ubuntu-pro-fips` role's README says so in place of its current claim that `fips-updates` installs a validated kernel and OpenSSL.

2. **The edge's strongSwan runs on the OpenSSL FIPS Provider 3.1.2 (CMVP certificate 4985), built from OpenSSL's release by its security policy and enforced, as designed for the boundary host.** The host's OpenSSL configuration for charon loads only the `fips` and `base` providers, with `default_properties = fips=yes`. charon's `openssl` plugin supplies every cipher, hasher, PRF, DRBG and key exchange it registers; the plugins that would supply them outside the provider (`aesni`, `aes`, `rc2`, `sha1`, `sha2`, `md5`, `random`, `xcbc`, `fips-prf`, `mgf1` and `drbg`) are not loaded. Every IKE and ESP proposal token must be on the FIPS Approved list, and the role refuses any other. The module's source tarball is pinned by SHA-256, and the certificate number 4985 is recorded by the role, not typed per host.

3. **The gate's "claimed" outcome means the certified module, enforced, with its certificate recorded, and nothing else.** The gate reads the module from the running host: provider `fips` active at version 3.1.2, the default provider inactive, the module's self-test passed, and charon reporting every registered algorithm from `openssl` except its nonce generator. A host where any of these fails, including every host on `fips-updates`, is "not validated" and needs the waiver to proceed, as the gate's waiver works today.

4. **The kernel ESP path is not validated until a certified kernel exists for the release.** charon negotiates keys in the provider, and the Linux kernel's XFRM code encrypts each packet. On 24.04 no kernel with its own CMVP certificate is offered (the `fips-updates` kernel is patched past its certificate). The pull request that builds the edge writes this into row 13 of the design doc, which [goatcore #2708](https://github.com/USAREUR-AF/goatcore/pull/2708) adds. It changes when Ubuntu Pro's certified `fips` stream, kernel included, is offered for the release the edge runs; the edge then takes that kernel and this decision is revisited.

5. **Proof at runtime.** The build pull request carries a probe in the shape of [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) decision 10: the provider reports FIPS mode from the running charon, a tunnel establishes with the approved suite, and a proposal outside the Approved list (ChaCha20-Poly1305, Curve25519) is refused. It shares the boundary host's probe where the two are the same.

## Alternatives considered

- **Keep `fips-updates` and record a CMVP number against it.** This is the state today and the cheapest. Rejected: the number names a module the host does not run, which an assessor will find, and the claim becomes the defect.
- **Wait for Ubuntu Pro's certified `fips` stream on 24.04.** This gives a certified kernel and OpenSSL together, from the vendor, with no build. Rejected as the only path: Canonical gives no date, and the edge would stay unvalidated until then. When the stream ships it becomes the preferred source and decision 4 is revisited.
- **Run the edge on 22.04 with `fips-preview`.** Rejected: `fips-preview` is a pre-certification build, not a validated module, and `fips` reads unavailable on 22.04 too when measured.
- **The AWS-LC FIPS module (the data router's).** One module for the router and the edge. Rejected for this host: AWS-LC replaces libcrypto rather than loading as an OpenSSL provider, so the edge would need its own strongSwan build linked against it instead of the archive's strongSwan with a provider configured. The boundary host made the same choice.

## Consequences

**Positive.**
- The edge's key exchange, authentication and IKE crypto run in a certified module, enforced, with its certificate recorded, and the gate's claim means what it says.
- The edge and the boundary host share one module, one build, one configuration shape and one probe.
- `fips-updates` stops being mistaken for validated anywhere in goat.

**Negative.**
- goat builds and pins a cryptographic module itself rather than taking it from the vendor, and owes its rebuild when OpenSSL ships a later validated version.
- CMVP 4985's tested environments are x86-64 (Ubuntu 22.04, Debian 11, others) and Apple M1. On Ubuntu 24.04 the unmodified module runs in an environment the certificate does not list, and the build pull request states this in row 13 of the design doc.
- The per-packet ESP encryption stays outside a validated module (decision 4) until a certified kernel exists.
- Security fixes to OpenSSL's FIPS provider arrive only with a new validated version, not with Ubuntu's archive updates.

## Assessor view (SCA-R)

This decision implements SC-13 (cryptographic protection) and SC-8(1) (cryptographic protection in transmission) for the partner IPsec edge's key exchange and authentication, on CMVP certificate 4985, and IA-3 through certificate authentication of the far edge. It removes a claim that would not survive assessment: a validated-module claim on `fips-updates`. Residual risk: the ESP data path in the kernel is not on a validated module, and the module runs in an operating environment its certificate does not list (the certificate lists no vendor-affirmed environments). Until a certified kernel exists for the release, the edge's state reads "IKE on a validated module; ESP not validated", and real data across the link rests on the waiver the gate records. The pathway is consistent with ADR 1302's cATO path.

## Trigger conditions for revisit

- Ubuntu Pro's certified `fips` stream is offered for 24.04 or for the release the edge moves to.
- CMVP certificate 4985 moves to the historical list, or OpenSSL's next FIPS provider (3.5.x) is certified.
- strongSwan gains a crypto backend for a module this decision does not name, or loses the `openssl` plugin's FIPS mode.
- The edge moves off Ubuntu.
