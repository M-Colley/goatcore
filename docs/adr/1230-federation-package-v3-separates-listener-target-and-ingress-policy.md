# ADR 1230 — Federation package v3 signs the listener target and the ingress policy separately

| Field | Value |
|---|---|
| Status | Proposed. Designed, not built: the grammar is written in [`federation-package-v3-spec.md`](../design/federation-package-v3-spec.md); no code emits, composes or applies v3. |
| Date | 2026-12-08 |
| Deciders | maintainers |
| Repo scope | goat core (`crates/goat-federation`, `crates/goatbuilder/src/federate`, `ops/federation/vectors-v3/`, `docs/design/federation-package-v3-spec.md`) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1242](1242-a-partys-next-ca-is-announced-in-package-v2-so-its-ca-rotates-without-a-gap.md) (package v2 and its next-CA member) · [ADR 1157](1157-cross-sovereign-federation-edge-terminated.md) (one edge router per partner) · [ADR 1218](1218-peering-forwarder-when-neither-edge-accepts-inbound.md) (the peering forwarder) · [ADR 1225](1225-federation-belongs-to-goatbuilder-one-command-one-decision.md) (one command, two confirmations) · [ADR 1229](1229-a-partners-new-package-is-confirmed-within-confirmation-1.md) (a partner's new package) · [`federation-package-spec.md`](../design/federation-package-spec.md) (v1) · [`federation-package-v2-spec.md`](../design/federation-package-v2-spec.md) (v2) · [`federation-package-v3-spec.md`](../design/federation-package-v3-spec.md) (v3) · issue #438 |

## TL;DR (for a layperson)

When two organizations link their networks, one side waits for the call and the other places
it. Today the package each side signs has one field, `endpoint`, that means two things: the
address the caller dials, and a hint about which addresses may call in. The side that only
places calls has no truthful value for it, and the tool refuses to go on. Version 3 of the
package splits the two: the side that listens signs where it can be called and, separately,
which addresses may call it. The side that only calls signs neither. Missing information
always stops the link; nothing is guessed. Versions 1 and 2 stay exactly as they are, and both
sides must choose version 3 for a peering before either uses it.

## Context

In package v1, `transport_offer.endpoint` is required in every transport offer and carries two
meanings: the listener's address that the dialer uses, and, when the partner's endpoint is a
literal IPv4 address, a source hint for the listener's firewall. Issue #438 shows the cost.
For a peering where the partner listens, `goatbuilder federate allocate` renders a
`federation.toml` with `listener = false` and no `endpoint`, and phase 3 (`federate init`)
refuses it with `missing field endpoint`. A side that only dials out has no address to give,
and any value it signed would be false.

The fix cannot go into v1. A v1 reader requires `endpoint`; making it conditional changes the
meaning of v1's normative vectors and can widen the UDP port a listener or forwarder exposes
without either side noticing. It cannot go into v2 either. Package v2 is v1 plus
`identity.ca_fingerprint_next` (ADR 1242), and ADR 1242 decision 3 fixes the rule:
fields accepted before any release has emitted v2 join v2, and once a release has emitted v2,
a change needs v3 ([`federation-package-v2-spec.md`](../design/federation-package-v2-spec.md)
§7). Phase 3 emits v2 for a peering that selects it since #899, and every goatbuilder release
from v0.9.0 through v0.18.3 contains #899. Package v2 has been emitted and is closed to new
members.

The v1 agreement does not carry the endpoint at all: its `transport` holds `kind`,
`link_subnet`, `listener` and `mtu`. The listener's target and its source policy are
therefore outside the compared digest today.

## Decision

1. **v1 and v2 stay frozen.** Their grammars, emission, signatures, composition, agreement
   bytes and vectors (`ops/federation/vectors/`, `ops/federation/vectors-v2/`) do not change.
   A v1 or v2 peering behaves after this decision exactly as before it.
2. **v3 is v2 plus the listener separation.** `federation-package/v3` and
   `federation-agreement/v3` are v2 as built, including the optional
   `identity.ca_fingerprint_next` and its agreement copy, with `transport_offer.endpoint`
   removed and three listener members added: `listener_path` (`direct` or `forwarder`),
   a structured `dial_target` (address kind, address, port) and `ingress_policy`. A v3 package
   that carries `endpoint` is refused, not read.
3. **Both parties select v3 explicitly, per peering.** v1 stays the default a party emits. Both
   parties select v3 in reviewed configuration before either emits it, as v2 is selected today.
   A version is never chosen from a package's shape, from a missing field or from the
   counterparty. A mixed pair is refused at composition (`C_SPEC_MIXED`); there is no retry and
   no downgrade. Under v1 and v2, the #438 case stays refused: a dialer with no truthful
   endpoint cannot emit a v1 or v2 transport offer, and its remedy is a v3 peering.
4. **The listener signs its facts; the dialer signs none of them.** With `listener: true`, all
   three members are required. With `listener: false`, all three are absent. No endpoint is
   fabricated for either role.
5. **The agreement carries what was selected.** Listener selection is v1's rule unchanged: the
   sole listener, `parties[0]` when both offer, refused when neither does. The agreement's
   `transport` copies the selected listener's `listener_path`, `dial_target` and
   `ingress_policy`, so both sides compare them in the digest. The other party's listener
   members, when both offered, are not copied and are not a failover.
6. **Policy is declared where it is enforced.** `ingress_policy.partner` is the rule at the
   first partner-facing interface: the edge for `direct`, the forwarder's public interface for
   `forwarder`. A forwarder policy also carries `carrier_sources`, the exact addresses the edge
   sees after the forwarder's translation. A source list is never empty, and an empty list
   never means any source.
7. **A signature authenticates; it does not authorize.** `partner.mode: unrestricted` with a
   signed `reason` is in the grammar so a listener can declare it, and no build
   applies it. Applying it needs a later decision. If one is made, the authority is a local
   opt-in in reviewed configuration bound to the exact agreement digest, scoped to that
   agreement's UDP port and interface; a boolean or a version-wide switch is not enough, and
   the signed reason is evidence, not authority.
8. **Local configuration cannot override the agreed sources.** Apply requires the local source
   declaration to equal the agreement. A local policy can refuse the peering and keep the link
   down; it cannot widen or narrow the agreed rule.
9. **The first apply profile is the smallest useful one.** WireGuard, `direct`, IPv4 target,
   `addresses` mode with IPv4 sources, on a UDP port this peering alone owns, with no
   translation on the listener's side. DNS targets, IPv6, forwarders, unrestricted mode and
   `ipsec-fips` each parse where the grammar allows and are refused before apply with their
   own named finding (v3 spec §6). Each later profile is added with its own vectors and
   enforcement evidence.
10. **Rollback is stated, not assumed.** Leaving v3 means both parties select v2 or v1 again and
    sign new packages. A dialer that has no truthful endpoint cannot emit a v1 or v2 transport
    offer, so its rollback withdraws the transport offer and the link stays down until both
    sides return to v3. No endpoint is invented to keep a link up.

## Alternatives considered

- **Add the fields to v2.** Package v2 is emitted by released goatbuilder; adding members now
  would give one version string two grammars, and two parties on different releases would
  compute different digests for the same pair.
- **Make `endpoint` conditional in v1.** Breaks every existing v1 reader and changes the
  meaning of v1's normative vectors.
- **A placeholder endpoint for the dialer.** Signs false data, and a literal address can be read
  as a firewall source and open a port.
- **The signature alone authorizes unrestricted ingress.** Confuses who said it with who may
  allow it.
- **An empty source list means any.** Recreates the silent widening this decision removes
  (`peering_forwarder_peerings[].partner_sources: []` means any source today).
- **Ship every profile at once.** Takes #438 into IPsec, IPv6, forwarder and DNS behavior
  before there is enforcement evidence for any of them.

## Consequences

**Positive.** A dialer with no address of its own can join a peering once both sides select v3.
The listener's target and source policy enter the compared digest for the first time. v3
carries ADR 1242's next-CA member unchanged, so a v3 peering keeps the CA overlap.

**Negative.** Composers, the republisher and the edge roles need a third version path. A
forwarder configured with an empty `partner_sources` cannot move to v3 without listing its
sources. A v3 peering whose dialer has no address has no live v1 or v2 rollback. Issue #438
stays open until v3 is built: the grammar, composition, selection in `goatbuilder federate`,
the first apply profile and the vectors under `ops/federation/vectors-v3/` are designed, not
built.

## Assessor view (SCA-R)

The decision supports SC-7 (boundary protection) and AC-4 (information flow enforcement) by
making each source rule at the federation boundary explicit, signed and refused when absent,
and CM-3 and CM-6 by binding the rule to compared configuration that local settings can refuse
whole but never alter. Unrestricted ingress is outside the first profile and is refused at
apply. No waiver or approval system is added.

## Trigger conditions for revisit

- A contract for IPsec under v3 is proposed.
- DNS, IPv6 or forwarder profiles have enforcement evidence and planned vectors, and move into
  the supported set.
- A required source pool cannot be listed as exact addresses; CIDR sources then need their own
  decision and vectors.
- A local authorization for unrestricted ingress cannot name one peering and one agreement
  digest without ambiguity.
