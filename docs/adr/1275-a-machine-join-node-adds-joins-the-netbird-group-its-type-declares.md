# ADR 1275 — A machine join-node adds joins the NetBird group its type declares, and the rules that group already has

| Field | Value |
|---|---|
| Status | Proposed (2026-11-28); rows 2a and 2b Accepted (2026-11-29). Four rows of Decision 2 are decided, each by the line it quotes: obs, federation-boundary, octo-pod and goat-processors (2d). Rows 2a (simple-boundary) and 2b (network-tap) were decided by the program coordinator under the maintainer delegation of 29 Nov 2026, which asked that open decisions be made now, reversibly, for later review; the maintainer reviews them afterwards. Reverting the change that accepted them returns them to open. Row 2e (a private overlay's type) was decided by the program coordinator under the maintainer delegation of 29 Nov 2026, on 2026-12-01, for later review; reverting this change reopens it. Row 2f (vendor-gateway) was decided by the program coordinator under the maintainer delegation of 29 Nov 2026, on 2026-12-02, for later review; reverting this change reopens it. Row 2c (first-bite) is decided by ADR 1284 (2026-12-03), under the same delegation. The type-file key is the one the reader in #1386 takes, where break-glass declares its group. A type that declares no group is refused before its machine changes (GB-430) |
| Date | 2026-11-28 |
| Repo scope | goat core (`ops/goatbuilder/targets/`, `crates/goatbuilder/src/joinnode.rs`, `ops/ansible/mesh-enroll-host.yml`); each deployment's rule intents hold the rules of the groups it uses |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1257](1257-every-machine-kind-is-a-goatbuilder-build-target-type-declared-as-data.md) (target types as data), [ADR 1141](1141-four-node-host-site-baseline.md) (the obs pair), [ADR 1092](1092-moon-pod-peer-classes.md) (`POD`), [ADR 1219](1219-peering-edge-on-the-mesh-reaches-only-the-core-router.md) (`PEERING-EDGE`), [ADR 1216](1216-net-engineer-group-and-edge-server-class.md) (`EDGE-SERVER`), [ADR 1253](1253-simple-boundary-node-pseudo-boundary-node-and-one-boundary-monitor.md) (the simple boundary), [ADR 1122](1122-scale-envelope-systems-vs-peers-pod-tier.md) (the pod tier), [ADR 1114](1114-breakglass-node-class-and-two-path-reach.md) and [ADR 1131](1131-network-jump-class-and-herd-gear-scope.md) (unchanged here), [ADR 1129](1129-warrant-scoped-expiring-network-authorizations.md) (rule intents) |

## TL;DR (for a layperson)

When goatbuilder adds a new machine to a goatnet, the machine joins the mesh, the private network every machine shares. On the mesh, a machine can reach only what its group allows. Today goatbuilder knows the right group for two kinds of machine only, the core servers and phones, so it refuses to add the other kinds rather than guess. This decision covers seven more kinds: observability servers, the two kinds of boundary machine, the edge pod, the processing server, the network tap and the message decoder. For four of them an earlier decision or the current build already names the group, and this decision follows it. For the other three it gives the options and recommends one for the operator to choose. If we had chosen differently, a new machine could land in a group that lets it reach more than it should, or a group that lets nothing reach it, so it could never be finished.

## Context

`join-node` phase 10 enrols a machine on the mesh with a single-use setup key. The key carries the NetBird groups the machine joins, and the groups decide everything it may reach and everything that may reach it. Today the key takes the groups of the founder's own peer, which are the site's `INFRA` group. That is right for a core node and for a phone node, which converges as one. For any other class it would put the machine in the substrate tier, which reaches every peer on every port, so `join-node` refuses the enrolment (GB-430) at the run's first phase.

Seven of the target types that ADR 1257 made into files are joined by `join-node` and are not core: obs, federation-boundary, simple-boundary, octo-pod, goat-processors, network-tap and first-bite. Each needs a group, and each group's rules must already exist, so that joining the machine grants nothing that a reviewed decision did not. Groups are written per scope as `PREFIX-<SUFFIX>` (for the synthetic goatnet `zagros`, `ZAGROS-POD`), from `ops/ansible/netbird_acl_taxonomy.yml`. Their rules are rule intents ([ADR 1129](1129-warrant-scoped-expiring-network-authorizations.md)): the public matrix for `zagros` carries only the substrate rules (`infra → all`, `all → infra` on web, DNS and fabric, `platform-admin → infra`), and a deployment's own intents carry the rules of the classes it uses.

`join-node` reaches the machine over the mesh after enrolment (phases 11 to 14), as the operator's own peer or through `INFRA`. A group that nothing may reach therefore also needs another way in: that is why the network-gear jump box is finished at its declared LAN or out-of-band address (GB-432).

## Decision

1. **A type file names the group its machine joins.** A key in the type file, `mesh_groups: [<SUFFIX>, ...]`, a list of suffixes of the taxonomy; each row of Decision 2 names one. `join-node` phase 10 mints the setup key with exactly `PREFIX-<SUFFIX>` for each, for the machine's scope, and with no other group: never the founder peer's groups, never `P2P`. A type without the key keeps today's behaviour: refused before the machine changes (GB-430). Core and phone keep the founder peer's groups. The key changes no rule; it only places the machine. (The key's name and its list shape follow the reader built in #1386; an earlier draft of this ADR named it `mesh_group` with one value.)
2. **The group of each type.** Four rows are decided: each follows a line that already names the group, quoted below, and so records existing behaviour or an existing decision rather than making a new one. The other three (2a, 2b, 2c) are open, each with options and a recommendation, and the operator rules. On 2026-11-29, 2a and 2b were decided under the maintainer delegation of that day, each as its recommendation; 2c stays open.

   | Type | Group | Follows | Reached for phases 11 to 14 |
   |---|---|---|---|
   | obs | `INFRA` | `standup` phase 12, quoted below | over the mesh, as core is |
   | federation-boundary | `PEERING-EDGE`, alone | ADR 1219, quoted below | `PLATFORM-ADMIN` on tcp 22, ADR 1219 §3 |
   | octo-pod | `POD` | ADR 1122 and ADR 1092, quoted below | `INFRA` any port and admins through `P2P`, ADR 1092 |
   | goat-processors | `FUSION` | the `goat` CLI's node classes, quoted below | over the mesh, by `infra → all` on tcp 22; see 2d |
   | simple-boundary | `SIMPLE-BOUNDARY`: see 2a | decided under the delegation, 2a | `PLATFORM-ADMIN` on tcp 22 |
   | network-tap | `TAP`: see 2b | decided under the delegation, 2b | `INFRA` and `PLATFORM-ADMIN`, as `EDGE-SERVER` |
   | first-bite | open: see 2c | no accepted decision names it | depends on the choice |
   | a private overlay's type | a group of its site's own taxonomy: see 2e | decided under the delegation, 2e | `PLATFORM-ADMIN` on tcp 22 |
   | vendor-gateway | `VENDOR-GATEWAY`: see 2f | decided under the delegation, 2f | `PLATFORM-ADMIN` on tcp 22 |

   **obs.** On an internet founder site, `standup` already puts the obs hosts in `INFRA`. `crates/goatbuilder/src/standup.rs` says: "on an internet site the stack leg enrols the obs hosts first, where their group declares mesh_enrollment_url, and phase 12 puts their peers in the INFRA group." Phase 12 runs `netbird-infra-peers.yml` for the obs group after the site's own hosts. `ops/scripts/goat-standup.sh` says the same: "Phase 12 puts the site's own hosts' peers in its INFRA group; the obs hosts enrolled above go with them, or the declared ACL leaves them reaching nothing." ADR 1141 makes the obs pair part of the host site, but it names no NetBird group itself. A joined obs host goes where `standup` puts the founder's obs hosts.

   **federation-boundary.** ADR 1219 Decision 1: "**`PEERING-EDGE` — a NODE CLASS** for a federation edge router, a peer of its own goatnet's mesh." Its TL;DR: "The edge sits in `PEERING-EDGE` alone". The federation-boundary type is that edge router ("the edge router machine that peers with another goatnet", `ops/goatbuilder/targets/federation-boundary.yaml`).

   **octo-pod.** ADR 1122 puts the octo-pod in the pod tier: "Pods and octo-pods sit *between* those counts: one enrolled box fronting many attached systems", and "ADR 1092 (POD/MOON) and the octo-pod integration gateway (the integration-pod design) give the fleet an aggregation appliance". ADR 1092 defines `POD` as "a moon-pod-guidance appliance inside our identity planes", with OPSYSTEM-grade substrate reach, and with `INFRA` reaching it on any port.

   **goat-processors.** `FUSION` is the node class for a box that publishes derived data. The `goat` CLI's enrolment help (`crates/goat-cli/src/cmd/machine.rs`, and `docs/goat-cli-book/src/reference.md` for `--node-class`) lists `FUSION` among the node classes, "the function the box performs (ADR 1116)", and refuses the old class: "PROCESSOR (legacy, no mesh group — use FUSION)". The taxonomy describes the group as "ADR 1116 gear class: publishes DERIVED data, not observation" (`ops/ansible/netbird_acl_taxonomy.yml`). ADR 1116 is not in this repository.

   Both `POD` and `FUSION` are custodian self-service classes in that same help text, not operator-only. This decision does not change that: `join-node` is run by an operator, and the class decides reach, not who may enrol.

   **2a. simple-boundary.** The machine sends chosen fabric data out to one partner receiver, outside NetBird (ADR 1253 §3), and serves its boundary monitor on its own mesh address behind `door: group-gated` (ADR 1253 §5), so `INFRA` must reach the monitor's port. Options:
   - (i) `PEERING-EDGE`. It is the other boundary's class, and its outbound shape (the core router's fabric port and the mesh nameserver) is what the sender needs. But nothing on the mesh but `PLATFORM-ADMIN` on tcp 22 may reach it, so the monitor's door could not.
   - (ii) `EDGE-SERVER` (ADR 1216). `INFRA` and `PLATFORM-ADMIN` reach it on any port, so the monitor's door works. But it opens no fabric port, so the sender could not subscribe. It is also delegable, so a site network administrator could enrol a machine that sends data out of the goatnet.
   - (iii) A new non-delegable class, `SIMPLE-BOUNDARY`: `PEERING-EDGE`'s outbound rules, plus `INFRA` reaching it on the monitor's port only, and `PLATFORM-ADMIN` on tcp 22. It needs its own decision and its rule intents.

   **Recommendation: (iii).** A machine whose purpose is to send data out of the goatnet should hold neither a delegable class nor reach it does not need.

   **Decided (2026-11-29, under the delegation): (iii).** The site's taxonomy gains a node class `SIMPLE-BOUNDARY`, never delegable (no custodian self-service, as `BREAKGLASS` and `NETWORK-JUMP` are operator-enrolled). Its rules are `PEERING-EDGE`'s outbound rules (the core router's fabric port and the mesh nameserver), `INFRA` reaching it on the boundary monitor's port only, and `PLATFORM-ADMIN` reaching it on tcp 22. The simple-boundary type declares `mesh_groups: [SIMPLE-BOUNDARY]`, and only that type may declare it. Each deployment's rule intents carry the rules, as they do `BREAKGLASS`'s; the public `zagros` taxonomy lists the class with no rules, so a site whose intents lack them fails closed. Until a site's intents hold them, its run is refused (GB-431).

   **2b. network-tap.** The tap records one Ethernet link and may hand chosen traffic to a decoder; it decodes nothing and publishes nothing on the fabric. Options:
   - (i) `EDGE-SERVER` as it stands (ADR 1216): `INFRA` and `PLATFORM-ADMIN` reach it, and it initiates only to `INFRA` on the management plane. But it is delegable, and a tap holds the recording of every frame on its link.
   - (ii) A new class with `EDGE-SERVER`'s shape that is not delegable, as ADR 1114 and ADR 1131 keep their classes operator-enrolled.

   **Recommendation: (ii).** It has the same reach as (i), and only the operator may enrol a machine that sees a whole link. If the operator accepts delegation, (i) needs no new class.

   **Decided (2026-11-29, under the delegation): (ii).** The site's taxonomy gains a node class `TAP`, never delegable, with `EDGE-SERVER`'s reach: `INFRA` and `PLATFORM-ADMIN` reach it, and it initiates only to `INFRA` on the management plane, which is where it ships what it records. The network-tap type declares `mesh_groups: [TAP]`, and only that type may declare it. Each deployment's rule intents carry the rules, as they do `BREAKGLASS`'s; the public `zagros` taxonomy lists the class with no rules, so a site whose intents lack them fails closed. Until a site's intents hold them, its run is refused (GB-431).

   **2c. first-bite.** It decodes captured messages against a declared dictionary and hands them to authorized software. An open proposal (ADR 1270, not accepted) would make first-bite the home of capture. Options:
   - (i) `KID`, the taxonomy's appliance that fronts devices that do not speak fabric, with `SENSOR-FEED`'s reach plus its local sensor side: right when first-bite publishes what it decodes onto the fabric.
   - (ii) The tap's class from 2b: right when it only hands decoded messages to software on its own machine or link.

   **Recommendation: (i)** when it publishes onto the fabric, which is how the build-targets design describes the edge kinds. The row waits for ADR 1270's decision on capture, and must not contradict it.

   **2d. goat-processors and phases 11 to 14.** The gear classes' rules are each deployment's own intents; the public matrix for `zagros` has none for `FUSION`. `join-node` can finish a `FUSION` machine over the mesh only where `INFRA` or `PLATFORM-ADMIN` reaches it on tcp 22. Wherever the substrate rules apply, `infra → all` gives that today. Decided, by the substrate rule quoted: the type keeps `reach: mesh`, and an acceptance row (not built) checks that `INFRA` reaches the machine on tcp 22, so that a deployment whose `FUSION` intents narrow that reach shows it before a join is attempted. Finishing it at a declared LAN address (`reach: declared`), as the jump box is, stays the answer for a deployment that removes the reach.
   **2e. A private overlay's type** (ADR 1257: an overlay adds types, and replaces none). Without a row, `join-node` refuses every overlay type at its first phase (GB-431: its group is no type's to declare), so no machine of a type a deployment adds can join its goatnet through goatbuilder. **Decided (2026-12-01, by the program coordinator under the maintainer delegation of 29 Nov 2026, for later review; reverting this change reopens it):** an overlay's type may declare a NetBird group from the site's own taxonomy: only a group that is in that site's taxonomy, never one of goatcore's reserved tiers (`INFRA`, `BREAKGLASS`, `NETWORK-JUMP`, `FUSION`, `SIMPLE-BOUNDARY`, `TAP`, `PEERING-EDGE`), never a tier of people or a person's capability or device (`PLATFORM-ADMIN`, `MONITOR`, `DEVELOPER`, `OBSERVER`, `CREW`, `P2P`, `HANDSET`; the taxonomy marks no such class, so they are named), never a holding lane (`PROBATION-*`, `QUARANTINED`), and only where a rule of the site's rule intents lets `PLATFORM-ADMIN` reach it on SSH, one way: the same checks as 2a and 2b (GB-431). The reserved tiers are the groups goatcore's own types declare, each for its one type. The deployment's rule intents carry the group's rules, as they do for every class it uses.
   **2f. vendor-gateway.** The machine runs the vendor bridges (ADR 1255): each subscribes to named key expressions on the fabric and sends what it reads to a vendor's system outside NetBird. Options:
   - (i) `EXTERNAL-KID`, the taxonomy's class for a vendor box with egress we do not control. But it is a delegable `KID`-family class whose fabric reach is its own topics only, and a bridge reads others' tracks; delegable reach for a machine that bridges an outside network.
   - (ii) A new non-delegable class, `VENDOR-GATEWAY`: `PEERING-EDGE`'s outbound rules (the core router's fabric port and the mesh nameserver), and `PLATFORM-ADMIN` reaching it on tcp 22.
   - (iii) `SIMPLE-BOUNDARY`, which has the same outbound shape. But 2a reserves it to the simple-boundary type.

   **Decided (2026-12-02, by the program coordinator under the maintainer delegation of 29 Nov 2026, for later review; reverting this change reopens it): (ii).** For 2a's reason: a machine whose purpose is to send data out of the goatnet holds neither a delegable class nor reach it does not need. The site's taxonomy gains a node class `VENDOR-GATEWAY`, never delegable (operator-enrolled, never custodian self-service). Its rules are `PEERING-EDGE`'s outbound rules and `PLATFORM-ADMIN` reaching it on tcp 22. The vendor-gateway type declares `mesh_groups: [VENDOR-GATEWAY]`, and only that type may declare it; it is one of goatcore's reserved tiers of 2e, which an overlay's type never declares. Each deployment's rule intents carry the rules; the public `zagros` taxonomy lists the class with no rules, so a site whose intents lack them fails closed. Until a site's intents hold them, its run is refused (GB-431).
