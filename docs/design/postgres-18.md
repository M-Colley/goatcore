# PostgreSQL 18 for postgres-spock

| Field | Value |
|---|---|
| Status | **Image and the paths in the roles built; its CI and the upgrade designed, not built.** The Dockerfile builds the 18 image (`PG_MAJOR=18`), measured on one local amd64 build (section 6, B1). `postgres_major` sets the paths in the roles, the image deploy refuses a pin on another major, and the stack plays refuse a `postgres_major` that differs from the pin or the running server (C0, C1). The workflow that builds and publishes the image and the per-site upgrade are designed, not built. Every goatnet runs PostgreSQL 16.15 with Spock 5 today. |
| Decided by | [ADR 1325](../adr/INDEX.md) decision 4: the server end of the database hop's hybrid key exchange needs PostgreSQL 18, and the move is its own change with its own migration across every Spock member |
| Companions | [`postgres-os-refresh.md`](postgres-os-refresh.md) (how the image's packages are pinned), [`pgbackrest.md`](pgbackrest.md), [`spock-mesh-peering.md`](spock-mesh-peering.md), [`island-mode-multi-writer.md`](island-mode-multi-writer.md) |
| Audience | Whoever builds the image or the upgrade step, and whoever runs the upgrade on a goatnet |

## 1. What changes, and why

PostgreSQL 16 sets the server's TLS key exchange from `ssl_ecdh_curve`, one classical curve, so a
client that offers the hybrid group SecP256r1MLKEM768 ends on P-256. PostgreSQL 18 replaces that
setting with `ssl_groups`, a list, and the server then negotiates the hybrid group. Every site's
`postgres-a` moves to PostgreSQL 18, one site at a time, while the Spock mesh keeps replicating.

The move keeps everything else: Spock 5 (5.0.15, the same release the PostgreSQL 16 image carries),
the same extensions, pgEdge's minimal image as the base, the same signed-package pinning, and the
same data model.

## 2. The image

**Plain:** a second image, `postgres-spock` on PostgreSQL 18, is built from the same Dockerfile and
published beside the 16 image; a goatnet switches by its pin, site by site.

**Detail.**

| Part | PostgreSQL 16 today | PostgreSQL 18 |
|---|---|---|
| Base | `ghcr.io/pgedge/pgedge-postgres:16-spock5-minimal` by digest | `ghcr.io/pgedge/pgedge-postgres:18.7-spock5.0.15-minimal-1`, index `sha256:0084071c1be4617dc07df3080ea25e4a9b9c89b665ceb81a1bcbe17ca4238713` (linux/amd64, linux/arm64) |
| OpenSSL | system `libssl.so.3`, 3.5.5 | system `libssl.so.3`, 3.5.9 (measured in the base's layers): the default provider has ML-KEM and the hybrid groups |
| Contrib (`pg_trgm`, `btree_gin`) | `pgedge-postgresql16-contrib` from the `contrib-cache` stage (`ops/postgres/spock/Dockerfile`): the signed RPM taken from a pinned image, its header signature checked against pgEdge's key, `rpm -V`, rebuilt reproducibly | `pgedge-postgresql18-contrib`, by the same stage, taken from pgEdge's own `18.7-spock5.0.15-standard-1` image (index `sha256:5f9247a8016b7bb618a4602483ce9f8a50229af9583693efcb235fc53b8c4b25`), which has it installed. The minimal base does not ship it, and `dnf.pgedge.com` does not answer |
| pgBackRest | 2.60.1 | 2.60.1 (pgBackRest added PostgreSQL 18 in 2.55.0). Measured on the 18 image: `stanza-create`, a full backup with WAL archiving, and a restore that started and returned the backed-up rows |
| OS fixes | Rocky Linux 9.8's, by exact version ([`postgres-os-refresh.md`](postgres-os-refresh.md)) | Rocky Linux 9.9's, by exact version: the 18 base is on 9.9 |
| Binaries and data | `/usr/pgsql-16`, `/var/lib/pgsql/16/data` | `/usr/pgsql-18`, `/var/lib/pgsql/18/data` |

The Dockerfile takes the major version as one build argument (`PG_MAJOR`, 16 or 18) that selects
the base digest, the contrib package name and its header pins, and the paths. The 16 image keeps
building unchanged until no goatnet pins it.

## 3. Configuration

**Plain:** two settings differ between the majors; every other setting carries over.

**Detail.**

- `ssl_groups = 'SecP256r1MLKEM768:prime256v1:secp384r1'` on PostgreSQL 18, written with the
  server's other TLS settings (`ssl = on`, the certificate and key from `/svid`) when the site's
  `postgres_tls` switch (`ops/ansible/tasks/postgres-a-tls.yml`) is on or required. PostgreSQL 18
  renamed `ssl_ecdh_curve` to `ssl_groups` and still reads the old name; the 18 image writes only
  `ssl_groups`.
- `output_plugin_libraries = 'spock_output'` stays: PostgreSQL 18.6 and later, like 16.15, require
  every logical decoding output plugin to be named there (`ops/postgres/spock/conf/postgresql.conf:80`).
- `shared_preload_libraries = 'spock'` and the replication settings are unchanged.

## 4. What names the major version

**Plain:** every path and image that names PostgreSQL 16 takes the major from one variable, so a
site on 18 and a site on 16 run from the same roles.

**Detail.** One group variable, `postgres_major` (16 or 18, `ops/ansible/group_vars/all.yml`), feeds the places below; a command that runs inside the container (the failover script's promote) reads the container's own `PGDATA` instead:

| Place | Where |
|---|---|
| `postgres_container_data_path` | `ops/ansible/roles/postgres-streaming-replication/defaults/main.yml:166` |
| `pgbackrest_pg1_path` | `ops/ansible/roles/pgbackrest/defaults/main.yml:33` |
| `postgres_encoding_migrate_pgdata` | `ops/ansible/roles/postgres-encoding-migrate/defaults/main.yml:60` |
| the promote command in the failover script | `ops/ansible/roles/keepalived-mgmt/templates/keepalived-mgmt-notify-master.sh.j2:23` |
| `postgres_basebackup_client_image` (its major must match the server's) | `ops/ansible/roles/postgres-streaming-replication/defaults/main.yml:31`, from a digest-pinned image per major (16 and 18) |
| the volume mount of `postgres-a` (and `postgres-b`) | `ops/compose/mgmt-host/docker-compose.yml`, `docker-compose.phase2.yml`: the path from `${POSTGRES_MAJOR:-16}`; on `postgres-a` the volume from `${POSTGRES_DATA_VOLUME:-pgdata-a}` (`pgdata-a` on 16, `pgdata-a-18` on 18, both declared), each rendered into `.env` by `mgmt-host.yml` and `site-bootstrap.yml`; `postgres_data_volume` in `postgres-streaming-replication` follows the same choice |
| the image's own tests | `ops/postgres/spock/tests/local-ident/run.sh`, `tests/contrib-provenance/run.sh`, `ops/ansible/roles/postgres-spock-image/tests/run.sh` |

The pin a site deploys stays `postgres_spock_image` in `ops/pins/fleet-pins.yaml`; a site on 18
pins the 18 image and sets `postgres_major: 18` in the same reviewed change.

## 5. The per-site upgrade

**Plain:** each site's database is upgraded in place with `pg_upgrade`, one site at a time, while
the other sites keep running and replicating; pgEdge documents this procedure for Spock, and goat's
upgrade step runs it.

**Detail.** The procedure follows pgEdge's rolling upgrade
([`docs/modify/pg_upgrade_rolling_tutorial.md`](https://github.com/pgEdge/spock/blob/main/docs/modify/pg_upgrade_rolling_tutorial.md)
in `pgEdge/spock`), applied to a goat site, which has one `postgres-a` primary, at most one
streaming standby behind keepalived, and pgBackRest. For a site `S`:

1. **Preconditions.** DDL replication is off for the window. Every other site has applied
   everything `S` committed (each logical slot on `S` confirmed past `S`'s current LSN). A
   pgBackRest backup of `S` completes. `max_slot_wal_keep_size` on the other sites covers the
   window, since their slots for `S` hold WAL while `S` is down. The Docker volume filesystem on
   `S`'s primary has free space of at least the cluster's size (`pg_database_size` summed) plus
   the slot WAL cap, for the copy step 4 makes.
2. **Record `S`'s replication origins** (`spock.subscription` joined with
   `pg_replication_origin_status`): `pg_upgrade` does not carry them over.
3. **Stop applying at `S`.** Disable `S`'s own subscriptions, and drop every other site's
   subscription to `S` (its slot on `S` goes with it).
4. **Upgrade.** Stop `postgres-a`. In a one-off container of the 18 image, with the site's 16
   volume mounted at `/var/lib/pgsql/16/data`, a new volume `pgdata-a-18` at
   `/var/lib/pgsql/18/data`, and the 16 binaries (`/usr/pgsql-16`, copied out of the pinned 16
   image) mounted read-only: `initdb` the 18 cluster with the old cluster's encoding, locale and
   checksum setting; `pg_upgrade --check`, then `pg_upgrade --copy`, with the new cluster's server
   started on the image's configuration (Spock needs `track_commit_timestamp = on` to start).
   Then start `postgres-a` from the 18 image on `pgdata-a-18`: with `postgres_major: 18` the
   rendered `.env` carries `POSTGRES_MAJOR=18` and `POSTGRES_DATA_VOLUME=pgdata-a-18`, and the
   compose file mounts that volume at the 18 path (C1).
5. **Standby.** A standby cannot follow a major-version change: rebuild it from the upgraded
   primary with `pg_basebackup` (the 18 client image), then confirm it streams.
6. **Rejoin.** Restore `S`'s replication origins from step 2, recreate every other site's
   subscription to `S` from the recorded position, and re-enable `S`'s own subscriptions. Confirm
   every subscription replicates and the sites agree (`spock-drift-watch`).
7. **Backups.** pgBackRest's stanza is upgraded (`stanza-upgrade`) and a full backup taken on 18.

Mixed majors are a supported state during the rollout: pgEdge's procedure runs one node at a time
while the others stay on the old major, and Spock replicates between them. A goatnet is done when
every site pins the 18 image.

**Why `--copy` into a new volume, not `--link`.** `--link` hard-links the old cluster's files
into the new one, and a hard link cannot cross mount points; the compose file mounts the data
volume itself at the data directory, so the 18 cluster has no place on the same mount without
changing the 16 layout. `--copy` needs free disk equal to the cluster's size (checked in step 1)
and takes longer, and in return the 16 volume is never written by the
upgrade.

Measured on one local amd64 host (the 18 image built from `PG_MAJOR=18`, `/usr/pgsql-16` copied
out of the published 16 image, a cluster with Spock 5.0.11): `pg_upgrade --check` and the
upgrade pass, the 18 server starts on the result with the rows intact, and the Spock extension
reads 5.0.15, the 18 image's release, with no `ALTER EXTENSION`. That run used `--link` within one
mount; `--copy` is the same procedure with copied files.

The step is a goatbuilder verb in the shape of `goatbuilder migrate admin-stores` (one site at a
time, stopping at the first site that fails with its rollback printed): `goatbuilder migrate
postgres-18 <env> [--site <site>] [--dry-run]`. The 16 volume is never written by the upgrade, so
its rollback depends only on what the site wrote after step 4:

- Before step 4 starts the 18 server, nothing is lost: the 16 image starts again on the 16 volume
  (`POSTGRES_MAJOR=16`, the 16 pin), and the other sites' subscriptions to `S` are recreated from
  the origins recorded in step 2.
- From that start until step 6, `S`'s services write to the 18 cluster only, and no other site
  receives those writes (their subscriptions to `S` are dropped). The same rollback discards them.
- After step 6 the other sites hold `S`'s writes on 18 as well, and the 16 volume is behind them.
  There is no downgrade from 18 to 16; the site stays on 18.

## 6. Order of work

| Step | What | Status |
|---|---|---|
| A | This design | written |
| B1 | The Dockerfile builds 18 beside 16 (`PG_MAJOR`): the base, contrib from pgEdge's standard image by the signed-RPM stage, Rocky 9.9's OS fixes; the image tests read the major | built. Measured on one local amd64 build: 16's RUN layers have the same digests as main's; 18 builds reproducibly (two builds without cache, every layer equal); on 18 the smoke checks, `local-ident`, `spire-peer`, `contrib-provenance`, two-instance Spock replication, pgBackRest backup and restore, and SecP256r1MLKEM768 negotiated with `ssl_groups` set pass. The arm64 contrib RPM pin is the digest CI's first arm64 build of 18 printed; that run's amd64 build matched the local x86_64 pin |
| B2 | `.github/workflows/postgres-spock.yml` builds, tests and publishes the 18 image beside 16 on both architectures, and runs ADR 1325's probe against it | designed, not built |
| C0 | The image deploy (`postgres-spock-deploy.yml`, role `postgres-spock-plan`) refuses a pin whose `PG_MAJOR` differs from the major the host's server reports, before any host moves: an 18 image on a 16 volume would not find the cluster at its `/var/lib/pgsql/18/data`. `mgmt-host.yml` and `site-bootstrap.yml` refuse, before their `.env` render, a `postgres_major` that differs from the pin's `PG_MAJOR` or from the major a running `postgres-a` reports (`tasks/postgres-major-agrees.yml`): either would start `postgres-a` on an empty cluster with the site's volume unmounted | built |
| C1 | `postgres_major` (group_vars/all.yml, 16) through the roles: the data path in `postgres-streaming-replication`, `pgbackrest` and `postgres-encoding-migrate`, the basebackup client image per major (`postgres:18-alpine` pinned by digest beside 16's), `POSTGRES_MAJOR` and `POSTGRES_DATA_VOLUME` in the rendered `.env`, so on 18 the compose file mounts the volume `pgdata-a-18` at the 18 path. The failover script's promote reads the container's own `PGDATA`. `postgres-b` (`docker-compose.phase2.yml`) mounts `pgdata-b` at the major's path with no volume per major: an 18 server there refuses the 16 cluster it finds; a volume per major for it is designed, not built | built |
| C2 | `goatbuilder migrate postgres-18`, measured on the VM tier across two sites | designed, not built |
