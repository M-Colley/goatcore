# ADR 1290 — A site catches up after a long outage from a compacted change journal, beside Spock

| Field | Value |
|---|---|
| Status | Accepted (2026-12-08). Built as a prototype in the change that adds this record (`ops/postgres/change-journal/`, version 0.1.0). Installed by the role `change-journal` (`change-journal-deploy.yml`, fleet-pins component `change-journal`, opt-in), off unless a goatnet sets `change_journal_enabled`; on no goatnet |
| Date | 2026-12-04 |
| Repo scope | goat core (`ops/postgres/change-journal/`); mirror `USAREUR-AF/pg-change-journal` (private) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1165](1165-island-mode-multi-writer-every-site-admits.md) (island mode: every site writes, write classes), [ADR 1084](1084-block-64r-mgmt-repset-and-two-node-federation.md) (the replicated NetBird tables) |

## TL;DR (for a layperson)

Sites copy each other's database changes continuously. When a site is cut off,
the others keep its missed changes in Postgres's raw log, which has a size
limit that a quiet database reaches in about an hour. Past it, the returning
site has to be copied again from scratch with its services stopped. This
decision adds a small table at each site that keeps, for every row that
changed, only its latest version and when and where it was written. A
returning site reads what changed since it left, however long it was away.

## Context

Spock replicates by logical decoding from a replication slot per subscriber.
The slot holds raw WAL until the subscriber returns, capped by
`max_slot_wal_keep_size`. The cap counts log position, and each
`archive_timeout` switch spends a whole WAL segment, so on a quiet founder
the cap (`ops/postgres/spock/README.md`, "The slot WAL cap") lasted about 64
minutes (measured on 2026-12-04). Past the cap the
slot is invalidated and the subscriber returns only through
`ops/scripts/spock-reseed.py`, which stops the site's writers while it copies.

Sites on tactical links are cut off for hours or days. Raising the cap and the
archive timeout lengthens the window; it does not bound it.

## Decision

- **A second catch-up path beside Spock.** Spock stays the live path between
  connected sites. The change journal (`ops/postgres/change-journal/`) is the
  path a site uses to catch up when its slot is gone, in place of the full copy.
- **Produced at every site, by triggers.** `cj.track(table)` adds an
  `ENABLE ALWAYS` row trigger, so the journal records local writes and rows
  Spock applies alike. Each entry is keyed by (table, primary key) and holds the
  latest row image or a delete marker; `cj.settle()` adds the origin node and
  commit time PostgreSQL recorded for the writing transaction, and the order
  in which entries are served. No slot is held and no WAL is retained.
- **Applied by the returning site, which pulls.** The returning site reads
  `cj.batch_since(watermark)` from a peer over the same authenticated database
  connection Spock uses (the replicator role, over the mesh), and applies it
  with `CALL cj.apply(source, batch)`. Batches are accepted from no other
  channel. Each entry is its own transaction stamped with the entry's origin
  and commit time (`pg_replication_origin_xact_setup`); last-update-wins on the
  returning site, and later Spock conflict resolution, compare against those
  times. An entry older than the site's row, or than a delete the site
  recorded, is skipped. The watermark moves with each entry, so an interrupted
  catch-up resumes.
- **Who may use it.** Schema `cj` and every object in it belong to the
  `NOLOGIN` role `cj_owner`; nothing in it is granted to `PUBLIC`; it is
  installed and driven by the installer role only. The capture trigger runs as
  `cj_owner`, so applications need no grant. The role a returning site
  connects as (the replication role) is granted `EXECUTE` on
  `cj.batch_since` and `cj.changes_since` only, by `cj.grant_reader`; those two
  run as `cj_owner`, so the role needs no grant on the journal table and can
  call nothing else in `cj`.
- **Scope.** The journal tracks only tables that Spock already replicates, and
  never tables that hold identities, credentials or tokens: Kratos, Hydra, the
  portal's registry, and NetBird's `personal_access_tokens` and setup keys.
  Those return through Spock or a reseed.
