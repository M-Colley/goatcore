# kratos-reseed

The rebuild of a site whose Spock slots were invalidated
([docs/operations/spock-site-rebuild.md](../../../../../docs/operations/spock-site-rebuild.md)),
for databases that carry the platform-admin guard
([hub-authority/kratos.sql](../../hub-authority/kratos.sql), ADR 1205 D10),
on two postgres-spock containers. In one database the founder is the hub, in
the other it is not. The cut site is rebuilt from the founder with the eight
steps of `ops/scripts/spock-reseed.py`. `run.sh`'s header says what is
written and what is asserted: the hub's platform admins are copied and kept,
a copy from a founder that is not the hub carries none, and the synced step
refuses (GB-349) an identity that holds PLATFORM-ADMIN at the site but not at
the hub.

```bash
docker build -t postgres-spock:rebuild ops/postgres/spock
IMAGE=postgres-spock:rebuild ops/postgres/spock/tests/kratos-reseed/run.sh
```

A run writes a few hundred megabytes of WAL and takes a few minutes. It is
not in CI. Linux Docker only, as every multi-site test in this directory.
