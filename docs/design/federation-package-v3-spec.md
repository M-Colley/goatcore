# Federation package v3

Package v3 is version 2 ([`federation-package-v2-spec.md`](federation-package-v2-spec.md)) with
the transport offer's `endpoint` replaced by three members that separate where a listener is
dialed from which sources may reach it (ADR 1230). Everything this document does not change is
v2's text, rule for rule, and through v2 it is v1's
([`federation-package-spec.md`](federation-package-spec.md)): the grammar, the canonical form
(§4), the signature (§5), the binding over an authenticated channel (§5.1), composition (§6 to
§9), the vectors' conventions (§10), and v2's `identity.ca_fingerprint_next` with its agreement
copy and findings. The texts and vectors of v1 and v2 are unchanged. v1 remains the version a
party emits unless it selects another.

**Status.** Designed, not built. Nothing parses, emits, composes or applies v3: not
`crates/goat-federation`, not `goatbuilder federate`, not the Go reference implementation, not
the partner bundle. The vectors of §7 are planned under `ops/federation/vectors-v3/` and do not
exist. A v2 build refuses a v3 pair with `C_SPEC_PIN`, as
`../../ops/federation/vectors-v2/refuse-both-v3` shows.

## 1. Versions

- A v3 package declares `"spec":"federation-package/v3"`.
- A v3 agreement declares `"spec":"federation-agreement/v3"`.
- A pair is composed under one version. Both parties select v3 in reviewed configuration before
  either emits it (ADR 1230 decision 3). In `goatbuilder federate` that is designed as
  `peerings[].package: v3`, beside the `v2` value built today.

## 2. The transport offer

`transport_offer` keeps `listener`, `public_key`, `proposed_link_subnet` and `measured_mtu` with
their v1 rules. It loses `endpoint` and gains three members whose presence `listener` decides:

| `listener` | `listener_path` | `dial_target` | `ingress_policy` |
|---|---|---|---|
| `true` | required | required | required |
| `false` | absent | absent | absent |

A missing required member is `M_MISSING_MEMBER` at its path, as in v1. A listener-only member on
a dialer is `M_NOT_APPLICABLE`. `endpoint` in a v3 transport offer is `M_ENDPOINT_IN_V3`: it is
refused, never read as a target and never passed over as an unknown member.

`dial_target`, `ingress_policy` and `ingress_policy.partner` are closed objects: a member these
tables do not name is `M_UNKNOWN_MEMBER`. Every other object keeps v2's rule.

### 2.1 `listener_path`

A string, exactly `direct` or `forwarder`; another value is `M_LISTENER_PATH`. `direct` means the
dialer reaches the listener's edge. `forwarder` means it reaches a peering forwarder (ADR 1218)
that relays to the edge.

### 2.2 `dial_target`

```json
{"address":"198.51.100.20","address_kind":"ipv4","port":51820}
```

| Member | Rule |
|---|---|
| `address_kind` | `dns`, `ipv4` or `ipv6` |
| `address` | the canonical text of a value of that kind (§3) |
| `port` | integer, 1 to 65535 |

An `address_kind` outside the three, an `address` that matches no grammar of §3, or a port out of
range is `M_DIAL_TARGET` at that member. An address valid under one grammar but not the declared
kind's is `M_ADDRESS_KIND` at `dial_target.address`.

### 2.3 `ingress_policy`

```json
{
  "carrier_sources": ["192.0.2.81"],
  "partner": {"addresses": ["198.51.100.44"], "mode": "addresses"}
}
```

`partner` is required: the source rule at the first partner-facing interface, the edge for
`direct` and the forwarder's public interface for `forwarder`.

| `partner.mode` | Requires | Forbids | Means |
|---|---|---|---|
| `addresses` | `addresses` | `reason` | only these exact sources reach the peering's UDP port |
| `unrestricted` | `reason` | `addresses` | any source; refused at apply (§6) |

