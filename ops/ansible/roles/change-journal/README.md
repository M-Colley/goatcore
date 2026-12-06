# change-journal

Installs the compacted change journal (`ops/postgres/change-journal/`,
[ADR 1290](../../../../docs/adr/1290-a-site-catches-up-after-a-long-outage-from-a-compacted-change-journal.md))
into a site's replicated databases. A site that was cut off past its Spock
slot's WAL cap catches up from a peer's journal by watermark instead of a full
copy.

Played by `ops/ansible/change-journal-deploy.yml`, or
`ops/scripts/deploy-component.sh change-journal --goatnet <goatnet>` for a
goatnet that lists `change-journal` under `opt_in:` in its fleet-pins row.

## Off until a goatnet turns it on

`change_journal_enabled` is false by default. The play ends every host whose
goatnet has not set it true before the role runs: nothing on the host changes
and no ledger row is written. A B standby also ends there; it receives the
journal from its primary by physical replication.

## What a run does, per database

| Step | Reads first | Changes only if |
|---|---|---|
| Source | the SQL, from this checkout (`tree`) or a release archive on the machine running Ansible (`release`: path, sha256, VERSION) | never: it refuses SQL whose sha256 is not the pin `change_journal_ref` |
| Preconditions | database owner, `track_commit_timestamp`, this site's Spock node, the reader role, `cj_owner` | never: any failure stops the host with what is wrong |
| Install | `cj.meta.sql_sha256` | the database runs other SQL than the pin; one transaction, `lock_timeout` 10 s, retried |
| Start | `cj.meta.local_origin` | it is not this site's Spock node name |
| Track | the tables in this node's replication sets, and which have the capture trigger enabled `ALWAYS` | a replicated table is not journaled, or a journaled table is no longer replicated or is a credential table |
| Grant | the reader role's `EXECUTE` on `cj.batch_since` and `cj.changes_since` | it lacks either (`cj.grant_reader`) |
| Read back | the same state | fails the host unless every table to journal has its trigger and nothing else is tracked |

Timers: `change-journal-settle.timer` runs `cj.settle()` every
`change_journal_settle_interval` (30 s), one run at a time; only settled
entries are served. `change-journal-prune.timer` runs
`cj.prune(change_journal_prune_after)` daily. Both skip a standby; a failing
database makes the unit fail without touching the others.

## Never journaled

Fixed in `vars/main.yml`, not settings:

- databases `kratos`, `hydra`, `netbird_idp`, and the admin stores'
  (`portal_registry`, `id_console_onboard`, `id_console_orgs`, or `goat_admin`
  after ADR 1296): refused by name;
- tables `public.personal_access_tokens`, `public.setup_keys`,
  `public.user_invites` (credentials and tokens): never tracked, and untracked
  with their entries removed if they ever were.

`change_journal_never_track_extra` adds to that list.

## The pin

`ops/pins/fleet-pins.yaml`, component `change-journal`, var
`change_journal_ref`: `change-journal@sha256:<sha256 of sql/change_journal.sql>`.
The ledger row (`/var/lib/goat/change-journal/deploy-history.jsonl`) names it,
and `deploy-component.sh` verifies each host against it. A change to the SQL
moves the pin in the same change.

## Undo

```sh
ansible-playbook ... change-journal-deploy.yml -e target=<group> -e change_journal_state=absent
```

drops schema `cj` in each database (and with it every capture trigger), the
replication origins its apply created, and the timers. The tracked tables keep
every row. A site cut off after that returns by Spock or a reseed, as before.

## Ownership

Schema `cj` belongs to `cj_owner`, a role that cannot log in. The checks other
roles run before they install into a database ("nothing in the database is
owned by a login") pass a role that cannot log in and has no members; this role
refuses to run if `cj_owner` can log in or has been granted to anyone.

## Tests

```sh
ops/ansible/roles/change-journal/tests/run.sh          # DOCKER=podman, IMAGE=<postgres-spock image>
```

One PostgreSQL 16 + Spock container, the play run against it with no
privilege: off by default, install, a second run changes nothing, capture and
settle, a table leaving the replication set, a wrong pin, a refused database, a
`cj_owner` given to a login, the ownership check, the release source, and
removal.
