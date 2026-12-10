# sever-list: what a severed site committed

A step of the sever procedure ([ADR 1205](../../../docs/adr/1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md)
D11). Right after the hub issues `sever_site` (role
[spock-hub-directives](../../ansible/roles/spock-hub-directives/README.md)), the hub lists every
row, in every replicated database, whose current version the severed site's Spock node committed
since a stated time. The hub's admin then revokes each listed row through the ADR 1193 ledger or a
directive. Nothing here revokes or writes anything.

Take the list at the sever. Postgres keeps a commit's origin only while it keeps that commit's
timestamp (`track_commit_timestamp`), so weeks later the rows are counted as of unknown origin
instead of listed.

## Run it

From `ops/ansible`, with the hub site's inventory group and the severed site's Spock node name as
`spock-mesh-peering` names it in netbird:

```bash
python3 ../scripts/sever-list.py --hub-group zagros_hosts --node zagros_b \
    --since 2026-12-08T10:00:00+00:00 --out ~/sever-list-zagros_b.json \
    --play "../scripts/ansible-preflight.sh -i inventory/hosts.ini"
```

`--since` needs its offset. `--dbs netbird,kratos` names the databases; by default they are the
hub-directives applier's: `spock_hub_directives_dbs` when the deployment sets it, else netbird, and
kratos and hydra when Ory is on Spock. In kratos and hydra
the same site's node is `<node>_<db>`; the name is matched exactly, never as a prefix.

The wrapper prints one line per database and writes the record (mode 0600). It exits 1 when any
database was not read whole: a failed read, or a line of the read it does not understand, is never
taken for an empty list. It also exits 1, with no
record, when no database has a Spock node of that name: a mistyped `--node` is never taken for a site
that committed nothing.

## What is listed

| Line in the record | Meaning |
|---|---|
| `rows` | table, primary key (or `ctid` for a keyless insert-only table), commit time |
| `origin_unknown` | per table, rows whose commit origin can no longer be read; counted, not listed |
| `severed_node_here: false` | the database has no Spock node of that site |

Only rows that still exist are listed. A delete, or a version later overwritten, shows only in
`spock.exception_log` and the drift watch. A row the severed site wrote and the hub later changed
is the hub's, and is not listed.

## How it reads

`sever-list.sql` runs once per database, in a session with `default_transaction_read_only` on and a
catalog-first search path. For each table of a replication set it reads each row's `xmin` through
`pg_xact_commit_timestamp_origin()`: Spock's apply stamps a commit with the sending node's
`node_id` as its replication origin, so the rows whose origin is the severed node's id are the
ones it committed. The play `ops/ansible/sever-list.yml` runs it on the hub's primary
(`router_role` A) through `docker exec` into the Postgres container.

## Tests

- `ops/scripts/test_sever_list.py`: the wrapper's parsing and verdicts.
- `test-two-site.sh`: two postgres-spock sites replicating both ways; the list at one site holds
  exactly the other site's later rows. Linux Docker only; CI job `sever-list` in
  `.github/workflows/postgres-spock.yml`.
