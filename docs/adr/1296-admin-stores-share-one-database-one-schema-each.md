# ADR 1296 — goat's admin stores share one Postgres database, one schema each

| Field | Value |
|---|---|
| Status | Accepted (2026-12-05, the operator; proposed 2026-12-04). Nothing changes on a running goatnet when this is accepted: the migration tool is in place, and no role uses the shared database until a later change switches it on |
| Date | 2026-12-04 |
| Deciders | operator |
| Repo scope | goat core (`ops/postgres/admin-stores-merge/`, the `goat-zenoh-portal-store` and `id-admin-console-store` roles, `spock-mesh-peering`, `ops/postgres/spock/init/01-databases.sql`) |
| Amends | [ADR 1165](1165-island-mode-multi-writer-every-site-admits.md) D1 ("each store in its own database") |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1288](1288-the-installer-not-the-portal-moves-the-portal-registry-schema.md), Proposed (store objects owned by a role that cannot log in; the login holds data rights only; the installer, not the service, changes the schema) · [ADR 1165](1165-island-mode-multi-writer-every-site-admits.md) (island mode: every site admits) · [`ops/postgres/spock/README.md`](../../ops/postgres/spock/README.md) "Slot and sender capacity" |

## Context

Spock replicates per database. Every replicated database costs each site one
replication slot, one WAL sender and one apply worker per other site, and one
Spock manager. Three databases replicate today (`netbird`, `kratos`, `hydra`).
Island mode (ADR 1165) adds goat's three admin stores, `portal_registry`,
`id_console_onboard` and `id_console_orgs`, each in its own database (D1). At
six replicated databases a full mesh of six sites needs 31 of the image's 32
slots and 47 of its 48 background workers, so island mode as decided has no
headroom at the size ADR 1122 names for its demonstration.

No goatnet replicates the three admin stores yet. They run unreplicated on each
management host's `postgres-a`.

## Decision

**D1.** The three admin stores live in one database, `goat_admin`, one schema
each: `portal_registry`, `id_console_onboard`, `id_console_orgs`. Each schema
and the objects in it are owned by that store's owner role, which cannot log
in, as [ADR 1288](1288-the-installer-not-the-portal-moves-the-portal-registry-schema.md) (Proposed) sets for the portal registry; the service's login holds data rights in
its own schema only, and reaches its tables through `search_path` in its
connection string. Island mode then replicates four
databases, not six, and a full mesh of 16 sites fits the limits measured for
it.

**D2.** NetBird, Kratos and Hydra keep their own databases. Merging them is a
later option, taken only if a goatnet must hold more sites than D1 and the
raised limits allow, and only after its own tests.

**D3.** An existing site moves with `ops/postgres/admin-stores-merge/merge.sh`,
one store at a time, with the store's service stopped. The source database is
never modified, so a rollback is pointing the service back at it.

**D4.** (Designed; built in rollout step 2.) The roles use the shared database only when
`admin_stores_shared_database` is true (default false). With it true, a role
refuses a site whose old database still holds tables that `goat_admin` does not,
so no service can start on an empty schema while its data sits in the old
database.

## How the migration behaves

`merge.sh <source-database> <schema>` copies the source's `public` schema
through a scratch database into `goat_admin.<schema>__incoming`, compares every
table with the source (row count and an md5 of every row's text), and only then
renames the staging schema to `<schema>` in one transaction.

| Condition | Result |
|---|---|
| A client session open in the source | exit 2 before any write |
| The source holds functions, types, operators, casts, rules or triggers owned by a role that can log in, or a constraint, default, generated column or index that calls such a function | exit 2 before any row is read; each object is named |
| Source missing, or a name that is not a lowercase identifier | exit 2 before any write |
| `<schema>` already in `goat_admin` and every table matches | exit 0, nothing written (the re-run of a finished merge) |
| `<schema>` already in `goat_admin` and something differs | exit 3, nothing changed; the difference is printed |
| Dump, restore or comparison fails | exit 4; `goat_admin` has no `<schema>`, at most a staging schema the next run drops |
| Staging or scratch left by an earlier failed run | dropped, then the merge completes |
| Rollback | `DROP SCHEMA <schema> CASCADE` in `goat_admin`; the source is as it was |

`ops/postgres/admin-stores-merge/tests/test.sh` runs these against a real
PostgreSQL 16 (18 checks), including sequences, foreign keys, indexes and table
owners carried across.

## Recovery

Binding. The migration runs only through `ops/postgres/admin-stores-merge/drive.sh`,
which enforces what this section sets; `RUNBOOK.md` beside it carries the same
steps for the person running it.

**Backups before each step.** Before `merge` and before `drop-old`, the run
holds two backups, taken by `drive.sh backup` and no older than six hours
(`MAX_BACKUP_AGE_HOURS`):

| Backup | Where it lives | How it is checked |
|---|---|---|
| A full pgBackRest backup of the site's cluster | the site's pgBackRest repository (the stanza's `repo1-path`, on the site's own disk); its label is recorded in the run's state | `pgbackrest info` reports it; the label is recorded |
| A custom-format `pg_dump` of each old store database | copied to a second host given as `--offhost HOST:DIR`, and kept in the run's state directory | read back with `pg_restore --list`; its sha256 on the second host equals the one taken |

Without both, `merge` and `drop-old` stop.

**Rollback per phase.**

| Phase | Rollback | Command |
|---|---|---|
| Merge, before the services switch | drop the new schema after an off-host dump of it; the old database was never modified | `drive.sh rollback-merge <store>`; refused if the new schema differs from the old database (writes since the merge) unless `--discard-writes`, which prints the difference |
| After the services switch | point the connection strings back (`admin_stores_shared_database: false`, run the store roles), then roll back the merge | as above, after the switch-back |
| After `drop-old` | `rollback-merge` is refused: the new schema is the only current copy. Rebuild the old database from its verified dump, or restore the site to the time before the step | `drive.sh restore-dump <store>`; or the point-in-time restore below |

**Point of no return.** `drop-old`, which drops the old databases. It runs only
with `--point-of-no-return`, fresh backups, a verified off-host dump of every
database it drops, no client session in them, every new schema present, and
every old database still equal to the fingerprint saved when it was merged (so
nothing written to it since is lost). After it, recovery is a restore.

**Detection.** Each of these stops the run, records it in the run's journal,
prints the rollback command and exits 5:

- `merge.sh` exits non-zero: 2 (refused before any write), 3 (the new schema
  exists and differs), 4 (copy or comparison failed); its row-count and row-md5
  comparison is part of every merge;
- a Spock subscription on the site that is not `replicating`, or a table sync
  that is not ready (`spock.sub_show_status()`, `spock.local_sync_status`),
  before and after the merge;
- fewer free replication slots than other sites (the condition join-node phase 0
  reports as GB-504);
- after the switch, the portal's or the console's health check failing.

**Point-in-time restore of one site.** Stop the services that write to the
site's Postgres, then Postgres. Restore to the time before the failed step:
`pgbackrest --stanza=<stanza> --type=time --target="<time>" --delta restore`.
Start Postgres; it replays archived WAL to the target and stops. Check the
restored data against the row counts in the run's journal. A replicated
database restored to an earlier time is behind its peers: rejoin it with
`ops/scripts/spock-reseed.py` before starting the services. Archived WAL bounds
the data lost: `archive_timeout` is one minute while every peer keeps up.

**The merge holds the source.** While `merge.sh` copies a store, the old
database's connection limit is 0, so no service login can connect (a connection
limit does not apply to a superuser, so the tool itself still can); after
the final rename it reads the source again and moves the new schema back to
staging if the source changed. The previous limit is recorded in the run's state
directory before the hold, so a run killed in between (`kill -9`, a reboot)
leaves the old database at 0 only until the next `merge.sh` run or
`drive.sh rollback-merge`, which restore the recorded limit first.

