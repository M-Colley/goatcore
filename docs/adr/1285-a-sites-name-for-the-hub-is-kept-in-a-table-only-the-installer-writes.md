# ADR 1285 — A site's name for the hub is kept in a table only the installer writes

| Field | Value |
|---|---|
| Status | Accepted — built: `goat_hub_site` and `goat_hub_name()` in `ops/postgres/spock/hub-authority/kratos.sql`, written by the `ory-narrow-repset` role |
| Date | 2026-12-03 |
| Repo scope | goat core |
| Amends | [ADR 1205](1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md) D8 (where the Kratos database reads the hub's name) and [ADR 1240](1240-a-platform-admin-grant-not-made-at-the-hub-arrives-without-the-group-and-is-recorded.md) (the name it matches) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1205](1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md) D6, D10; [`island-mode-multi-writer.md`](../design/island-mode-multi-writer.md) §3; [`island-mode-write-inventory.md`](../design/island-mode-write-inventory.md) §11 |

## TL;DR (for a layperson)

Every site of a goatnet keeps its own note of which site is the hub, and the
checks in its identity database read that note to decide who may make a
platform admin and who owns an identity nobody has claimed. The note is a
one-row table that only the installer writes.

## Context

ADR 1205 D8 gives each site its own belief about which site is the hub, from
its own configuration and never from a replicated row. The Kratos database
read it from the server setting `goat.hub_site`, written by the
`ory-narrow-repset` role with `ALTER SYSTEM`. The platform-admin ceiling (D10,
ADR 1240) and the owner rule (D6), which treats an identity with no
`owner_site` as the hub's, both read the hub's name.

## Decision

- The Kratos database holds the hub's name in `public.goat_hub_site`: one
  row, in no replication set, with every privilege revoked from `PUBLIC`. Only
  the role that installs `hub-authority/kratos.sql` writes it.
- Every check reads it through `goat_hub_name()`, which runs as the
  installer (`SECURITY DEFINER`, fixed `search_path`). No check reads
  `goat.hub_site`.
- `ory-narrow-repset` writes the row from `goatnet_hub_site` after it installs
  the file and empties it when `goatnet_hub_site` is unset. It still writes
  the server setting `goat.hub_site`, which the portal registry reads
  (island-mode-multi-writer.md, schema version 6); no Kratos check reads it.
- Everything else in D8 and ADR 1240 holds: the name comes from the site's own
  configuration, it is matched exactly (`<hub>` or `<hub>_<database>`), and a
  site that names no hub trusts no platform-admin grant.

## Alternatives considered

- **Keep the server setting.** It is cluster-wide and survives a reload; a
  table gives the value one writer, the installer, and one reader function.
- **The applier's environment file.** The checks run inside Postgres and
  cannot read a host file without file-access privileges for the Kratos role.

## Consequences

**Positive.** The value the checks depend on is written only by the
installer, and read through one definer function.

**Negative.** A site whose role has not run since this change names no hub
until it does: platform-admin grants are refused there and identities with no
`owner_site` have no owner. The role writes the row in the same run that
installs the file.

## Assessor view (SCA-R)

Configuration integrity (CM-5, CM-6) and least privilege (AC-6): the value an
access decision depends on is writable only by the installing role, and is
read through a definer function. The installer is the database superuser today; moving Kratos off that role is a
separate least-privilege item. No waiver depends on this.

## Trigger conditions for revisit

- Kratos connects as a role other than the installer, or the installer
  changes.
- The hub's name is needed in another database of the site.
