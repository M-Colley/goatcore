# ADR 1343 — A simple boundary node's link declares its tunnel transport, takes the strongest both ends support, needs a recorded reason for a classical one, and fails closed

| Field | Value |
|---|---|
| Status | Proposed. Built today, and kept: the WireGuard tunnel with an optional static preshared key (`simple-bn-wg-prepare.yml`), IPsec with IKEv2 (`encryption.ipsec`), and IPsec's hybrid ML-KEM exchange (`encryption.ipsec.hybrid`, RFC 9370) on Ubuntu 26.04, negotiated in CI with ML-KEM-768 and loaded with ML-KEM-1024. Designed, not built: ML-KEM-1024 as the default for `ipsec-pq` (decision 1), the `transport` field and its selection rule (decisions 1 to 4), the refreshed post-quantum preshared key of `wireguard-pq` (decision 2), the transport check and its metric (decisions 5 and 6) |
| Date | 2026-12-15 |
| Deciders | operator |
| Repo scope | goat core: `ops/ansible/roles/simple-bn/` (declaration, tunnel tasks, refusals), `ops/ansible/simple-bn-wg-prepare.yml` and `roles/goat-peering-wg` (the WireGuard tunnel), `ops/simple-bn/bn_monitor.py` (status document, health, metric), design [`simple-boundary-node.md`](../design/simple-boundary-node.md) §4, §6, §7; the private overlay records each link's transport and reason |
| Amends | [ADR 1263](1263-simple-boundary-node-partner-ipsec-gateway-fails-closed-and-real-data-needs-a-validated-module.md) (decision 8: its stages 1 and 2 become four transports, and its sentence that ML-KEM is not on the path), [ADR 1327](1327-a-simple-boundary-nodes-link-is-declared-outbound-inbound-or-both-and-inbound-messages-enter-under-the-outside-systems-own-slot.md) (decision 5, the tunnel check: an inbound link needs one of the four transports) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1253](1253-simple-boundary-node-pseudo-boundary-node-and-one-boundary-monitor.md) (the simple boundary node and its monitor), [ADR 1302](1302-every-hop-is-encrypted-and-authenticated-on-a-fips-140-3-validated-module.md) (every hop on a validated module), [ADR 1305](1305-every-mutual-tls-hop-negotiates-a-post-quantum-key-exchange-inside-its-validated-module.md) (post-quantum key exchange on mutual-TLS hops), [ADR 1341](1341-every-mutual-tls-hop-negotiates-ml-kem-1024-on-every-goatnet.md) (ML-KEM-1024 with P-384 on every mutual-TLS hop; `ipsec-pq` takes the same parameter set), [ADR 1186](1186-credentials-at-rest-are-references-only.md) (keys as references), [ADR 1326](1326-every-connection-between-machines-rides-netbird-and-the-site-management-links-are-the-named-exception.md) (data leaves or enters only through a boundary node, in its own tunnel) |

## TL;DR (for a layperson)

A simple boundary node exchanges plain messages with a system outside goat through an encrypted tunnel of its own. That
tunnel can now be one of four kinds: WireGuard, WireGuard with a post-quantum key added, IPsec, or IPsec with a
post-quantum key exchange. Each link uses the strongest kind that both our machine and the far end can run, so a
recording of today's traffic cannot be decrypted later by a quantum computer wherever the partner allows it. Choosing a
kind without the post-quantum part needs a written reason in the link's record. If the tunnel cannot be set up the way
the link declares, no data is sent, and the boundary node's status page and metrics show which kind each link is
actually using.

## Context

ADR 1263 gave a simple boundary node two encrypted stages: stage 1, a WireGuard tunnel, and stage 2, the receiver's own
protected transport, built as IPsec with strongSwan. Its decision 8 left post-quantum key exchange off the path. Since
then both tunnels gained a post-quantum option. IPsec runs ML-KEM as IKEv2's first additional key exchange (RFC 9370)
after the classical one, on Ubuntu 26.04's strongSwan 6.0.4 and OpenSSL 3.5.5 (`encryption.ipsec.hybrid`), measured in
CI job `ipsec-hybrid`. WireGuard can mix a preshared key into every handshake (`wireguard.peer.psk_env`); a static one
protects recorded traffic only for as long as that one key stays secret.

The choice between these is spread over three settings today: `encryption.stage`, `hybrid: off | preferred | required`,
and whether `psk_env` is set. Nothing records why a link runs without post-quantum protection, and `hybrid: preferred`
falls back to a classical exchange without anyone deciding it. ADR 1327 adds inbound links, where a weak tunnel lets an
outsider write into the fabric. Partners differ in what their gateways run, so the choice is per link, and it needs one
name, one rule and one place where it is visible.

## Decision