3. **Break-glass and the network-gear jump box stay as they are.** `BREAKGLASS` (ADR 1114) and `NETWORK-JUMP` (ADR 1131) are operator-enrolled classes whose rules those decisions fix. `join-node` finishes the jump box at its declared address (`reach: declared`, GB-432). This decision does not change either.
4. **`PEERING-EDGE` is placed, not minted.** ADR 1219 places the class by the membership declaration (`exact: [PREFIX-PEERING-EDGE]`) and never mints it. For federation-boundary, `join-node` phase 10 therefore mints a key with no group, and a peer in no group reaches nothing. Before phase 11, a gate waits until the declaration has placed the machine in `PREFIX-PEERING-EDGE` and in no other group, and refuses if it has not.
5. **Nothing new is granted by joining.** A row is built only once its group's rules exist in the scope's intents. `check-warrant-narrowing.py` and the ACL assertions (ADR 1126) then hold the machine to them. The machine's acceptance rows check it is in exactly its group.

## Alternatives considered

- **Keep refusing every class but core and phone.** Safe, but `join-node` can then build only two of the nine types it lists, and a person enrols the rest by hand, choosing the groups in the dashboard. That hand step is how ADR 1216's one-device-every-port policies arose. Rejected.
- **Give every machine the founder peer's groups (`INFRA`).** It needs no new key. But every edge, boundary and tap machine would then reach every peer on every port, which the classes named above exist to prevent. Rejected.
- **Let the operator pass the groups on the command line.** Flexible, but the group would then be a per-run choice that no reviewed file records, and two runs could place two machines of one type differently. Rejected in favour of the type file.
- **Derive the group from the machine's identity class at the portal.** That is how a person's device is placed. A machine `join-node` builds has no portal enrolment, and ADR 1219 forbids minting `PEERING-EDGE` from an enrolment class. Rejected.

