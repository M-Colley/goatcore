# ADR 1311 — The hub checks a join once it has a peer, and carries out the hub's directives from its first join

| Field | Value |
|---|---|
| Status | Accepted (2026-12-08) |
| Date | 2026-12-08 |
| Repo scope | goat core: role `spock-mesh-peering` (`tasks/join-check.yml`), role `ory-narrow-repset` (`tasks/main.yml`), `ops/scripts/join-readiness.py`, `goatbuilder join-node` phase 13 |
| Amends | [ADR 1309](1309-a-join-is-checked-at-the-site-it-enters.md) Decision 4 (the hub is never exempt) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1205](1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md) D2 (the origin check), D4 (sever and restore), D9 (admit before join); [`island-mode-multi-writer.md`](../design/island-mode-multi-writer.md) §3 |

## TL;DR (for a layperson)

The hub admits each site before it joins. Before its first join the hub has no replication peer
and nothing to admit with, so the first site to join is not checked at the hub: the hub's own
operator wires it in. Every site after that is checked. From the first join on, the hub also
carries out its own directives, so a later admission or a sever takes effect at the hub too.

## Context

ADR 1309 Decision 4 says the hub is never exempt from the join check: "a founder with no peer
yet has no subscription either, and the first join into it is checked there". The check reads
`goat_hub_authorized(<site>)` in the hub's netbird database, which counts only directives the
hub's applier has recorded `applied` (`ops/postgres/spock/hub-authority/netbird.sql`).

At a first join the hub cannot pass that check:

- The hub's directive ledger is installed by `spock-mesh-peering` when the role runs at the hub,
  which `join-node` does in phase 13's founder-side mirror, after the joiner's pass 3. In pass 3
  the hub has no ledger, so `goatbuilder admit-site` has nowhere to write and the hub-side check
  of `join-check.yml` refuses the joiner.
- The joiner's own pass 3 creates the hub's Spock node in each database
  (`tasks/per-database.yml`, "remote-side: ensure peer node exists") before the join check runs.
  So whether the hub is a Spock node cannot tell a first join from a later one; whether it has a
  subscription can.
- Standup bootstraps the founder before it declares replication, and `join-node` runs only
  `spock-mesh-wire.yml` at the founder. The hub's directive applier (`spock-hub-directives`,
  `site-bootstrap.yml` tag `hub-directives`) is never installed there. Without it the hub never
  applies an `admit_site`, so a second join is refused at the hub, and never applies a
  `sever_site`, so the hub keeps taking a severed site's writes.

## Decision

1. **The hub checks a join once it has a subscription in that database.** The rule of ADR 1309
   Decision 4 for a site other than the hub now covers the hub too: a site that had no
   subscription in a database when the role's run reached it does not check its own new
   subscriptions there for the rest of that run, and a peer with no subscription in that
   database does not check the subscription it is about to make from the joining site. The
   counts are read before the run creates any subscription in the database.
2. **The same rule in `ory-narrow-repset`** for kratos and hydra, read per database.
3. **`join-readiness` (phase 0)** passes GB-646 when the hub has no subscription in netbird: the
   site is its first join. When the hub has one, an unadmitted site fails as before.
4. **The hub carries out the hub's directives from its first join.** Phase 13 of `join-node`,
   after the founder-side mirror, runs the founder's site-bootstrap with tag `hub-directives`.
   That installs `spock-hub-directives` where the founder declares Spock and names the hub; it is
   idempotent, so later joins run it again harmlessly.
5. **Nothing else changes.** Subscriptions from the hub's node are still exempt (ADR 1309
   Decision 3), the founder flow calls no `admit-site`, and every join after the first needs the
   hub's `admit_site`, or a `restore_site` after a sever.

## Alternatives considered

- **Check the hub once it is a Spock node in that database.** The joiner's pass 3 makes the hub
  a Spock node before the check runs, so read at check time it refuses every first join. Read
  when the run began, it works on a clean run, but a first join resumed after pass 3 finds the
  hub a Spock node with no ledger and fails.
- **`admit-site` makes the hub ready first.** It would create the hub's netbird node, ledger and
  applier ahead of the first join, moving the hub's Spock node out of phase 13 and changing the
  measured founder-and-joiner sequence.
- **Keep Decision 4 as written.** No first join can complete.

## Consequences

- Until the hub has its first peer in a database, a site is wired into it only by the hub's own
  operator, who runs the founder-side mirror at the hub with the hub's credentials.
- From then on no site joins without an applied, unexpired `admit_site` at the hub, or a
  `restore_site` after a sever, and the hub applies a `sever_site` like every other site.
- A hub whose subscriptions in a database were all dropped counts as having none for its next
  run, as any other site does (ADR 1309 Consequences).
- A goatnet that names no hub (`goatnet_hub_site` empty) makes no join check (ADR 1205 D1), in
  `spock-mesh-peering`, `ory-narrow-repset` and `join-readiness` alike, so its joins keep the path
  they had before ADR 1309.
- A CI scenario on real Spock (`ops/postgres/spock/tests/hub-authority/join-order.sh`, in the
  partition harness) runs the join check, `admit-site.yml` and the hub's applier: the hub's first
  join passes unchecked, a second site joins only once the hub applied its `admit_site`, a site
  never admitted is refused, the same join in a goatnet that names no hub passes, and the hub
  applies a `sever_site` and a `restore_site`.

## Assessor view (SCA-R)

The hub's authorization of a join is enforced at every site from the hub's first peer on, the
hub included. The one join made before that is the hub's first, run by the hub's operator at the
hub. The hub applies its own sever and admission directives from that join on.

## Trigger conditions for revisit

- A path appears that creates a subscription at the hub without the hub's operator.
- The hub's Spock node or first subscription is created at standup instead of at the first join.