1. **Each link declares one transport.** `encryption.transport` is one of:

   | Transport | What it is | Built |
   |---|---|---|
   | `wireguard` | a point-to-point WireGuard tunnel, `goat-peering-wg`, one peer, optionally with a static preshared key | built (stage 1) |
   | `wireguard-pq` | the same tunnel with a preshared key that a post-quantum key exchange between the two ends replaces every two minutes (decision 2) | designed |
   | `ipsec` | IKEv2 with strongSwan, the classical exchange of ADR 1263 (ECDH P-384 by default) | built (stage 2) |
   | `ipsec-pq` | IKEv2 with ML-KEM-1024 as the first additional key exchange after ECDH P-384 in every proposal (RFC 9370), `hybrid: required`, `hybrid_kem: mlkem1024` | built (`hybrid: required`, Ubuntu 26.04); ML-KEM-1024 as its default designed |

   `wireguard` and `wireguard-pq` take ADR 1263's stage 1 settings; `ipsec` and `ipsec-pq` take its stage 2 settings
   (`encryption.ipsec`: mode, initiator or responder, identity, authentication, fail-closed routing). Stage 0 stays as
   ADR 1263 decides: plain, synthetic data only, never inbound (ADR 1327).

   `encryption.far_end_supports` is required whenever `transport` is declared; the role refuses a declaration without
   it and names the key. A declaration written before `transport` exists has neither key. The role maps it from its
   present keys and takes the far end to support the mapped transport alone. No mapped link changes its tunnel
   silently: each shape either runs as before or is refused with the key it needs.

   | Declaration today | Maps to | What it needs before the role that builds `transport` runs on it |
   |---|---|---|
   | stage 1 | `wireguard` | `transport_reason` (decision 4); refused without it |
   | stage 2, `hybrid: off` | `ipsec` | `transport_reason` (decision 4); refused without it |
   | stage 2, `hybrid: required`, `hybrid_kem: mlkem1024` | `ipsec-pq` | nothing |
   | stage 2, `hybrid: required`, `hybrid_kem` unset | `ipsec-pq` with `mlkem768`, the KEM it runs today, not the new default | `hybrid_kem: mlkem1024` once the partner's gateway is confirmed to run it, or `transport_reason` for ML-KEM-768; refused with neither |
   | stage 2, `hybrid: required`, `hybrid_kem: mlkem768` | `ipsec-pq` with `mlkem768` | `transport_reason` for ML-KEM-768 (decision 4), or `hybrid_kem: mlkem1024` once the partner's gateway is confirmed to run it; refused with neither |
   | stage 2, `hybrid: preferred` | none | `transport: ipsec-pq`, or `transport: ipsec` with a reason; refused (decision 5) |

   `ipsec-pq` uses ML-KEM-1024 after ECDH P-384: the CNSA 2.0 parameter set that [ADR 1341](1341-every-mutual-tls-hop-negotiates-ml-kem-1024-on-every-goatnet.md)
   makes the rule for mutual-TLS hops, so a goatnet has one post-quantum strength on its tunnels and its TLS hops.
   `hybrid_kem` defaults to `mlkem1024`; `mlkem768` is accepted for a partner gateway without ML-KEM-1024 and counts
   as weaker than the default (decision 4).

2. **`wireguard-pq`: a preshared key from a post-quantum key exchange, refreshed.** Beside the WireGuard interface each
   end runs Rosenpass, which performs a key exchange built on Classic McEliece 460896 and Kyber-512 with the other end every
   two minutes and writes the result into WireGuard as the peer's preshared key. A recorded session then needs both the
   Curve25519 exchange and the post-quantum exchange broken, and a key that leaks exposes only the sessions keyed under
   it: the handshakes of its two minutes, each session ending at most 180 seconds after its handshake (WireGuard's
   reject-after time).
   Each end's Rosenpass key pair is made on its host and only the public keys are exchanged, as for WireGuard keys
   today. Rosenpass is not packaged for Ubuntu 24.04 or 26.04: it is built from a pinned upstream release, recorded
   under `ops/upstream/deps/` like every other upstream build. A link with a static preshared key alone is `wireguard`. Rosenpass's parameter sets are below
   ADR 1341's ML-KEM-1024, which is one reason `ipsec-pq` ranks above `wireguard-pq` (decision 3).

