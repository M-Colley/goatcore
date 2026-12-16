# ADR 1348 — Platform admins reach a goatnet's jump box on SSH only, through the ACCESS-JUMP group

| Field | Value |
|---|---|
| Status | Accepted (2026-12-16, maintainer). Built in `ops/ansible/netbird_acl_taxonomy.yml` (`_default`), `ops/warrant/port-sets.yaml` (`shell`) and `ops/scripts/goatlite-render.py`; tested by `tests/test_goatlite_render_acl.py` |
| Date | 2026-12-16 |
| Repo scope | goat core (`ops/ansible/netbird_acl_taxonomy.yml`, `ops/warrant/port-sets.yaml`, `ops/scripts/goatlite-render.py`) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1131](1131-network-jump-class-and-herd-gear-scope.md) (`NETWORK-JUMP`, which nothing reaches), [ADR 1280](1280-a-network-jump-machine-joins-network-jump-alone-and-nothing-reaches-it.md) (join-node's check that nothing reaches `NETWORK-JUMP`), [ADR 1114](1114-breakglass-node-class-and-two-path-reach.md) (the break-glass tier), [ADR 1129](1129-warrant-scoped-expiring-network-authorizations.md) (rule intents and port-sets), [ADR 1185](1185-no-default-all-to-all-standup-applies-declared-acl.md) (the declared rules are the whole surface), [ADR 1213](1213-goatlite-preset-one-box-one-file.md) (the goatlite preset) |

## TL;DR (for a layperson)

A jump box is a machine a platform administrator logs in to so they can work on equipment reached from it, such as the network gear on its local network. Every goatnet now has a mesh group for jump boxes, and one rule: platform administrators may open an SSH session to a machine in that group. A jump box is put in that group and no other, so nothing else may connect to it on the mesh, and it reaches nothing on the mesh itself. Without this, each goatnet would grant the access by hand, and the next rule reconcile could treat that hand-made grant as drift.

## Context

The cutover deletes NetBird's Default all-to-all policy, so the declared rules are a goatnet's whole surface ([ADR 1185](1185-no-default-all-to-all-standup-applies-declared-acl.md)). Platform admins reach the substrate (`INFRA`) on any port and a break-glass machine on any port ([ADR 1114](1114-breakglass-node-class-and-two-path-reach.md)), but no declared group or rule covers a jump box that admins log in to. A goatnet that has one grants the access outside its declaration.

The one jump class the taxonomy has, `NETWORK-JUMP` ([ADR 1131](1131-network-jump-class-and-herd-gear-scope.md)), is the opposite shape: it dials out and nothing reaches it, and join-node refuses a site whose rules name it as a destination ([ADR 1280](1280-a-network-jump-machine-joins-network-jump-alone-and-nothing-reaches-it.md) decision 2). A machine admins log in to cannot be in that group.

NetBird groups only add reach together, so a jump box's inbound access has to be its own group, or it widens whatever group the machine already holds.

## Decision

1. **Every goatnet's taxonomy has `ACCESS-JUMP`.** The `_default` taxonomy, which every conventional goatnet inherits, and the goatlite render both declare it. The bootstrap creates it with no peers, so it grants nothing until a machine is put in it.
2. **One rule reaches it: `platform-admin → access-jump (ssh only)`.** Source `PLATFORM-ADMIN`, destination `ACCESS-JUMP`, protocol tcp, port-set `shell` (tcp 22), one way. No other rule names `ACCESS-JUMP` as a destination.
3. **A jump box is in `ACCESS-JUMP` alone, and the group gives it no reach.** No rule names `ACCESS-JUMP` as a source. NetBird adds reach group by group, so a machine that also held another group would be reached by every rule that reaches that group; a jump box therefore holds `ACCESS-JUMP` and no other group, as a network-jump machine holds `NETWORK-JUMP` alone ([ADR 1280](1280-a-network-jump-machine-joins-network-jump-alone-and-nothing-reaches-it.md)). It is never in `P2P`. With that, the platform-admin rule is its only inbound reach and it reaches nothing on the mesh. join-node has no type for it, so the administrator who adds the machine to the group keeps it there alone.
4. **Checks hold the rule.** `PLATFORM-ADMIN → ACCESS-JUMP` is a `required_by` pair of the `shell` port-set, so `ops/ci/check-warrant-registry.py` fails a rule that reaches `ACCESS-JUMP` from `PLATFORM-ADMIN` on another port-set. The pair is checked only where a goatnet's rules name both groups, and the grant is the only rule that names `ACCESS-JUMP`, so a declaration that drops the grant takes the pair out of scope and passes that check. What fails a dropped grant is the accept assertion: the administrator reaches `ACCESS-JUMP:22`, in the goatnet's `netbird_acl_tests`, which `goat acl test` evaluates. The goatlite render writes the rule and two assertions: the administrator reaches `ACCESS-JUMP:22` and not its web or fabric ports, and no other group reaches `ACCESS-JUMP:22`. A goatnet with its own declaration adds the same assertions beside the rule.
5. **`NETWORK-JUMP` does not change.** A herd connector stays in `NETWORK-JUMP`, which nothing reaches. A machine is in at most one of the two jump groups.

## Alternatives considered

- **Reach the jump box through `INFRA` or `BREAKGLASS`.** Either grants far more than SSH, both to the box and from it. Rejected.
- **Put the jump box in `NETWORK-JUMP` and add an inbound rule.** Breaks ADR 1131's "reachable by nothing" and is refused by join-node (GB-431). Rejected.
- **Leave it to each goatnet's own rule.** The access would differ goatnet to goatnet and be invisible to CI. Rejected.

## Consequences

**Positive.**
- Platform-admin access to a jump box is declared in one place, is the same on every goatnet, and survives a rule reconcile.
- A declaration that drops the grant fails `goat acl test`, through the accept assertion on `ACCESS-JUMP:22`; a rule that reaches the group on another port-set fails `check-warrant-registry.py`, through the `shell` set's `required_by` pair.

**Negative.**
- join-node has no type that enrols a machine into `ACCESS-JUMP`; an administrator adds the machine to the group and keeps it in no other group. No check refuses a jump box placed in a second group.
- A goatnet's overlay that keeps its own taxonomy adds the group and the rule there; the `_default` template reaches only goatnets that inherit it.

## Assessor view (SCA-R)

Access control (AC-3, AC-4, AC-6, AC-17): remote access to a jump box, which holds `ACCESS-JUMP` alone, is limited to the platform-admin group, on one port, in one direction, by a declared rule; the group grants its members nothing. Configuration management (CM-2, CM-3, CM-7): the group and rule are in reviewed files, the `required_by` check fails a rule that reaches the group on another port, the accept assertion fails a declaration that drops the grant, and the rendered assertions test the applied ACL. The residual risk is a machine placed in `ACCESS-JUMP` that should not be there, or a jump box placed in a second group, which would then be reached as that group is; group membership changes are reviewed like any other peer's. No waiver is needed.

## Trigger conditions for revisit

- A jump box needs reach from a group other than `PLATFORM-ADMIN`, or on a port other than tcp 22.
- join-node gains a type for jump boxes.
- `NETWORK-JUMP` gains an inbound rule (ADR 1131's open item), and the two jump groups could be merged.
