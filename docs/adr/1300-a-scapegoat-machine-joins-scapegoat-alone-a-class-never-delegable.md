# ADR 1300 — A scapegoat machine joins SCAPEGOAT alone, a class that is never delegable

| Field | Value |
|---|---|
| Status | Accepted (2026-12-07). Reverting this change returns scapegoat to being refused at join-node's first phase (GB-430). Built in `ops/goatbuilder/targets/scapegoat.yaml`, `crates/goatbuilder/src/joinnode.rs` and `ops/ansible/netbird_acl_taxonomy.yml`; not measured |
| Date | 2026-12-05 |
| Repo scope | goat core (`ops/goatbuilder/targets/scapegoat.yaml`, `crates/goatbuilder/src/joinnode.rs`, `ops/ansible/netbird_acl_taxonomy.yml`); each deployment's rule intents hold the class's rules |
| Supersedes | — |
| Superseded by | — |
| Amends | [ADR 1275](1275-a-machine-join-node-adds-joins-the-netbird-group-its-type-declares.md) (a row 2g for the scapegoat type; 2e's reserved tiers gain `SCAPEGOAT`) |
| Related | [ADR 1275](1275-a-machine-join-node-adds-joins-the-netbird-group-its-type-declares.md) 2a and 2f (the simple boundary's and the vendor gateway's classes, whose shape this one takes), [ADR 1284](1284-a-first-bite-machine-joins-first-bite-alone-a-class-never-delegable.md) (first-bite's class, decided the same way), [ADR 1219](1219-peering-edge-on-the-mesh-reaches-only-the-core-router.md) (`PEERING-EDGE`'s outbound rules), [ADR 1216](1216-net-engineer-group-and-edge-server-class.md) (`EDGE-SERVER`, delegable) |

## TL;DR (for a layperson)

A scapegoat is a small machine that talks to a sensor on the goatnet's behalf: some sensors send nothing until something speaks to them first, and the scapegoat is that something. When goatbuilder adds a scapegoat to a goatnet, the machine must join the right group on the private network, and today goatbuilder refuses because no decision said which group. This decision gives it its own group, `SCAPEGOAT`, which only scapegoat machines join and only the operator may enrol. The group may reach the goatnet's data fabric and its name server, and only an administrator may connect to it. If we had chosen differently, a machine that talks to an outside system could be enrolled by a site's own staff, or share a group whose rules were written for other machines.

## Context

`join-node` phase 10 enrols a machine on the mesh with a setup key that carries the NetBird groups its type declares (`mesh_groups:`, [ADR 1275](1275-a-machine-join-node-adds-joins-the-netbird-group-its-type-declares.md) decision 1). A type that declares none, other than core and phone, is refused before the machine changes (GB-430). The scapegoat type (`ops/goatbuilder/targets/scapegoat.yaml`) declares none, because ADR 1275 has no row for it.

A scapegoat machine holds one session with a sensor outside NetBird, on its own wired interface, and hands what the sensor sends to the goatnet. So, like the vendor gateway (2f), it talks to a system the goatnet does not control, and it needs the core router's fabric port and the mesh nameserver outbound and nothing else on the mesh. 2a, 2b, 2f and ADR 1284 settled the same question for four other types the same way: a node class of its own, never delegable, declared by that one type only, its rules in each deployment's intents, and the public `zagros` taxonomy listing the class with no rules, so a site without them refuses the join (GB-431). `join-node` already enforces that form (`DECLARABLE_GROUPS`, `RESERVED_GROUPS` and the GB-431 checks in `crates/goatbuilder/src/joinnode.rs`).

## Decision

1. **The site's taxonomy gains a node class `SCAPEGOAT`, never delegable.** No custodian self-service: like `VENDOR-GATEWAY`, `TAP` and `BREAKGLASS`, only the operator enrols it, through `join-node`.
2. **Its reach is `VENDOR-GATEWAY`'s.** It initiates only to the core router's fabric port (tcp 7447) and to the mesh nameserver (udp 5353). Nothing on the mesh initiates toward it except `PLATFORM-ADMIN` on tcp 22, which is how `join-node` finishes it in phases 11 to 14 and how `doctor --target scapegoat --live` will read it (that row is not built). It has no lateral reach and is never a `P2P` destination. Its sensor link is on its own interface and is not a NetBird rule.
3. **The scapegoat type declares `mesh_groups: [SCAPEGOAT]`, and only that type may declare it.** `join-node` phase 10 mints its setup key with exactly `PREFIX-SCAPEGOAT` for the machine's scope, and no other group. `SCAPEGOAT` joins ADR 1275 2e's reserved tiers, so no overlay's type may declare it.
4. **The rules are each deployment's.** Each deployment's rule intents carry them, as they carry `VENDOR-GATEWAY`'s. The public `zagros` taxonomy lists the class with no rules, so a site whose intents lack them fails closed. Before the machine changes, `join-node` refuses unless the site's taxonomy has the group and a one-way rule of its intents lets `PLATFORM-ADMIN` reach it on SSH (GB-431, the check 2a, 2b and 2f use).
5. **What it may publish stays the fabric's rules.** This class grants transport to the core router only. Which keys a scapegoat may write, and who may read them, are the fabric's write and read rules. Nothing here grants a key or a reader.

## Alternatives considered

- **`VENDOR-GATEWAY`, as it stands.** It has the same reach, but 2f reserves it to the vendor-gateway type, and `join-node` holds one type to each such class, so its members could no longer be read as vendor gateways. Rejected for a class of the same shape that only scapegoat declares.
- **`EXTERNAL-KID` or `KID`.** Delegable gear classes, whose rules are whatever a site's gear intents give every member, which may include reach a scapegoat does not need. Rejected, for 2a's and 2f's reason: a machine that talks to a system outside the goatnet holds neither a delegable class nor reach it does not need.
- **`EDGE-SERVER` (ADR 1216).** It opens no fabric port, and it is delegable. Rejected.

## Consequences

**Positive.**
- `join-node` can build a scapegoat end to end, on a site whose intents carry the class's rules.
- Every member of `SCAPEGOAT` is a scapegoat machine, so its rules and its acceptance rows can be read as the scapegoat's.

**Negative.**
- A deployment must write `SCAPEGOAT`'s rules before it can join a scapegoat; until then its run is refused (GB-431).
- One more class in every site's taxonomy.
- `join-node` checks that the admin's one-way SSH rule exists, not that the site's intents grant nothing more. The narrowing check and the ACL assertions hold the applied ACL to decision 2.

## Assessor view (SCA-R)

Access control by group membership (AC-3, AC-4, AC-6): a scapegoat's reach comes from one declared group, named in a reviewed type file, which only that type may declare and only the operator may enrol (AC-2). Its enrolment is refused unless the site's declared rules give an administrator its one way in. Configuration management (CM-2, CM-3) holds the group in the type file and the refusals in code with tests. Information flow to the fabric stays under the fabric's own write and read rules (AC-4), unchanged here. The residual risk is a site's rules for the class granting more than decision 2 describes; the narrowing check and the ACL assertions (ADR 1126) remain the control for the applied ACL. No waiver is needed.

## Trigger conditions for revisit

- A scapegoat needs a second group, or a site wants one group per sensor.
- A scapegoat needs reach on the mesh beyond the core router's fabric port and the nameserver.
