# Spock replication: what each sender and apply worker costs (2026-12-04)

**Question.** What does each WAL sender, Spock apply worker and Spock manager
cost in memory and CPU, so `max_replication_slots`, `max_wal_senders` and
`max_worker_processes` can be raised without overloading the smallest supported
host (4 GiB RAM, 2 vCPU, `ops/postgres/spock/conf/postgresql.conf`)?

**Method.** `spock-process-cost.sh` in this directory: three containers of the
pinned `postgres-spock` image (PostgreSQL 16.15, Spock 5.0.11, arm64, under
Podman with 2 vCPU and 2 GiB), four databases each, a table in Spock's
`default` set, and every site subscribed to every other in every database: 24
subscriptions, all `replicating`. On one site it reads, for every Postgres
process, the private memory (`Private_Clean + Private_Dirty`, USS) and the
proportional memory (`Pss`) from `/proc/<pid>/smaps_rollup`, and the CPU ticks
from `/proc/<pid>/stat`, over 60 s idle and then over 90 s while every site
inserts 4 rows a second into each database (the measured site applies 32 rows a
second from its two peers). Raw output: `run-2026-12-04.txt`.

**Results (per process, site a: 8 senders, 8 apply workers, 4 managers).**

| Process | USS idle | PSS idle | CPU idle | USS busy | PSS busy | CPU busy |
|---|---|---|---|---|---|---|
| WAL sender | 1.6 MiB | 2.7 MiB | 0.03 % | 1.7 MiB | 2.6 MiB | 0.36 % |
| Spock apply worker | 1.4 MiB | 2.6 MiB | 0.09 % | 1.6 MiB | 3.0 MiB | 0.28 % |
| Spock manager | 1.2 MiB | 2.2 MiB | 0.07 % | 1.2 MiB | 2.0 MiB | 0.03 % |

All Postgres processes on the site together: 93.5 MiB PSS idle, 99.2 MiB busy.

**Projection (inferred, linear in process count).** A site in a full mesh of
16 sites with four replicated databases runs 60 senders, 60 apply workers and
4 managers: about 340 MiB PSS and about 38 % of one core at this write rate.
CPU grows with the write rate, since every sender reads the whole WAL; a
sender's decoding buffer is bounded by `logical_decoding_work_mem` before it
spills to disk, so a burst of large transactions can raise memory above the
steady figure.

**What it does not show.** The projection was not run at 16 sites; per-process
cost was measured at two peers and multiplied. The write rate is light. A test
at the real number of peers and a production write rate on the smallest host is
the next measurement.
