# postgres-spock

Spock-enabled PostgreSQL 16 image for the goat multi-site mesh.

Design: `docs/design/ha-multi-site.md` §5.

## What it is

A thin overlay on `ghcr.io/pgedge/pgedge-postgres:16-spock5-minimal`:

- Config file baked in (`postgresql.conf`, `pg_hba.conf`) tuned for Spock.
- Init SQL (`init/*.sql`) runs on first boot: verifies config, creates the
  three Netbird databases, loads the Spock extension per replicated DB.

Node registration (`spock.node_create`) and subscriptions (`spock.sub_create`)
are driven by Ansible per-site, not baked in — every node needs site-specific
DSNs, peer lists, and a replicator password.

Published as `ghcr.io/usareur-af/postgres-spock` by the matching CI workflow
([.github/workflows/postgres-spock.yml](../../../.github/workflows/postgres-spock.yml)),
multi-arch (`linux/amd64` + `linux/arm64`).

CI jobs that run the image (the partition harness, the smoke, revoke, exporter
and forward-origins tests, the Ory soak) pull the published image named in
`ci-image.txt` by digest while the image's inputs (`Dockerfile`, `conf/`,
`init/`, `build/`) are as they were at the commit it was built from
(`ci-image.sh`), so they do not depend on the package sources the build
fetches from. A change to those inputs makes the jobs build the image again;
after it merges and main publishes the image, `ci-image.sh pin <image>@sha256:<digest>`
points `ci-image.txt` at it.

When such a job's build cannot finish (a package source down) and only `conf/`
or `init/` changed, `ci-image.sh overlay` gives the job the published image
with this change's `conf/` and `init/` copied over it: the Dockerfile only
copies those files in, and no later step reads them. The job log carries a
warning with the overlay's image id. A change to the `Dockerfile` or `build/`
still fails, naming which, since those layers come only from a build.

| Inputs compared with the published image | `build`, pull request | `build`, push or tag | `reproducible` |
|---|---|---|---|
| the same | nothing | retags the pinned digest; builds nothing | nothing |
| only `conf/` or `init/` changed | `ci-image.sh ensure` | builds and publishes from the sources; publishes the layered image when `reproducible` could not build them | pull request: that overlay twice; push: the sources twice, or the layered image twice when the source build does not finish |
| anything else changed | builds from the sources | builds and publishes from the sources | the sources twice |

