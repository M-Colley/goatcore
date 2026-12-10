# Runbook: moving the admin stores into the shared database, one site

What this does: moves `portal_registry`, `id_console_onboard` and
`id_console_orgs` on one site into their schemas of `goat_admin`
([ADR 1296](../../../docs/adr/1296-admin-stores-share-one-database-one-schema-each.md)).
Every step goes through `drive.sh`, which refuses a step whose backups, drill
record or gates are missing, and prints the rollback when it stops.

A whole goatnet runs steps 1 to 4 on every site with one command,
`goatbuilder migrate admin-stores <environment>` (`--drill` for the drill,
`--dry-run` to see each site's steps and commands): it stops at the first site
that fails and prints that site's rollback from `drive.sh`, and a re-run skips
finished sites ([goatbuilder.md](../../../docs/design/goatbuilder.md),
"migrate admin-stores"). The steps below are what it runs, and the recovery
when it stops.

Who decides when it stops: the goatnet's platform admin on duty, then the
operator. Any stop (exit 5) halts the rollout at this site until one of them
decides.

Run as root on the site's management host, from the tool's directory, with a
state directory kept for this run (default `/var/lib/goat-admin-stores-merge`).

## 0. Only after the drill

The drill runs first on a development goatnet: steps 1 to 6 below with
`--drill` in step 1, a rollback from each point (step 4 before and after the
switch, step 7), and one point-in-time restore (step 8). Read the recovery time
and the rows lost from `drive.sh status` (the journal's timestamps) and write
the drill record, JSON with `goatnet`, `date`, `recovery_time_seconds`,
`rows_lost` and `verdict` (`pass`), into the deployment overlay's state. Every
other goatnet names that file in step 1.

## 1. Preflight

```
./drive.sh preflight --drill-record <drill-record.json> --offhost <second-host>:<dir>     # the drill itself: --drill --goatnet <drill goatnet>
```

Passes when the drill record is complete, every Spock subscription on the site
is `replicating` with every table sync ready, and the site has a free
replication slot for each other site (GB-504's condition). With `--offhost`, it
also checks, as the user that runs the backup, that this host reaches the second
host over SSH with no prompt, that the directory there is writable and that the
host has `sha256sum`. Nothing changes.

## 2. Backups

```
./drive.sh backup --stanza <site>-netbird --offhost <second-host>:<dir>
```

Takes a full pgBackRest backup and records its label; dumps each old store
database, reads each dump back, copies it to the second host and checks its
sha256 there. Repeat if more than six hours pass before step 3 or step 6.

## 3. Merge

Stop the portal and the ID console, then:

```
./drive.sh merge
```

Each store is copied, compared table by table (row count and an md5 of every
row) and renamed into place. Stops on any `merge.sh` refusal or failure, or a
Spock subscription that is not replicating afterwards.

## 4. Switch, and roll back if needed

Set `admin_stores_shared_database: true` for the site, run the store roles
with the Postgres superuser password, as `ops/scripts/goat-standup.sh` runs
them (`-e 'postgres_superuser_password={{ lookup("env", "<SITE>_PG_PASS") }}'`
on `portal-deploy.yml` and `id-admin-console-deploy.yml`), start the services,
and check the portal's and the console's health. On a host that already has a
store, the store roles add the pg_hba line that admits each service to
`goat_admin` only when they have that password
(`roles/goat-zenoh-portal-store/tasks/main.yml`,
`roles/id-admin-console-store/tasks/main.yml`); without it the service is
pointed at `goat_admin`, Postgres refuses it (`no pg_hba.conf entry`), and the
play stops at its settle check.

Where `goat_admin` replicates, apply the observability role
(`site-bootstrap.yml` phase 4 on the mgmt host) with the id-admin-console
deploy or right after it; until both have run, `SpockMeshSubscriptionsMissing`
fires for `goat_admin`.

If health fails or anything is wrong:

- before the switch: `./drive.sh rollback-merge <store>`
- after the switch: set `admin_stores_shared_database: false`, run the store
  roles (the services go back to their old databases), then
  `./drive.sh rollback-merge <store>`. Anything written in the new schema since
  the switch makes it refuse and print the difference; `--discard-writes` drops
  those writes, after dumping the schema to the second host.

The old databases are untouched until step 6.

## 5. Run a week

Leave the old databases in place while the site runs on `goat_admin`.

## 6. Point of no return: drop the old databases

```
./drive.sh backup --stanza <site>-netbird --offhost <second-host>:<dir>
./drive.sh drop-old --point-of-no-return
```

Refuses unless the backups are fresh, every database it drops has a verified
off-host dump, no client uses them, every new schema exists, and every old
database is unchanged since it was merged. After this, recovery is a restore,
and `rollback-merge` is refused.

## 7. After the point of no return: rebuild an old database

```
./drive.sh restore-dump <store>
```

Rebuilds the old database from this run's verified dump (fetch it from the
second host into the state directory if the local copy is gone). Then point the
service back at it as in step 4.

## 8. Point-in-time restore of the site

1. Stop the services that write to the site's Postgres, then Postgres.
2. `pgbackrest --stanza=<site>-netbird --type=time --target="<time before the failed step>" --delta restore`
3. Start Postgres; it replays archived WAL to the target and stops.
4. Check the restored data against the row counts in the run's journal
   (`./drive.sh status`).
5. A replicated database restored to an earlier time is behind its peers: rejoin
   it with `ops/scripts/spock-reseed.py`, then start the services.

Archived WAL bounds the data lost: `archive_timeout` is one minute while every
peer keeps up.