3. **The default is the strongest transport both ends support, in this order: `ipsec-pq`, `wireguard-pq`, `ipsec`,
   `wireguard`.** Post-quantum before classical, because traffic recorded now can be decrypted later; within each,
   IPsec before WireGuard, because only IPsec can run on a validated module (ADR 1263 decision 8). The role chooses
   from two lists:
   - **What the far end supports**, `encryption.far_end_supports`, taken from the interconnection agreement (ADR 1263
     decision 9) and recorded in the private overlay.
   - **What may carry this link's data**: real data to a receiver outside our organization `ipsec-pq` or `ipsec`, and
     `wireguard-pq` or `wireguard` only where an authorizing official has accepted WireGuard for that interconnection in
     writing (ADR 1263 decision 8, unchanged); real data between goatnets of our own sovereign any of the four;
     synthetic data any of the four.

   Our end's support counts too. `ipsec-pq` needs a host whose strongSwan and OpenSSL offer ML-KEM (Ubuntu 26.04 today).
   Under the role's FIPS switch (`simple_bn_fips`), a link to a receiver outside our organization that carries real
   data over IPsec runs in one of two configurations, and the role refuses it in any other:
   - `ipsec-pq` with ECDH P-384 and ML-KEM-1024, both from the validated provider;
   - `ipsec` with IKEv2, ECDH P-384, AES-256-GCM and SHA-384 (IKE `aes256gcm16-prfsha384-ecp384`, ESP
     `aes256gcm16-ecp384`), every algorithm from the same validated provider, and a `transport_reason` that names what
     is missing: a validated ML-KEM-1024 measured on this provider.

   No validated provider with ML-KEM has been measured on the boundary host, so such a link runs the second. The reason
   lifts, and the link moves to `ipsec-pq`, when that measurement is recorded. The link never falls from one
   configuration to the other while it runs (decision 5). A WireGuard link that an authorizing official has accepted
   stays available as ADR 1263 decision 8 provides: its `transport_reason` cites that written acceptance, and it is
   recorded as accepted, not as validated.

4. **A transport weaker than the default needs a recorded reason; a classical one always does.** The declaration
   carries `encryption.transport_reason`, one line, whenever the declared transport is `ipsec` or `wireguard`, is
   `ipsec-pq` with `hybrid_kem: mlkem768`, or is lower in decision 3's order than one both ends support. The role refuses the declaration without it and names the key.
   The same line goes into the link's interconnection record (ADR 1263 decision 9), so an assessor reading the system
   security plan sees each classical link and why. Typical reasons: the partner's gateway has no RFC 9370, or no ML-KEM-1024; the boundary
   host carries real data under FIPS and no validated ML-KEM-1024 has been measured on its provider.

5. **Fail closed: the negotiated transport is the declared one, or nothing is sent.**
   - `ipsec-pq` renders every proposal with its ML-KEM exchange and no classical alternative, as `hybrid: required`
     does today. A gateway without RFC 9370 then establishes no SA, and the sender fails with `send-error`, as ADR 1263
     decision 4 already provides. `hybrid: preferred`, which offers classical proposals beside the hybrid ones, is
     refused, because it lets the far end choose a weaker transport than the declaration.
   - `wireguard-pq`: when Rosenpass has not refreshed the preshared key within its lifetime, the key in WireGuard is
     replaced by a random one that neither end holds, so handshakes fail instead of continuing on an old key or on none.
     A session already up keeps the keys of its last handshake, made under a valid preshared key, until WireGuard
     rejects them 180 seconds after that handshake; no data is sent on keys made without a valid preshared key. The
     tunnel returns when the next exchange succeeds.
   - A privileged check on the boundary host reads what each tunnel actually runs, every 30 seconds:
     `swanctl --list-sas` (the key exchange and the additional one, `KE1 ML_KEM_1024`, `KE1 ML_KEM_768` or none) and `wg show` with the
     Rosenpass state. When the negotiated transport differs from the declared one, it closes the link's sending path
     (the route into the tunnel in table 4101, or the policy route) and, for an `inbound` or `both` link, its inbound
     port, until the two agree. Its drop rule sits in a table of the check's own, `inet simple_bn_transport`, which
     the ingress role's re-render of `simple_bn_ingress` does not remove; a drop in either table drops the packet.
   - The link stays open only while the check keeps confirming it (designed, as the rest of the check: the inbound
     drop and this lease are not built). Each check that finds the two equal renews a
     90-second lease; a separate timer, not the check, closes the sending path and the inbound port when the lease
     lapses. A check that stops, or cannot read a tunnel, therefore closes the link as a mismatch does, and the next
     check that finds the two equal reopens it.

6. **The negotiated transport is a metric and is on the status page.** The privileged check writes
   `/run/goat-sbn/transport.json`; the boundary monitor, which runs unprivileged, reads it.
   - The status document `goat.boundary-status/v1` gains per link `transport` (declared), `transport_negotiated`,
     `transport_reason` when there is one, and the time of the last check. This also puts tunnel state on the page,
     which ADR 1263 left off because the monitor cannot read strongSwan's state.
   - `/api/v1/health` answers 503 naming a link whose negotiated transport differs from the declared one, or whose
     check is older than 90 seconds.
   - The monitor serves `GET /metrics` on its mesh address with `goat_sbn_link_transport{link,transport}` (1 for the
     negotiated transport), `goat_sbn_link_transport_declared{link,transport}` and
     `goat_sbn_link_transport_mismatch{link}`; the goatnet's Prometheus scrapes it, and a mismatch pages.
   - The run's tunnel report keeps showing the negotiated exchange, as it does today.

