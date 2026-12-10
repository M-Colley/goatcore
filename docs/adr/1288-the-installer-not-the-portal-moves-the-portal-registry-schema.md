# ADR 1288 — The installer, not the running portal, moves the portal registry's schema

| Field | Value |
|---|---|
| Status | Proposed. Built in the pull request that adds this record: `goat-zenoh-portal install-sql`, `registry.Open` and `registry.MigrateAndOpen` in `ops/goat-zenoh-portal`, and `tasks/schema-install.yml` with `files/registry-schema.sh` in the `goat-zenoh-portal-store` role, which takes this path only when `portal_store_install_sql` is true: false while the pinned portal image has no `install-sql`, and set with the pin that moves to one (`ops/ci/check-portal-install-sql-pin.py`) |
| Date | 2026-12-04 |
| Repo scope | goat core |
| Amends | [ADR 1165](1165-island-mode-multi-writer-every-site-admits.md) D2 (who applies step B's versioned migrations) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1285](1285-a-sites-name-for-the-hub-is-kept-in-a-table-only-the-installer-writes.md); [`island-mode-multi-writer.md`](../design/island-mode-multi-writer.md) §5.2; [`portal-postgres-cutover.md`](../operations/portal-postgres-cutover.md) |

## TL;DR (for a layperson)

The portal keeps its records in a Postgres database. Until now the portal changed the shape of that database itself each time it started. From now on the deployment tool sets up and changes the database's shape, under a role that cannot log in, and the portal's own account can only read and write rows. A portal that finds the database older than it expects stops and says which deployment step to run.

## Context

ADR 1165 D2 moves the portal registry to Postgres (step A) and then reshapes it under a versioned migration table (step B). As built, the running portal applied those migrations at start, so its database login owned the database, the `public` schema and every table and function the migrations made.

The portal role already runs `goat-zenoh-portal-store` before it renders or starts the portal, on every deploy, and that role reaches the database container over its local socket with no stored password.

## Decision

- **The schema belongs to a role that cannot log in.** `portal_db_owner` (default `portal_registry_owner`) is created `NOLOGIN` with no members, owns the registry database, its `public` schema and every object the migrations make. The portal's login (`portal_db_user`) holds `CONNECT` and `TEMPORARY` on the database, `USAGE` on `public`, `SELECT`, `INSERT`, `UPDATE` and `DELETE` on the tables (`SELECT` only on `schema_migrations`), `USAGE` on the sequences and `EXECUTE` on the functions that are not trigger functions. It holds no `CREATE` on the database or any schema. A temporary table the login makes lives only in its own session, and every registry function ends its `search_path` in `pg_temp` (schema version 18), so it reads the registry's own tables whatever temporary table a session has; no registry function runs with its owner's rights. The install's check refuses a function that runs with its owner's rights or does not end its `search_path` in `pg_temp`.
- **The installer applies the migrations.** `goat-zenoh-portal install-sql --owner <role> --login <login>` prints the build's install script: every migration not yet recorded, each in its own transaction under the migration lock, run as the owner role, then the grants above. It reads no database and holds no secret. `tasks/schema.yml` runs it on every Postgres deploy through `docker exec ... psql` over the local socket, with `search_path` fixed to `pg_catalog, pg_temp` for the session, and records the hub (ADR 1285's table). A second run changes nothing.
- **The running portal changes no schema.** `registry.Open` reads the schema version and refuses a database older than the build with `X-PORTAL-001`, naming both versions and the `goat-zenoh-portal-store` role. `registry.MigrateAndOpen` keeps the old behaviour for tests, the partition harness and nothing else.
- **A database the login owns is copied, not handed over.** When the registry database is owned by anyone but the owner role, `registry-schema.sh` makes `<db>_next` owned by the owner role and installs the build's schema there, or, when the old database records an older schema version, the build's schema up to that version. It compares the old database's catalog with it: a database or role setting on the old database, a relation, index or constraint the build's schema does not have, or a column whose name, position, type or collation differs fails the deploy before the portal is stopped, naming it. It then stops the portal, closes the old database to the login (recording its owner and connection limit on it once), reads its schema versions with `COPY` and matches them with the ones `<db>_next` was installed with, copies the rows with `pg_dump --data-only`, compares the dump's row counts with the new database's table by table, and renames in one transaction: the old database becomes `<db>_before_installer_<UTC time>` with connections off, and `<db>_next` becomes `<db>`. Only rows and sequence values are carried. A database moved at an older version is then brought forward to the build's by the same deploy's install step, as the owner role; an old database whose versions are not a set the build installs, or that is newer than the build, fails the deploy, naming both. A failure after the stop gives the old database back to the owner and connection limit it had before the move, leaves no `<db>_next` and starts the portal again; a failure after the rename committed says the registry moved. The kept database is removed only when `portal_registry_remove_kept` names it exactly; a name already removed is reported and changes nothing.
- **The store role runs before the portal.** Every play that names both roles runs `goat-zenoh-portal-store` first; `ops/ci/check-portal-store-before-portal.py` refuses one that does not.

## Alternatives considered

**Keep migrating at portal start.** Simplest, and every existing deploy works unchanged. Not chosen.

**Hand the old database's objects to the owner role in place** (`REASSIGN OWNED`, then `ALTER DATABASE ... OWNER`). One statement and no copy. Not chosen: the registry after the move is a fresh install of the build's schema carrying rows only.

**Bring an older login-owned database to the build's schema in the old database before the copy.** Not chosen: the move runs no migration in the old database. It installs the new database at the old database's version, copies the rows, and brings the new database forward as the owner role. (As first built, the deploy refused an older database and named a previous portal to run once; no portal that migrates its own database reaches the versions this path added, so that step could not be taken.)

## Consequences

**Positive.** The portal's login cannot change the registry's tables or functions, and a deploy states the schema the database is at. A registry database the login owned is replaced by a clean install carrying only its rows.

**Negative.** A portal upgrade now needs the store role to run first; a portal started by hand against an older database stops with `X-PORTAL-001`. Moving a login-owned database stops the portal for the time the copy takes (the registry is small) and leaves a kept database for the operator to remove.

## Assessor view (SCA-R)

Least privilege (AC-6) and configuration change control (CM-3, CM-5): the account a running service uses holds data rights only, and schema change is a deployment action by a role that cannot authenticate. The change to existing databases is a copy with row-count verification (SI-7) and the previous database is kept until the operator removes it by name (CP-9). No waiver.

## Trigger conditions for revisit

- The registry database is replicated before every site has been moved, so a copy-and-rename would have to run under Spock.
- A later schema change cannot be written as SQL run by the owner role (for example a change that needs the running portal's code).
