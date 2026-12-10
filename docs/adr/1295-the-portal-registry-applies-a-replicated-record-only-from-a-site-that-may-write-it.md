# ADR 1295 — The portal registry applies a replicated record only from a site that may write it

| Field | Value |
|---|---|
| Status | Proposed. Built in the pull request that adds this record: registry schema version 22 (`ops/goat-zenoh-portal/internal/registry/migrations/0022_apply_from_owner.sql`), the readers `goat_installer.sending_node()` and `goat_installer.forwards_origins()` in `ops/goat-zenoh-portal/installer/hub.sql`, and `SpockApplyRefused` |
| Date | 2026-12-04 |
| Repo scope | goat core |
| Amends | [ADR 1165](1165-island-mode-multi-writer-every-site-admits.md) D3, class "changes to an owned record", for the portal registry |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1205](1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md) D9, D10; [ADR 1193](1193-revocations-are-absorbing-on-replicated-mesh-and-identity-tables.md); [ADR 1288](1288-the-installer-not-the-portal-moves-the-portal-registry-schema.md); [`island-mode-multi-writer.md`](../design/island-mode-multi-writer.md) §5.2 |

## TL;DR (for a layperson)

Each site keeps a copy of the portal's registry, and some records in it, such as who is responsible for an enrolled machine, may only be changed by one site. Until now each site checked that rule only for its own edits. Now a site also checks the edits it receives from other sites: an edit to such a record from a site that may not make it is not taken, the site keeps what it had, and it writes down what it received and from whom, which raises an alert. Without this, one site that skipped its own check would change the record at every site.

## Context

ADR 1165 D3 makes the owner the only writer of an owned record. In the portal registry, schema versions 10 and 12 enforce that with triggers on a site's own writes: a slot's enrolment record is written at the site that owns the slot, and a custody re-stamp (`portal_slot_restamps`) only at the hub. Those triggers do not run inside Spock's apply, so a change made at a site without them is applied everywhere it replicates to.

Inside Spock's apply a trigger enabled `ALWAYS` runs, and a `BEFORE` trigger can change the row or skip it (measured with Spock 5: a modified `NEW` is stored, a `NULL` skips only that row, and `backend_type` names the subscription). The kratos database already reads the sending node this way for the platform-admin ceiling (ADR 1205 D10). Raising an error inside the apply is not an option: with `spock.exception_behaviour = discard` it drops the sender's whole transaction (ADR 1193).

## Decision

**Rule.** At Spock's apply, the portal registry takes a replicated change of an owned record only from a site that may write it:

- A change of a slot's enrolment record (`enrolled_by`, `node_class`, `autonomy`, `affiliation`, `workloads`, `enrolled_at`) is applied from the slot's stored owner site; from the hub when the slot has no live assignment or the hub has re-stamped that assignment; or from any site when it only ends custody (sets `enrolled_by` to null and changes nothing else). Otherwise those six columns keep this site's values.
- What version 12 lets only the owner site change locally is kept the same way at apply: a slot's `idx` and `slot_id` never change there; its assignment (`assignment_id`, `identity_id`, `lifecycle_class`, a new holder in `assigned_to`, a revocation undone) changes only from the owner; its removal, and a new row carrying an assignment or a record, apply only from the owner. Every other column of the row applies.
- A `portal_slot_restamps` row is applied only from the hub; otherwise the row is skipped.
- While any subscription in the database forwards origins (forbidden by ADR 1205 D9), or the sending node cannot be read, neither is applied.
- Nothing raises inside the apply.

**Sending node.** Read only through `goat_installer.sending_node()` and `goat_installer.forwards_origins()`, `SECURITY DEFINER` functions with a fixed `search_path`, installed by the database's bootstrap role (ADR 1288, schema version 11), and called by the registry only after it checks that role owns them. Spock runs the apply triggers as the table's owner: where the installer installs the schema, that owner (`portal_db_owner`, which cannot log in) may call these two and `hub_site()` and `site_name()`, and no other role may, the portal's login included. A registry whose tables the login owns gets none, and the deploy refuses it where it replicates. Inside the apply the node is the subscription's origin, read from `backend_type`; during a re-seed's table copy it is the provider named in `goat_reseed_copy` for the copying session. No `goat.*` setting of a session, role or database is read. A node is a site only by exact name: `<site>` or `<site>_<database>`.

**Record.** Each change not applied is a row of `portal_apply_refused` (table, key, operation, sending node, reason `not_owner`, `not_hub`, `forwarding` or `unknown`, the values as received, the commit time at the sender). The table and `goat_reseed_copy` are local, in no replication set, and the portal's login has no grant on either.

**Alert.** `spock-drift-watch` counts `portal_apply_refused` per peer (`spock_apply_refused_rows`); `SpockApplyRefused` (critical) fires on an increase over 2h.

## Alternatives considered

- **Raise in the apply.** Stops the change, but under `discard` it also drops every other row of the sender's transaction, and under other settings it stalls the subscription. Rejected for the same reason ADR 1193 rejected it for revocations.
- **Skip the whole slot row.** Columns no site owns alone, such as `generation` and the certificate and bundle times, would then stop converging. Keeping only the columns version 12 gives to the owner at their old values loses nothing else.
- **Read the sending node from a session setting.** Any session can set it, so it proves nothing.

## Consequences

- A slot's record can differ between sites after a change is refused. It converges when the owner, or the hub for a re-stamp, writes the record again; the alert names the slot.
- The registry's schema floor moves to 15 (`spock_mesh_schema_floor`): a site at 12 would still apply such changes.
- Between two allowed writers that each write on one side of a cut, the later write still decides: the hub's re-stamp against the owner's later enrolment (`portal-c2-custody-restamp-by-hub`) and against the owner's re-allocation of the slot (`portal-c2-restamp-after-reallocation`), both expected failing. Not built.
- drift-watch's user for `portal_registry` needs `SELECT` on `portal_apply_refused` to count it; without it the count is reported unreadable.

## Assessor view (SCA-R)

Access enforcement (AC-3) holds at each copy of the data, not only at the site where a change is made. A change refused at apply is recorded with its source and contents and raises an alert (AU-2, AU-12, SI-4). The identity of the sender comes from the replication system's own state through functions owned by the installing role, never from a value a session can set (SI-10).

## Trigger conditions for revisit

- Spock changes how an apply backend names itself, or adds a supported way to read the origin node inside apply.
- A deployment needs `forward_origins` (ADR 1205 D9 would have to change first).
- Another registry table gets an owned record whose writes replicate.
