# ADR 1327 — A simple boundary node's link to a system outside goat is declared outbound, inbound or both, and inbound messages enter the fabric under the outside system's own slot, attested by the boundary host

| Field | Value |
|---|---|
| Status | Accepted (2026-12-10). Built: the outbound direction (ADR 1253, ADR 1263), and the `direction` field and the inbound direction, run on synthetic data only so far: the role's inbound tasks (`ops/ansible/roles/simple-bn/tasks/inbound.yml`, tested in `ops/simple-bn/tests/test_inbound_role.py`), the adapter's sender, format and rate checks (`ops/provenance/goat-ingress/`, tested in `ops/provenance/goat-ingress/tests/adapter.rs`) and the monitor's inbound feeds (`ops/simple-bn/tests/test_monitor_inbound.py`). Designed, not built: the outside-origin line in `goat sub --provenance` and Fieldkit Feeds (decision 4) and a CoT adapter (decision 5) |
| Date | 2026-12-10 |
| Deciders | operator |
| Repo scope | goat core: `ops/simple-bn/` (status document, monitor), `ops/provenance/goat-ingress/` (the inbound adapter), `ops/ansible/roles/simple-bn/` (declaration, tunnel and firewall), design [`simple-boundary-node.md`](../design/simple-boundary-node.md) §1, §2a, §6, §7 |
| Amends | [ADR 1253](1253-simple-boundary-node-pseudo-boundary-node-and-one-boundary-monitor.md) (decision 1: a simple boundary node sends one way; it now sends, receives or both, as each link declares) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1263](1263-simple-boundary-node-partner-ipsec-gateway-fails-closed-and-real-data-needs-a-validated-module.md) (encryption stages and real data), [ADR 1251](1251-every-source-keeps-its-identity-through-a-pod-carriage-rules-provenance-at-entry-and-pod-local-authority.md) (keyless sources, ingress adapters, provenance at entry), [ADR 1157](1157-cross-sovereign-federation-edge-terminated.md) (federation boundary node, `from/<sov>/`), [ADR 1208](1208-sovereign-environments-release-namespaces-and-grant-encryption.md) (only released data leaves), [ADR 1224](1224-transit-is-one-hop-unless-the-owner-marks-a-general-release.md) (transit), [ADR 1032](1032-zenoh-volatile-non-persisted-namespace-class.md) (`volatile/`), [ADR 1260](1260-every-tactical-link-in-one-registry-with-one-health-record.md) (tactical link registry), [ADR 1266](1266-a-tactical-data-chain-is-declared-source-to-receiver-judged-hop-by-hop-and-pages-when-data-stops-between-two-hops.md) (data chains), [ADR 1326](1326-every-connection-between-machines-rides-netbird-and-the-site-management-links-are-the-named-exception.md) (data leaves or enters only through a boundary node, in its own tunnel) |

## TL;DR (for a layperson)

A simple boundary node is the one machine through which a goatnet exchanges plain messages, such as radar reports in
the ASTERIX format, with a system that is not goat. Until now it only sent. Some of those systems also have data for us,
for example a partner's console reporting the drones it tracks. Each link to such a system is now declared as outbound,
inbound or both. Inbound messages arrive only through the link's encrypted tunnel, only from the one address declared for
that system, only in the declared format and only up to a declared rate. The boundary machine then puts them on the
goatnet under an identity enrolled for that outside system, with a signed note saying it received them and how, so every
reader can tell they came from outside goat. The same status page that shows what a boundary node sends shows what it
receives.

## Context

ADR 1253 made the simple boundary node a one-way sender: released feeds from the fabric go out as plain messages, over UDP
or TCP, to one declared receiver. ADR 1263 settled how that link is encrypted and which stage may carry real data. Systems
on the far side of such links also produce data goat needs: a console's own tracks, a sensor network's reports. [ADR 1326](1326-every-connection-between-machines-rides-netbird-and-the-site-management-links-are-the-named-exception.md)
allows data to enter a goatnet only through a federation boundary node or a simple boundary node, each in its own tunnel.
A system that is not goat cannot use the federation boundary node, so its data enters through a simple boundary node or
not at all.