7. **Inbound links follow the same rule.** ADR 1327 decision 5 requires stage 1 or 2 for `inbound` and `both`; that
   now reads one of the four transports, chosen and checked as above. Real data from an outside system still needs
   `ipsec-pq` or `ipsec` on a validated module.

## Alternatives considered

| Option | Why not |
|---|---|
| Keep the three settings (`stage`, `hybrid`, `psk_env`) and document the combinations | The weaker combinations stay silent: no reason is recorded, and `hybrid: preferred` falls back without a decision |
| One transport for every link, `ipsec-pq` | Partners' gateways without RFC 9370, and our own goatnets on Ubuntu 24.04 hosts, could not connect; a link that cannot run it would need an exception anyway, which is decision 4 |
| Let IKEv2 negotiate between hybrid and classical proposals (`hybrid: preferred`) | The far end, or anyone who can make the hybrid fail, decides that the link runs classical. IKE_AUTH stops an attacker from stripping proposals in flight, but not a gateway configured without RFC 9370 |
| `wireguard-pq` as a static preshared key exchanged once | Every recorded session depends on that one long-lived key; a key refreshed by a post-quantum exchange limits one leak to the sessions keyed in its two minutes and needs no out-of-band exchange after set-up |
| A post-quantum WireGuard fork with a changed handshake | It changes the protocol both ends must run; Rosenpass leaves WireGuard unchanged and uses its preshared-key slot as designed |
| Order WireGuard before IPsec | IPsec is the only one of the two with a path to a validated module, which real data to an outside receiver requires |
| Read the negotiated transport only at deploy time | A partner can change its gateway after deployment; the 30-second check and the metric show a change while the link runs |

## Consequences

**Positive.**
- Every link states its transport by name, and every link without post-quantum protection states why, in the
  declaration and in the interconnection record.
- A link never runs weaker than declared: a far end that cannot match it gets no data.
- The boundary node's page and Prometheus show which transport each link runs, which also brings tunnel state onto the
  page.

**Negative.**
- `wireguard-pq` adds Rosenpass, built from upstream and pinned, on both ends of a link; a partner must run it too.
- The role owes the `transport` field and its refusals, the Rosenpass tasks, the privileged check with its lease timer
  and inbound drop rule, and the monitor's
  `/metrics`; the goatnet's Prometheus owes the scrape target and the mismatch alert.
- Existing declarations need editing before the role that builds `transport` reaches their goatnet (decision 1's
  table): every stage 1 and `hybrid: off` link adds a `transport_reason`; a `hybrid: required` link with no
  `hybrid_kem`, or with `hybrid_kem: mlkem768`, sets `mlkem1024` or adds a reason for ML-KEM-768; a `hybrid: preferred`
  link names its transport. A link left unedited is refused and carries nothing until it is edited.
- A link over IPsec carrying real data to an outside receiver stays on classical IPsec until a validated provider with
  ML-KEM is measured on the boundary host.

## Assessor view (SCA-R)

SC-8 and SC-8(1) are met by an encrypted tunnel on every link, with no plaintext fallback (decision 5). SC-13 follows
ADR 1263: real data across an organizational boundary uses IPsec on a CMVP-validated module, or WireGuard where an
authorizing official has accepted it in writing for that interconnection; ML-KEM joins IPsec only when it comes from
that module. SC-12 is met by keys made on each host and, for `wireguard-pq`, a post-quantum exchange that
replaces the preshared key every two minutes. CA-3 and PL-2 are met by the transport and its reason in each
interconnection record and the system security plan row (decision 4). SI-4 and CA-7 are met by the 30-second check, the
status page and the `goat_sbn_link_transport_mismatch` alert (decision 6). The waiver for WireGuard inside the mesh is
unchanged and still excludes traffic across an organizational boundary. Residual risk: a classical link remains open to
later decryption of recorded traffic by a quantum computer; the compensating controls are the recorded reason, the
metric, and the move to `ipsec-pq` once both ends support it.

## Trigger conditions for revisit

- A validated cryptographic module with ML-KEM is measured on the boundary host: real data to an outside receiver then
  defaults to `ipsec-pq` under the FIPS switch.
- WireGuard or Rosenpass changes its handshake or key schedule, or a WireGuard implementation with a post-quantum
  handshake becomes the norm on partner equipment.
- A partner needs a transport outside the four, for example TLS or a vendor tunnel.
