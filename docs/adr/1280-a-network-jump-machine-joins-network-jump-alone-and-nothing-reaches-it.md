# ADR 1280 — A network-jump machine joins NETWORK-JUMP alone, and only where no rule reaches that group

| Field | Value |
|---|---|
| Status | Accepted (2026-11-29). Decided by the program coordinator under the maintainer delegation of that day, which asked that open decisions be made now, reversibly, for later review; the maintainer reviews it afterwards. Reverting this change returns network-jump to being refused at join-node's first phase (GB-430). Built in `crates/goatbuilder/src/joinnode.rs` and `ops/goatbuilder/targets/network-jump.yaml`; measured: the founder VM harness's `--then network-jump` leg passed on `main`, enrolled in `NETWORK-JUMP` alone (gate row J15, #1755) |
| Date | 2026-11-29 |
| Repo scope | goat core (`ops/goatbuilder/targets/network-jump.yaml`, `crates/goatbuilder/src/joinnode.rs`) |
| Supersedes | — |
| Superseded by | — |
| Amends | [ADR 1275](1275-a-machine-join-node-adds-joins-the-netbird-group-its-type-declares.md) (decision 3: the network-gear jump box, left refused there, gets its row) |
| Related | [ADR 1131](1131-network-jump-class-and-herd-gear-scope.md) (the `NETWORK-JUMP` class and its reach), [ADR 1114](1114-breakglass-node-class-and-two-path-reach.md) (the break-glass row this one is shaped like), [ADR 1183](1183-rescue-nodes-are-part-of-the-site-baseline.md) (a site declares its network-jump node) |

## TL;DR (for a layperson)

The network-gear jump box is the one machine allowed to open a console session to a site's switches and routers. An earlier decision says nothing on the goatnet's private network may connect to it. When goatbuilder adds such a machine, it must put it in the right network group, and today it refuses because no decision said which group. This decision says: the jump box joins its own group, `NETWORK-JUMP`, and nothing else, and goatbuilder adds it only where the site's rules really do let nothing connect to that group. If we had chosen differently, the jump box would either stay something a person adds by hand, or could land in a group that other machines can reach.

## Context

`join-node` phase 10 enrols a machine on the mesh with a setup key that carries its NetBird groups ([ADR 1275](1275-a-machine-join-node-adds-joins-the-netbird-group-its-type-declares.md) decision 1). A type names its groups with `mesh_groups:`; a type that names none, other than core and phone, is refused before the machine changes (GB-430). ADR 1275 decision 3 left break-glass and the network-gear jump box "as they are". Break-glass already declares `BREAKGLASS`, and `join-node` checks, before the machine changes, that the site's taxonomy has that group and that a rule lets `PLATFORM-ADMIN` reach it (GB-431). The jump box declares nothing, so it is refused (GB-430).

[ADR 1131](1131-network-jump-class-and-herd-gear-scope.md) §2 fixes the class: "Reachable by **Nothing.** The connector dials out, so no peer initiates toward it and there is no inbound rule". It initiates to `NETWORK` on tcp 22 and to `INFRA` for DNS, NTP and audit records, and it is "never ... a destination of any `all → *` rule". The taxonomy's own description says inbound from `INFRA` is "deliberately NOT declared yet ... so the class is fail-closed until it does". So break-glass's check (an admin can reach the group) cannot be the jump box's: for this group, any inbound rule is the fault.

`join-node` already finishes the jump box without the mesh: its type says `reach: declared`, and phases 11 to 14 run at the LAN or out-of-band address its site declares in the type's inventory, never at its mesh address (GB-432).

## Decision

1. **The network-jump type declares `mesh_groups: [NETWORK-JUMP]`.** `join-node` phase 10 mints its setup key with exactly `PREFIX-NETWORK-JUMP` for the machine's scope, and no other group: never the founder peer's groups, never `P2P`. Only the network-jump type may declare `NETWORK-JUMP`, as only break-glass may declare `BREAKGLASS`.
2. **It is enrolled only where nothing reaches the group.** Before the machine changes, at the run's first phase, `join-node` refuses (GB-431) unless the site's taxonomy has a `NETWORK-JUMP` group and no rule of the site's rule intents names `NETWORK-JUMP` as a destination, whatever its action, protocol, ports or direction, and no rule that is bidirectional, or leaves `bidirectional` out (the ACL play applies such a rule both ways), names it as a source. A scope-qualified name (`HOST:NETWORK-JUMP`) is another scope's group and is not read. A drop rule naming it counts too: the check reads the declaration, and a declaration that mentions the group as a destination is not the one ADR 1131 describes.
3. **It is finished at its declared address.** The type keeps `reach: declared`. Nothing here changes GB-432.
4. **Its outbound rules are the site's.** The rules that let the machine reach `NETWORK` on tcp 22 and `INFRA` on the management plane are the site's own intents (ADR 1129). `join-node` does not require them: a group with no rules reaches nothing, so enrolling into it grants nothing (ADR 1275 decision 5). The machine's acceptance rows show whether it can reach its gear.
5. **The connector's image is the deployment's.** The herd connector the type runs serves network gear a deployment owns, and goatcore ships no image for it. Each deployment declares `herd_connector_image`, pinned by its index digest, in its own overlay's group_vars; a machine without it, or with the role's placeholder, is refused before it changes (GB-414, unchanged). The public tree's VM run keeps the pause image, pinned by its digest, as a stand-in, and says so in its record; the gate rows say the connector itself is not built in public. No public build of the connector is planned by this decision.

## Alternatives considered

- **Keep it refused until a broader joining-tier ruling.** ADR 1131 already fixes the group and its reach, so waiting decides nothing new and leaves the jump box a hand step. Rejected.
- **Use break-glass's check (`PLATFORM-ADMIN` reaches it on tcp 22).** It would require the very inbound rule ADR 1131 forbids. Rejected.
- **A temporary admin rule during the join only.** Considered for the joining question in November and set aside for finishing at the declared address, which needs no rule. Rejected.
- **Require the outbound rules before enrolling.** Safe, but it ties `join-node` to the shape of a site's gear rules, which ADR 1131 leaves to the site. The acceptance rows show it instead. Rejected.

## Consequences

**Positive.**
- `join-node` can build the jump box end to end on a site whose taxonomy has the group.
- A site whose rules let something reach `NETWORK-JUMP` is refused before the machine changes, naming the rule, so a mistaken inbound rule is found at the join and not after.

**Negative.**
- When ADR 1131's open item lands (inbound from `INFRA` on the connector's control port), the check in decision 2 refuses every site that declares it, until this decision is amended to allow exactly that port.
- A site's taxonomy must carry `NETWORK-JUMP`. A goatlite's rendered taxonomy does not yet.
- A jump box runs only where its deployment supplies the connector's image; the public CI tier proves the machine around a stand-in, not the connector.

## Assessor view (SCA-R)

Access control by group membership (AC-3, AC-4, AC-6): the jump box's reach comes from one declared group, named in a reviewed type file, and its enrolment is refused unless the site's declared rules leave that group unreachable, as ADR 1131 requires. Configuration management (CM-2, CM-3) holds the group in the type file and the refusal in code with tests. The residual risk is a rule that reaches the group under a name the check does not read, such as another scope's qualified group; the ACL assertions (ADR 1126) remain the control for the applied ACL. No waiver is needed.

## Trigger conditions for revisit

- ADR 1131's open item lands and declares an inbound port from `INFRA` to `NETWORK-JUMP`.
- A jump box needs a second group, or one group per piece of gear.
- The connector gets a public build: decision 5 is then amended to name it.
- The maintainer's review of the 29 Nov delegated decisions changes this one.