goat already has the pieces for bringing in data from a source that holds no goat key. ADR 1251 enrolls such a source as a
keyless source with its own slot and a custodian, and an ingress adapter (`goat-ingress`, built for ASTERIX over UDP)
accepts only the declared sender, checks the framing and the categories, publishes under the source's slot and signs
`adapter-attested` provenance. The cross-sovereign path has its own namespace, `from/<sov>/`, written only by the
federation republisher for a peer with a sovereign code (ADR 1157, ADR 1224). This decision places inbound boundary
traffic in that existing design.

## Decision

1. **Each link declares its direction.** A simple boundary node's link to one outside system is declared
   `direction: outbound`, `inbound` or `both`. `outbound` is the default, so every existing declaration keeps its
   meaning. `both` is one outside system, one tunnel, traffic each way. A link still has exactly one outside system.

2. **Outbound is unchanged.** Released feeds (`release/<set>/**`, ADR 1208) go out as plain messages to the one declared
   receiver, as ADR 1253 and ADR 1263 decide. Built.

3. **Inbound lands under the outside system's own keyless slot.** The outside system is enrolled as a keyless source
   (ADR 1251 decision 5; design [`pod-carriage-and-provenance.md`](../design/pod-carriage-and-provenance.md) §7.3): its own
   slot, no key, the boundary host named in `adapters`, and `receive` naming the tunnel interface, the port and the
   sender. Its custodian is the person who owns the interconnection on our side, in the organization that signed the
   interconnection agreement, and the custodian owns the data on the fabric. Messages are published with the existing key
   layout for that format, for ASTERIX `<source-slot>/stream/asterix/<cat>/raw/v1`, or under `volatile/<source-slot>/…`
   when the link declares `volatile: true` (ADR 1032). Inbound data is never written under `release/`, which is ours to
   release, nor under `from/`, which belongs to federation peers. The payload is published as received.

4. **The marks of outside origin are the provenance and the signer.** Every inbound sample carries `adapter-attested`
   provenance (ADR 1251 decision 5) signed by the boundary host, naming the source slot, interface, port and sender
   address. An outside system holds no goat key, so its data can never be graded `device-signed`, and the signer is a
   machine of the `simple-boundary` type, which the portal's machine record says. Designed, owner `goat-owners`:
   `goat sub --provenance` and Fieldkit Feeds print "outside goat, through <boundary node>" when the signer's machine
   is a simple boundary node.