A run publishes the image `reproducible` built twice and compared. On a push
that changes only `conf/` or `init/`, a source build that cannot finish (a
package source down) no longer fails the run: `reproducible` builds the layered
image twice instead (the published image by its pinned digest with this
commit's `conf/` and `init/` copied over it, `ci-image.sh overlay-file`), and
`build` publishes that image for both architectures under main's tags and an
extra `layered-sha-<short sha>` tag. Its labels say what it is:

| Label | Value |
|---|---|
| `org.goat.postgres-spock.build` | `layered` |
| `org.opencontainers.image.base.name` | the image it was layered on, by digest (`image=` in `ci-image.txt`) |
| `org.opencontainers.image.base.digest` | that digest |
| `org.goat.postgres-spock.base.revision` | the commit that image was built from |

`ci-image.sh pin` on a layered image adds `layered_on=` to `ci-image.txt`. A
change to the `Dockerfile` or `build/` is never layered: it publishes only a
build from the sources.

## Layout

```
ops/postgres/spock/
├── Dockerfile
├── conf/
│   ├── postgresql.conf      baked into image; used via `-c config_file=...`
│   └── pg_hba.conf          same; Ansible renders site-specific replicator
│                            lines between the BEGIN/END markers at deploy time
├── build/
│   └── goat-pg-local-ident  the entrypoint: keeps the socket's map lines in
│                            $PGDATA/pg_ident.conf, then runs the base entrypoint
├── init/
│   ├── 00-verify-config.sql fails fast if wal_level/spock preload missing
│   ├── 01-databases.sql     CREATE DATABASE netbird, netbird_idp, netbird_events
│   └── 02-spock-extension.sql CREATE EXTENSION spock in replicated DBs
└── README.md
```

## Run

Always start with the baked config path:

```
docker run -d --name pg-a \
  -p 5432:5432 \
  -e POSTGRES_PASSWORD=... \
  ghcr.io/usareur-af/postgres-spock:latest \
  postgres -c config_file=/etc/postgresql/postgresql.conf
```

The `init/00-verify-config.sql` script will abort startup if you forget the
`-c config_file=...` and end up with the initdb-default `postgresql.conf`
(which has `wal_level=replica`).

## Spock prerequisites encoded in the config

The bits of `postgresql.conf` that matter for replication correctness
(captured here because it's easy to drift):

| Setting | Value | Why |
|---|---|---|
| `wal_level` | `logical` | Required for any logical replication |
| `max_worker_processes` | `96` | Spock's apply workers and managers, and parallel queries. See "Slot and sender capacity" |
| `max_replication_slots` | `64` | One slot per remote subscriber per DB, and one for a streaming standby. See "Slot and sender capacity" |
| `max_wal_senders` | `64` | Same — one per outbound replication stream |
| `max_slot_wal_keep_size` | set here, and raised on a pair's primary (both values below) | Safety valve — invalidates a slow slot before disk fills. **Critical for island-mode scenarios.** See "The slot WAL cap" |
| `track_commit_timestamp` | `on` | Required for LWW conflict resolution |
| `shared_preload_libraries` | `spock` | Loads the Spock extension at startup |

## Slot and sender capacity

Each site holds one logical replication slot, and one WAL sender, for every
other site that subscribes to each replicated database (`netbird` from
`spock-mesh-peering`, `kratos` and `hydra` from `ory-narrow-repset`), and one
more for a streaming standby when the site has a pair. With D replicated
databases and N sites in a full mesh that is D × (N − 1) slots and senders,
plus the standby's.

A site also runs one Spock apply worker for each subscription it holds (D for
each other site), one Spock manager for each replicated database, and three
more: the Spock supervisor, the `spock_failover_slots` worker and Postgres's
logical replication launcher. That is D × N + 3 background workers, measured
with three databases as 12 at three sites, 15 at four and 18 at five (Spock
5.0.11, PostgreSQL 16.15). A site short of workers does not start a database's
Spock manager, and none of that database's subscriptions reaches
`replicating`. Parallel queries take their workers from the same pool
(`max_parallel_workers`, 8 by default).

| Setting | Value | Holds |
|---|---|---|
| `max_replication_slots` | 64 | D × (N − 1) + 1: 57 at four databases and 15 sites |
| `max_wal_senders` | 64 | the same count |
| `max_worker_processes` | 96 | D × N + 3 + 8 parallel: 71 at four databases and 15 sites |

Plan for at most 15 sites at four databases: that leaves 7 slots and senders
spare for a reseed's temporary slots and a second standby. Sixteen sites take 61
of 64, with 3 spare. Four databases is island mode's count once the admin stores
share one database (ADR 1296). The cost of each process was measured on a three-site mesh of four
databases (`docs/measurements/spock-process-cost-2026-12/`): a WAL sender used
about 1.7 MiB of private memory and 2.6 MiB proportional, an apply worker about
1.6 MiB and 3.0 MiB, each under 0.4 % of a core at 4 rows a second per
database. At 16 sites that projects to about 340 MiB and 38 % of one core per
site at that write rate, inside the smallest supported host (4 GiB, 2 vCPU).
CPU grows with the write rate, because every sender reads the whole WAL; a
sender's decoding buffer is bounded by `logical_decoding_work_mem` before it
spills to disk.

A change of any of these settings takes effect only when Postgres restarts. On
a site with a streaming pair the standby needs values at least as large as the
primary's, so it restarts on the new image first.

Going back to the previous image (32 slots and senders, 48 workers, a 1 GB slot
WAL cap) is safe only while the site uses no more than it allows. Read before
moving the pin back: `SELECT count(*) FROM pg_replication_slots` must be at most
32, and the WAL its slots retain,
`SELECT max(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)) FROM pg_replication_slots`,
at most 1 GB. Above 32 slots the previous image refuses to start; above 1 GB of
retained WAL it invalidates the slots behind it at its first checkpoint, and
those subscribers must be seeded again.

## The slot WAL cap

`max_slot_wal_keep_size` is the most WAL a replication slot may hold before
Postgres invalidates it, and the subscriber behind it must be seeded again
(`docs/operations/post-partition-convergence-runbook.md` §A). Two places set
it, and both values are meant:

| Where | Value | Which Postgres |
|---|---|---|
| This image's `conf/postgresql.conf`, which every site's `postgres-a` starts with (`-c config_file=`) | 4 GB | every site |
| The `postgres-streaming-replication` role, variable `postgres_max_slot_wal_keep_size`, written with `ALTER SYSTEM` | 6 GB | the primary of a site with a streaming pair (`intra_site_pair: true`), and its standby, whose data directory is a copy of the primary's |

Postgres reads `postgresql.auto.conf`, where `ALTER SYSTEM` writes, after the
configuration file, so on a pair's primary the role's value is the one in
effect. Nothing passes the setting on the command line. Every other site runs
with the image's value.

The two differ because the hosts do. A site with a streaming pair runs its
database on the storage tier sized for it, and holds a slot's WAL for longer
outages: 6 GB is about 18 hours at the write rate measured during F-093
(about 330 megabytes an hour), and days at a normal rate. A site with no pair may be
one small machine, such as a goatlite or a phone node, and the image sets its
cap at 4 GB. All of a site's slots share one WAL stream, so the cap bounds the
WAL the site keeps in total, from its furthest-behind slot, not per slot: a site
needs free space under its PGDATA of at least 8 GiB, or twice its cap if that is
larger. join-node phase 0 checks this on every existing Spock site before a new
site joins (GB-585), and the postgres-spock deploy play checks it on every host,
against the cap the host will run with, before any host moves.

Most of what counts against the cap is not data. `archive_timeout` closes a
part-filled 16 MB segment so it can be archived, and each close moves the WAL
position to the next segment boundary; the cap counts WAL position. At one
minute that is 16 MB a minute of position whatever the write rate (measured on
an idle founder: under 0.05 MB a minute of real WAL), which spends the image's
cap in about four hours. The `pgbackrest` role's `wal-retention-governor` therefore
holds `archive_timeout` at one minute while every logical slot keeps up and
moves it to 15 minutes once one falls 15 segments behind, so an absent
subscriber's slot lasts about 2.7 days at an idle site instead of four hours.
Replication to connected subscribers streams per commit and does not depend on
`archive_timeout`.

How long a subscriber may be away depends on the site that holds its slot:
the cap there divided by that site's WAL rate. Read the live value on that
site (`SHOW max_slot_wal_keep_size;`, or the exporter's
`spock_config_max_slot_wal_keep_size_bytes`). Never assume either number.
`ops/ci/check-slot-wal-cap-agrees.py` holds this section's table to the two
values, row by row: the image's as Postgres reads it (the last assignment,
includes followed) and the role's default. It refuses a command line that
passes the setting, and a size written beside `max_slot_wal_keep_size` in any
other file, except a file listed with its reason in
`ops/ci/slot-wal-cap-mentions.allow`.

## Sign-in on the Unix socket

The first `local` rule of `conf/pg_hba.conf` is
`local all all peer map=postgres-a-local`: Postgres asks the kernel which OS
user is on the socket and looks that user up in the `postgres-a-local` map in
`$PGDATA/pg_ident.conf`. The image's entrypoint, `build/goat-pg-local-ident`,
keeps this block in that file before the server takes a connection, on a new
data directory after `initdb` and before the init files run, and on every
later start:

```
# --- BEGIN goat postgres-a-local ---
postgres-a-local postgres all
postgres-a-local root all
# --- END goat postgres-a-local ---
```

So `docker exec postgres-a psql`, as postgres or root, signs in as any role
without a password, and no password goes on the command line. Any other uid
signs in only as a role that another line of the map names. A shared
`pg_hba`/`pg_ident` writer, `ops/ansible/tasks/postgres-a-hba.yml` (designed,
not built), adds such lines in its own marked blocks; the entrypoint leaves
any other block as it is. A uid
with no name in the image's `/etc/passwd` is refused; uid 1000 is named
`spire-server` for that reason. A file with a `BEGIN` marker and no `END`
marker, or the reverse, stops the start with exit 65.
`bash tests/local-ident/run.sh <image>` checks all of this on a built image.

## Operational notes

- **Coordinated upgrades**: Netbird AutoMigrate-emitted DDL does not replicate
  through Spock. Follow `docs/design/ha-multi-site.md` §6
  before upgrading Netbird at any site.
- **Slot invalidation recovery**: if `max_slot_wal_keep_size` is exceeded
  during a multi-day partition, the slot goes invalid and the disconnected
  node must be rebuilt via `pg_basebackup` + re-subscribe. Runbook:
  [`docs/operations/post-partition-convergence-runbook.md`](../../../docs/operations/post-partition-convergence-runbook.md) §A.