`carrier_sources` is required for `forwarder` and forbidden for `direct`. It lists the exact
sources the edge sees after the forwarder's translation, and has no unrestricted form. A member
forbidden by the path or the mode is `M_NOT_APPLICABLE`; another `mode` value is
`M_INGRESS_MODE`.

`partner.addresses` and `carrier_sources` are non-empty (`M_EMPTY_SET_ARRAY` otherwise), hold
addresses of §3 only (`M_SOURCE_ADDRESS` otherwise: no DNS names, no CIDR), and are strictly
ascending by UTF-16 code unit with no duplicate (`M_SOURCE_ORDER` otherwise). Unlike v1's
`release` and `transports`, which the composer normalizes, these lists are refused when unsorted:
the signer sorts them, and a reader never repairs signed bytes.

`reason` is a string of 1 to 512 UTF-8 bytes, with no code point U+0000 to U+001F or U+007F to
U+009F and no leading or trailing space; it is compared as signed, never trimmed or normalized.
Another value is `M_REASON`.

## 3. Address text

Address grammar is exact and numeric, so every implementation agrees without a library's
`is_global` or `is_private`.

- **IPv4.** Four decimal octets 0 to 255, no leading zero. Valid from `1.0.0.0` to
  `223.255.255.255`, except `0.0.0.0/8`, `127.0.0.0/8` and `169.254.0.0/16`. `169.254.0.0/16` is
  valid in `carrier_sources` only, where a forwarder's carrier link lives.
- **IPv6.** Lower-case RFC 5952 text, the input equal to its own rendering; no zone, brackets,
  port or dotted suffix. Valid in `2000::/3` and `fc00::/7`, and `fe80::/10` in `carrier_sources`
  only. Refused everywhere: `::/96`, `::ffff:0:0/96`, `::ffff:0:0:0/96`, `64:ff9b::/96`,
  `64:ff9b:1::/48`, `2001::/32` and `2002::/16`, since an embedded IPv4 address makes the source
  rule ambiguous.
- **DNS.** An ASCII A-label host name of 1 to 253 bytes, two or more labels of 1 to 63 bytes from
  `a-z`, `0-9` and interior `-`, no trailing dot; the last label holds at least one letter, so no
  name reads as an IPv4 address. Readers do no IDNA mapping, case folding or lookup.

The documentation ranges `192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24` and `2001:db8::/32`
are valid in a package so examples and vectors stay synthetic; apply refuses them (§6).

## 4. The agreement

The v3 agreement is the v2 agreement with three differences:

- `spec` is `federation-agreement/v3`;
- `transport`, when present, adds `listener_path`, `dial_target` and `ingress_policy`, copied
  verbatim from the selected listener's offer, the source lists in their signed order;
- each `parties[n]` keeps v2's `ca_fingerprint_next` rule.

Listener selection is v1's §7 rule unchanged: the sole listener, `parties[0]` when both offer,
`C_NEITHER_LISTENER` when neither does. When both offer, the other party's listener members are
not copied and are not a failover; changing listener takes new packages and a new agreement.
Because the target and policy are in the agreement, they are in the digest: two sides whose
digests match have agreed where the dialer calls and which sources the listener admits.

v3 composes `wireguard` only. A pair whose selected `transport.kind` is another is refused
before any agreement is written: `C_V3_TRANSPORT`. An `ipsec-fips` peering stays on v1 or v2.

## 5. Routing

v2's §4 applies with three versions. Signatures are verified first (step 0), since `spec` is a
claim of an unauthenticated package until then and is inside the signed bytes. Then:

1. both v1, both v2 or both v3: the pair is composed by that version's rules exactly;
2. any two different supported versions: `C_SPEC_MIXED`, before any agreement is written;
3. any other version: `C_SPEC_PIN`.

There is no retry and no downgrade. A package relabelled to another version after signing fails
step 0 with `C_SIGNATURE`.

## 6. Findings