5. **Four checks before anything is published, in this order.** Anything that fails one is dropped and counted, never
   published, queued or stored.
   - **Tunnel.** Inbound needs encryption stage 1 or 2. The adapter listens on the link's tunnel address only (stage 1 the
     WireGuard interface's address, stage 2 route mode `tunnel_local`), never on the public or mesh address, and the host
     firewall admits the port only on the tunnel interface. The role refuses `inbound` or `both` at stage 0: without a
     tunnel, anyone who can forge the sender's address could write into the fabric. Real data follows ADR 1263 decision
     8: from a system outside our organization, stage 2 on a validated module.
   - **Source address.** Only the declared sender's inside address, and its port when declared, as the adapter already
     enforces (`wrong_sender`).
   - **Format.** For ASTERIX: whole blocks, declared categories only (`lint_dropped`), as built, and, when the link
     declares `sac` or `sic`, only blocks from that source (I010 of the block's first record), as the egress relay
     checks. A format with no built adapter is refused by the role: ASTERIX over UDP is built, CoT is designed (ADR 1251).
   - **Rate.** A per-link ceiling in datagrams and bytes per second, taken from the interconnection agreement and
     required by the role for `inbound` and `both`. Excess is dropped and counted (`rate_dropped`), as built.

6. **The boundary host writes only what it attests.** The adapter uses the boundary host's own goat identity. The core
   router admits its writes to exactly the declared keyless slots through the carriage subject ADR 1251 renders
   (`carry-<anchor>`); it writes nothing else. On the outbound side the host still reads only `release/` keys. Inbound
   data therefore never leaves again by itself: putting it into a release set is its custodian's deliberate act
   (ADR 1208), allowed only where the interconnection agreement says the outside system's owner consents to onward
   release, and it then leaves one hop, as ADR 1224 decides for transit.

7. **The boundary monitor shows both directions.** The status document `goat.boundary-status/v1` gains a per-feed
   `direction` (absent means `outbound`). An inbound feed shows `received`, `published`, `rejected_source`,
   `rejected_format`, `rate_dropped`, `publish_failed` and the last receive, and its state is `receiving`,
   `waiting-for-input` (nothing for 30 s), `publish-error` or `stopped`. `/api/v1/health` answers 503 naming an inbound
   feed that is not `receiving`. `/api/v1/modifications` shows `unchanged` for an inbound feed, because the payload is
   published as received. The receiver's view on the tunnel address (`monitor.receiver`) shows the outside system the
   same counts, so it can see that its messages arrived. The link's manifest carries its direction into the tactical
   link registry (ADR 1260), and an inbound link is a hop of a data chain (ADR 1266).

8. **Each inbound link is recorded before real data crosses it.** ADR 1263 decision 9's records state the direction: the
   interconnection security agreement and the system security plan row name what enters, the ports and protocols
   register lists the inbound port on the tunnel, and the first-run evidence includes a subscriber's `goat sub
   --provenance` reading of the inbound keys.

## Alternatives considered

| Option | Why not |
|---|---|
| Publish inbound data under the boundary host's own slot | Every outside system would look like the boundary host, the problem ADR 1251 removed for pods; readers could not tell two outside systems apart |
| Publish under `from/<code>/…` | `from/<sov>/` is the federation peers' namespace, written only by the republisher for a peer with a sovereign code (ADR 1157, ADR 1224). An outside system has no sovereign code, and a second writer would blur what `from/` attests |
| Quarantine-rewrite every key under a peering prefix (ADR 1020's ingress gateway) | That fits a Zenoh peer that chooses its own keys. An outside system sending plain messages chooses no key; the adapter chooses it from the enrollment, so there is nothing to quarantine |
| A second machine for the inbound direction | The tunnel ends on the boundary host (ADR 1263 decision 1); a second machine would need a second tunnel or a plaintext hop between the two |
| Allow inbound at stage 0 for testing | The fabric cannot tell a synthetic inbound message from a forged one; a test link uses stage 1 or 2 as outbound real data does |
| No rate ceiling, relying on the router's quotas | A flood from outside would spend the custodian's quota and the router's capacity before any check named its cause; the ceiling stops it at the edge and the monitor names it |

## Consequences

**Positive.**
- A partner system that is not goat can feed the fabric without goat software, through the link it already uses to
  receive our feeds.
- Inbound data has an owner, a slot and a provenance grade, like every keyless source, and any subscriber can verify it.
- The operator watches both directions on one page.

**Negative.**
- Each inbound link costs one keyless enrollment and one carriage subject in addition to the declaration.
- `goat-ingress` carries a status writer for the boundary monitor, a rate ceiling and the SAC/SIC check, and the role
  carries the `direction` field, the listener on the tunnel address and the firewall rule: built, and run on synthetic
  data only so far.
- The boundary host now holds a write grant on the fabric, limited to the slots it attests.

## Assessor view (SCA-R)

AC-4 is met by one declared outside system per link, a declared direction, a write grant limited to that system's keyless
slot, and outbound reads limited to `release/` keys. SC-7 is met by the dedicated boundary host (ADR 1253 decision 2) and
an inbound port admitted only on the tunnel interface from one address. SC-8 and SC-13 follow ADR 1263: stage 2 on a
validated module for real data across an organizational boundary. SI-10 is met by the format checks, SC-5 by the rate
ceiling, and AU-10 by `adapter-attested` provenance on every inbound sample. CA-3 is met by the interconnection records of
decision 8. A compromised outside system can write only its own slot, at its declared rate, in its declared format.

## Trigger conditions for revisit

- An outside system needs to send in a format with no adapter.
- An outside system needs several goat identities on one link, for example one slot per sensor behind it.
- An outside system gains the ability to hold a goat key, so its data could be device-signed.