- **Island mode.** The journal replays writes that their origin site already
  accepted; it creates no write of its own. A write class that island mode
  closes away from the hub (`island_write_classes`, ADR 1165) is refused at the
  writing site, so it never enters a journal. Apply runs with
  `session_replication_role = replica`, as Spock's apply does: ordinary
  triggers and foreign-key checks do not fire during a batch; triggers enabled
  `ALWAYS`, including the revocation guards in
  `ops/postgres/spock/revocation-guard/`, do.
- **Packaging and mirror.** The component is self-contained (own version,
  `LICENSE`, `NOTICE`, installer and tests, no goatcore imports) so that it
  installs unchanged from goatcore or from its own repository. It is developed
  in goatcore and mirrored, history included, to the repository
  `USAREUR-AF/pg-change-journal`, which stays private until a separate operator
  decision to publish it. The organisation's rules on every repository's
  default branch require signed commits and admit a change only through a pull
  request whose required workflows have passed. The mirror therefore syncs
  through the GitHub App `goat-change-journal-mirror` (App id 6061475),
  installed on that one repository only, with contents and workflows write and
  metadata read; the mirror allows only GitHub-owned actions and the pinned
  token action; its pull requests
  trigger the required workflows, which a workflow's own token cannot. The
  component carries `.github/workflows/mirror-from-goatcore.yml`, which goatcore
  does not run and which becomes the mirror's own workflow. Hourly and on demand
  it mints a short-lived installation token (`actions/create-github-app-token`;
  the App ID is the mirror's variable `MIRROR_APP_ID`, its key the mirror's
  secret `MIRROR_APP_PRIVATE_KEY`), clones the public goatcore, runs `git subtree
  split --prefix=ops/postgres/change-journal`, pushes the split with its history
  to the branch `goatcore-history` with a lease, and brings `main` to the
  split's tree through a pull request it opens and merges once the checks pass
  (`mirror/sync-main.py`; commits by `createCommitOnBranch` and a squash merge,
  so GitHub signs every commit on `main`, and each names the goatcore commit and
  the goatcore commits since the last sync). No person's token is in any
  workflow. `main` was created once by an org admin with
  `ops/postgres/change-journal/mirror/bootstrap.sh` (a README and the workflow,
  in commits GitHub signs). Publishing is a change of the mirror's visibility.

## Alternatives considered

| Option | Why not |
|---|---|
| Raise `archive_timeout` and `max_slot_wal_keep_size` only | Lengthens the window, still bounded; adopted alongside, not instead |
| Debezium with Kafka log compaction | The same idea with a JVM connector and a broker cluster at every site |
| Capture from a logical decoding slot (test_decoding, wal2json) | The postgres-spock image allows only `spock_output` as an output plugin |
| pgEdge ACE `table-repair` | Repairs from one chosen source node, not by per-row commit time |
| Spock Zero Downtime Add Node | Re-adds the site from a full copy, losing what it wrote while away |

## Consequences

**Positive.** A site's return after an outage of any length is a catch-up of
the rows that changed, with its services running. The journal's size is
bounded by the tracked data. No WAL is retained for it.

**Negative.** One extra row write per tracked row change. A second path to keep
correct beside Spock. Schema changes are not carried; both sites must run the
same schema. Clock skew between sites changes which write wins, as it does for
Spock.

## Assessor view (SCA-R)

The journal is an integrity mechanism for replicated configuration data
(SI-7, SC-8 via the existing mesh transport). It holds row images of tracked
tables at rest in the same database, under the same encryption and backup
controls. Access is restricted to the installer role (AC-6); it adds no
network listener. Residual risk: a peer's batch is trusted for origin and
commit time, compensated by accepting batches only over the authenticated
replication connection.

## Trigger conditions for revisit

- The partition harness shows a missed or duplicated row through a handoff.
- A tracked table's churn makes the per-row trigger write measurable in
  latency.
- Spock gains a decoded catch-up store of its own.