## Consequences

**Positive.**
- Each type's group is recorded once, in its reviewed type file, beside its plays and checks.
- A row is settled only where a reviewed line already names the group; the rest wait for the operator. `join-node` enrols nothing into a group with no rules.
- GB-430 lifts one type at a time, as each row is decided and built.

**Negative.**
- Three rows (simple-boundary, network-tap, first-bite) stay refused until the operator rules. 2a and 2b are now decided under the delegation, so first-bite alone waits; the other two wait for their classes' rule intents and the join-node change that lets their types declare them. Two of the recommendations need a new class, with its own decision and rule intents.
- A federation boundary's join depends on the membership declaration being applied before phase 11, so a run can wait on another change.
- `obs` in `INFRA` gives an observability host the substrate tier's reach. This matches what `standup` does for the founder's obs hosts today, and a narrower obs class would be its own decision.

## Assessor view (SCA-R)

This is access control by group membership (AC-3, AC-4, AC-6): a new machine's network reach comes from one declared group per type, never from a person's choice at enrolment or from the founder's own groups. Configuration management (CM-2, CM-3) holds the group in a reviewed file, and the existing narrowing check and ACL assertions (CA-7) show that joining grants nothing beyond the group's reviewed rules. The residual risk is a type file that names the wrong suffix. A reviewer catches it in the pull request, and the machine's acceptance rows catch it on the machine, because they check that it is in exactly its group. No waiver is needed.

## Trigger conditions for revisit

- The operator rules on 2c, or ADR 1270 is decided: the row is settled, by amendment.
- The maintainer, reviewing the delegated decisions, reverses 2a or 2b: the row returns to open and its type to GB-430.
- A group a row settles on stops letting `INFRA` or `PLATFORM-ADMIN` reach the machine on tcp 22.
- A type gains a second group, or a machine of one type needs two groups at once.
- An obs class narrower than `INFRA` is proposed.
