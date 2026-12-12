# spock-drift-watch

Interim L2a drift detection per [ADR 1010 §D5](../../../../docs/adr/1010-ory-on-spock-mindful-operation.md) and Block 52A.3. Runs every hour on a mgmt-host, computes per-table content hashes against a configured list of Spock peer postgres instances, emits `spock_ace_drift_*` gauges through the node_exporter textfile collector.

**Interim form, deliberately.** A small bash + psql script. Upgrades to a sidecar / Go daemon iff the cron form proves insufficient — no current evidence it will. ADR 1010 §D5 names the destination state ("ACE drift-watch cron"); pgEdge ACE is not yet packaged in the postgres-spock image, so this role implements an SQL-only equivalent for the watched-tables list.

## Scope

- **Per-site**, with N≥2 Spock peers reachable from the running host. Peer list is config (`spock_drift_watch_peers`); one entry per postgres instance. Left empty (the default), it is derived (built): this site and every peer site its Spock node wires, `spock_mesh_target_peers` from spock-mesh-peering's own inventory walk (`roles/spock-mesh-peering/tasks/peer-sites.yml`), each at its publisher host, port 5432, as the replicator login (`spock_drift_watch_peer_user`), with the cluster-wide password read under the founder's name (`spock_drift_watch_password_env`). The derived list exists once the play has run the walk: `ops/ansible/spock-drift-watch.yml`, which `goatbuilder join-node` (phase 13) and a joiner's `goatbuilder standup` (phase 6) run at the founder, each mirrored peer and the joining site once they replicate, and site-bootstrap after Phase 7B. At each site `tasks/peer-grants.yml` gives that login `SELECT` on each watched table there and on `goat_ceiling_refused` in `kratos`, nothing to write.
- **Pair-wise comparison**: every unordered pair of peers compared on every cycle.
- **Per-table hash + count diff**: caught by `spock_ace_drift_rows{db,table_pair,site_pair}` > 0 → alert.
- **Heartbeat**: `spock_ace_drift_watch_last_run_seconds{site}` updated on every successful run; staleness alert fires at 2× cadence.

If `spock_drift_watch_peers` has fewer than 2 entries, the script writes a heartbeat and exits cleanly with a "no-peers" gauge — no drift checks run, no alerts fire.

## Watched tables (default)

Matches the [`daily-state-reconciliation.md` §5 reconcile-list](../../../../docs/design/daily-state-reconciliation.md):

```yaml
spock_drift_watch_tables:
  - { db: netbird, table: accounts }
  - { db: netbird, table: users }
  - { db: netbird, table: setup_keys }
  - { db: netbird, table: peers }
  - { db: netbird, table: groups }
  - { db: netbird, table: policies }
  - { db: kratos,  table: identities }
  - { db: kratos,  table: identity_credentials }
  - { db: hydra,   table: hydra_client }
```

Override per-site if the table list grows or shrinks.

An entry may carry `schema:` for a table outside `public`. The admin stores
share one database, `goat_admin`, one schema each, once
`admin_stores_shared_database` is true (ADR 1296); a watched table of the portal
registry is then `{ db: goat_admin, schema: portal_registry, table: topics }`,
and while the flag is false `{ db: portal_registry, table: topics }`. A series
of an entry with a schema carries a `schema` label; an entry without one keeps
the labels it had.

An entry may carry `where:` to compare only the rows every site must share.
The default list uses it once: `hydra.networks` compares only the pre-seeded
shared row (`created_at < '2013-01-01'`), because each Hydra migration adds
its own default row with a random id. That row is unused,
since Hydra adopts the earliest row, but without the filter the table would
show drift permanently on every goatnet that runs Ory on Spock.

**A `where:` entry needs a peer user that is not a superuser.** Such an entry
is read with a query on the table, so drift-watch reads it only as a peer
user that is neither a superuser nor a member (directly or through other
roles) of a superuser role; a catalog session asks first, for every entry.
With postgres or another superuser as the peer user for that database, the
entry is skipped with GB-544 on stderr and `spock_ace_drift_readable` 0 for its
table pair; the other entries are compared and the run ends 0. Set a login that
is not a superuser, with SELECT on the table, as the peer user for that database
(for the default list, `hydra`), or drop the `where:`.

**No peer user may be a member of a superuser role.** Every entry of a
database whose peer user is a member of a superuser role, with or without a
`where:`, is skipped with GB-544 in the same way. A superuser reads a
whole-table entry with COPY.

## How the diff works

For each (peer-A, peer-B, db, table), each peer's table is read with

```sql
COPY "<schema>"."<table>" TO STDOUT
```

(`public` unless the entry names a schema),

