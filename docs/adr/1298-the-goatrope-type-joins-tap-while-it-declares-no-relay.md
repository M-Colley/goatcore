# ADR 1298 — The goatrope type joins TAP while it declares no relay

| Field | Value |
|---|---|
| Status | Proposed (2026-12-05). Becomes Accepted in the change that lets the goatrope type declare `TAP` |
| Date | 2026-12-05 |
| Repo scope | goat core |
| Amends | [ADR 1275](1275-a-machine-join-node-adds-joins-the-netbird-group-its-type-declares.md) (rows 2b and 2e: `TAP` is no longer the network-tap type's alone, and so is the one reserved tier two of goatcore's types declare) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1257](1257-every-machine-kind-is-a-goatbuilder-build-target-type-declared-as-data.md) (target types as data), [`../design/goatbuilder-build-targets.md`](../design/goatbuilder-build-targets.md) (the network tap, the goatrope type) |

## TL;DR (for a layperson)

A goatrope machine sits beside one network link, records it, and picks out the messages it is told to, which it decodes and sends on to a named receiver. That is a network tap that also forwards what it finds, so it gets the network tap's place on the goatnet's private network: only operators may add one, administrators and the core servers may reach it, and it may reach only the core servers. goatrope can also act as a relay, letting machines elsewhere on the goatnet send traffic onto the link. That gives outsiders a way into the link, so a goatrope machine that declares a relay is refused until a later decision gives relays their own group. Had we chosen a new group now, every deployment would have to write rules for a group whose reach is the same as the tap's.

## Context

ADR 1275 makes each machine type declare the one NetBird group `join-node` enrols it in. Row 2b gave the network-tap type the class `TAP`: never delegable, `INFRA` and `PLATFORM-ADMIN` reach it, and it initiates only to `INFRA` on the management plane. It also says that only the network-tap type may declare `TAP`.

goatrope (its own repository, release 0.4.1) has three roles: **tap** (records the link, listening or inline), **decode-and-send** (extracts named datagrams from the tap's copy, optionally decodes or converts them, and sends them to a UDP, TCP or HTTP destination or a file) and **relay** (remote machines exchange the UDP datagrams and TCP connections its rules name with machines on the link, over the mesh or a dedicated tunnel to a boundary point).

The goatrope target type (`ops/goatbuilder/targets/goatrope.yaml`) is a machine that runs goatrope's tap and decode-and-send roles. A machine that declares only the tap is a network-tap, and `join-node` refuses it as a goatrope machine. A type that declares no group is refused at `join-node`'s first phase (GB-430).

## Decision

1. **The goatrope type declares `mesh_groups: [TAP]`.** The class, its reach and its rule intents are 2b's, unchanged. A machine of the type has exactly the network tap's reach. Operators enrol it, because it sees a whole link. `INFRA` and `PLATFORM-ADMIN` reach it, so `join-node` finishes it over the mesh. It initiates only to `INFRA`, which is where decode-and-send delivers.
2. **2b's last rule changes from "only that type may declare it" to "only the network-tap and goatrope types may declare it".** `TAP` stays one of goatcore's reserved tiers (2e): an overlay's type never declares it. 2e says the reserved tiers "are the groups goatcore's own types declare, each for its one type"; `TAP` is the exception, declared by the network-tap and goatrope types.
3. **The goatrope type declares no relay.** `join-node` refuses, before any phase, a goatrope machine whose goatrope declaration holds a `[relay]` table. A relay accepts traffic from named mesh peers and sends it onto the link. That reach into a link is not `TAP`'s, and it is not decided here. A relay row of ADR 1275 decides it, with its own class and rule intents.
4. **In listen mode the machine still sends no frame on its tap ports.** Decode-and-send reaches its destinations through the management interface, and in listen mode the tap ports' egress is dropped, so `doctor --target`'s listen-mode check applies to a goatrope machine unchanged.

## Alternatives considered

- **A new never-delegable class for the type (`ROPE`), as 2a and 2f did.** It is the right shape for a machine whose reach differs from every existing class. Without a relay, this machine's reach is the same as `TAP`'s, so a new class would duplicate the tap's rules in every deployment's intents and leave a second place for them to drift apart. Rejected while the type declares no relay. It is the likely answer for a relay.
- **Allow the relay under `TAP`.** Remote peers would then reach the machine on the relay's ports and, through it, the link. `TAP`'s rules do not admit that, so a deployment would either widen `TAP` for every network tap or have its relay fail closed with no declared reason. Rejected.
- **`EDGE-SERVER`.** Rejected for 2b's reason: it is delegable, and this machine sees a whole link.

## Consequences

- A goatrope machine joins wherever a site's rule intents already carry `TAP`'s rules, with no new intents. Where they do not, its run is refused (GB-431), as a network tap's is.
- A deployment whose decode-and-send destination is outside `INFRA` has that traffic dropped by its own ACL. The type's acceptance row (a numbered feed reaching its destination in full) shows the drop before the machine is called working.
- `join-node`'s declarable groups gain `TAP` for the goatrope type, with the test that keeps every other type from declaring it.
- Relay is designed in goatrope and not built in goatbuilder: no goatrope machine is enrolled with a relay until its row is decided.

## Assessor view (SCA-R)

Access control by group membership (AC-3, AC-4, AC-6) is unchanged: the goatrope machine gets an existing reviewed class whose rules already apply to the network tap, and a reviewed type file names it (CM-2, CM-3). The one capability that would widen reach, the relay, is refused before the machine changes, so no machine holds reach its class does not grant. Operator-only enrolment holds, because `TAP` is never delegable. The acceptance rows (CA-7) check that the machine is in exactly its group and sends no frame on its tap ports. No waiver is needed.

## Trigger conditions for revisit

- A goatrope relay is wanted on a goatnet: a new row of ADR 1275 gives it a class, and this decision's refusal of `[relay]` is lifted for that class only.
- `TAP`'s rules are narrowed or widened for the network tap: the goatrope type moves with them, or gets its own class if the two must differ.
- This decision is reversed: the goatrope type returns to declaring no group (GB-430).