| Finding | Where | When |
|---|---|---|
| `M_ENDPOINT_IN_V3` | `transport_offer.endpoint` | a v3 transport offer carries v1's `endpoint` |
| `M_NOT_APPLICABLE` | the member | a listener member on a dialer; `carrier_sources` on `direct`; `reason` under `addresses`; `addresses` under `unrestricted` |
| `M_UNKNOWN_MEMBER` | the member | a member not named in `dial_target`, `ingress_policy` or `partner` |
| `M_LISTENER_PATH` | `transport_offer.listener_path` | not `direct` or `forwarder` |
| `M_DIAL_TARGET` | the `dial_target` member | kind not one of three, address in no grammar of §3, port out of range |
| `M_ADDRESS_KIND` | `transport_offer.dial_target.address` | the address is valid but not of the declared kind |
| `M_INGRESS_MODE` | `transport_offer.ingress_policy.partner.mode` | not `addresses` or `unrestricted` |
| `M_SOURCE_ADDRESS` | the list element | not an address valid for that list (§3) |
| `M_SOURCE_ORDER` | the list element | the first duplicate, or the right-hand entry of the first descending pair, whichever has the lower index |
| `M_REASON` | `transport_offer.ingress_policy.partner.reason` | outside §2.3's text rule |
| `C_V3_TRANSPORT` | `transport.kind` | the selected transport is not `wireguard` |
| `C_SPEC_MIXED`, `C_SPEC_PIN` | `spec` | as v2 §5, with three versions |

`M_MISSING_MEMBER` and `M_EMPTY_SET_ARRAY` keep v1's meaning at the new paths.

Apply runs after composition, on one side's agreement and host, and refuses before it renders
anything. The first profile it supports is WireGuard, `direct`, an IPv4 target assigned to the
named ingress interface with the target port equal to the WireGuard listen port, `addresses` mode
with IPv4 sources, a UDP port this peering alone owns, and no translation on the listener's side.
The firewall rule is read back after loading and compared by meaning, not by hash. Every other
case has its own refusal:

| Apply finding | When |
|---|---|
| `A_DOCUMENTATION_ADDRESS` | a target or source in a documentation range |
| `A_POLICY_MISMATCH` | the local source declaration differs from the agreement, wider or narrower |
| `A_UNRESTRICTED_UNSUPPORTED` | `partner.mode` is `unrestricted` |
| `A_DNS_UNSUPPORTED` | `dial_target.address_kind` is `dns` |
| `A_IPV6_UNSUPPORTED` | an IPv6 target or source |
| `A_FORWARDER_UNSUPPORTED` | `listener_path` is `forwarder` |
| `A_LISTENER_TRANSLATION` | the target address or port is translated before the WireGuard socket |
| `A_SOURCE_UNVERIFIED` | the dialer's sources after its own NAT are not shown complete and stable for the term |
| `A_PORT_OWNERSHIP` | another listener, peering, published container port or DNAT rule can use the port, or ownership cannot be read |
| `A_ENFORCEMENT_MISMATCH` | the rule read back after loading differs from the agreement |

## 7. Vectors

Planned, not built, under `ops/federation/vectors-v3/`, with v2's conventions (§6 of v2: the
evaluation date in `now.txt`, the test keys `../vectors/testkeys/`, no trailing newline, a
refusal asserted by the rule that fired):

- composing pairs: a dialer with a `direct` IPv4 listener; both listeners, `parties[0]` selected
  and the other's members not copied; a `forwarder` listener with `carrier_sources`; v2's next CA
  on one side and on both, so the digest moves with the CA set;
- refusal pairs: v1 with v3 and v2 with v3 (`C_SPEC_MIXED`); a v2 package relabelled v3 after
  signing (`C_SIGNATURE`); neither listener; a pair selecting `ipsec-fips` (`C_V3_TRANSPORT`);
- single packages, one per row of §6's first table, including a listener missing each member,
  a dialer carrying `dial_target`, a stray `endpoint`, `address_kind: dns` with an IPv4 address,
  each invalid address form of §3, and unsorted, duplicated and empty source lists;
- apply fixtures for each apply finding, run against the agreement of a composing pair.

The v1 and v2 vectors stay byte-identical and keep their expected results.
