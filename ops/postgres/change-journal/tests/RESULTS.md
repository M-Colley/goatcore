# Test results

Command, from this directory:

```sh
IMAGE=ghcr.io/usareur-af/postgres-spock@sha256:038f12f0e5339b2722754c06273a2277fcc4e4e17056c8afd2f52f28ed16e56c \
DOCKER=podman tests/run.sh
```

Image: PostgreSQL 16.15, Spock 5, Rocky Linux; `track_commit_timestamp = on`,
`spock.conflict_resolution = last_update_wins`, `spock.exception_behaviour = discard`.
Two nodes, `node_a` and `node_b`, on one container network.

## 2026-12-04: all pass

Tests 1 to 3 passed in three consecutive runs (from 08:34 UTC); all four, 22 checks, passed at 09:04 UTC after the access rules were added. Tests 1 to 3 ran on plain test tables (`t`, `t2`, `x`, `parent`, `child`); test 4 on `pub`.

| Test | Check | Result |
|---|---|---|
| 1 origin-time | an entry older than b's local write is skipped | pass |
| | an entry newer than b's local write is applied | pass |
| | the applied row's commit time on b equals the entry's origin time | pass |
| | the applied row's commit origin on b is the entry's origin (`cj_node_c`) | pass |
| | Spock, applying a's change afterwards, keeps the journal row stamped newer than it | pass |
| | Spock applies a's change over the journal row stamped older than it | pass (1 row in `spock.resolutions`, 0 in `spock.exception_log`) |
| 2 handoff | after the subscription is dropped, a keeps no Spock slot for b | pass |
| | a writes 300 rows, updates 31, deletes 6 while b is unsubscribed; b writes 50 | |
| | b re-subscribes while a writes 300 more rows; b catches up from a's journal | 344 applied, 118 skipped; second round 0 applied, 291 skipped |
| | a and b hold identical rows (md5 over every row, and count) | pass: 744 rows each |
| 3 compaction | one journal entry per key (names recorded schema-qualified, `public.x`) after delete-then-reinsert, delete, parent+child in one transaction, child deleted before parent, parent updated later | pass |
| | the child's entry precedes its parent's in journal order | pass |
| | `x`, `parent` and `child` identical on a and a fresh b; no orphan child | pass |

Test 1 is the fact the design depends on most: PostgreSQL records the stamped
origin commit time as the row's commit timestamp, and Spock's last-update-wins
on the receiving node compares an arriving change against it.
| 4 privileges | a login with no grant on schema `cj` cannot read `cj.journal`, call `cj.put` or `CALL cj.apply` | pass |
| | that login's insert into a tracked table it may write succeeds and is journaled | pass |
| | schema `cj` and every table, sequence, function and procedure in it grant nothing to `PUBLIC` | pass |
| | a role given `cj.grant_reader` reads `cj.batch_since` and `cj.changes_since`, and cannot call `cj.put`, `CALL cj.apply` or read `cj.journal` | pass (27 of 27 checks, 2026-12-04 09:09 UTC) |

## Not tested here

- More than two nodes; a third origin appears only as stamped entries.
- Schema changes between nodes.
- Volume: the tests move hundreds of rows, not gigabytes.
- Clock skew between nodes.