**The drill comes first.** `drive.sh preflight` refuses a run unless it is the
drill (`--drill --goatnet <name>`, accepted only for the goatnet the drill
record names as `drill_goatnet`) or names a drill record (`--drill-record FILE`) with the
goatnet it ran on, its date, the measured recovery time in seconds, the rows
lost, and the verdict `pass`. The drill runs on a development goatnet: phase 1,
a rollback from each point in the table above, and one point-in-time restore,
timed from the run's journal. The record lives in the private deployment
overlay's state, where the rollout reads it.

**Downtime per site.** The portal and the console are stopped at a site from
the moment its merge begins until both are healthy on `goat_admin`; nothing
else stops. The drill measures that time for each of the two services at each
site it runs on, and the record carries it beside the recovery time. This ADR
states the measured figure once the drill has run; until then a site's
downtime is unmeasured, and the rollout's first site is the drill's goatnet.

**Who decides.** For a goatnet, its platform admin on duty, then the operator.
Any detection signal stops the rollout at that site until one of them decides.
`drive.sh`, `merge.sh` and join-node phase 0 refuse on their own and need no
decision.

## Rollout order

1. This change: the decision, the migration tool and its test. No role changes
   behaviour.
2. The roles and every reader of the three databases switch to `goat_admin`
   behind `admin_stores_shared_database`: the two store roles (database and
   schema creation, ownership, `pg_hba`, the DSN's `search_path`), the hub
   record (the installer schema `goat_installer`, which `merge.sh` does not
   copy, is installed again in `goat_admin`), the ADR 1288 installer (its owner
   role owns the store's schema in `goat_admin`, not a whole database),
   `budget-notify`, the Zenoh lazy-registry settings, the portal and
   console helper scripts under `ops/scripts` and `ops/goat-id-console/scripts`,
   the monitoring tests, the partition harness, `spock-mesh-peering`'s example
   and schema floor (keyed by store), and the checks that read these names.
3. The drill on a development goatnet, its record kept (Recovery, above).
4. Per goatnet, on each site, through `drive.sh`: preflight with the drill record,
   backup, stop the portal and the console, merge each store, set `admin_stores_shared_database: true`, run the store
   roles, start the services. The old databases stay until the goatnet has run
   a week on the new one; `drive.sh drop-old --point-of-no-return` then drops them.
5. Island mode's replication sets name `goat_admin` instead of three databases.

**Why the migration comes before island mode replicates the stores.** Today
no goatnet replicates the admin stores: Spock replicates only NetBird's
database between sites. So each site moves alone, with only its own portal and
console stopped, and a site that has moved and one that has not do not affect
each other. Once island mode replicates the admin stores, a store would be
replicated under a different database name at moved and unmoved sites, so
moving one site would need every site of the goatnet moved together, with
replication stopped and rebuilt around it. Steps 3 and 4 therefore finish on
every goatnet before step 5, and step 5 refuses a goatnet that still has a site
on the old databases.

## Alternatives considered

- **Keep three databases and raise the limits further.** Rejected: six
  replicated databases cost six processes per peer at every site; the limits
  would have to grow with every store added.
- **Merge all six replicated databases.** Deferred (D2): one apply worker per
  peer would then carry every service, so a lock or migration in one delays all;
  the upstream services' migrations would have to be proven in a shared database
  first.
