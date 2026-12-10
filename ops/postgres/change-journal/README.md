# change-journal

A compacted record of row changes, kept inside each PostgreSQL database, that a
peer catches up from after it has been disconnected for any length of time.

**Status: prototype (0.1.0).** The three behaviours it depends on pass against
PostgreSQL 16.15 with Spock 5 (`tests/RESULTS.md`). It is not deployed on any
goatnet.

## Why

Logical replication (pglogical, Spock, built-in subscriptions) keeps a
replication slot for each subscriber. A slot holds the raw write-ahead log
from the subscriber's last position until it returns, capped by
`max_slot_wal_keep_size`. The cap is measured in log position, not in changed
data, and it fills even when almost nothing changes: one `archive_timeout`
segment switch spends a whole 16 MB segment. When a subscriber stays away past
the cap, Postgres invalidates the slot (`wal_status = lost`), and the only way
back is to copy every table again.

The journal keeps what an absent peer needs in decoded form instead: for each
changed row, its latest version or a delete marker, with the origin node and
commit time of the write that produced it. A peer that was away a minute or a
month asks for everything after its watermark. The journal never grows past one
entry per row, so its size is bounded by the data, not by the outage.

## How it works

| Step | What happens |
|---|---|
| Capture | `cj.track(table)` adds an `ENABLE ALWAYS` row trigger. On every insert, update or delete, including rows logical replication applies, the trigger upserts `cj.journal` keyed by (table, primary key) with the new row image, or a delete marker, in the same transaction. A later change to the same row replaces the entry. |
| Settle | `cj.settle()` gives each committed entry its order (`seq`), and the origin and commit time PostgreSQL recorded for its transaction (`pg_xact_commit_timestamp_origin`). Only settled entries are served, so a peer's watermark never passes a transaction that commits later. |
| Serve | `cj.changes_since(seq, limit)` or `cj.batch_since(seq, limit)` (one JSON array). |
| Apply | `CALL cj.apply(source, batch)` on the peer. Each entry is its own transaction, stamped with the entry's origin and commit time (`pg_replication_origin_xact_setup`), so the row's commit time on the peer is the original one and logical replication's last-update-wins compares against it. An entry older than the peer's row, or than a delete the peer recorded, is skipped. Foreign keys are not checked during a batch (`session_replication_role = replica`, as logical replication's apply runs), because compaction can put a child before its parent. |
| Prune | `cj.prune(interval)` drops delete markers older than the longest outage a peer must survive. |

Schema `cj` and everything in it belong to the `NOLOGIN` role `cj_owner` and
grant nothing to `PUBLIC`; it is installed and driven by the installing
superuser. The capture trigger runs as `cj_owner`, so roles that write tracked
tables need no grant on `cj`. `SELECT cj.grant_reader('<role>')` lets the role
peers connect as read batches (`cj.batch_since`, `cj.changes_since`) and
nothing else.

There is no replication slot and no retained WAL. Capture uses triggers rather
than a logical-decoding output plugin, so it works on servers whose
`output_plugin_libraries` allows only the replication extension's own plugin.

## Install

In goatcore, the Ansible role `ops/ansible/roles/change-journal` installs it on
a site: SQL pinned by its sha256, the tables Spock replicates tracked, the
reader granted, settle and prune on timers, and an undo.

By hand, from this directory, whether it sits in a monorepo or in its own repository:

```sh
./install.sh -h <host> -U <superuser> -d <database>     # idempotent; re-run to upgrade
psql ... -c "SELECT cj.start('<this node name>');"
psql ... -c "SELECT cj.track('public.some_table');"      # each replicated table in scope
```

Scope: track only tables that logical replication already carries, and no
table that holds identities, credentials or tokens.

Requirements: PostgreSQL 13 or later, `track_commit_timestamp = on`, primary
keys on tracked tables, and a role that may create replication origins.
Transport between nodes is the caller's: the tests move `cj.batch_since` output
with `psql`.

## Tests

```sh
IMAGE=<postgres 16 + spock image> tests/run.sh     # DOCKER=podman to use podman
```

Two nodes in containers; nothing outside this directory is used.

## Limits of this version

- Generated columns are skipped on apply; unchanged TOAST values are read from
  the row image, so they are complete.
- One trigger write per row change; write-heavy tables pay that cost.
- Schema changes are not journaled; both nodes must run the same schema.
- Clock skew between nodes changes which write wins, as it does for
  last-update-wins in general.

## Licence

Apache License 2.0. See `LICENSE` and `NOTICE`.