one line per row, and counted and hashed by the script: the lines sorted, the
md5 of each joined with `,`, and the md5 of that (empty for no rows). Both
peers must run the same version of the script for their hashes to compare.
An entry with `where:` is read with a query instead:

```sql
SELECT
  COUNT(*)::text || '|' ||
  COALESCE(md5(string_agg(md5(format('%s', t)), ',' ORDER BY format('%s', t))), '')
FROM "<schema>"."<table>" t WHERE <where>
```

and only for a peer whose user is neither a superuser nor a member of one;
otherwise the entry is skipped with GB-544 (above).

Every session starts with `PGOPTIONS=-c search_path=pg_catalog,pg_temp
-c restrict_nonsystem_relation_kind=view,foreign-table
-c standard_conforming_strings=on -c role=none`: names resolve from pg_catalog
whatever the database's owner put in `public` or set as its search_path, a view
or foreign table in place of a table is refused, and the session sets role
none. Compare:
- If row counts differ → drift count = abs(count_a - count_b).
- If row counts match but hashes differ → drift count = 1 (column-level divergence; F-003 LWW silent loss class).
- If both match → drift count = 0.

Output one line per (db, table_pair, site_pair) to the textfile collector:
`spock_ace_drift_rows`, and `spock_ace_drift_readable` (1 compared, 0 skipped
with GB-544; a skipped pair has no `spock_ace_drift_rows`). The script does not attempt to identify *which* rows differ — that's L3 reconciler scope per ADR 0823.

## Platform-admin grants refused

The platform-admin guard (ADR 1205 D10) applies a replicated grant of
`PLATFORM-ADMIN` that did not come from the hub without the group, and logs it
in `goat_ceiling_refused` in the `kratos` database. When `kratos` is among the
watched databases, drift-watch reports for every peer:

```text
spock_ceiling_guard_installed{site,peer,db}             1, or 0 when the table is missing
spock_ceiling_refused_readable{site,peer,db}            0 when this user cannot read it
spock_ceiling_refused_rows{site,peer,db}                the rows of goat_ceiling_refused
spock_ceiling_refused_last_commit_seconds{site,peer,db} newest committed_at, 0 when none
```

Before counting it runs `goat_ceiling_refused_stamp()`, which fills in
`committed_at` from each refused grant's commit timestamp, when the user has
`UPDATE` on the table and `EXECUTE` on the function; otherwise it counts
without it and says so on stderr. `SpockCeilingRefused`
(`ops/compose/mgmt-host/monitoring/rules/spock.yml`, critical) alerts on an
increase of `spock_ceiling_refused_rows` over 2h.

## Portal registry changes not applied

The portal registry (schema version 22, ADR 1295) does not apply a replicated
slot enrolment record from a site that does not own the slot, nor a re-stamp
from a site that is not the hub; it keeps its own values and logs the change in
`portal_apply_refused`. The role names the registry's database and schema
(`SPOCK_DRIFT_APPLY_DB`, `SPOCK_DRIFT_APPLY_SCHEMA`) from
`admin_stores_shared_database`: the `portal_registry` database's `public` schema
while it is false, schema `portal_registry` in `goat_admin` while it is true.
When a table of the registry is watched there, drift-watch reports for every
peer (with `schema` among the labels in `goat_admin`):

```text
spock_apply_check_installed{site,peer,db}               1, or 0 when the table is missing
spock_apply_refused_readable{site,peer,db}              0 when this user cannot read it
spock_apply_refused_rows{site,peer,db}                  the rows of portal_apply_refused
spock_apply_refused_last_commit_seconds{site,peer,db}   newest committed_at, 0 when none
```

It stamps `committed_at` with `portal_apply_refused_stamp()` under the same
conditions as the platform-admin log. The registry grants the portal's own
login nothing on the table, so drift-watch's user for this database needs
`SELECT` on it (and `UPDATE` with `EXECUTE` on the function to stamp).
`SpockApplyRefused` (critical) alerts on an increase of
`spock_apply_refused_rows` over 2h.
## NetBird role report

A NetBird role demotion caps the user's role at every site (rule X6,
`ops/postgres/spock/revocation-guard/netbird.sql`), an owner's included. When
`netbird` is among the watched databases, drift-watch runs each peer's
`goat_netbird_role_report()` and reports:

```text
spock_netbird_role_caps_installed{site,peer,db}         1, or 0 when the report is missing
spock_netbird_role_report_readable{site,peer,db}        0 when this user cannot run it
spock_netbird_role_held_above_cap{site,peer,db}         users held above a standing role cap
spock_netbird_accounts_owner_count_wrong{site,peer,db}  accounts without exactly one owner
```

