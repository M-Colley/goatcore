# admin-stores-merge

Moves one of goat's admin stores (`portal_registry`, `id_console_onboard`,
`id_console_orgs`) from its own database into its schema of the shared
database `goat_admin` ([ADR 1296](../../../docs/adr/1296-admin-stores-share-one-database-one-schema-each.md)).

A site is migrated only through `drive.sh`, which runs the phases in order and
enforces the Recovery section of ADR 1296: a drill record before any run that is
not the drill, a verified pgBackRest backup and off-host dumps before `merge`
and `drop-old`, gates on Spock replication and replication-slot capacity, a
scripted rollback for each phase, and an explicit flag at the point of no
return. [RUNBOOK.md](RUNBOOK.md) carries the same steps for the person running
it. `drive.sh` calls `merge.sh` for each store:

```
merge.sh <source-database> <schema> [--target goat_admin] [--fingerprint-out FILE]
merge.sh <source-database> <schema> --verify-only      # compare, write nothing
merge.sh <source-database> <schema> --print-fingerprint
```

While it copies, the source's connection limit is 0 (restored on exit; the
previous value is recorded in `$STATE_DIR/hold.<source>` first, so a killed run's
hold is undone by the next run or by `drive.sh rollback-merge`), and after the
final rename it reads the source again. The portal store role's installer schema,
`goat_installer`, is not copied: that role installs it again on its next run.

Run it on the management host, with the store's service stopped, once per
store. It talks to the `postgres-a` container as the superuser through
`docker exec` (`PG_CONTAINER` and `DOCKER` override both).

It copies the source's `public` schema through a scratch database into a
staging schema, compares every table with the source (row count and an md5 of
every row), and only then renames the staging schema into place in one
transaction. The source database is never modified.

| Exit | Meaning |
|---|---|
| 0 | merged, or already merged (every table matches; nothing written) |
| 2 | refused before any write: a client session in the source, an unreachable or missing source, a name that is not a lowercase identifier, or objects in the source that the tool does not copy (functions, types, operators, casts, rules or triggers owned by a role that can log in, or a constraint, default, generated column or index calling such a function; each is named) |
| 3 | refused: the schema already exists in the target and differs from the source; the difference is printed |
| 6 | (`--verify-only`) no such schema in the target |
| 4 | the copy or the comparison failed; the target has no new schema, and the next run drops any staging it left |

Rollback: `DROP SCHEMA <schema> CASCADE` in `goat_admin`, and point the service
back at its old database.

Tests: `tests/test.sh` for `merge.sh` and `tests/drive-test.sh` for `drive.sh` (Docker, or
`DOCKER=podman`), both run in CI by `.github/workflows/admin-stores-merge.yml`.
