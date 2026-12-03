# ADR 1284 — A first-bite machine joins FIRST-BITE alone, a class that is never delegable

| Field | Value |
|---|---|
| Status | Accepted (2026-12-03). Decided by the program coordinator under the maintainer delegation of 29 Nov 2026, which asked that open decisions be made now, reversibly, for later review; the maintainer reviews it afterwards. Reverting this change returns first-bite to being refused at join-node's first phase (GB-430). Built in `ops/goatbuilder/targets/first-bite.yaml`, `crates/goatbuilder/src/joinnode.rs` and `ops/ansible/netbird_acl_taxonomy.yml`; not measured |
| Date | 2026-12-03 |
| Repo scope | goat core (`ops/goatbuilder/targets/first-bite.yaml`, `crates/goatbuilder/src/joinnode.rs`, `ops/ansible/netbird_acl_taxonomy.yml`); each deployment's rule intents hold the class's rules |
| Supersedes | — |
| Superseded by | — |
| Amends | [ADR 1275](1275-a-machine-join-node-adds-joins-the-netbird-group-its-type-declares.md) (row 2c, first-bite, left open there, is decided; 2e's reserved tiers gain `FIRST-BITE`) |
| Related | [ADR 1275](1275-a-machine-join-node-adds-joins-the-netbird-group-its-type-declares.md) 2a and 2b (the simple boundary's and the tap's classes, which this one is shaped like), [ADR 1216](1216-net-engineer-group-and-edge-server-class.md) (`EDGE-SERVER`, delegable), ADR 1116 (the gear classes `KID` and `SENSOR-FEED`), ADR 1270 (proposed: first-bite as the home of capture) |

## TL;DR (for a layperson)

first-bite is a program that reads messages captured from a network cable, decodes them with a dictionary, and passes them on. When goatbuilder adds a machine that runs it to a goatnet, the machine must join the right group on the private network, and today goatbuilder refuses because no decision said which group. This decision gives first-bite its own group, `FIRST-BITE`, which only first-bite machines join and only the operator may enrol. The group may send what it decodes to the goatnet's data fabric and reach the core services, and only an administrator may connect to it. If we had chosen differently, a machine that sees everything on a cable could be enrolled by a site's own staff, or share a group whose rules were written for other devices.

## Context

`join-node` phase 10 enrols a machine on the mesh with a setup key that carries the NetBird groups its type declares (`mesh_groups:`, [ADR 1275](1275-a-machine-join-node-adds-joins-the-netbird-group-its-type-declares.md) decision 1). A type that declares none, other than core and phone, is refused before the machine changes (GB-430). The first-bite type (`ops/goatbuilder/targets/first-bite.yaml`) declares none, because ADR 1275 left its row, 2c, open: "The row waits for ADR 1270's decision on capture, and must not contradict it." 2c's options were `KID`, ADR 1116's appliance that fronts devices which do not speak fabric, with `SENSOR-FEED`'s reach, and the tap's class from 2b.

A first-bite machine captures one link on a local interface, which is not the mesh, and decodes what it captures with a declared dictionary. Its decoded messages, and under ADR 1270 its capture slices, go onto the fabric through the core router. So it needs the fabric's port outbound, which `TAP` does not open. Like a tap, it holds the content of a whole link, which is why 2b made `TAP` operator-enrolled.

2a and 2b settled the same question for two other types the same way: a node class of its own, never delegable, declared by that one type only, its rules in each deployment's intents, and the public `zagros` taxonomy listing the class with no rules, so a site without them refuses the join (GB-431). `join-node` already enforces that form for `SIMPLE-BOUNDARY` and `TAP` (`DECLARABLE_GROUPS`, `RESERVED_GROUPS` and the GB-431 checks in `crates/goatbuilder/src/joinnode.rs`).

## Decision

1. **The site's taxonomy gains a node class `FIRST-BITE`, never delegable.** No custodian self-service: like `TAP`, `BREAKGLASS` and `NETWORK-JUMP`, only the operator enrols it, through `join-node`.
2. **Its reach is `KID`'s, with an administrator's way in.** It initiates only to the core router's fabric port, where it publishes, and to `INFRA` on the management plane, the mesh nameserver included: `SENSOR-FEED`'s "Publish + INFRA". Nothing on the mesh initiates toward it except `PLATFORM-ADMIN` on tcp 22, which is how `join-node` finishes it in phases 11 to 14 and how `doctor --target first-bite --live` reads it. It has no lateral reach and is never a `P2P` destination. Its capture interface is local and is not a NetBird rule.
3. **The first-bite type declares `mesh_groups: [FIRST-BITE]`, and only that type may declare it.** `join-node` phase 10 mints its setup key with exactly `PREFIX-FIRST-BITE` for the machine's scope, and no other group. `FIRST-BITE` joins ADR 1275 2e's reserved tiers, so no overlay's type may declare it.
4. **The rules are each deployment's.** Each deployment's rule intents carry them, as they carry `SIMPLE-BOUNDARY`'s and `TAP`'s. The public `zagros` taxonomy lists the class with no rules, so a site whose intents lack them fails closed. Before the machine changes, `join-node` refuses unless the site's taxonomy has the group and a one-way rule of its intents lets `PLATFORM-ADMIN` reach it on SSH (GB-431, the check 2a and 2b use).
5. **What it may publish stays the fabric's rules.** This class grants transport to the core router only. Which keys a first-bite machine may write, and who may read them, are the fabric's write and read rules, which ADR 1270 sets if it is accepted. Nothing here grants a key or a reader.
6. **First-bite on a tap keeps the tap's class.** Where first-bite runs on a network-tap machine as a component the tap may run (`may_run:`), the machine stays in `TAP`, which opens no fabric port. There it hands decoded messages only to software on its own machine, 2c's second option. This decision covers machines of the first-bite type.

## Alternatives considered

- **`KID`, as it stands (2c's recommendation).** It has the right reach, but it is ADR 1116's gear class for every appliance that fronts devices, so the group could not be first-bite's alone. Its rules would be whatever a site's gear intents give every `KID`, which may include sensor-side reach a decoder does not need. Rejected for a class with `KID`'s reach that only first-bite declares.
- **`TAP`, 2c's second option.** Operator-enrolled, but it opens no fabric port, so a first-bite machine could not publish what it decodes. Rejected for a machine of the first-bite type; kept where first-bite runs on a tap (decision 6).
- **`EDGE-SERVER` (ADR 1216).** It opens no fabric port, and it is delegable, so a site network administrator could enrol a machine that reads a whole link. Rejected.
- **Wait for ADR 1270.** ADR 1270 decides the fabric's keys and readers for capture, not the mesh tier. Decision 5 leaves those to it, so waiting decides nothing this decision needs, and it leaves J20's join refused. Rejected.

## Consequences

**Positive.**
- `join-node` can build a first-bite machine end to end, on a site whose intents carry the class's rules, once the type, taxonomy and checks are built.
- Every member of `FIRST-BITE` is a first-bite machine, so its rules and its acceptance rows can be read as first-bite's.

**Negative.**
- A deployment must write `FIRST-BITE`'s rules before it can join a first-bite machine; until then its run is refused (GB-431).
- One more class in every site's taxonomy.
- If ADR 1270 is rejected and first-bite publishes nothing, the fabric port opens a path nothing uses; decision 2 is then narrowed by amendment.

## Assessor view (SCA-R)

Access control by group membership (AC-3, AC-4, AC-6): a first-bite machine's reach comes from one declared group, named in a reviewed type file, which only that type may declare and only the operator may enrol (AC-2, account management). Its enrolment is refused unless the site's declared rules give an administrator its one way in. Configuration management (CM-2, CM-3) holds the group in the type file and the refusals in code with tests. Information flow to the fabric stays under the fabric's own write and read rules (AC-4), unchanged here. The residual risk is a site's rules for the class granting more than decision 2 describes; the narrowing check and the ACL assertions (ADR 1126) remain the control for the applied ACL. No waiver is needed.

## Trigger conditions for revisit

- ADR 1270 is decided: if first-bite publishes nothing onto the fabric, decision 2 drops the fabric port.
- A first-bite machine needs a second group, or a site wants one group per dictionary or per link.
- The maintainer's review of the decisions made under the 29 Nov delegation changes this one.