`NetBirdAccountOwnerCount` (critical) fires while an account has no owner or
more than one: a transfer of ownership that crossed the new owner's demotion at
another site leaves none, and NetBird refuses a transfer then. A person decides
who owns the account and runs `goat-reinstate-netbird-role --set-owner` on one
NetBird site host, then restarts NetBird management there, as
`goat-netbird-owner-promote.yml` does. `NetBirdRoleHeldAboveCap` (warning) fires when a held user
stands for 2h, which means the guard at that peer is not acting.
`NetBirdRoleReportUnreadable` (warning) fires when drift-watch's user cannot run
a peer's report for 2h, since the other two cannot fire for that peer then. Two
owners (two sites each repaired the account) clear by a transfer between them in
the NetBird dashboard. `NetBirdRoleCapsMissing` (warning) fires when one peer
has no role caps for 2h while another peer has them: no site records a role
demotion until every peer has them.

## Losses a heal hides

The diff compares what the sites hold now. When two sites wrote different
rows under one key while cut off, last-write-wins keeps one of them at both
sites on heal, so the diff reports them equal and the other row is gone.
Spock logs each such replacement in `spock.resolutions` (with
`spock.save_resolutions = on`, set in the image's `postgresql.conf`).

For every peer and every watched table, drift-watch reports how many rows that
log shows replaced with different content:

```text
spock_ace_lww_lost_rows{site,peer,db,table}
```

counted per schema and table, so two stores in `goat_admin` with a table of the
same name (each has a `goat_revocations`) are counted apart, each series with
its `schema`.

For every peer and watched database it also reports how many tables an
enabled subscription has not finished copying (`spock.local_sync_status`
not `r`):

```text
spock_table_sync_pending_tables{site,peer,db}
spock_table_sync_readable{site,peer,db}    1, or 0 when this user cannot read the catalog
```

Such a subscription reads `replicating` while the tables it is still copying
stay short at that peer. `SpockTableCopyStuck` fires when the count stays
above zero for two runs.

It counts `insert_exists` and `update_update` rows whose local and remote
versions differ. A resolution whose two versions are equal, such as one row
written identically at both sites, is not a loss. A row whose versions differ
only in a value each site stamps for itself (a `created_at`, say) still
counts. The gauge is the count of the log as it stands, so nothing is kept
between runs, and it falls when the log is pruned. `SpockHealReplacedRow`
(`ops/compose/mgmt-host/monitoring/rules/spock.yml`) alerts on an increase
over 2h, twice the hourly cadence.

Reading `spock.resolutions` needs `USAGE` on schema `spock` and `SELECT` on
the table, which a non-superuser does not have by default. When the peer's
user cannot read it, drift-watch writes no loss count for that peer and
database, reports `spock_ace_lww_lost_readable{site,peer,db} 0`, and still
exits 0. It reports `1` when the count was made, or the database has no
Spock. The partition harness
(`ops/postgres/spock/tests/partition-harness`, scenario
`portal-c1-same-topic-both-sides-loss-reported`) proves the count on a real
heal.

## What this role does NOT do

- **Not authoritative-mode merge.** Reports only. Per ADR 1010 §D5 + ADR 0823 §7.
- **No row-level diff output.** Only counts. L3 reconciler is the destination for canonical state diff.
- **No cross-site Postgres credential management.** Operator wires peer credentials into `.envrc.local` per the existing pattern; this role just consumes env vars at runtime.
- **No automatic peer discovery.** Peer list is explicit config — drift-watch is *not* the place to auto-detect Spock subscriptions.

## Files

- `files/spock-drift-watch.sh` — the diff script
- `templates/spock-drift-watch.service.j2` — oneshot systemd unit
- `files/spock-drift-watch.timer` — hourly schedule
- `templates/spock-drift-watch.env.j2` — env file with peer list + credentials
- `defaults/main.yml` — config surface

## Verification

After deploy:

```bash
sudo systemctl status spock-drift-watch.timer
sudo systemctl start spock-drift-watch.service   # one-shot run
cat /var/lib/node_exporter/textfile/spock_ace_drift.prom
```

Expect a heartbeat line + per-pair drift counts. Prometheus `up{job="node-exporter"}` scrape should pick up the new metrics within one cycle.

## Validation drill (alert fire-test)

Per [`replication-consistency-observability.md` §9](../../../../docs/design/replication-consistency-observability.md):

```sql
-- On peer A only — bypass Spock to create deliberate drift
\c netbird
BEGIN;
SET LOCAL spock.replicate = 'off';
INSERT INTO drift_test_synth (id, val) VALUES (gen_random_uuid(), 'drift-watch-test-2026-05-03');
COMMIT;
```

Within one cycle, `spock_ace_drift_rows{table="drift_test_synth"}` should report 1, and `SpockACEDriftDetected` should fire after 5m. Clean up by deleting the row on both sides through normal replication after the alert fires.
