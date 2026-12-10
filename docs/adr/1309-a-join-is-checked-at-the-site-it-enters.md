# ADR 1309 — A join is checked at the site it enters; pulls from the hub, and pulls by a site with no subscription yet, need no authorization

| Field | Value |
|---|---|
| Status | Accepted (2026-12-08). Built in `ops/postgres/spock/hub-authority/netbird.sql` (`admit_site`, `goat_hub_authorized`), the `spock-hub-directives` applier, both subscription tasks of `spock-mesh-peering`, the subscriptions of `ory-narrow-repset`, `join-node` phase 0 and `goatbuilder admit-site`. Decision 4 for the hub, amended by [ADR 1311](1311-the-hub-checks-a-join-once-it-has-a-peer.md) (Accepted) |
| Date | 2026-12-08 |
| Repo scope | goat core: `ops/postgres/spock/hub-authority/netbird.sql`, roles `spock-hub-directives`, `spock-mesh-peering` and `ory-narrow-repset` |
| Amends | [ADR 1205](1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md) D9 (where the join check runs, what it exempts, and that `ory-narrow-repset` makes it too) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1205](1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md) D2 (the origin check), D4 (a severed site returns by rebuild, re-seed and `restore_site`); [`island-mode-multi-writer.md`](../design/island-mode-multi-writer.md) §3; [`goatbuilder-v1-gate.md`](../design/goatbuilder-v1-gate.md) "Fast follow after 1.0" |

## TL;DR (for a layperson)

A new site joins a goatnet only when the hub has authorized it. Every site that already belongs
checks that authorization before it takes the new site's changes in. The new site itself does
not have to check the sites it connects to. It cannot: the hub's authorization reaches a site
only through the connections it is still making. Connections from the hub need no
authorization, and neither do connections made by a joining site that has none yet. Either way,
nothing reaches the sites that already belong without their own check.

## Context

ADR 1205 D9 has `spock-mesh-peering` read "the site's local table before it creates a
subscription from a node", and refuse unless that table holds an applied, unexpired
`admit_site`, or a later `restore_site`, for the node. Read literally, that covers every
subscription the role creates, at either end.

The role creates both ends of each pair from whichever host it runs on. On the local side, this
site subscribes to each peer. On the remote side, delegated to the peer, the peer subscribes to
this site. A joining site J cannot pass the check for its own subscriptions:

- J's copy of `goat_hub_directives` grows only through its subscriptions, and they are created
  with `synchronize_data` false. An `admit_site` the hub issued before the join never
  replicates to J.
- Ledger rows copied into J by its seed are J's own local commits. Their origin is J, so J's
  applier records them `refused_origin` (D2), and rightly.

So the literal check stops every join. D9's reason is about the sites that already belong: "a
site that could bring in another site could bring in an attacker's node with it". D9 also
accepts that a site can wire a node into itself alone, because empty `forward_origins` keeps
that node's writes from going further.

## Decision

1. **Where.** At site S, before S creates a subscription from node N, S reads
   `goat_hub_authorized(<N's netbird name>)` in its netbird database. When it is false, S
   refuses and prints the command the hub's admin runs. Both subscription tasks of
   `spock-mesh-peering` make the check, and so do the subscriptions `ory-narrow-repset` creates
   in kratos and hydra. In those databases N is named `<site>_<db>`, and `_<db>` is stripped
   by exact suffix before the lookup.
2. **What authorizes.** If the hub ever severed N, only a `restore_site` later than N's last
   `sever_site` authorizes it: an `admit_site` does not readmit a severed node. Otherwise an
   `admit_site` authorizes N until its expiry. Only directives S's applier has recorded
   `applied`, after the origin check, count. An `admit_site` whose body has no
   `reason`, or whose `expires` has no offset or is already past, is recorded `failed` and
   authorizes nothing.
3. **Exempt: the hub.** A subscription from the hub's node needs no authorization. The hub's
   node is `goatnet_hub_site`, or `<hub>_<db>`, matched exactly.
4. **Exempt: a site other than the hub with no subscription yet.** If S is not the hub and
   had no subscription in that database when the role's run began, S's own subscriptions in
   that database are not checked for the rest of that run. This is a joining site, or a
   severed site rebuilt and re-seeded. It is read once per database, before the first
   subscription the run creates. The hub is never exempt: a founder with no peer yet has no
   subscription either, and the first join into it is checked there.

## Alternatives considered

- **The literal D9.** It stops every join (Context).
- **Count directives still pending whose origin is the hub, not only applied ones.** J still
  holds no `admit_site`, because none replicated to it.
- **Have the seed mark its copied ledger rows applied.** J would then trust rows because they
  were copied, not because the hub committed them. That bypasses D2.
- **Exempt only the hub.** J could then subscribe only to the hub. Its subscriptions from the
  other sites would still need an `admit_site` J never receives.

## Consequences

- No site that already belongs takes a node's writes without its own applied authorization
  for that node.
- A site with no subscription yet can subscribe to any node. Its subscriptions bring that
  node's writes into its own database only, and empty `forward_origins` passes none of them
  on (D9). Reading from a provider still needs the provider's replicator credentials.
- A site whose subscriptions in a database were all dropped counts as having none for its next
  run. The same bound applies: what it takes in stays in its own database.
- An existing subscription is never checked again. An expiry limits when a join can be made,
  not how long a joined site stays.

## Assessor view (SCA-R)

Joins become an authorization the hub grants, enforced at every site that already belongs and
recorded in each site's `goat_hub_directive_applied`. A join made without one fails at the
site's own check, and that site's role run says so. The two exemptions admit no node's writes
into any site other than the one making the subscription.

## Trigger conditions for revisit

- Any subscription is ever created with a non-empty `forward_origins`.
- A join path appears that creates subscriptions outside `spock-mesh-peering` and
  `ory-narrow-repset`.
- The seed comes to carry the hub's ledger with its origin intact.
