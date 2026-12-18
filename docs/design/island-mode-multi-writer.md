# Island mode, every site writes: portal, console, NetBird and Kratos on Spock

**Status:** Step A (§5) built: the portal and console run on Postgres, in no Spock replication set. The partition harness (§6) is built for NetBird, Kratos and Hydra, and runs the portal registry and the id console beside them; every scenario it registers has its file (`scenarios/pending.tsv` lists none). Gate G3 per class built: `ops/ansible/files/island-write-class-g3.json` states whether each class passed and the commit on main it was measured at, and a class opens only on a checkout whose deciding files are those of that commit (§9.2). Step B for the portal registry built: schema version 5 (`ops/goat-zenoh-portal/internal/registry/migrations/0005_multi_writer.sql`, §5.1) and later versions, in no replication set on a goatnet. Step B for the console built in part (§5): the onboarding store's versions 2 to 10 and the org registry's 2 to 5, applied by a console that has a site. Measured in gate row I1 (#2681, VM run `gb-i1-vm-aad9559-2` on `main` at `aad9559d`): the portal registry at version 27 and the console's stores at onboarding version 10 and org registry version 5, with `owner_site` on 10 tables. The drill (gate G4) is built and passed on the VM harness's two-site goatnet with classes 1, 2 and 4 open (cloud-horse job `drill-7`, `goatbuilder/v0.18.7`, 8 Dec 2026); its run on a standing two-site goatnet follows goatbuilder 1.0 (§8.1). No class is open on any standing goatnet (`island_write_classes` defaults to `[]`), so the admin surfaces run at one site per goatnet ([ADR 1084](../adr/1084-block-64r-mgmt-repset-and-two-node-federation.md) D3); the intended placement is every site. Decision: [ADR 1165](../adr/1165-island-mode-multi-writer-every-site-admits.md) and [ADR 1205](../adr/1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md), accepted together 2026-11-14. Execution and resume point: `island-mode-program.md`. Builds on ADR 1193 (revocations are absorbing; Proposed). §2 is the measurement before step A, against `USAREUR-AF/goatcore` main `2aa281381`, 2026-10-28.

Any site of a goatnet that is cut off from the others must keep working fully —
admitting people, enrolling machines, changing and revoking access — and merge cleanly
when the link returns. This doc is the design that makes that true for the four stores
an admin touches: the portal registry, the id console, NetBird management and Kratos.

The approach in one line: move the portal and console onto the Postgres that Spock
already replicates, then shape every write so two sites almost never touch the same row,
and send the rare collision to an admin instead of letting last-write-wins drop it.

---

## 1. Terms

| Term | Meaning |
|---|---|
| Site | One physical location of a goatnet with its own management host and `postgres-a` |
| Island mode | A cut-off site keeps working on its own, then rejoins ([ADR 0206](../adr/0206-island-mode-by-construction.md)) |
| Spock | pgEdge's multi-master logical replication for Postgres ([ADR 0801](../adr/0801-postgresql-spock-multi-master.md)) |
| Last-write-wins | Spock 5's default conflict rule: keep the row with the later commit timestamp, whole row |
| Owner site | The site that created a record; the only site that changes it. For a person's identity, the site it was registered at or last made active at (`metadata_admin.owner_site`, [ADR 1205](../adr/1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md) D5) |
| Hub | The goatnet's highest-echelon site, declared as `goatnet_hub_site`. The only site whose changes take precedence over an owner's and the only site that can sever another (ADR 1205), both through `goat_hub_directives` |
| Harness | The two-node Spock partition test in CI (§6) |

---

## 2. What exists today

**Plain:** Spock replicates NetBird and Ory between sites. Everything an admin does in the
portal or console is in SQLite on one host, and [ADR 1084](../adr/1084-block-64r-mgmt-repset-and-two-node-federation.md)
D3 pins all admin writes, NetBird and Ory included, to one site per goatnet.

| Store | Engine | Replicated | Declared in |
|---|---|---|---|
| NetBird management | Postgres `netbird` | 22 tables, repset `netbird_mgmt`: 20 NetBird tables, `goat_revocations` and `goat_hub_directives` | `roles/spock-mesh-peering/defaults/main.yml` |
| Kratos + Hydra | Postgres `kratos`, `hydra` | 11 tables, repset `ory_narrow`: 10 Ory tables and `goat_revocations` | `roles/ory-narrow-repset/defaults/main.yml:79-92` |
| Portal registry | SQLite `/opt/goat-zenoh-portal/registry.db`, 20 tables | no | `roles/goat-zenoh-portal/defaults/main.yml:20` (`portal_db_path`) |
| Console onboarding | SQLite `/var/lib/goat-id-console/onboard.db`, 6 tables | no | `roles/id-admin-console/defaults/main.yml:153` (`id_admin_console_onboard_db_path`, rendered as `ONBOARD_DB_PATH`) |
| Console orgs | SQLite `/var/lib/goat-id-console/orgs.db`, 4 tables | no | `roles/id-admin-console/defaults/main.yml:170` (`id_admin_console_org_db_path`, rendered as `ORG_DB_PATH`) |
| Console invites | process memory (`internal/store/invites.go`) | no; lost on restart | `cmd/console/main.go:78` |
| Peerview hold records | JSONL | no | `roles/peerview/defaults/main.yml:58` |
| SPIRE | Postgres `spire` | no, by design | per-site trust domain, [ADR 1164](../adr/1164-per-site-spire-trust-domains.md) |

Conflict rule: Spock 5 default, `track_commit_timestamp=on`
(`ops/postgres/spock/conf/postgresql.conf:46`). Exception logging: not configured.
DDL: not replicated. `ops/ansible/coordinated-upgrade.yml` migrates the migrator site
first, then each other site's database in turn before starting its services, so a schema
change reaches every site and replication resumes (built; not measured on an upgrade that
adds a column). Each site's wait for management reads the host port management-a publishes
for its port 80 from the container (`docker port management-a 80/tcp`), since
`mgmt_container_host_port` differs between sites (built).

### 2.1 Portal and console stores, re-measured

The store boundary in Go is clean: SQL lives only in `portal/internal/registry`,
`console/internal/onboardstore`, `console/internal/orgstore`. This replaces the counts in
[`portal-console-multisite-readiness.md`](portal-console-multisite-readiness.md) (2026-09-06).

| Item | Count | Where |
|---|---|---|
| Tables | 30 (20 / 6 / 4) | new since Sept: `onboard_actions`, `probation_reactivation_requests` |
| Integer AUTOINCREMENT tables | 6 | `topics`, `topic_schemas`, `topic_code_examples`, `org_parent_edges`, `audit_events`, `trashgoat_specs` |
| `LastInsertId` | 5 | `registry.go:911`, `schemas.go:108`, `code_examples.go:85`, `trashgoat.go:123`, `affiliation_repair.go:203` |
| `ORDER BY …, rowid` | 7 | `actions.go:236,238,275`, `probation.go:96`, `proposals.go:316,352,380,406` |
| SQLite-only SQL | 14 | `PRAGMA table_info` ×2, `PRAGMA wal_checkpoint` ×2 (`walwatch.go:172,227`), `sqlite_master` ×2, `json_extract` ×4, two-argument `MAX` ×3 (`progress.go`), `INSERT OR IGNORE` ×1 (`envelope.go:187`) |
| Uniqueness by error string | 7 | `strings.Contains(err.Error(),"UNIQUE")`, e.g. `registry.go:635`, `orgstore/store.go:361` |
| `SetMaxOpenConns(1)` relied on as a lock | 3 stores | `onboardstore/store.go:15`, `invites.go:394` |
| Places a DB file is opened | 6 | `registry.go:176`, `reader.go:97`, `probe.go:43`, `walwatch.go:109`, `onboardstore/store.go:41`, `orgstore/store.go:137` |
| Scripts opening the files directly | 11 (3 write; `pubsub-export` runs migrations) | write: `ops/scripts/backfill-invite-recipients.py:204`, `goat-id-console/scripts/retro-backfill.py:304`; read: `reap-orphans.py`, `sync-slot-anchors.py`, `slot-identity-backfill.py`, `budget-notify.py:92`, `register-drift.sh`, `roles/goat-zenoh/tasks/main.yml:194`, `registry-wal-signals` role, `registry-wal.yml` alert rules |
| Foreign keys | 10; 6 `ON DELETE CASCADE`, all from `vendors` | `registry.go:1032` fans one delete across 5 tables |
| Secrets held in rows | 4 columns | `operator_keys.secret`, `onboard_proposals.setup_key` and `handset_key`, `bundle_token` |
| Files referenced from rows | 5 kinds | vendor/slot/proposal bundles, schema files at `<SchemaDir>/<int topic_id>/`, recipient certs, `OPERATOR_KEY_DIR` |

---

## 3. The five write classes

**Plain:** last-write-wins is safe when two sites never change the same row. Every write
across the four stores is put in one of five classes, and each class has a rule that
keeps sites apart or makes the merge order-free. The per-path assignment, 151 paths with
file:line, is [`island-mode-write-inventory.md`](island-mode-write-inventory.md).

| # | Class | Rule | Portal | Console | NetBird | Kratos / Hydra |
|---|---|---|---|---|---|---|
| 1 | **New rows, site-unique or derived ids** | ids are xid/UUID, or derived from the inputs so two sites creating the same thing write the same row | topics (id derived from org + key pattern), schemas, code examples, grants, access requests, govern nominations | invites, proposals, actions, ssh keys, operator keys, probation requests | setup keys, peers, users (xid) | identities, credentials (UUID) |
| 2 | **Changes to an owned record** | `owner_site` on the row; only the owner writes; a logged takeover moves ownership. The owner may be a site, or the org or person the record belongs to | slot claim (owner = the site whose range holds the slot), vendor and budget edits, machine enrolment; org-owned topics, envelopes and examples | proposal state, runner claims and leases (leases replicate; the `owner_site` filter on every claim stops a second site's runner minting), key reissue, dormancy release, invite and org edits | peer group membership for peers the site admitted | identity traits |
| 3 | **Revocations** | any site; append-only ledger rows; effective state = revoked if any site revoked, until a reinstatement that names the revoke events it cancels | grant revoke, org offboard, `network_admin` removal | offboard, invite revoke, operator-key revoke, mesh hold | disable/delete peer; group-membership removal and `users.role` downgrade (new ledger kinds) | identity deactivate; Kratos session and Hydra consent revoke, re-run when the ledger row arrives at each site |
| 4 | **Unique by value** | any site; a collision goes to the resolution queue | `vendors.prefix`, alias, probation hold | email, invite token, ssh key, one live operator key per person, org slug | a setup key's `usage_limit` (enrolments at every site together, inventory X15) | email identifier (`identity_credential_identifiers`) |
| 5 | **Global derived state** | while cut off, regenerate only by updating existing ids; creates and deletes run at the hub after heal | slot pool initialisation (deterministic), router ACL render | operator-key directory | warrant ACL policies (`PUT` existing ids only while cut off; `POST`/`DELETE` at the hub after heal); `accounts.network_serial` kept from going down at each site and raised at every site to the highest any site served (inventory X15, no hub step) | `hydra_client` |

Org records (`orgs.id`, aliases, parent edges) are class 4: a slug registered at two sites
resolves through the existing org merge (`orgstore/merge.go`). The merge itself is the one
write refused while a site is cut off.

### 3.1 What each class needs in the schema

| Class | Schema change |
|---|---|
| 1 | Text ids on `topics`, `topic_schemas`, `topic_code_examples`, `org_parent_edges`; derived ids for topics, govern reconcile and the multipub pool handle |
| 2 | `owner_site` on proposals, actions, invites, slots, grants; `slot_ranges(site, lo, hi)` over the pre-cut pool, partner blocks split per site; claims by `UPDATE … WHERE owner_site = $me` with `FOR UPDATE SKIP LOCKED`; each slot claim gets an assignment id; `ownership_takeovers` audit table |
| 3 | NetBird and Kratos: the ADR 1193 ledger and guard (`ops/postgres/spock/revocation-guard/`, PR #1538), extended with kinds for group membership, user role, holds, sessions and consent; reinstatement names the revoke events it cancels, so order does not depend on clocks. Portal and console: the same ledger shape in their own databases; the console's onboard database has it at schema version 5, applied with a site, with the kinds `console.invite` and `console.operator_key`, revoke rows only; every console that opens a database holding it, with a site or without one, reads an invite's and an operator key's revocation from it and writes its revokes to it (built). A `TRUNCATE` of the console's `goat_revocations` is not refused, and the onboard replication set replicates it; only the table's owner can issue it. A revoke is keyed on the person or machine, not on row ids, and re-runs when its ledger row arrives. The console's release of a hold (inventory C17) keeps its outcome apart from the action row: schema version 6, applied with a site, adds `onboard_action_outcomes`, insert-only, one row per action and site whose runner carried the release out, and the view `onboard_actions_effective` reads an action's status, result and finish time from its outcome, so a release finished at one site and asked again at another while cut off is one action after heal with the finished outcome kept (`onboardstore/outcomes.go`) |
| 4 | Each secondary unique index becomes the primary key or is removed; a `value_collisions` view over the tables plus `spock.exception_log` feeds the queue; cross-row rules (machine quota, last org admin, one pending action, no parent cycle) are checked locally and violations go to the same queue after heal |
| 5 | None; regeneration is a job keyed by the hub's `site_id` (`goatnet_hub_site`, ADR 1205 D1) |

Status that changes on a read or a timer (invite expiry, lease reaping) is computed when
read, and reapers act only at the owner site. Routine runtime writes on admin rows (API-key
digest backfill, ssh installer reports) move to per-site tables.

Built of class 2, in the console's two stores (`internal/onboardstore/owner.go`,
`internal/orgstore/owner.go`):

- `owner_site` on `onboard_proposals`, `onboard_invites` and `onboard_actions`, and
  `claim_site` on `onboard_proposals`, as schema version 2. A console applies it only when
  it has a site (§9.1 P5); a single-site console stays at version 1 and no statement names
  the columns. A console with no site refuses to start on a version 2 store whose tables
  are in a Spock replication set: with no owner filter it would claim every site's rows.
- Version 2 changes the tables, and DDL does not replicate (§2), so every site's store
  reaches version 2 in one coordinated upgrade (`coordinated-upgrade.yml`), before the
  onboarding store joins a replication set: a row carrying `owner_site` cannot be applied
  at a site whose table lacks the column.
- With a site, a new row is owned by that site. The runner's claim of a proposal or an
  action takes only a row this site owns, with `FOR UPDATE SKIP LOCKED`, and answers 409
  `not_owner` for a row another site owns. The stale-claim requeue, the release-claim
  requeue and the stale-invite archive act only on rows this site owns, except that an
  offboard claim, which any site may take, is requeued only by the site that took it
  (`claim_site`). An expired invite
  read at a site that does not own it is returned as expired and not written.
- A row written before the site was set has an empty `owner_site` and is the hub's, for
  good. Nothing fills the column in later: a rewrite of every such row at the hub would be
  one whole-row write per row, and on heal last-write-wins could let it replace a change
  another site made to that row while cut off.
- The offboard claim is not owner-filtered (inventory C11: an offboard runs at any site).

- Every other proposal and invite write is made only at the owner site, and answers 409
  `not_owner` elsewhere: decisions, results, invite edits, archive, restore, retry, field,
  GitHub and repo-access edits, drafts, and the re-entry to approved. The offboard leg,
  which any site may run, is the exception. An invite is consumed, and an action queued,
  only at the owner site, so one link or one request used at two sites while cut off
  yields one mint.
- A console refuses a database whose schema version is above the highest it reads.

Built, for the two-person rule on operator keys (inventory C26, C27): who filed each
request, `operator_key_requesters`, replicates with the onboarding store through its own
list, `onboardstore.ReplicatedTables`, held with `Tables` to
`spock_mesh_id_console_onboard_tables` by `ops/ci/check-admin-repset-tables.py`, so that
every site compares a decider with the same filer. That cross-site reading is measured:
in the partition harness (`console-c2-operator-key-approve-owner-only`) a request filed at
one site is approved there while cut off, and the other site refuses its own approval as
not its own (409 `not_owner`). Its rows are class 1 and insert-only: a trigger enabled `ALWAYS` refuses every
`UPDATE` and `DELETE` at every site, also when replication applies it. `TRUNCATE` is not
refused, since a replication resync of the table uses it. The console writes the filer row
and the key row in one transaction. `store-migrate` copies `Tables` only, and an import
refuses a database whose filer table holds any row, so a request imported from a SQLite
checkpoint still has no filer and nobody can decide it (GHSA-2w7v). A key row that reaches
a site before its filer row is refused there as unverifiable until the filer row arrives;
it is never decided under a weaker rule.

Built, for class 1 (inventory C21): a probation reactivation request's id is derived from
the hold it asks about, `react-` and the first 16 hex digits of the SHA-256 of the peer id,
a newline and the hold's start in epoch seconds (`onboardstore.ReactivationRequestID`).
Two sites that each take a request for the same hold while cut off write the same row, so
after heal there is one request, keyed by the pair `(peer_id, hold_entered_at)` through its
id. A row written before ids were derived keeps its random id; a later request for that
hold updates that row, as before. Not yet run in the partition harness
(`console-c1-reactivation-request-both-sides`).

Built, for class 4 in the console (inventory C1, C3, C23, C26, C31, C34): each store
opened with a site has a `value_collisions` view, the resolution queue's input, in schema
version 4 of the onboarding store and version 3 of the org registry
(`onboardstore/valuecollisions.go`, `orgstore/valuecollisions.go`). It lists, one row each:

- more than one live proposal for one `lower(email)` (C1, C3), and more than one live
  operator key for one `(handle, env)` (C26), read from the replicated rows;
- an ssh key both sites took for one person, whose id is derived from the pair
  (`SSHKeyID`: `sshk-` and the first 16 hex digits of the SHA-256 of the handle, a newline
  and the key body, C23), and an org slug or alias both sites registered (C31, C34): Spock
  keeps one row by last write and records the other in `spock.resolutions` as
  `insert_exists`, and the view reads the handle, slug or alias from that record;
- a unique violation Spock logged in `spock.exception_log` for a table of the store, with
  the value of the index that refused it, as the portal registry's view does.

Version 4 drops the unique index on live operator keys (`operator_keys_live`): it is not
the primary key, so it would refuse the second site's request on arrival and leave the two
sites with different rows. `RequestOperatorKey` checks for a live key under an advisory
lock on `(handle, env)`, so one site still takes one live request per person and goatnet,
and `ApproveOperatorKey` refuses a request while another key for the pair is active. A
single-site store stays at version 1 and keeps the index. The four scenarios
(`console-c4-same-email-both-sides`, `console-c4-org-slug-both-sides`,
`console-c4-ssh-key-both-sides`, `console-c4-operator-key-both-sides`) pass in the
partition harness across a cut and inside the replication delay.

Built, for the NetBird store's counters (inventory N19, rule X15):
`ops/postgres/spock/network-serial/netbird.sql`, which `spock-mesh-peering` installs before
it curates `netbird_mgmt` (switch `spock_mesh_network_serial`). `accounts.network_serial`
never goes down at a site, each site records the highest serial it wrote in its own row of
`goat_network_serial_served`, and when another site's row arrives the site raises its serial
to the highest any site served, so every site ends on the same value with no step at the hub.
A user's `last_login` is kept the same way: it never goes down at a site, each site records
the latest login its management saved in its own row of `goat_user_login_seen`, and an
arriving row raises the site's `last_login` to it. A login saved while another site rewrote
the same `users` row (a role demotion, a block) therefore survives whichever of the two
commits Spock keeps, at any clock difference (inventory N6). Built.
Each site counts its own enrolments per setup key in `goat_setup_key_used`, and the NetBird
store's `value_collisions` view lists a key whose enrolments at every site together exceed
its `usage_limit`. `netbird-x15-enrol-both-sides-serial` passes in the partition harness
across a cut and inside the replication delay; it reads both sites' serials once replication
has caught up and before the push, whose own policy changes would raise them without the triggers. A raise that arrives by replication does not
make a site's management push network maps; the hub's `netbird_push` directive makes each
site push once after heal (§3.3).

Built, for rule X3 in the console's org registry (inventory C33; org store schema version 4,
applied with a site, `orgstore/parentcycles.go`): a parent edge's id defaults to a random 63-bit
integer, so edges two cut-off sites add never share an id, and the org registry's
`value_collisions` lists each loop of open parent edges once, as an invariant named by the
loop's lowest org id. The id stays an integer rather than the text id of §2 so store-migrate
export copies it to SQLite unchanged. Both edges of a loop are kept; an operator breaks it.
`console-x3-parent-cycle-both-sides` passes across a cut and inside the replication delay.

Built, for rule X12 in the console's org registry (inventory C35; org store schema version 5,
applied with a site, `orgstore/cutoff.go`): an org merge or unmerge is refused (409
`org_merge_cut_off`) while any Spock subscription of the org registry's database is not
`replicating`, read through `orgs_subscriptions_not_replicating()`. A single-site console makes
no such check. `console-x12-merge-refused-while-cut-off` passes across a cut.

Not built: `owner_site` on the other class 2 records; a check that `GOAT_SITE` names this
database's Spock node (with the replication sets, P3); slot ranges; and
`ownership_takeovers`.

### 3.2 Data that stays local and never replicates

`audit_events`, `audit_replay_cursor`, `vendor_progress` (its foreign key to `vendors` is
dropped), `trashgoat_specs`, the four secret columns (moved to local tables),
download and publish counters, and the per-site runtime tables above. These go in a
per-site database (`portal_local`, `console_local`) outside every repset.
`vendor_topic_activity` has had no writer since `progress.go:233` and is dropped.
`govern_meta` replicates, because its marker gates a one-time migration.

Built in the console's onboarding store (schema version 7, applied with a site;
`onboardstore/local.go`): an installer's report on an ssh key, installed or skipped, is a
row of `ssh_key_installs` at the site the host reached, listed in `onboardstore.LocalTables`
and `spock_mesh_admin_local_tables` and in no repset (inventory C24, rule X9). The
replicated `ssh_keys` row is written only by submissions and decisions. The store reads keys
through the view `ssh_keys_effective`: an approved key reads as installed where this site
holds an install report, and a revoke on the replicated row reads as revoked at every site.
The table is in the onboarding store's own database, not a separate `console_local`
database. Schema version 8 adds `offboard_claims` the same way (inventory C11): an
offboard's claim is a row at the site whose runner took it, the proposal reads as
`offboarding` there, and only the result writes the replicated row. `console-x9-installer-report-vs-revoke` passes across a cut and inside the
replication delay.

Built in schema version 9 (`onboardstore/operatorkey_secret.go`): an approved operator key's
secret is a row of `operator_key_secrets` at the approving site, written in the approval's
transaction and removed by its one collection or a revoke (inventory C27). The replicated
`operator_keys` row keeps the status, the fingerprint and the delivery time, with its
`secret` column empty; the version moves a secret a version 8 row holds into the table.
`operator_keys_effective` reads a key's secret from this site's table, so a key reads as
collectable only at the site that approved it. Scenario
`console-c2-operator-key-secret-site-local`.

Built in schema version 10 (`onboardstore/proposal_keys.go`): the NetBird keys the runner
minted for a person, `setup_key` and `handset_key`, are a row of `onboard_proposal_keys` at
the proposal's owner site, written in the same transaction as the runner's result, a
welcome resend's corrected key or a reissue, all of which only the owner site writes; a
restore empties the setup key there (inventory C8). The replicated `onboard_proposals` row
keeps both columns empty; the version moves keys a version 9 row holds into the table.
Every read of a proposal at a site takes its keys from that site's table, so the welcome
package's download and resend find a key only at the owner site, and another site answers
them as it does for a proposal with no key. Scenario `console-c2-proposal-keys-site-local`.

Built in the portal registry (schema version 27,
`migrations/0027_bundle_token_site_local.sql`): an org's bundle download token is a row
of `portal_bundle_tokens` at the site that minted the bundle, listed in
`registry.LocalTables` and `spock_mesh_admin_local_tables` and in no repset. The org row
keeps the bundle's path and mint time and the slot row its cert and bundle stamps, with
their `bundle_token` columns empty; the version moves a token an org row holds into the
table. A link opens only at the minting site, which is the one site holding the tarball.
`portal-c2-bundle-token-site-local` passes: the other site's database holds the token in
no table, while cut off or after heal.

### 3.3 The hub's authority over the other sites

**Plain:** every site writes, so one site broken into could otherwise reach every other.
The hub is the one site whose word is final ([ADR 1205](../adr/1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md));
each mechanism below makes another site refuse what did not come from it.

The hub's authority does not extend to deciding another site's records. A record of class
2, such as an onboarding proposal or an operator-key request, is decided only at its owner
site. The hub acts on another site's record only by taking over its ownership (the
ownership handover of ADR 1205), after which it is the owner and decides; it never decides
the record in place while another site owns it. A record with no owner (written before the
site was set) is the hub's. Designed. The id console's owner-only decisions are in review;
the handover for these records is not built.

| Mechanism | Where | Scope | Status |
|---|---|---|---|
| Directives accepted only from the hub's replication origin; `sever_site`, `restore_site`, owner-site precedence, identity ownership (D1 to D7) | `goat_hub_directives` (`ops/postgres/spock/hub-authority/netbird.sql`), role `spock-hub-directives` | In 1.0 | built; proven by the harness; applied by no play until PR #596. A sever or restore matches the subject's node as `<node>` in netbird and `<node>_<db>` in kratos and hydra, exactly (`ops/postgres/spock/tests/hub-authority/sever-node-names.sh`). `restore_site` drops each disabled subscription from the node and creates it again under the same name and replication sets, with no initial sync and no forwarded origins, so it starts at the node's present position: a write the node made while severed is not applied, and a node rebuilt since, whose old slot is gone, is subscribed afresh. The new subscription's slot is created on the node by the apply worker after the restore commits, so a write the node makes before that slot exists is not applied at this site either, and nothing records it; the rejoin rule is that the restored node takes no writes until every re-created subscription reads `replicating` in `spock.sub_show_status()` (§3.3, the rejoin half). Measured on real Spock, with and without a rebuild, by `ops/postgres/spock/tests/hub-authority/restore.sh` |
| The first site declares itself the hub at standup, and a joining site inherits the value; the hub's name is read only from each site's configuration (D8) | `goatbuilder standup` writes `goatnet_hub_site` beside `goatnet_founder`; the config preflight refuses a joiner that declares no hub or another; the D10 guard and the owner rule read the Kratos table `goat_hub_site` (ADR 1285) and the portal registry the Postgres setting `goat.hub_site`, both written by role `ory-narrow-repset` from `goatnet_hub_site` | In 1.0 | `goat_hub_site`, `goat.hub_site` and their writer: built, run in the partition harness; the standup and preflight parts: designed, not built |
| A platform-admin grant is made only at the hub (D10, and the amendment proposed in [ADR 1240](../adr/1240-a-platform-admin-grant-not-made-at-the-hub-arrives-without-the-group-and-is-recorded.md)) | grant paths refuse at a non-hub site; a trigger on Kratos `identities` (`ops/postgres/spock/hub-authority/kratos.sql`, installed by `ory-narrow-repset` when a site is bootstrapped, and on a running site by the pinned component `hub-authority`, `ops/ansible/hub-authority-deploy.yml`) refuses a local grant of `PLATFORM-ADMIN` at a non-hub site, applies a replicated one whose sending node is not the hub without the group, and logs it in `goat_ceiling_refused`, which alerts; an alert on `netbird_admin_reconcile_stray_admins`; the sponsor ceiling at a non-hub site stops at `iam-admin` | In 1.0 (gate row I4) | the trigger and `goat_ceiling_refused`: built, run in the partition harness (`kratos-c2-platform-admin-grant-hub-only`); its install on a running site through `deploy-component.sh hub-authority` (fleet pin = sha256 of `kratos.sql`, ledger row, a B standby left alone, a host with `parked_host: true` refused): built, tested against a stub `docker` on localhost (`ops/ansible/tests/hub-authority-deploy/`), not run on a goatnet; the grant-path refusals and the sponsor ceiling: built in the console (`ops/goat-id-console/internal/handlers/platform_admin_hub.go`): a console that knows its site and is not the hub refuses, naming the hub, a group change or new identity that adds `PLATFORM-ADMIN` or `ADMINS`, an invite bound to that tier, and an approval, vouch, restore or retry that queues a platform-tier mint, for every actor; `goat admin platform-admin grant`, `goat admin role set` and the onboarding plays write through those paths. Tested in the console suite, not measured on a two-site goatnet; the stray-admin alert (`NetBirdStrayAdmin`, `ops/compose/mgmt-host/monitoring/rules/netbird-admin.yml`, on the reconciler's `netbird_admin_reconcile_stray_admins`): built, with a promtool test |
| After heal, every site's NetBird management pushes the network map it now holds (inventory rule X15): the hub issues one `netbird_push` directive; each site carries it out once, after its netbird subscription from every peer is replicating and the peer's slot for it has confirmed the peer's current WAL (read over the subscription's own connection), and until then leaves it pending (`goat_hub_directives_pending`). It creates a disabled policy over the All group through its management's API with the site's existing token (`<SITE>_NB_API_TOKEN`) and deletes it: each call bumps the serial and pushes, and a disabled policy changes no map. A site with no management URL or token records it `refused` (GB-575, `goat_hub_directives_unconfigured_total`) | `goat_hub_directives` kind `netbird_push`, role `spock-hub-directives` | In 1.0 (gate row I2) | built; measured by `netbird-x15-enrol-both-sides-serial` across a cut and inside the delay; issuing it after a real heal is the hub operator's step (no hub-side trigger is built) |
| A join or rejoin needs an applied `admit_site` (or a later `restore_site`) for the joining node (D9), checked at the site it enters ([ADR 1309](../adr/1309-a-join-is-checked-at-the-site-it-enters.md)) | directive kind `admit_site` with `goat_hub_authorized(<node>)` (`ops/postgres/spock/hub-authority/netbird.sql`); the hub issues it with `goatbuilder admit-site <env> --site <node> --reason --expires --ack` (`ops/ansible/admit-site.yml`); both subscription tasks of `spock-mesh-peering` (`tasks/join-check.yml`) and `ory-narrow-repset` check it before `spock.sub_create`; `join-node` phase 0 (`join-readiness`) refuses an unadmitted site with GB-646 and prints the hub's command; the role refuses a non-empty `spock_mesh_forward_origins` (GB-351) | After 1.0 | built; tested against stand-in sites (`ops/postgres/spock/tests/hub-authority/admit.sh` in the partition harness, `ops/ansible/roles/spock-mesh-peering/tests/join-check/run.sh`), not run on a goatnet. The hub checks a join once it has a subscription in that database, so its first join passes unchecked; `join-node` phase 13 installs the hub's directive applier at the founder (site-bootstrap tag `hub-directives`), so the hub applies a later `admit_site` and any `sever_site`: built, per [ADR 1311](../adr/1311-the-hub-checks-a-join-once-it-has-a-peer.md) (Accepted); run on real Spock in the partition harness (`ops/postgres/spock/tests/hub-authority/join-order.sh`: the first join unchecked, a later site refused until the hub applied its `admit_site`, a site never admitted refused, the same join in a goatnet that names no hub passing, sever and restore applied at the hub): built. A goatnet that names no hub (`goatnet_hub_site` empty) makes no join check (D1) |
| After a sever, the hub lists the rows whose current version the severed node committed since a stated time, by commit origin, and revokes them (D11) | `ops/scripts/sever-list.py` runs `ops/ansible/sever-list.yml` on the hub's primary Postgres, which reads every Spock database with `ops/postgres/sever-list/sever-list.sql` in a read-only session and writes one record; nothing is installed | After 1.0 | the list: built, proven by `ops/postgres/sever-list/test-two-site.sh` (real Spock apply both ways), run on no standing goatnet; revocation: by hand through the ADR 1193 ledger or a directive |

How the D10 trigger decides. It reads only `metadata_public->'groups'`, the
admin-managed groups (ADR 1182). A grant is a row whose groups hold `PLATFORM-ADMIN`
where the site's previous row did not, or a new row that holds it; a removal is never
touched. A local grant is allowed at the hub and at a site with no Spock node, and raises
an error at any other site, and at a Spock site whose `goat_hub_site` names no hub; the
error names the role that writes it. A replicated grant is applied as is only when its
sending node is the hub, read from the Spock apply backend's server-set `backend_type`
and the subscription's `sub_origin`. A re-seed's table copy (`goatbuilder join-node
--reseed`, [spock-site-rebuild.md](../operations/spock-site-rebuild.md)) writes through a
client backend the sync worker opens, not an apply backend; its rows are taken to come from
the subscription's provider only while `goat_reseed_copy`, a table only a superuser may
read or write and in no replication set, names that subscription and the session's role,
the session's `application_name` is `<subscription>_copy` and a replication origin session
is set up. The re-seed writes that row only when the provider is the hub, deletes it when
the copy is over, and then compares the copied site's platform admins with the hub's
(GB-349). Otherwise it is applied with `PLATFORM-ADMIN` taken
out and the other groups kept, so the rest of the row still replicates, and logged in
`goat_ceiling_refused` with the reason (`not_hub`, `forwarding` or `no_hub`), the groups
as received and the commit timestamp of the sending site's commit. The trigger enforces
D9's empty `forward_origins` itself: while any subscription at the site forwards origins,
the sending node is not always the node that made the commit, so every replicated grant
there is treated as not from the hub. The hub's name is the one row of `goat_hub_site`
(ADR 1285), in no replication set, which only the installer may write; `ory-narrow-repset`
writes it, and every check reads it through `goat_hub_name()`; running apply workers read a
new value at once. It holds
`goatnet_hub_site`, the hub's node name as `spock-mesh-peering` names it; in the
`kratos` database the same site's node is `<name>_kratos`, and the trigger accepts either
name by equality only (`goat_is_hub_node`): `<name>_other`, a prefix or a pattern is not the
hub. `ops/postgres/spock/tests/hub-authority/unit.sh` checks that, in CI before the harness.

A harness scenario proves each part before it is built: a platform-admin grant at B
refused at A (gate row I4 of [`goatbuilder-v1-gate.md`](goatbuilder-v1-gate.md)), a join
with no `admit_site` refused, and the post-sever list naming exactly the rows B wrote (a
two-site Spock test, `ops/postgres/sever-list/test-two-site.sh`).
The sever-and-restore drill on a standing goatnet is listed under "Fast follow after 1.0"
in the gate file.
Its sever half is built and measured: `ops/e2e/sever-drill.py run --drill FILE`
on a two-site goatnet, where the hub issues `sever_site` for the other site, its applier
disables its subscriptions from that site, a row the site writes after the sever stays away
from the hub, and the post-sever list names the row the site wrote just before it (measured on `main` at `bf91cce6`, in the VM harness's two-site goatnet under KVM (`ops/e2e/vm/founder.sh --phase-11-stand-in --joiner-site beta`), relay job `post1-sever-drill-vm-6`: all seven steps passed (preflight, write-before, sever, severed, write-after, not-arrived, sever-list); the hub `zagros` issued `sever_site` for `beta` and its applier disabled its subscriptions from `beta`, the row `beta` wrote after the directive was absent at the hub in each of 27 reads over 60 s, and the post-sever list at the hub named exactly one row, the one `beta` wrote just before the sever (`goat_hub_directives`), with no row of unknown origin; the record is the run's `sever-drill-rec/` (`drill.json`, `sever-list.json`)). The
restore with no rebuild is built and measured on `main` at `1fffe8a822`, in the same VM harness goatnet, relay job `post1-sever-drill-vm-9`: all six steps passed (preflight, restore, restored, write-restored, arrived, not-replayed): `ops/e2e/sever-drill.py restore`, where the hub issues `restore_site` for the site, its applier re-creates the hub's subscriptions from the site in each Spock database (netbird, kratos, hydra), the site writes nothing until each reads `replicating`, then its next write reaches the hub and the write it made while severed does not. The site waits because a write made before then is never applied at the hub. The rejoin with a rebuild (rebuild, re-seed from the hub, then `restore_site`) is designed, not built.

### 3.4 A replicated NetBird write reaches the receiving site's peers

**Plain:** NetBird management sends its peers a new network map only after a change it made
itself. After a heal, the hub's `netbird_push` directive (§3.3, built) makes each site push
once. A change that reaches a site's database by Spock replication while the sites are
connected still reaches that site's peers only at that management's next change of its own, or
when each peer next reconnects. The design closes this gap: when Spock applies a NetBird change
at a site, a trigger notifies that site's management, which then pushes every connected peer a
map read from its own database. The push writes nothing, so it does not replicate and cannot
start a push at another site. The trigger is built and run in the partition harness; the listener in management is designed, not built, so no site pushes on it yet.

**Detail.** NetBird `v0.68.3`, the version `netbird_mgmt_image` pins
(`ops/ansible/roles/netbird-mgmt/defaults/main.yml`); the paths below are in its `management/` tree.

- Management pushes only after a write it made itself, by calling `UpdateAccountPeers` or
  `BufferUpdateAccountPeers` (`server/peer.go:1293-1299`). The write is one of three kinds:
  - a change through its API, which also increments `accounts.network_serial` in the same
    transaction (for example `UpdateAccountSettings`, `server/account.go:287`, increments the
    serial at `:359` and pushes at `:406`);
  - a peer's own login, sync or status change (`SyncPeer`, `server/peer.go:886`);
  - the peer login and inactivity expiry schedulers, which expire peers and then push
    (`server/account.go:545-612`).
  Nothing in management reacts to a row that changes in its database without its own write.
- A push builds each connected peer's map from the account as the database holds it:
  `sendUpdateAccountPeers` (`internals/controllers/network_map/controller/controller.go:154`)
  reads it through `GetAccountWithBackpressure` (`server/account_request_buffer.go:58`), which
  batches reads that arrive within 100 ms and keeps no copy. The experimental map builder
  (`NB_EXPERIMENT_NETWORK_MAP`, `NB_EXPERIMENT_NETWORK_MAP_ACCOUNTS`,
  `internals/controllers/network_map/interface.go:15-16`) instead reads an in-memory copy of
  the account, which a replicated change never reaches. goat sets neither variable, and this
  design requires both to stay unset.
- A peer that opens its `Sync` stream gets a full map read the same way
  (`internals/shared/grpc/server.go:222-315`). The client reconnects with exponential backoff
  when the stream drops (`client/internal/connect.go:175`). It takes any map whose serial is
  equal to or above the one it holds (`client/internal/engine.go:1215`).

| Part | Design and status |
|---|---|
| Signal | Each NetBird table that `spock_mesh_netbird_mgmt_tables` lists for the `netbird_mgmt` repset (§2; `ops/ansible/roles/spock-mesh-peering/defaults/main.yml`; 20 today), and none of goat's own `goat_*` tables in that list, which carry no `account_id`, gets an `AFTER INSERT OR UPDATE OR DELETE` row trigger, enabled `ALWAYS`. It runs `pg_notify('goat_netbird_applied', …)` only when `session_replication_role` is `replica`, which is how Spock applies a change, so a site's own writes notify nothing. The payload is the row's `account_id`, or `id` on `accounts`; a row with neither sends an empty payload. Postgres delivers notifications at commit and sends identical notifications from one transaction once, so one applied transaction gives at most one notification per account. The X15 raise of `network_serial` (inventory rule X15, part c) runs under the replica role, so it notifies too, and the push that follows carries the raised serial. Built: `ops/postgres/spock/apply-notify/netbird.sql`, installed by `spock-mesh-peering`, which refuses a repset table the file does not name; a `personal_access_tokens` update that changes only `last_used` notifies nothing, and a replicated `TRUNCATE` sends an empty payload. |
| Push | Management, in the goat NetBird fork (`USAREUR-AF/netbird`, the fork of [ADR 1273](../adr/1273-a-peer-keeps-and-regains-the-mesh-when-management-is-unreachable.md)), holds a `LISTEN goat_netbird_applied` connection to its own database. On each notification it calls `BufferUpdateAccountPeers` for the named account, or for every account when the payload is empty. The buffer folds a burst, such as a heal applying a partition's backlog, into the push already running plus one more (`controller.go:284-314`; `NB_PEER_UPDATE_INTERVAL_MS`, 500 ms in `ops/compose/mgmt-host/docker-compose.yml`). Notifications sent while no `LISTEN` connection is open are lost, so each new connection, after a start or a dropped connection, pushes every account once. Designed, not built. |
| Rollout | `spock-mesh-peering` installs the trigger with the repset (built; `spock_mesh_apply_notify`, on by default), and `netbird_mgmt_image` moves to a fork image that carries the listener (not built). The listener does nothing until the trigger sends, and the trigger has no effect on an upstream image. |
| Proof | The harness scenario `netbird-x15-enrol-both-sides-serial` (inventory §10) checks that every peer receives a network map after heal. `netbird-x15-apply-notifies-receiving-site` checks that a peer Spock applies at B notifies B on `goat_netbird_applied` with its account id, that B's own write notifies nothing, and that a writer that is not a superuser still writes. A scenario that changes a group at one site while the sites are connected and checks that the other site's peers receive it is designed, not written. |

The push is made by management itself, not through its HTTP API. An API call pushes only
with a write of the change and of `network_serial`, and that write would replicate and make the
other site push and write in turn. A management restart at heal is not used: it drops every
peer's stream at once, so every peer reconnects at the same moment, and it covers only a heal,
not a change that replicates while the sites are connected.

---

## 4. Failure is visible

**Plain:** a write that cannot be applied at the other site is logged and shown to an
admin; a divergence between sites raises an alert.

- The ADR 1193 apply settings on every node, in `ops/postgres/spock/conf/postgresql.conf`:
  `spock.exception_behaviour = discard` (a failed row is logged, the rest of the
  transaction applies; `transdiscard` dropped whole transactions, F-574) and
  `spock.save_resolutions = on`.
- The console reads `spock.exception_log`, `spock.resolutions` and the `value_collisions`
  view into one resolution queue, with the cause and the fix for each row.
- `spock-drift-watch` (role `spock-drift-watch`, ADR 1084 D5) gains every replicated table of
  `portal`, `console`, `orgs` in `spock_drift_watch_tables`, and every site gets its peers in
  `spock_drift_watch_peers`. It reads each watched table as `public.<table>` in a session
  whose search_path is `pg_catalog, pg_temp` (built), so the names in the query drift-watch
  runs in a watched database resolve only from pg_catalog.
- drift-watch also counts, per peer, the rows of `goat_ceiling_refused` in the `kratos`
  database: the platform-admin grants that peer's guard applied without `PLATFORM-ADMIN`
  (ADR 1205 D10). It runs `goat_ceiling_refused_stamp()` first, when its user may, and
  reports the newest refused grant's commit time. `SpockCeilingRefused` (critical,
  `ops/compose/goat-obs/prometheus/rules/spock-ceiling.yml`, installed by the mgmt-host stack and a site's obs machine) alerts on an increase. Built: the count
  and the alert, with a promtool test; the count is run in the partition harness against the
  guard in a local run only, since the guard and this count land separately. Measured end to
  end in Docker on one machine, with the pinned images and the roles' own configurations
  (`ops/ci/spock-ceiling-alert-stack.sh`; not measured on a deployed mgmt host): a refused
  grant reaches Alertmanager's `critical-fanout` through either node-exporter setup a mgmt
  host runs. Both
  read drift-watch's directory, `node_exporter_textfile_host_dir` (default
  `/var/lib/node_exporter/textfile`); the observability role's `docker-compose.obs.yml`
  mounts the default at `/textfile`.
- drift-watch also reports, per peer and watched table, the rows `spock.resolutions` shows
  last-write-wins replaced with different content (`spock_ace_lww_lost_rows`): a heal can
  leave both sites equal with one site's row gone, which the row compare alone passes.
  Built and proven in the partition harness (`portal-c1-same-topic-both-sides-loss-reported`);
  `SpockHealReplacedRow` (`ops/compose/mgmt-host/monitoring/rules/spock.yml`) alerts on an
  increase.
- Alert on: subscription not `replicating`, empty repset, any unresolved exception
  older than 1 h, any drift-watch mismatch.

---

## 5. Engine swap: blue-green, SQLite kept four weeks

**Plain:** the engine changes first with the tables unchanged, so going back is a
straight copy. The schema changes afterwards on Postgres, where point-in-time restore
is the way back.

**Step A — engine, tables identical**

1. Postgres build of portal and console: port the 14 SQLite-only statements, the 7
   rowid orderings, the 5 `LastInsertId` sites (via `RETURNING`); replace error-string
   checks with SQLSTATE `23505`; replace connection-as-lock with transactions; delete
   `walwatch.go`, `reader.go`, `probe.go` and the `registry-wal` alerts; DSN config keys
   replace `portal_db_path`, `ONBOARD_DB_PATH`, `ORG_DB_PATH`.
2. `store-migrate import` (SQLite → Postgres, per-table row counts and hashes) and
   `store-migrate export` (Postgres → SQLite, straight copy), shipped in the console image.
   For the console, the databases are `id_console_onboard` and `id_console_orgs` on
   `postgres-a`, owned by the `id_console` role, in no Spock replication set. That is the
   layout while `admin_stores_shared_database` is false; with it true the portal registry
   and the console's two stores are schemas of the same names in one database, `goat_admin`
   ([ADR 1296](../adr/1296-admin-stores-share-one-database-one-schema-each.md), amending
   ADR 1165 D1), and island mode's replication sets name `goat_admin` at ADR 1296 rollout
   step 5.
   The login that owns a store database sets that database's search_path and owns its
   `public` schema, so every psql a role runs as postgres in it, or in a database named
   by a variable, starts its session with `PGOPTIONS=-c search_path=pg_catalog,pg_temp`
   and names its tables with their schema. Built: the store roles, both cutover
   playbooks, `spock-mesh-peering`, `spock-drift-watch`, `spock-forward-origins-check`,
   `spock-hub-directives` and `postgres-encoding-migrate`;
   `ops/ci/check-postgres-psql-search-path.py` refuses a psql run as postgres without
   the option unless its database is listed in `ops/ci/postgres-search-path-databases.yaml`
   (databases postgres owns, each checked by the role that creates it, which also refuses
   any relation or schema in it owned by a role that is not a superuser (built)), and
   `ops/ansible/tests/psql-search-path/` runs the commands in a login-owned database.
   The same sessions start with `restrict_nonsystem_relation_kind=view,foreign-table`,
   `standard_conforming_strings=on` and `role=none`; before the cutover gates, schema-floor
   and spock-reseed read a store database's tables, a catalog check stops the run when the
   database carries a database-wide `role` or `session_authorization` setting (GB-511)
   (built); and each role checks first that its server
   runs Postgres 16.4 or later (GB-498) (built). Beyond name lookup: the cutover count
   gates count a name only when it is a plain table the store's login owns, and refuse
   a view, including one put under that name while the count waits (built); the cutover
   row gates, schema-floor's version read and spock-reseed's row counts and digests read
   a table's rows with `COPY <table> TO STDOUT` and count, hash or take the highest
   value from the lines on the controller (built); spock-reseed reads rows by key over
   the table owner's own connection (built); `postgres-encoding-migrate`'s capture rows
   and hash, key sets, foreign-key orphan check and row counts read each table with
   `COPY <table> TO STDOUT` and count, hash or compare the lines on the host (the
   orphan check compares text only for key types whose equal values have one text,
   and counts every other foreign key with its own query over the owner's
   connection), and its
   reconcile reads and inserts a table's rows over the table owner's own connection,
   and its phase-9 probe table is created, written and read over the database owner's
   own connection (built); `spock-drift-watch` reads a watched table with `COPY` and hashes the lines
   locally, and reads a table with a `where` only as a peer user that is neither a
   superuser nor a member of a superuser role; it skips every entry of a database
   whose peer user is a member of a superuser role, and a `where` entry for a
   superuser, with GB-544 (built); `herd-audit-forward.sh` runs as the herd
   database's own login and refuses postgres, any superuser and any member of a
   superuser role (built); `postgres-encoding-migrate` passes table and column names as
   psql variables, never inside SQL text, and its reconcile reads only plain tables
   (built); `ops/scripts/state-store-census.sh` and `spock-reseed.py` pin every
   database postgres does not own (built). Those commands turn a table's row into text
   with `format('%s', <row>)`, which reads no cast (the check refuses a whole row cast to
   text); `postgres-encoding-migrate`'s capture, counts and key sets, `spock-drift-watch`
   and the seed comparison read tables in sessions that also start with
   `restrict_nonsystem_relation_kind=view,foreign-table`, so a view or foreign table in
   place of a table is refused; and phase 5 of `postgres-encoding-migrate` restores each
   data and post-data entry that a role other than postgres owns over that role's own
   connection (`files/pg-restore-owners.py`) (built).
   `spock-reseed.py` reads a table's rows only under the table's lock, after checking it
   is still the plain table it looked up, with the same owner and every column type in
   pg_catalog (GB-499), and writes replayed rows over the table owner's own connection
   (built).
   The databases postgres owns keep their own path, guarded by an owner check on each
   host before its own tasks. `spock-mesh-peering` also reads each peer's
   `goat_revocation_kinds_report()` with that path, relying on the check the peer
   made on its own run (built). Changing a database's owner takes a superuser, so
   a login cannot make a postgres-owned database its own between the check and the read.
3. Rehearsal on the dev goatnet: import, export, byte-compare table dumps.
4. Cut over per goatnet: dev, preprod, prod, each after the previous has soaked. The
   pin moves through `ops/scripts/rc.sh`; the copy and the switch are one driver,
   `ops/ansible/id-console-postgres-cutover.yml`
   ([runbook](../operations/id-console-postgres-cutover.md)). The console role refuses to
   start a Postgres-era image (image label `org.usareur-af.goat-id-console.store=postgres`)
   on a goatnet whose group_vars do not declare `id_admin_console_store: postgres`, or on a
   host the cutover has not marked.
5. Archive: checkpoint and `chmod 0444` the SQLite files in place, copy them read-only to a
   dated directory on the console host with a manifest (sha256, the previous image,
   retain-until), keep 28 days. The blue image stays pinned in the ledger.
6. Rollback inside 28 days: `export`, then pin the blue image
   (`ops/ansible/id-console-postgres-rollback.yml`). `export` copies schema version 1
   only. A console that has been given a site (§9.1 P5) has its onboarding store at
   version 2, and its way back is to restore the backup taken before the site was set
   (§3.1).

**Step B — schema, on Postgres**

1. Versioned migration table in both modules; version 1 is the step A schema. The
   onboarding store has versions 2 to 10 and the org registry versions 2 to 5
   (`ops/goat-id-console/internal/onboardstore/store.go`,
   `ops/goat-id-console/internal/orgstore/store.go`; `owner_site` at onboarding 2 and 3
   and org registry 2, §3.1), applied only by a console that has a site.
2. Migrations for §3.1 and §3.2, each expand-then-contract.
3. Invite store and peerview hold records into Postgres. The console's admin invites are
   rows of `admin_invites` in the onboarding store (inventory C38): built. Peerview hold
   records: not built.
4. Bundles and schema files into `bytea` rows, so another site has them without file
   replication.
5. After 28 days on all three goatnets: delete the archives, remove `modernc.org/sqlite`
   from both `go.mod` files, repoint the 11 scripts (§2.1).

Status: items 1 and 2 built for the portal registry (§5.1) and the console. Measured in
gate row I1 (#2681, VM run `gb-i1-vm-aad9559-2` on `main` at `aad9559d`): at the founder,
the console's onboarding store at version 10 with `owner_site` on 10 tables and its org
registry at version 5. Item 3 built for the admin invites; peerview hold records not
built. Items 4 and 5 not built (both `go.mod` files still require `modernc.org/sqlite`).

### 5.1 The portal registry's schema version 5

Built. Versions 1 to 4 are SQL constants in Go: version 1 the SQLite schema moved
unchanged, versions 2 to 4 the slot leaves (`leaves.go`) and the carriage tables
(`carriage.go`), made for one site. Version 5 on is one file each,
`ops/goat-zenoh-portal/internal/registry/migrations/<version>_*.sql`, applied in order
(`registry.Migrations`) by the `goat-zenoh-portal-store` role before the portal starts
(§5.4); the partition harness applies them through `registry.MigrateAndOpen`. Two
requirements shape it:

- **A value two sites can create independently is held by a unique index that is not
  the primary key, and the primary key is made at the writing site.** Two sites creating
  the same value then keep a row each; Spock refuses the incoming one with a unique
  violation and logs it in `spock.exception_log`, which the `value_collisions` view
  reads back with the value. Nothing replaces a row without a record.
- **In a replicated table, every revocation and every one-time action is an insert-only
  row**, never a status column or a counter. A revocation is a row of the ADR 1193 ledger
  `goat_revocations` in the registry's own database; a one-time action is a row with a
  unique key on what may happen once. The effective state is read from those rows.

| Rule | What version 5 does | Rows (inventory §3) |
|---|---|---|
| Class 1, derived ids | `topics`, `topic_schemas` and `topic_code_examples` take a 53-bit id derived from the values that make them unique, set by a trigger when the insert names no id. One topic registered at two sites is one row. `topic_schemas.uploaded_order` keeps the order of uploads, which the id no longer gives | P19, P22, P23 |
| Class 4, per-site keys | `vendors.id` is a uuid made at the creating site and the primary key. From version 26 `vendors.prefix` is not an index (version 26 below); what references an org references its id: its API keys, and from version 26 its topics and envelopes | P2 |
| Credentials as rows | An org's API key is a `vendor_api_keys` row, insert-only; the org row holds none (a CHECK keeps the old columns empty). Rotation inserts the new key and retires every older key with a `goat_revocations` row (`portal_rotate_api_key`); a slot hand-over retires every live key of the org the same way. A key of a slot's org records the slot's assignment and collect round when it is made, and authenticates only while the slot is at that assignment and no later round, so a hand-over or a re-collect reissue ends every key of the previous holder at every site once its row arrives, including a key another site made while cut off. Rotation, rekey, relink and reissue of a slot's org run only at the slot's owner site. A collection holds a per-slot advisory lock from its first check to its stamp, so two requests at one site rotate the key once. The locks are held on a small connection pool of their own, the wait for one is bounded (503 `collection_busy`), and a lock whose release fails ends its session. A digest learnt on the bcrypt leg goes to the local `vendor_api_key_digests`; that leg keeps the process-wide bcrypt gate | P6, P35 (X1, X9) |
| Revocation ledger | A grant's revocation is a `goat_revocations` row (`portal.grant`); grant rows are insert-only and `grants_effective` reads status, `revoked_at` and `revoked_by` from the ledger. The grants a hand-over, a slot revoke, a reassignment or a reissue ends are revoked there too | P27 |
| One-time actions | A decision on an access request is a `data_access_decisions` row, unique per request; an approval mints its grant under an id derived from the request, in the same transaction. A credential collection is a `slot_collections` row, unique per slot assignment and collect round; a hand-over and a re-collect reissue start a new round. A collection is recorded only while the slot is at the generation and identity its leaf was minted for (SQLSTATE `GP003`) | P7, P25 |
| Class 2, owner site | `portal_site` (local) holds the site's name and the hub, from `GOAT_SITE` and `GOAT_HUB_SITE`; a recorded site name is never cleared, and a portal with a site name and no slot ranges does not start. A request records the site that took it (`owner_site`) and is decided only there; `slot_ranges` cuts the pool per site (`PORTAL_SLOT_RANGES`, from `goatnet_slot_ranges`), a site claims only inside its own ranges, and a slot's credential is collected only at the site whose range holds it. A record with no owner site (a request made before version 5, a slot outside every range) belongs to the hub. The ranges are one list at every site: a start whose list differs from the stored rows is refused, and an overlapping range row written at a site is refused. Spock's apply does not run that check, so ranges written at two cut-off sites can overlap once both arrive: a slot that more than one site's range holds has no owner site, belongs to the hub, and no site claims it. A slot in the overlap that both sites claimed during the cut stays claimed at both until the hub settles it. While an overlap is stored no declared list matches, so every portal start is refused: the hub removes the stray range (`goat-zenoh-portal slot-range-remove <site>:<lo>-<hi>`, refused away from the hub or while the sites record different hubs) and the declared list starts again. The list is changed the same way: the hub removes the ranges, then the hub starts with the new list and the other sites start with the same one. From schema version 6 a site with a name claims nothing while no range is stored, so no running site takes a slot between the removal and the new list. Each site records the hub it was given in its own row of `portal_hub_views` (replicated); a portal does not start when the site it names as hub records a different hub, and while any two rows differ, a record with no owner belongs to no site. Two sites first started during a cut with different hubs, before either row has replicated, each own the records with no owner until the link returns; from then no site owns them until one site's hub is corrected. A retired or severed site keeps its last row, so after the hub moves away from it the hub removes that row (`goat-zenoh-portal hub-view-forget <site>`, refused at a site whose configured hub is another site; a site configured as its own hub, rightly or wrongly, may remove any other site's row). A refused write raises SQLSTATE `GP001` naming the owner site; the portal answers 409 `not_owner_site` | P1, P7, P25 |
| X8, derived ids | The first multipub pool of an org has a handle derived from the org; a nomination the portal makes on its own has an id derived from the org and member | P28, P38 |
| §3.2, local tables | `portal_site`, `vendor_api_key_digests`, `audit_events`, `audit_replay_cursor`, `vendor_progress` (its foreign key dropped), `trashgoat_specs`, `vendor_topic_activity` (no writer) from version 27, `portal_bundle_tokens` (an org's bundle download token, §3.2) and, from version 29, `probation_peer` and `probation_peer_events` (probation entries of kind `peer`, [`peer-fault-handling.md`](peer-fault-handling.md)) and, from version 31, `portal_intent_redeemed` (the re-enrolment intents a site redeemed, spent only at the intent's owner site, [`phoenix-reenrolment-intents.md`](phoenix-reenrolment-intents.md)) are listed in `registry.LocalTables` and in no repset; `registry.ReplicatedTables` is what a repset carries | — |
| Resolution queue | `value_collisions`: every unique violation Spock logged for a registry table, with the value, and the orgs with more than one live API key; from version 26, a prefix that more than one org holds. The hub resolves an org collision by deleting the losing org by id; the delete replicates and takes that org's topics and envelopes with it. `portal_resave_vendor` re-issues a kept row that a site refused before version 26 | P2 |

Every existing row gets ids derived from its own values, so every site that applies the
migration to the same rows writes the same ids. Every site reaches version 5 before the
registry joins a replication set: version 5 empties the key columns of every org row,
and that write replicated to a site still at version 4 would erase its keys.
`TestMigration5_carriesAPopulatedV4Registry` applies it to a registry populated at
version 4. The columns version 5 stops writing stay
until a later version drops them. The cutover installs version 1, `store-migrate import`
fills it as the portal's login, and the store role installs the later versions when the
portal role next runs (§5.4); `store-migrate export` refuses a
database past version 1, so from then on the way back is a Postgres point-in-time
restore.

Not built in version 5: a class for the tables versions 2 to 4 added (`slot_leaves` and the
carriage tables), which later versions give them (§5.3: built for every one);
the alias and govern-admin uniqueness as indexes (a unique index would refuse to build on
an existing duplicate); class 3 for org offboarding, `network_admin` removal and
govern-admin removal (P8, P12, P30); the X2 ledger row for a slot revoke: a revoke
(`RevokeSlot`, `RevokeAssignedSlot`) is still a column write on the `slots` row, so a revoke
made at a site other than the slot's owner can be undone by last write wins at heal; the X3 invariants other than the API-key one; the
console's resolution queue page (§4); schema files and bundles in `bytea` (step B item
4).

### 5.2 Later registry versions: writes the hub makes

Built, not measured on a goatnet. Each version below is a file in
`ops/goat-zenoh-portal/internal/registry/migrations/`; every site reaches it before the
registry joins a replication set, and `spock-mesh-peering` refuses to wire the registry
while any site is below version 30 (`spock_mesh_schema_floor`; version 19 is §5.3's `slot_leaves`, version 20 its `carriage_local_rules`, version 21 a schema's bytes in its row, version 22 the check at Spock's apply, version 23 a carriage pod's owner, version 24 an org's offboarding at every site, version 26 an org's id on its topics and envelopes, version 27 an org's bundle token in a local table, version 30 a slot's claiming site).

- **Version 6, slot ranges at the hub.** The hub is the site each site's installer
  records from `goatnet_hub_site` (version 11); a portal whose
  `GOAT_HUB_SITE` names another hub does not start (`Registry.RequireHub`). `slot_ranges`
  is written only at the hub: a local write elsewhere is refused (`GP001`). At start the
  hub writes each declared range it does not hold and refuses one that overlaps a held
  range or a list that leaves a held range out; any other site writes none and starts
  only when its declared list is the one the hub wrote, so a site whose registry has not
  received the hub's ranges does not start (`Registry.ApplySlotRanges`). A range is added by declaring it at the hub; one is removed with `slot-range-remove` at the hub, now the site the server names. A
  site with a name claims a slot only from a range stored for it, and nothing while no range
  is stored (`portal_slot_claimable`), so no running site claims while the hub replaces the
  list; version 5 let every claim through then. Version 5's
  overlap trigger takes a transaction lock, so two local writes made at once are checked
  one after the other. There is no exclusion constraint: a constraint is also checked
  when Spock applies a row, where a refusal would drop the whole remote transaction; an
  overlap that arrives by replication leaves the contested slots to the hub (§5.1).
- **Version 7, start fills at the hub.** The two data fixes a portal made at every
  start, before it had recorded its site (the ADR 1075 label fill, and the rewrite of a
  machine grant's, custody stamp's or leaf custodian's handle to its slot anchor), are whole-row updates
  that, replicated, could undo a change the hub made. They leave `registry.Open` and run
  after the portal records its site and checks its hub (`Registry.RunStartFills`): only
  at the hub, or at a portal with no site name, only while every site records that hub,
  and each writes a row only when its value is empty or wrong.
- **Version 8, governance admins removed at the hub.** Each site counted an org's active
  governance admins against its own rows, so two cut-off sites could each remove one of
  an org's last two. A removal is now made only at the hub (`portal_remove_govern_admin`;
  elsewhere the portal answers 409 `not_owner_site`), with the count taken there under a
  lock on the org's rows. An org left with no active admin anyway (rows from before the
  rule, or a restore) is listed in `value_collisions` for the operator.
- **Version 9, probation holds per site.** A hold is restrictive state, so two sites that
  hold one entity while cut off keep both holds. Each hold records the site that made it
  (`held_site`), one open hold is allowed per entity per site, and the entity is on
  probation while any hold is open. An entity with more than one open hold is listed in
  `value_collisions`; the operator closes all but one, each with a record.
- **Version 10, a slot's enrolment record at its owning site.** The record
  (`enrolled_by`, `node_class`, `autonomy`, `affiliation`, `workloads`, `enrolled_at`)
  is guarded as one unit, the local half of the owner-site column class. At a portal
  with a site name, a trigger on `slots` refuses (`GP001`) any local change of the
  record outside these functions; a change that comes with a new `assignment_id` (an
  allocation) starts a new record and is allowed:
  - `portal_enrol_slot`, an enrolment, only at the site that owns the slot (as version 5
    decides it; elsewhere the portal answers 409 `not_owner_site`);
  - `portal_restamp_slot`, the custody re-stamp (`PUT /api/slots/{anchor}/custody`,
    `Registry.RestampMachineCustody`), the affiliation repair of a live slot, and the
    hub's start rekey of custody stamps (version 7): only at the hub, and only with
    the hub epoch recorded (`goatnet_hub_epoch`, 128 bits of hex, version 11; while none
    is recorded a re-stamp at a portal with a site is refused and the start rekey changes
    the grants and leaves the stamps). Each is captured as an insert-only row of
    `portal_slot_restamps` (replicated) with the slot's `assignment_id`, the values, the
    actor, the site and the epoch. Within that assignment the re-stamp overrides the
    owner: the owner's later enrolment of it is refused (`GP004`, 409 `not_owner_site`)
    until the slot is assigned again;
  - `portal_end_custody`, the end of an anchor's custody of the machines it enrolled
    when the anchor's holder ends (offboard, allocation, hand-over, reissue,
    GHSA-fghv). It runs at any site: it only removes authority, and the anchor's slot and
    its machines' slots can belong to different sites.

  The half at Spock's apply is version 22 below: a record or re-stamp row from a site
  that may not write it is not applied. Precedence between two writers that are both
  allowed, each on one side of a cut, is version 25 below: within one assignment the
  hub's re-stamp holds against the owner's enrolment, and a newer assignment holds
  against any re-stamp of an older one.
- **Version 11, the hub from the installer's record.** `portal_hub_site()` and
  `portal_hub_epoch()` read only the record in `goat_installer.hub`
  (`ops/goat-zenoh-portal/installer/hub.sql`), which the `goat-zenoh-portal-store` role
  installs as the database's postgres role and writes from `goatnet_hub_site` and
  `goatnet_hub_epoch` (`tasks/hub-record.yml`), emptying it when `goatnet_hub_site` is
  unset. The schema, the table and the readers belong to the installer and are in no
  replication set. `hub.sql` refuses to install over any of them that another role made,
  and the portal reads a reader only when the installer owns it and its schema. The
  installer is the database's bootstrap role (oid 10), which this assumes is the role the
  store role connects as (`postgres`, made by initdb in its container); `hub.sql` stops
  when any other role runs it, so a different installer fails the deploy. Only
  `portal_db_user` may call the readers; it can neither read nor write the table. The
  portal no longer reads the server setting `goat.hub_site`; its hub-only refusals name
  the missing record and the role that writes it. Where the installer has not
  run, no hub is named: a portal with a site does not start (`ErrHubUnset`) and every
  hub-only write is refused.
- **Version 12, a slot's claim, identity, lifecycle class and enrolment record at its
  owning site.** At a portal with a site name, a trigger on `slots` refuses (`GP001`) a
  write for a slot whose stored owner is another site: a claim (the slot gets a holder) of
  a slot outside this site's range (`portal_slot_claimable`); a change of the slot's
  `assignment_id`, `identity_id` or `lifecycle_class`; an inserted row that carries a
  holder, an assignment, an identity or a lifecycle class; and a deleted row. A slot's
  anchor and index never change, a row is not inserted at an index another slot already
  holds (inserts take one lock, so at the default isolation level two inserts at one new
  index are decided one after the other), `slots` is not truncated, and `slot_ranges` is
  truncated only at the hub. The portal answers 409 `not_owner_site` on
  `PUT /api/slots/{anchor}/identity` and `PUT /api/slots/{anchor}/lifecycle`.
  - The enrolment guard reads the slot's owner from the stored row. Version 10's enrolment
    and re-stamp functions write the record, each holding a marker for its one write: a
    temporary table, which needs the database's `TEMPORARY` privilege (PostgreSQL grants it
    to every role by default). The guard takes such a write only at the slot's stored owner
    (refused, `GP004`, once the hub has re-stamped the assignment), at the hub for an
    assignment it has re-stamped or a slot with no live assignment, and at any site for an
    end of custody. What refuses another site's write is the slot's stored owner.
  - A slot's stored owner is the site whose stored range holds it, or, for a slot in no
    single range, the hub the installer records while every site names that hub. The site
    is this site's stored row; once a name is set it is not emptied, and the row is not
    deleted or truncated. Version 13 takes the site, and the writers' marker, from the
    installer.
  - The grant half of `POST /api/machines/affiliation/repair` runs only at the hub
    (`portal_repair_grant_affiliation`, 409 `not_owner_site` elsewhere; the slot half is
    version 10's re-stamp).
  - Each function this version creates or replaces runs with a search_path of `pg_catalog`,
    the registry's schema and then `pg_temp`, fixed when the migration runs. The triggers
    fire on this site's own writes and not inside Spock's apply, so the owner's change
    reaches every site.
- **Version 13, this site's name from the installer.** The goat-zenoh-portal-store role
  records this site's name (`goatnet_site`) at each site in `goat_installer.site`, beside
  the hub's record (`installer/hub.sql`; only the portal's login calls its reader,
  `goat_installer.site_name()`). Where the installer records a name, `portal_site()`
  returns it, so every owner, range and hub check reads it, and a write of another name to
  the portal's own site row changes none of them. A start whose `GOAT_SITE` is not that
  name is refused. Where the installer records the hub but no name for this site,
  `portal_site()` refuses, and with it every write that reads the site, and a start is
  refused. The store role records the hub only beside a site name: a run that
  names a hub and no site records no hub where no site name is recorded (a
  goatnet not in island mode, whose portal reads its own row), and leaves the
  record as it is where one is, and records
  `portal_site` (default `goatnet_site`), trimmed, the value the portal is given as
  `GOAT_SITE`. A start is refused too where the installer records the hub without its
  site reader (a record from before version 13, or a reader the installer did not make).
  A database where the installer records no hub reads its own row, as before.
  The enrolment writers' marker is the installer's too: `goat_installer.enrolment_mark()`
  and `enrolment_unmark()` run as `goat_installer_mark`, a role `installer/hub.sql` makes
  and keeps without login, members or attributes, and write a row naming the session and
  its transaction; only the portal's login calls them, or the reader
  `goat_installer.enrolment_marked()`. Where the installer has made them, the enrolment
  guard reads only that marker, and a temporary table counts for nothing. A database
  without them keeps version 12's temporary table.
- **Version 14, more values in the resolution queue.** `value_collisions` also lists an
  alias held by more than one live slot, and a custodian whose machines exceed the grant's
  quota (counted as `MachineQuotaFor` counts them: live enrolled machines and quarantined
  slots). Each is a value two sites can each take once while
  cut off; the queue shows it, and nothing is undone. A view only: the `spock-mesh-peering` floor does not change.
- **Version 15, a removed network-admin entitlement holds (rule X6, row P12).** A local
  write that clears a custodian's `network_admin` (`SetNetworkAdmin`) also appends a
  `goat_revocations` row of kind `portal.network_admin`, from a trigger on the row, so the
  ledger row follows the row's change in one transaction: at another site that change
  meets the site's later row first and loses to it, and the ledger row then corrects the
  row as the last write. Granting it again writes the reinstate first. While
  the ledger holds the entitlement removed, the custodian's `machine_grants` row keeps
  `network_admin` 0 whoever writes it: another site's later row for the grant, such as a
  quota change made before it saw the removal, is applied with `network_admin` 0, and the
  ledger row arriving from another site clears `network_admin` on the row there without
  changing any other column. Both triggers run in Spock's apply too (`ENABLE ALWAYS`). A
  site below version 15 would refuse that ledger kind, so the floor is 15.
- **Version 16, carriage rules and opt-outs classed (§5.3).** `carriage_rules` and
  `carriage_opt_outs` move into `ReplicatedTables` and the `spock-mesh-peering` list, and
  the schema floor moves to 16. A rule records the site that made it (`owner_site`), and
  a trigger refuses its accept or extend elsewhere (`GP001`, 409 `not_owner_site`), and
  any delete. A revoke is a `goat_revocations` row of kind `portal.carriage_rule`, made at
  any site; every read goes through `carriage_rules_effective`, which takes a revoked
  rule, and a rule past its end date, as archived. `portal_archive_carriage_rules`, run by
  every rule read and change, archives a revoked rule at any site with its first
  revocation's time and actor, so two sites write the same row, and an expired rule only at
  its owner, at its end date, so another site's archive of an older copy cannot undo an
  extend the owner made before that date. One live org rule per
  org per site (`carriage_rules_one_org_rule_per_site`); `value_collisions` lists an org
  with more than one. An opt-out is changed only at the site that owns the source slot,
  and opting back in sets `opted_in_at`.
- **Version 17, an org's edits, a topic budget and a probation hold's decision at the
  owning site** (inventory rows P3, P4, P5, P17, P32). `vendors`, `topic_budgets` and
  `probation` get `owner_site`, set to this site when a row is inserted here. A row from
  before version 17 has none and is not rewritten: it belongs to the hub the installer
  records while every site names that hub, except that a hold recording the site that made
  it (`held_site`, version 9) belongs to that site. At a portal with a site name, a trigger
  (`portal_owned_record_refuse`) refuses (`GP001`, naming the owner) a change made at a
  site that does not own the row: on `vendors`, a change of the display name, the
  sponsorship or the labels (`PATCH /api/orgs/{vendor}`, `POST …/sponsorship`,
  `PUT …/labels`); on `topic_budgets`, any update or removal (`PUT` and
  `DELETE /api/budget-grants/{owner}`); on `probation`, any update or removal
  (`POST /api/access/probation/{id}/decide`). The portal answers 409 `not_owner_site`
  (error catalog `X-PORTAL-002`). `owner_site` does not change on update at any site, and
  an insert naming another site as owner is refused away from the hub. The columns other
  paths write on an org row (approval, bundle, download count) and an org's removal
  (offboarding, P8, class 3) are not refused, nor is the hub's start fill of version 7,
  which sets an empty fidelity label of a synthetic org to notional for every site's org and
  changes nothing else (`TestHubStartFillLabelsAnotherSitesSyntheticOrg`). The end of an anchor's allowances (a slot
  revoke, hand-over or reissue) removes the anchor's budget at any site through
  `portal_end_budget`, which holds the enrolment writers' marker for its one write: it
  only takes authority away. An access request's decision (P25) was already its owner's
  (version 5). Measured in the partition harness through the portal's own routes
  (`portal-c2-vendor-edit-owner-only`, `portal-c2-budget-edit-owner-only`,
  `portal-c2-decide-off-owner-refused`), across a cut and inside the replication delay.
- **Version 18, every registry function reads the registry's own tables.** Each function
  in the registry's schema whose `search_path` did not already end in `pg_temp` gets
  `pg_catalog`, the registry's schema, then `pg_temp`, as versions 12 and 13 give their
  own. The portal's login may make temporary tables (the start fills and the enrolment
  marker need them); with this, a temporary table of a registry table's name changes
  nothing a registry function reads. With `pg_catalog` first, `current_schema()` inside a
  function is `pg_catalog`, so a function that calls it is made again first with the
  registry schema's name in its place: `portal_value_collisions()` still finds Spock's
  logged unique-key conflicts for the registry's tables. The installer refuses a registry
  with a function whose `search_path` does not end in `pg_temp`
  (`files/registry-schema.sh`, GB-538).
- **Version 21, a schema's bytes in its row** (§5 B4). `topic_schemas` gains `content`
  (`bytea`); an upload stores its bytes there as well as in its file, and every read
  (fetch, render, decode, the format check, the pub/sub snapshot) takes them from the row,
  so a site that holds the row by replication serves it. A row uploaded before version 21
  has no bytes in the row and is read from its file, at the site that has the file. A site
  at version 20 cannot apply a replicated row that carries `content`, so every site reaches
  version 21 before the registry is wired into replication.
- **Version 22, an owned record checked at Spock's apply**
  ([ADR 1295](../adr/1295-the-portal-registry-applies-a-replicated-record-only-from-a-site-that-may-write-it.md),
  Proposed). Measured in the partition harness (`portal-c2-enrolment-arrives-from-non-owner`,
  `portal-c2-restamp-arrives-from-non-hub`).
  - `slots_apply`, `BEFORE INSERT OR UPDATE OR DELETE`, enabled `ALWAYS`, acts only in a
    session whose `session_replication_role` is `replica` and that has a replication
    origin. It keeps, as this site has it, what version 12 lets only the slot's owner site
    change, when the change comes from any other site:
    - `idx` and `slot_id` never change at apply, from any site.
    - `assignment_id`, `identity_id`, `lifecycle_class` and (version 30) `claimed_site`
      change only from the owner of the slot's stored `idx`, and `claimed_site` only to
      empty or to the sender's own site, except that a free from any site empties
      `claimed_site`; `assigned_to` too, unless it is cleared; `revoked_at` too,
      unless it is set where it was empty. Clearing a holder or revoking removes
      authority, which version 12 lets any site do.
    - The enrolment record (`enrolled_by`, `node_class`, `autonomy`, `affiliation`,
      `workloads`, `enrolled_at`) changes from the owner; from the hub when the slot has
      no live assignment or a `portal_slot_restamps` row exists for this site's
      assignment; and from any site when it only ends custody (an anchor's end at any
      site, above).
    - A removal applies only from the owner; otherwise it is skipped. A new row that
      carries an assignment or a record applies only from the owner of its `idx`; an
      empty pool row applies from any site.
    Every other column applies.
  - `portal_slot_restamps_apply`, `BEFORE INSERT`, enabled `ALWAYS`: a row is applied only
    from the hub; otherwise it is skipped.
  - The sending node comes from `goat_installer.sending_node()`: the subscription's origin,
    read from the apply backend's `backend_type`, or, during a re-seed's table copy, the
    provider that `goat_reseed_copy` names for the copying session. While any subscription
    forwards origins (`goat_installer.forwards_origins()`), or the sender is unknown, or the
    readers are not the installer's (version 11's ownership check), nothing is applied.
    Both readers are `SECURITY DEFINER` with a fixed `search_path`, in `installer/hub.sql`.
    Spock runs a table's apply triggers as the table's owner, so where the installer
    installs the schema, the role that owns the registry's tables (`portal_db_owner`,
    which cannot log in) may call these two and `hub_site()` and `site_name()`
    (`goat-zenoh-portal-store` `tasks/hub-record.yml`, which fails the deploy without
    them). No other role may, the portal's login included. A registry whose tables the
    login owns (`portal_store_install_sql` false) gets none, and the deploy refuses it
    where its database has a Spock subscription. A node is a site by exact name, `<site>` or
    `<site>_<database>` (`portal_node_is_site`).
  - Nothing raises. Each change not applied is a row of `portal_apply_refused` (local),
    with the sending node, the reason (`not_owner`, `not_hub`, `forwarding`, `unknown`),
    the values as received and the commit time at the sender
    (`portal_apply_refused_stamp()`). `spock-drift-watch` counts it per peer and
    `SpockApplyRefused` alerts on an increase. The portal's login has no grant on
    `portal_apply_refused` or `goat_reseed_copy`, and `Open` does not require them.
- **Version 23, a carriage pod's registration and generation at the owner of its slot**
  (inventory rows P47, P48). A pod's owner is always the current owner of its slot
  (`portal_carriage_pod_owner`, read through `portal_slot_owner_site`, version 12); the pod
  stores none, so when the hub moves a range the pods on it move with their slots, and a pod
  from before version 23 follows the same rule. At a portal with a site name, a trigger
  (`portal_carriage_pod_refuse`) refuses (`GP001`, naming the owner) a registration, update
  or removal of a pod at a site that does not own its slot: a re-registration (`POST /api/carriage/pods`) and a new
  generation number (`GET /api/carriage/pods/{pod_slot}/generation` when the content it
  renders does not have the stored hash) answer 409 `not_owner_site`. When the rendering has
  the stored hash, any site serves the stored number, which writes nothing to the pod's
  row. `carriage_pods` joins the registry's replicated tables (`ReplicatedTables`; the
  `spock-mesh-peering` list already carried it), and the three columns of what a site saw
  of the pod's visits (`last_pulled_at`, `last_pulled_generation`, `last_ledger_at`, class
  L) move, with their values, to `carriage_pod_visits`, a table of each site's own
  (`LocalTables`), so a pull served at any site cannot carry an older generation over the
  owner's newer one when the link returns. Measured in the partition harness
  (`portal-c2-carriage-generation-owner-only`), across a cut and inside the replication
  delay.
- **Version 24, an org's offboarding at every site** (P8, class 3). Offboarding deletes
  the org's row (`DeleteVendor`); a trigger on `vendors`, firing on this site's own
  deletes, appends a `goat_revocations` row of kind `portal.vendor` naming the org's id,
  after the delete and in its transaction. The ledger row arriving at another site
  deletes the org with that id there (a trigger enabled `ALWAYS`), so an edit of the
  org made there during the cut does not keep it. That delete appends no second ledger
  row. A prefix back in the pool can name a new org with a new id, so each offboarding
  of it is a new ledger row, and a replay of an old row leaves the new org. Spock's apply
  does not run foreign-key cascades, so a second `ALWAYS` trigger deletes, whenever an
  org row is deleted in the apply, the rows that reference it at that site: its topics
  with their schemas and code examples, its envelope, its topic activity and its API
  keys; `portal_resave_vendor` (the hub's re-issue of an org row) keeps them. A row
  another site makes for the org while cut off, and that arrives after the org's row is
  gone, stays with no org: Spock's apply inserts it with no foreign-key check. Such an
  API key authenticates no one: both legs of the portal's key check read the org row
  (`VendorByAPIKeySHA256` and `LegacyAPIKeyFor` in
  `ops/goat-zenoh-portal/internal/registry/registry.go`, and the liveness check
  `portal_api_key_live` both call, in `migrations/0005_multi_writer.sql`), measured by
  `TestResolvePrincipal_KeyOfADeletedOrgIsRefused`. Removing these rows is designed, not
  built: a reaper at each site deletes a topic, envelope or key row whose org row has
  been absent longer than a grace period. The design is a reaper, not a refusal at apply
  time, because a third site can receive a row before the org row it references, from
  two origins in either order, and a refusal would drop that row. A site below version
  24 would refuse that ledger kind, so the floor is 24.
  Partition-harness case `portal-c3-offboard-at-a-edit-at-b`.
- **Version 25, two allowed writers of one slot across a cut** (the remote half of
  version 10). Built; measured in the partition harness
  (`portal-c2-custody-restamp-by-hub`, `portal-c2-restamp-after-reallocation`, both modes).
  - At any site, an owner's change of the enrolment record arriving in an assignment
    this site holds a `portal_slot_restamps` row for keeps this site's record
    (`portal_apply_refused`, reason `restamped`). The owner made it before it saw the
    re-stamp: once it has, its own enrolment is refused (`GP004`). A change that comes
    with a new `assignment_id`, or that only ends custody, applies. So does a change from
    an owner that is the hub (the sending node against this site's hub record): it is the
    record of the hub's own re-stamp, such as an affiliation repair
    (`portal_restamp_affiliation`) or the boot migration's custodian-anchor stamp, and
    `portal-c5-affiliation-repair-hub-only` and `portal-c5-boot-migration-once` need it.
  - At the slot's owner, a re-stamp row the hub sends (`portal_slot_restamps_applied`,
    `AFTER INSERT`, enabled `ALWAYS`) writes its values to the slot when it is for the
    slot's current assignment, so the owner's own later write cannot keep it out by last
    write wins; the hub's slot row that follows in the same transaction then applies as
    version 22 allows. A re-stamp of an assignment the owner has since replaced stays a
    record only, and the slot is queued in `portal_slot_reassert_due` (local, no
    replication set; the portal's login has no grant on it).
  - The owner's re-assert after heal: `portal_slot_reassert()` writes each queued slot
    this site still owns again, unchanged, in the site's own transaction, so its row
    reaches the hub with a later commit than the hub's re-stamp of the old assignment,
    and empties the queue. `spock-hub-directives` runs it each tick with
    `spock_hub_directives_owner_reassert` on, in the database
    `spock_hub_directives_portal_db` (the registry's database where `portal_store` is
    `postgres`; empty otherwise). Each queued slot is written in its own
    subtransaction: one a local guard refuses stays queued and counts as a failed
    re-issue, and the others are written.
  - The re-assert and the hub's own re-stamp of the old assignment meet at the hub
    as an update of the same row, which Spock settles by commit timestamp across
    the two hosts. The re-assert is later only by the time between the heal and the
    owner's next directives run; a clock skew between the sites larger than that
    can lose it, and the hub then keeps the old assignment.
- **Version 26, an org's prefix is not an index.** At version 5 the prefix stayed a unique
  index beside the per-site key, so two sites that each registered an org under one prefix
  while cut off each refused the other's org on apply (`23505` on `vendors_prefix_key`) and
  kept different orgs. Version 26 makes the index not unique (§3.1, class 4); it keeps its
  name, so a conflict Spock logged on it before version 26 still shows its prefix in the queue. A site still refuses a
  second org under a prefix it holds: the trigger `vendors_prefix_once` takes a lock on the
  prefix and raises the same unique violation, so `CreateVendor` answers `ErrVendorExists`
  as before. Spock's apply fires no ordinary trigger, so the other site's org arrives, and
  the prefix is one entry of `value_collisions` (`portal_org_prefix_collisions`) at every
  site until the hub deletes all but one of its orgs by id. Topics and envelopes reference
  the org's id (`vendor_id`, filled from the prefix where the row is written; a write under
  a prefix that more than one org holds is refused until the entry is resolved), so that
  delete takes the losing org's rows and no other's, at the hub and where Spock applies it
  (version 24's removal of an org's rows goes by its id from version 26). Every portal statement that names an
  org by its prefix (approve, delete, the bundle and its download, the owner's edits, the
  legacy key lookup) acts on the org `portal_org_id_held` returns, so while the prefix is
  queued it is refused (`ErrOrgPrefixQueued`) and touches neither org; `GetVendor` answers
  the same error rather than either org. `vendor_topic_activity` is local and
  loses its foreign key. The DDL changes replicated tables, so every site reaches version
  26 in one coordinated upgrade, as for version 2, and the `spock-mesh-peering` floor is 26.
- **Version 27, a bundle's download token at its minting site.** §3.2: the token is a
  row of the local table `portal_bundle_tokens`, written by `MarkBundle` in the
  transaction that stamps the org row's bundle path, read by `LookupBundle`, and removed
  with the org by `DeleteVendor`. The `bundle_token` columns of `vendors` and `slots`
  stay, empty; the version moves each org row's token into the table and empties both
  columns. A site below it would fill the columns again and send the token to every
  site, so the `spock-mesh-peering` floor is 27.
- **Version 28, a schema version uploaded twice is in the queue** (§5 B4). A schema row's id
  is derived from `(topic_id, version)`, so two sites that each upload one version while cut
  off write one id; on heal Spock keeps one row by last write and records the other in
  `spock.resolutions` as `insert_exists`, and both sites hold the bytes kept. Where the two
  rows' `sha256` differ, `value_collisions` lists the version (`portal_schema_version_collisions`,
  value `<topic_id>,<version>`) with the sha256 kept and the one replaced, at each site that
  logged the resolution; the replaced bytes are uploaded again as a new version. Two uploads
  of the same bytes are not listed. It adds a function and changes a view only, so it sets no
  floor.
- **Version 29, probation entries of kind `peer` at the site that measured them.** §3.2:
  two local tables, `probation_peer` (an entry, under an id of its own) and
  `probation_peer_events` (its history), written by `ReconcilePeerReading` and the
  operator actions of [`peer-fault-handling.md`](peer-fault-handling.md) stage 4, and in no
  repset. The replicated `probation` table is unchanged and never holds a peer entry. It
  adds local tables only, so it sets no floor.
- **Version 30, a slot's claim records the site that made it**
  ([phoenix-provenance.md](phoenix-provenance.md) §5). `slots.claimed_site`, class 2 with
  the claim: a write that gives the slot a holder (as version 12 counts a claim) sets it to
  `portal_site()`, a write that empties `assigned_to` empties it, and nothing else changes
  it. On this site's own writes the trigger `slots_claimed_site` stamps it and refuses
  (`GP001`) a value naming another site or a change outside a claim or a free. At apply,
  `slots_apply` takes a free's empty value from any site, keeps any other change as this
  site has it unless it comes from the slot's owner, takes the owner's value only when it
  is empty or names the sender, and takes an empty
  pool row only with it empty. Slots claimed before version 30 keep `''`. It adds a column
  a row carries, so the floor is 30.
- **Version 31, a re-enrolment intent is spent once, at its owner site**
  ([phoenix-reenrolment-intents.md](phoenix-reenrolment-intents.md)). §3.2: one local table,
  `portal_intent_redeemed`, keyed by the intent's nonce and written by `RedeemIntent` in the
  transaction that checks the slot's generation, and in no repset. It adds a local table only,
  so it sets no floor.

### 5.3 The tables versions 2 to 4 added: their classes

Built for `carriage_rules` and `carriage_opt_outs` (version 16), for `slot_leaves`
(version 19, `migrations/0019_slot_leaves_class1.sql`) and for `carriage_local_rules`
(version 20, below) and `carriage_pods` (version 23); `carriage_keyless` needs no schema
change and is in `ReplicatedTables`. Not measured on a goatnet.
Versions 2 to 4 added a record of every leaf issued for a slot and the five carriage tables
(ADR 1251), made for one site. The inventory classes each of their 18 write paths
([island-mode-write-inventory.md](island-mode-write-inventory.md) §3.3, P43 to P60).
Every table of the registry is in `ReplicatedTables` or `LocalTables`
(`TestEveryRegistryTableIsReplicatedOrLocal`); the partition harness's scenarios named in the
inventory cover each (`slot_leaves`: `portal-c1-leaf-quarantine-after-range-move`).

| Table | Class | Schema and code, designed |
|---|---|---|
| `slot_leaves` | 1; `superseded_at` 2 | Built (version 19). Text id made at the writing site (a random uuid). Before version 19 the peering list already carried the table, so a peered goatnet holds the same rows at every site; an existing row's id is made from its content (`l:` and the md5 of slot, generation, serial, `not_after` and `issued_at`), so every site migrating on its own gives a leaf the same id. Rows with that content are one leaf recorded twice (two sites each recorded or backfilled it under their own numbers, where replication then kept one copy by overwrite or both); the migration makes them one row, carrying the earliest supersede and whatever identity, late flag and custodian either copy set. A trigger enabled `ALWAYS` (`slot_leaves_guard`) refuses `DELETE` and every `UPDATE` except `superseded_at`, once, from `NULL`; a late linkage's `issued_for_identity`, once, from empty, with `late_attributed` (`StampSlotIdentity`); and `issued_for_custodian`, which only the hub's start fill writes (versions 7 and 10: a handle becomes its anchor), so only where `portal_at_hub()` holds or in Spock's apply. The table replicates, so a site that later holds a slot's range sees every leaf still valid for it, and `slotReusableSQL` keeps that slot out of the free pool there too. |
| `carriage_pods` | 2; three columns L | The owner is the site that owns the pod's slot (`portal_slot_owner`). Registration and the generation number are written only there (`GP001` elsewhere). A pod refuses a generation lower than one it holds ([pod-carriage-and-provenance.md](pod-carriage-and-provenance.md) §7.1), so numbers issued at two sites would let the site with the lower count fail to deliver a removal. At another site, `GET …/generation` serves the stored number when the content it renders has the stored hash, and otherwise answers 409 `not_owner_site`; the pod keeps its last generation and its local authority (§4 of that design). `last_pulled_at`, `last_pulled_generation` and `last_ledger_at` move to a per-site table, so pod health is what this site saw. Built in version 23 (§5.2): the owner-only trigger, the owner read from the slot each time, and `carriage_pod_visits`. |
| `carriage_rules` | 1, 2, 3, 4, 5 | Built (version 16). A new rule keeps its random `cr_` id (class 1). `owner_site` is the site that made the rule; an accept or an extend is written only there (class 2; an empty value is the hub's). A revoke is a `goat_revocations` row of kind `portal.carriage_rule`, and the effective state is read from a view, as `grants_effective` (class 3). One live org rule per org per site stays a partial unique index, and `value_collisions` lists an org with more than one (class 4). A rule past its end date reads as archived at every site, and its row is archived only at the owner, with `updated_at` = the end date, so another site's archive of an older copy cannot undo the owner's earlier extend; the archive of a revoked rule writes its first revocation's time at any site, so two sites write the same row (class 5). A rule is never deleted. |
| `carriage_opt_outs` | 2 | Built (version 16). The owner is the site that owns the source slot. Opting back in sets a column instead of deleting the row, so an opt-out and an opt-in made at two sites resolve on one row. |
| `carriage_keyless` | 1 | No change: the key is a slot claimed from this site's range, and the row is never updated. |
| `carriage_local_rules` | 1; decisions 2 | Built, version 20 (`migrations/0020_carriage_local_rule_decisions.sql`). The id is derived from `(pod_slot, seq)` (`portal_local_rule_id`), so a ledger line sent to two sites is one row; a different line at one `seq` is a collision that `value_collisions` shows. An existing row keeps its random id. The decision (ratify or lapse) is an insert-only `carriage_local_rule_decisions` row unique on the line, as `data_access_decisions`, written at the site that owns the pod's slot (`portal_decide_local_rule`; `GP001` elsewhere, answered 409 `not_owner_site` before the ratify acts). A trigger refuses a decision row written anywhere else, whatever path writes it; it does not fire in Spock's apply, so the owner's decision reaches every site. A lapse the portal records on receipt is a decision only at the owner site; elsewhere the line stays pending with the reason in `arrival_note`, shown as the line's note until the owner decides, so two sites cut off cannot both decide one line. A line's state is read from `carriage_local_rules_effective`. Both tables are in `ReplicatedTables`. |

Each class has its partition-harness case in inventory §10. `ops/ci/check-admin-repset-tables.py`
holds `spock_mesh_portal_registry_tables` to `ReplicatedTables` and `LocalTables`.

---

### 5.4 Who applies the registry's migrations

Built ([ADR 1288](../adr/1288-the-installer-not-the-portal-moves-the-portal-registry-schema.md), Proposed); not measured on a goatnet.

- **The switch.** The store role takes this path only when `portal_store_install_sql` is
  true. Its default is false while the pinned portal image (`ops/pins/fleet-pins.yaml`,
  `portal_image`) predates `install-sql`: the database then belongs to the portal's login
  and that image migrates it at start, as before this section. The change that pins an
  image built with `install-sql` sets the default to true in the same commit;
  `ops/ci/check-portal-install-sql-pin.py` records for each pinned digest whether its
  image has `install-sql` and fails when the default and the pin disagree. A goatnet that
  runs a newer portal with the switch off is refused by that portal at start
  (`X-PORTAL-001`).

- **Owner and login.** The registry database, its `public` schema and every object a
  migration makes belong to `portal_db_owner` (default `portal_registry_owner`), a role
  that cannot log in and has no members. `portal_db_user`, the portal's login, holds
  `CONNECT` and `TEMPORARY`, `USAGE` on `public`, row access to the tables (`SELECT` only on
  `schema_migrations`), the sequences and the functions that are not trigger functions,
  and no `CREATE` anywhere. Every registry function ends its `search_path` in `pg_temp`
  (version 18), so it reads the registry's own tables whatever temporary table a session
  has, and none runs with its owner's rights; the install's check refuses either.
- **The installer applies them.** `goat-zenoh-portal install-sql --owner <role> --login
  <login>` prints the build's install script (no database, no secret). The
  `goat-zenoh-portal-store` role runs it on every Postgres deploy (`tasks/schema-install.yml`)
  through `docker exec ... psql` over the database container's local socket, then
  records the hub (version 11 above). A new registry database is made from `template0`.
  Before any schema version is installed, `CREATE` on `public` is taken from `PUBLIC`
  and every other session in the database that holds a transaction id is ended (every
  other session when `CREATE` was open), and the deploy
  fails with `GB-538` when the database has a prepared transaction, a role other than the
  owner role may still create there, `public` belongs to another role, or it holds anything (no schema yet) or an object the
  owner role does not own. The portal role includes the store role before it
  renders or starts the portal; `ops/ci/check-portal-store-before-portal.py` holds every
  play to that order.
- **The portal applies none.** `registry.Open` refuses a database older than the build
  with `X-PORTAL-001`, naming both versions and the store role.
- **A database the login owns** (every registry made before this) is copied into a new
  one, not handed over (`files/registry-schema.sh`): `<db>_next`, owned by the owner
  role, made from `template0` and taking no connection until the move, gets the build's
  schema. Every session of the script and of the hub record runs as the bootstrap role
  whatever role a setting names (`role` none). The old database's catalog is compared with it, and a
  database or role setting on the old database, a relation, index or constraint the
  schema does not have, or a column whose name, position, type or collation differs
  fails the deploy before anything stops. The portal is then stopped, the old database
  is closed to the login (its owner and connection limit recorded on it once), its
  schema version is read with `COPY` and must equal the build's, the rows are copied
  with `pg_dump --data-only` and loaded in one transaction with the new database's
  trigger states, row counts from the dump are compared with the new
  database's per table, and the databases are renamed in one transaction: the old one is
  kept as `<db>_before_installer_<UTC time>` with connections off until
  `portal_registry_remove_kept` names it, and the new one takes connections. A failure after the stop gives the old
  database back to the owner and connection limit it had before the move and leaves no
  `<db>_next`, even when an earlier attempt stopped part way; a failure after the rename
  committed says the registry moved. The role's test
  (`tests/schema/run.sh`) runs each case against a throwaway `postgres:16`.

## 6. The partition harness

**Plain:** a CI job that cuts two Spock nodes apart, runs every write path on both
sides, reconnects, and fails if anything diverged, was dropped silently, or was issued
twice.

- Two `pgedge-postgres` containers from the pinned image (`ops/postgres/spock/Dockerfile`),
  Spock subscriptions both ways; portal, console, NetBird management, Kratos, Hydra and an
  onboard-runner on each. NetBird is written by the onboard-runner through
  `goat admin onboard --native`, not by the console.
  Base: `ops/postgres/spock/tests/partition-revoke/run.sh` and its CI job `partition-revoke`
  (PR #1538), which already proves class 3 for NetBird and Kratos with `GUARD=0`/`GUARD=1`.
- Partition by disabling both subscriptions; heal by enabling.
- Status of the admin stores in the harness (`admin-stores.sh`). Built: the portal
  registry at each site, at the schema the portal runs on (the registry's own `Open`
  applies every migration), and the id console at each site on its own two databases,
  with an onboard-runner per site. The runner's mint is a stand-in that records each
  request; the harness then makes the mint's NetBird setup key and Kratos identity at
  that site. The three databases replicate over repsets `portal_registry` and
  `id_console`, holding the tables each store declares in Go (the layout while
  `admin_stores_shared_database` is false; the harness moves to `goat_admin` with ADR 1296
  rollout step 5); no role declares them yet; the portal's are `registry.ReplicatedTables` (§5.1). Built, passed on a local
  run: `portal-c1-topic-create-both-sides` keeps one row under one id at both sites, from
  the schema version 5 derived ids, and is no longer listed in
  `scenarios/expected-failing.tsv`. `console-c2-claim-both-runners`
  passes: each console and runner is given its site and the hub, so the shared proposal
  is owned by the site that admitted it and only that site's runner claims it. Without
  the owner-filtered claim it failed, with both runners claiming and minting the one
  proposal, leaving two setup keys and two identities.
- Status of NetBird clients in the harness (`netbird-client.sh`, gate row I2). Built: a
  scenario that calls its functions gets NetBird management at the pinned image
  (`netbird-mgmt` in `ops/pins/fleet-pins.yaml`) on a site's own database, started with
  migrations skipped as a deployed site starts it, and peers that enrol there with a setup
  key. A peer is NetBird's own management client at the commit `ops/netbird/Dockerfile`
  builds management from (`netbird-client/main.go`): it registers, holds the Sync stream
  and keeps the network map as the client's engine does, ignoring one whose serial is
  below the serial it holds. A scenario reads each peer's held serial and remote peer
  count (`nbc_serial`, `nbc_peers`); no TUN device or privilege is needed. Other
  scenarios start none of it. `selftest/netbird-client.sh` checks it: a peer enrolled at A
  accepts the map A's management pushes when a second peer enrols there across the cut.
- One scenario per class per store, plus the cross-store cases: the same email onboarded
  at both sites; a revoke at A while B reissues the key; a slot claimed at both sites;
  the same org slug registered at both sites.
- Pass: drift-watch reports equal on every table; every exception is in the queue with
  a resolution; no slot id or setup key appears for two subjects.
- Runs on every PR touching a store package, `ops/postgres/spock/`, or a write handler.
- Nightly under injected faults ([ADR 1322](../adr/1322-the-partition-harness-runs-every-night-under-injected-faults-and-reports.md),
  `.github/workflows/chaos-nightly.yml`). Built: `run.sh` takes `HARNESS_FAULT`, in cut mode
  only, from `ops/postgres/spock/tests/lib/faults.sh`: `loss` (10% packet loss and 50 ms
  ± 20 ms delay between the two site databases, both directions, for the whole scenario;
  `tc netem` in each site container's network namespace, filtered to the other site's
  address), `skew` (site B's database 120 s behind, libfaketime from EPEL 9 in an image
  built from the harness image; checked within 5 s at start-up) and `kill` (site B's
  database container killed with SIGKILL and started again after the island writes,
  before the heal). Every scenario records its convergence time, heal to both sites'
  slots confirmed (`HARNESS_CONVERGE`); with `HARNESS_CONVERGE_BOUND` set, a scenario over
  it fails. The nightly workflow runs `none`, `loss`, `skew` and `kill`, three shards
  each, with a 120 s bound, writes each job's table to its summary and uploads it.
  A job fails when a scenario fails with any failure that
  `partition-harness/chaos-known.tsv` does not list for its fault (every failure of the
  scenario is read, from `run.sh`'s `HARNESS_FAILS`), or when a scenario it was to run has
  no result; `chaos-summary.sh` decides, and `test-chaos-summary.sh` tests the verdict. The
  list holds the 33 `skew` scenarios whose only failure is the clock-ordered
  resolution rows: the 32 below, and `console-c3-invite-revoke-vs-consume`. Report-only: no required check, not in `ci-result`. `lib/test-faults.sh` checks that
  each fault takes effect and that the sites still replicate under it. Measured, first
  run (Actions run 48499353650, 126 scenarios per class, 12 jobs, 409 runner-minutes):
  `none` and `loss` pass all 126; mean convergence 2.9 s under `none` (max 5 s) and
  6.9 s under `loss` (max 14 s). `kill` passes 125: in `netbird-x15-enrol-both-sides-serial`
  NetBird management at site A did not come up (unconfirmed whether the kill caused it).
  `skew` fails 36: in 32 the `spock.exception_log` / `spock.resolutions` rows are those of
  the other site winning, since last-update-wins reads the skewed commit times; in
  `console-c3-invite-revoke-vs-consume` the table's `status` column stays `submitted` at
  both sites: it is last-update-wins, and A's consume is the later commit under the skew.
  The invite is revoked for every reader: the console reads invites through
  `onboard_invites_effective`, which takes the revocation from the ledger with no
  timestamp compared, and the token is refused at both sites after the heal. The scenario
  now asserts that view (#3256); its only failure under `skew` is the clock-ordered
  resolution row. Nothing corrects the column itself; doing so is a change of its own. In `netbird-x6-role-demote-at-a-login-at-b` B's login is not
  kept; `portal-c1-schema-same-version-both-sides` keeps A's bytes; and
  `kratos-c3-deactivate-at-a-edit-at-b` leaves `kratos.identities` different between the
  sites. No class issued anything to two subjects. Built: the partition-revoke suite
  under the same faults (ADR 1322 decision 5, step 2). `partition-revoke/run.sh` takes
  `REVOKE_FAULT` (`none`, `loss`, `skew`, `kill`, from `lib/faults.sh`): `loss` from the
  seed until after the heal, `skew` on site B's database from the start, `kill` of site B's
  database after every write and before the heal. The nightly job `revoke` runs it with the
  revocation guard installed under each class; the verdict is the suite's own, every
  revocation surviving on both sites, and a failure fails the job (no known-failure list). Measured, first run (Actions run 48552528542, on its pull request): all four classes pass with the guard on; site B's clock read 119 s behind under `skew`, and B's database came back after SIGKILL under `kill`; each job took about two minutes.
  Built: the planted defect the run must catch (step 3). `run.sh` takes `HARNESS_PLANT`;
  `skip-hub-check`, after the hub is named, makes `goat_is_hub_node` true for every node at
  both sites, so a site that is not the hub grants PLATFORM-ADMIN and the hub applies it.
  The nightly job `planted` runs `kratos-c2-platform-admin-grant-hub-only` (TM-state-5)
  under it and passes only when that scenario fails. Built: the asymmetric partition
  (step 1, `oneway`), a fifth class in `lib/faults.sh`: in place of the subscription cut,
  site A's connections to site B's database (TCP to port 5432) are dropped in A's network
  namespace with iptables, so A's writes keep reaching B during the cut while B's reach A
  only after the heal removes the drop. The harness and the partition-revoke suite take it,
  and the nightly runs it in both jobs; `lib/test-faults.sh` checks the drop takes effect
  one way and is removed. Designed, not built: long severance (`sever`, a cut held for
  hours) and per-release results in `docs/measurements/chaos-<release>/`.

---

## 7. Accepted risks

| Risk | Mitigation |
|---|---|
| The same person or org created at two sites while cut off | Class 4 queue; admin resolves with offboard or org merge |
| `postgres-a` becomes the single dependency for admin | Precondition: F-581 disk and WAL-archive guards, live prod standby (#1953) |
| Every schema change needs coordinating across sites | Additive migrations only; coordinated-upgrade pattern |
| Clock drift on a cut-off site | No class orders by timestamp: reinstatements name the revokes they cancel, `network_serial` converges on the highest value any site served (inventory X15), and a user's `last_login` on the latest any site saved (inventory N6); class 4 goes to a human |
| Spock fails its operational bar | `ha-multi-site.md` §17 fallback (streaming replication, one writer) |
| A site is cut off longer than its peers' slot cap (`max_slot_wal_keep_size`), so its slots are lost and it cannot catch up | The site rebuild ([`../operations/spock-site-rebuild.md`](../operations/spock-site-rebuild.md)): the rows only that site wrote are exported and accepted before its tables are copied again from the founder, then written back, so they reach the others. Built; measured on three lab containers (`ops/postgres/spock/tests/site-rebuild/run.sh`), not on a live goatnet |

---

## 8. Gates

Gates G2 to G4 are rows of the goatbuilder 1.0 gate, group I ([goatbuilder-v1-gate.md](goatbuilder-v1-gate.md)). Gate G4 is the gate's row I5, which one drill on the VM harness's two-site goatnet at the full preset closes; the drill on a standing two-site goatnet follows 1.0 (decided 7 Dec 2026, the gate document's "Fast follow after 1.0") and is planned in §8.1.

| Gate | Evidence |
|---|---|
| G0 preconditions | ADR 1193 / PR #1538 merged and rolled out; F-581 guards live on all goatnets; prod standby replicating (#1953); harness green on main |
| G1 step A | Round-trip rehearsal byte-equal on the dev goatnet; three goatnets on Postgres |
| G2 step B | Migration table at the §3 schema on three goatnets; SQLite gone from main |
| G3 per class | Harness scenarios for that class green; ADR 1084 D3 lifted for that class in group_vars. Computed per class, built: `ops/ci/island-g3-record.py` (§9.2, the gate) |
| G4 drills | Measured: the partition drill (`ops/e2e/partition-drill.py run`) passed on the VM harness's two-site goatnet at the full preset, classes 1, 2 and 4 open at both sites, in the cloud-horse job `drill-7` at `goatbuilder/v0.18.7` (gate row I5): the cut, a person admitted and a machine enrolled at each side, each absent at the other side while cut, the heal and the agreement. The drill's own writes use classes 1, 2 and 4: intake (inventory C1) and the runner's Kratos identity (K1) are class 4, approve, claim and result (C4, C7, C8) and the portal's enrolment (P9) class 2, the runner's setup key (N1) class 1; away from the hub the portal accepts a write route only when its classes are open (`ops/goat-zenoh-portal/internal/api/write_classes.go`). Its preflight (`partition-drill.py preflight`) stops the drill until each class the drill file names (`write_classes`) is open at every site and has passed G3. Designed, after 1.0: the drill on a standing two-site goatnet, the development goatnet first (§8.1) |

### 8.1 The drill on a standing goatnet

**Plain:** the drill that closed gate G4 ran on a two-site goatnet the VM harness built for it. The same drill on a standing two-site goatnet follows goatbuilder 1.0, on the development goatnet first. Every step that touches that goatnet is live and is run from the operator's laptop; the goatnet's own values (hosts, addresses, token files, the drill file) live in its private configuration repository, not in this document. Status: designed, not run.

**What the goatnet needs first.** In this order, S1 to S8; each row names what does it. S9 is a follow-up the drill does not wait for.

| # | Needed | Status | Done by |
|---|---|---|---|
| S1 | The three admin stores in `goat_admin` at each drill site ([ADR 1296](../adr/1296-admin-stores-share-one-database-one-schema-each.md) rollout step 4), after that goatnet's merge and rollback drill. A store in its own database is never replicated: the store roles refuse it (GB-538) | built: `ops/postgres/admin-stores-merge/drive.sh` and its `RUNBOOK.md`; not run on a standing goatnet | the operator, per `RUNBOOK.md` |
| S2 | `goat_admin` in the goatnet's Spock replication between the two drill sites (§9.1 P3; ADR 1296 rollout step 5) | built in `spock-mesh-peering` (`spock_mesh_databases`, schema floors per store) | the operator, `spock-mesh-peering` at each site |
| S3 | The goatcore commit the laptop runs from has a G3 record (`ops/ansible/files/island-write-class-g3.json`) that passes classes 1, 2 and 4 | built; preflight checks it | CI on main |
| S4 | `assert-admin-write-host.yml` compares `island_write_classes` and site names only among the hosts that name the same `goatnet_hub_site` as the host it runs for, and the hub among the hosts of the play and every host of the inventory that carries a class, so a host that opens classes and names a hub of its own is refused. A goatnet that declares `goatnet_name` is grouped by that name instead (S9). The inventory goatbuilder loads (`inventory/mgmt-hosts.ini`) holds every goatnet's hosts, so a comparison over the whole inventory would refuse every guarded play of every goatnet once one goatnet set its classes | built, tested on an inventory of three goatnets (`ops/ansible/tests/admin-write-guard/test_admin_write_guard.py`) | goatcore |
| S5 | `partition-drill.py run` and `teardown` without the synthetic administrator: given none of the six seed arguments, teardown runs no tool and records `not needed`; some but not all of them is a usage error before any host is touched. The drill's steps use each site's portal operator key and never the administrator, whose tool (`ops/e2e/vm/seed-platform-admin.py`) runs only on a goatnet the VM harness built (GB-556) | built, tested against stand-in sites (`tests/test_partition_drill.py`) | goatcore |
| S6 | In the goatnet's group_vars: `island_write_classes: [1, 2, 4]` at every host that names the goatnet's hub, a Spock member the drill leaves out included (setting it in the repository changes nothing on that member until a deploy reaches it); `goatnet_site` on each site's admin writer (§9.1 P5); `goatnet_slot_ranges`, each site's range of machine slots | `goatnet_hub_site` set; the rest not set | a change to the private repository |
| S7 | The portal, the id console and the onboard-runner at each drill site, the hub first | built (`goatbuilder deploy`; at a joining site, gate row I3) | the operator |
| S8 | The custodian's machine grant at the hub (`POST /api/machines/grant`, inventory P12) | built | the operator |
| S9 | A goatnet identity on every host: `goatnet_name`, declared once in the goatnet's group_vars beside `goatnet_hub_site` (`ops/ansible/group_vars/_examples/goatnet-hub.example.yml`). The guard compares the lists, the site names and the hub among the hosts that carry the same name, so a host of the goatnet that names a different hub is refused whether or not it carries a class, and two named goatnets of one inventory may both open classes. A hub named by hosts of two goatnets (two names, or a name and none) is refused once a class is open there. Hosts with no name keep the S4 rule: a host that carries no class and names a different hub is a goatnet of its own, and two unnamed goatnets cannot both open classes (`test_two_goatnets_that_both_open_classes_in_one_inventory_are_refused`). `host-net-publish` reports under `goatnet_name` unless `host_net_goatnet` is set | built, tested on an inventory of two named goatnets (`ops/ansible/tests/admin-write-guard/test_admin_write_guard.py`) | goatcore; the name in each goatnet's group_vars is a change to the private repository |

**A Spock member the drill leaves out.** A goatnet can have a third member that must stay untouched. The drill leaves it alone: the cut adds rules only on the core hosts of the two sites the drill file names; with `forward_origins` empty (§9.1 P2) the third member relays nothing between them while they are cut; and the agreement step reads only the two named sites. The third member's slots at the two sites keep WAL while it is away, and the drill's writes add to that WAL; the slot cap (`max_slot_wal_keep_size`) bounds it.

**The run.** From a goatcore checkout at the commit of S3, on the laptop, once S1 to S8 hold. `<private>` is the private repository's checkout, `<a>` the hub site's group, `<dir>` a directory of mode 0700 for the record and the token files. The drill file (`<dir>/drill.yml`) is written as `partition-drill.py`'s docstring describes; each site's `console_token_file` and `portal_token_file` hold that site's portal operator key (the console resolves a bearer through its portal's `/api/whoami`). One command per line:

```
python3 ops/e2e/partition-drill.py preflight --vars <private>/ops/ansible/group_vars/<a>_hosts/vars.yml --drill <dir>/drill.yml --record <dir>/record
python3 ops/e2e/partition-drill.py run --vars <private>/ops/ansible/group_vars/<a>_hosts/vars.yml --drill <dir>/drill.yml --record <dir>/record
```

Preflight exits 0 when the classes are open and have passed G3, 3 when they are not, and 2 when the drill file is not usable, touching no host in each case. `run` exits 0 when every step passed. `<dir>/record/drill.json` is the record: each step's result, the step that stopped the drill, and the two people and two machines the drill leaves on the goatnet (`left_on_goatnet`). The record goes to the goatnet's private records, and the gate document's "Fast follow after 1.0" row cites it.

## 9. Turning on a write class (program step 6)

**Plain:** a class is opened one goatnet at a time and one site at a time, by
configuration only, after its harness scenarios pass. Closing it again is the same
setting removed. Built: P5 (§9.1) and the switch (§9.2). The rest of this section is
designed, not built.

### 9.1 What every class needs first

These are preconditions for opening any class. Each one is safe on its own, because the
admin surfaces stay single-homed (ADR 1084 §D3) until 9.2's switch names a class.

| # | Precondition | Where it is set | Checked by | Rollback |
|---|---|---|---|---|
| P1 | Gate G0: the ADR 1193 revocation guard and the `postgres-spock` image with the apply settings (`discard`, `save_resolutions = on`) on every replicating node | goatnet group_vars, rolled per site with the operator present | `00-verify-config.sql` at start; the harness's own check of the two settings | the previous image pin; the guard stays (it only refuses) |
| P2 | Every site subscribes to every other site. With `forward_origins` empty, a write made at one non-hub site reaches the hub and not a third site | `spock-mesh-peering` per database, goatnet group_vars | `spock.sub_show_status()` `replicating` for every pair | drop the added subscriptions |
| P3 | The portal and console databases (`portal_registry`, `id_console_onboard`, `id_console_orgs`; with `admin_stores_shared_database` true, their schemas in `goat_admin`, ADR 1296) in their own repsets, holding each store's declared tables (`Tables`; for the portal, `ReplicatedTables`; for the onboarding store, also its `ReplicatedTables`) less the §3.2 local tables (the portal's `LocalTables`). The lists are written (`spock_mesh_portal_registry_tables`, `spock_mesh_id_console_onboard_tables`, `spock_mesh_id_console_orgs_tables` in the `spock-mesh-peering` defaults, held to the Go source by `ops/ci/check-admin-repset-tables.py`); no goatnet uses them yet. With the flag true the three are one entry, `spock_mesh_goat_admin_database`: database `goat_admin`, the registry in set `portal_registry` and the console's two stores in set `id_console`, each table named with its store's schema; the role installs the spock extension in the database at this site and each peer and adds each table by its schema-qualified name (`tasks/per-database.yml`, an entry's `repsets` list); built, and `tests/run-test.sh` replicates a row of each schema between two nodes. The store roles still refuse their schema in a database with spock (GB-538). The harness (§6, `admin-stores.sh`) replicates every declared table, the local ones included. The role refuses to wire a database while a store's schema (`schema_migrations`) in it is below the store's floor at this site or any peer, or cannot be read there (`spock_mesh_schema_floor`, keyed by store and read where the store role puts it under either value of the flag; `tasks/schema-floor.yml`); built. The portal registry's floor is version 30 (§5.1 to §5.3; version 30 is a slot's claiming site, [phoenix-provenance.md](phoenix-provenance.md) §5), the onboarding store's version 10 (§3.2) and the org store's version 5 (§3.1, rules X3 and X12): a store gets one with the first migration an older copy could not apply beside it | `spock-mesh-peering` databases list, goatnet group_vars | drift-watch over every table of the three databases (§4), equal at every pair | remove the databases from the list; each site keeps its rows |
| P4 | Drift-watch reads `spock.resolutions` as well as rows. A row that last-write-wins replaced on heal compares equal afterwards, so a rows-only compare passes over a lost write (registered as `portal-c1-same-topic-both-sides-loss-reported`) | `spock-drift-watch` role | a harness scenario that loses a row on heal and must fail drift-watch | the previous role version |
| P5 | Each site's name and the goatnet's hub: the per-host Spock node name (`site_<x>`) and `goatnet_hub_site` (ADR 1205 D1), passed by the portal, console and runner roles as `GOAT_SITE` and `GOAT_HUB_SITE`. A surface given one without the other refuses to start, and a host that declares its site with no hub fails the deploy. Built in the three binaries and roles; no goatnet sets it yet | site: `goatnet_site` in host vars; hub: `goatnet_hub_site` in goatnet group_vars | each surface logs its site and the hub at start | remove `goatnet_site`; the surfaces then run single-site |

The order of P1 to P5 across sites is hub first, then each other site. P3 must precede
every class; replication with one writer is the state ADR 1084 §D3 already allows.

For P3 the store roles take a spock database only where it replicates
(`admin_stores_replicated`): the shared database `goat_admin`, with
`admin_stores_shared_database` true and `spock_mesh_databases` naming it, on a goatnet
born on `goat_admin`. There the registry's schema is installed and the console's two
schemas made with the spock extension present; anywhere else, and in a store's own
database whatever the list says, the roles refuse it (GB-538). Built;
`tests/shared-database/run.sh` of `goat-zenoh-portal-store` and `id-admin-console-store`
cover both.

### 9.2 The switch

One goatnet-level list, `island_write_classes` (default `[]`), in the goatnet's
group_vars, never in a site's: two sites that disagree about which classes are open would
each accept writes the other refuses to make. With it empty, every surface behaves as
today. With a class in it:

- `assert-admin-write-host.yml` lets the admin surfaces install at every site that
  declares a site name, instead of only on `admin_write_role`. The single-home guard stays
  in force while the list is empty. It compares the list among the hosts of one goatnet,
  those that name the same `goatnet_hub_site`, so an inventory that holds several
  goatnets can open classes at one of them.
- At a site that is not the hub, each surface refuses, with a stated reason, every write
  endpoint whose class (inventory §3 to §6) is not in the list. The hub accepts every
  write, as the single home does today.
- A site can be left out by not deploying the surfaces there; the hub can stop a site
  that misbehaves with `sever` (ADR 1205), which needs no change to the list.

Status: built in code; no goatnet sets the list.

- **The gate.** A class is listed only once its gate G3 has passed (§8).
  `ops/ci/island-g3-record.py` computes that for each class from the write inventory
  and the partition harness: every path of the class ([inventory](island-mode-write-inventory.md)
  §3 to §7; a §8 rule path under the classes this section gates it under, and any other
  rule path under every class) has a measured verdict in inventory §11, and no scenario of
  the class is in `pending.tsv` or `expected-failing.tsv` (a pending or failing scenario
  whose name gives no class holds every class). A verdict is measured when the path's one
  scenario is built and passes across a cut, the same scenario passes inside the
  replication delay and is on the `HARNESS_MODE: delay` step of
  `.github/workflows/partition-harness.yml` (a step holding only a name, the harness's
  own environment and exactly `run.sh` with scenario names, in a job and workflow with no
  defaults, needs, matrix, container, condition or env of their own, running the image the
  job builds with the workflow's delay, after only steps that prepare the harness, each
  exactly as the script lists it: an action at its commit with its inputs and condition,
  or a command; a name there counts only once a delay run is attested for it in
  `ops/ansible/files/island-write-class-g3-attestations.json`, which
  `.github/workflows/island-g3-record.yml` checks with two Actions API reads per
  attestation, the job and its run, which must agree: a push or dispatch of
  `.github/workflows/partition-harness.yml` in this repository on main, of a commit on
  main, at the job's own attempt, which concluded success, the delay job itself (no other
  job or workflow at that commit under its name) completed with its delay step successful, and the name on the
  delay step at that commit; the paths the workflow's own filter names, and the record script, must be
  the same at that commit as at the record's `measured_at` (the filter holds every path the harness reads while it runs, each
  directory whole, and every `.gitattributes`; no file or directory where it reads may be a
  symlink or gitlink, at the attested commit or at `measured_at`; every Python the harness job runs ignores the
  working directory (`-I`) or runs a script by its path; and the check runs on every pull
  request and every push to main); a bump of a
  pinned action makes the record refuse until the script's pin list is edited to match),
  and the path is safe at every site, or one
  site only with its refusal at a second site measured by a named scenario that passes.
  Every scenario a §11 cell names must exist and be neither pending nor failing. The
  result is committed as `ops/ansible/files/island-write-class-g3.json`: whether each
  class passed, and `measured_at`, the one commit on main the counted attestations ran at
  (`null` when none counts; `--write` refuses counted attestations of two commits).
  `island-g3-record.yml` checks the record is true of the files at `measured_at`: it
  computes the classes from the inventory, the scenario lists, the scenario files and the
  workflow as that commit holds them, with the current script, and requires `measured_at`
  to be on main. A later change to a path that decides a run therefore leaves the check
  green, and the pull request merges through the queue like any other; an edited `passed`
  or `measured_at` fails it. With `measured_at` null the classes are computed from the
  checkout. `--explain` lists what holds each class back. Built.

  The decision that the record covers the files being deployed is made at deploy time.
  Every reader opens a class the record passes only when the deciding paths in the
  working tree of the checkout it runs from (committed, staged and unstaged changes, and
  untracked files that are not ignored) are the same as at `measured_at`. The deciding
  paths are the union of the workflow's `pull_request` paths filter at `measured_at` and
  in the checkout, the workflow itself and the record script, so a filter shortened since
  opens nothing. A checkout with no git history, a `measured_at` the checkout's history
  does not hold, a missing or unreadable record and a `measured_at` of null open no class.
  The refusal is GB-475 and names why, with the first 10 changed files. The readers are
  `ops/ansible/files/island-write-class-g3-unchanged.sh` (run by the Ansible guards
  below, the three surface env templates and `ops/e2e/partition-drill.py`) and
  `goatbuilder join-node` (`crates/goatbuilder/src/joinnode/end_state.rs`,
  `g3_unchanged`). Built. To deploy with a class open, deploy from `measured_at`, or from
  a later commit whose deciding paths are unchanged; a record measured at a new commit
  takes one manual partition harness run on main and one pull request. An offline site
  bundle carries no git history: the design is that `goatbuilder bundle` writes the
  reader's answer, with `measured_at` and the bundle's source commit, into the bundle at
  build time, and a checkout with no `.git` accepts only that answer, and only when it
  names the record's `measured_at`. Designed, not built: the bundle carries no checkout
  files today (`docs/design/site-bundle.md`), so a checkout with no `.git` opens no class. A table the script cannot read, a path
  with two §11 rows, and a §11 class that differs from §3 to §7 are refused, never
  passed. `assert-admin-write-host.yml` refuses (GB-475) a class the record does not
  pass, or a missing record, whenever `island_write_classes` or a surface's own
  `<surface>_island_write_classes` holds it, or whose files the record does not cover,
  in every play that includes the guard; it
  reads the file, the classes and the reader's answer inside the task's condition so no
  variable stands in for them, and refuses a surface list set apart from `island_write_classes`. The id
  console, portal and onboard-runner roles start with the same G3 check
  (`ops/ansible/tasks/assert-island-write-class-g3.yml`, every tag), so a play that runs
  them without the guard, such as `site-refresh.yml`, refuses too, and their env
  templates never render a class the record does not pass, whatever tags a run skips.
  `goatbuilder join-node` refuses a listed class the same way before any phase. Built.

- **The list.** `island_write_classes` defaults to `[]` in `ops/ansible/group_vars/all.yml`.
  `tasks/assert-admin-write-host.yml` refuses a value that is not a list of 1 to 5, a
  list on a goatnet with no `goatnet_hub_site`, and a play whose hosts do not all carry
  the same list, which is what a list set in one site's or host's vars looks like at
  deploy time. This repository holds no goatnet's group_vars, so there is no static
  check of where the list is declared.
- **The guard.** With the list empty it is unchanged. With a class in it, a host that
  declares `goatnet_site` installs the surface whatever its `router_role`; a host
  without one follows the single-home rules, and the admin writer without one fails
  (`ops/ansible/tests/admin-write-guard/`).
- **The surfaces.** The three roles pass the list as `GOAT_ISLAND_WRITE_CLASSES`. A
  surface reads it only when it has a site, and refuses to start on a value it cannot
  read.
  - The id console classes every route that writes in one table
    (`internal/handlers/write_classes.go`), read from the C rows of the inventory, and
    a test fails when a mutating route has no entry. Away from the hub a write whose
    class is not open is answered 409 `write_class_closed`, naming the class, before
    its handler runs. A route that needs two classes needs both open. Org merge and
    unmerge are made only at the hub. A route that writes no replicated store is not
    gated. The jobs that write owned records on a timer (the draft sweep, the
    enrollment watcher, the stale-invite and stale-claim sweeps) run away from the hub
    only while class 2 is open.
  - The onboard-runner reads and states the list; it writes through the console.
  - The portal classes every route that writes in one table
    (`internal/api/write_classes.go`), read from the P rows of the inventory, and a test
    fails when a mutating route has no entry, or an entry names a route the portal does
    not register. Away from the hub a write is accepted only when every class its entry
    names is open; otherwise, and for a class 5 write (P13), the trashgoat specs (P33)
    and any route with no entry, it is answered 409 `write_class_closed`, naming the
    site and the class, before its handler runs. A route under both `/api/vendors` and
    `/api/orgs` has one entry. A route that writes no replicated store (the browser
    session, the peering workbench) is not gated. Built; no class is open on any goatnet, so away from the hub every portal write is still refused. Reads are not gated, by
    design, including the three reads that write: gating them would refuse the read
    itself at a site that is not the hub, and a class 5 read (P55) for good. What guards
    each: P48, the pod's generation, is numbered only at the pod's owner site, and
    refused by the registry elsewhere (built, schema version 23); P55, the rule archive,
    is written only at the rule's owner (built, schema version 16); P34, the bundle
    download counter, moves to `portal_local` (not built; inventory row P34), and until
    then the registry is in no replication set, so the counter lands only at this site.
    The three reads that write the registry at any site: a bundle download stamps its count and time on `vendors`
    (`RecordBundleDownload`); a carriage pull numbers the pod's generation and stamps
    its time on `carriage_pods` (`IssueCarriageGeneration`, `RecordCarriagePull`); and a
    list of carriage rules archives the rules past their end date
    (`ArchiveExpiredCarriageRules`). The registry is in no replication set, so each lands
    only in that site's registry. The counters are the download counters of §3.2, which
    move to the per-site `portal_local` before the registry joins a replication set
    (§9.1 P3); until then a row they touch would replicate whole and could replace another
    site's edit of that vendor or pod on heal. The generation number and the archive take
    the classes in §5.3.
- **Paths the inventory marks with a shape rather than a class**, and the class the
  console gates them under until their own rule is built: an installer's report on an
  ssh key (X9) as class 2; a key reissue request and a parent edge (X3) as class 4; a
  group change (X6) as classes 2 and 3; a session revoke (X11) as class 3; an admin
  recovery link (X13) is not gated, because it writes only this site's Kratos tables.

Order across sites, for each class: open it at one site next to the hub, soak, then the
next site; on a phone-sized site last. Order across classes: 1, 2, 3, 4, 5. A class opens
on a goatnet only after it is open and soaked on the dev goatnet, as gate G3 states (§8).

Soak, for every class: seven days with drift-watch equal at every pair, no
`spock.exception_log` or `spock.resolutions` row for that class's tables that its
scenarios do not account for, and every subscription `replicating`.

### 9.3 Per class

Measured on the harness (`ops/postgres/spock/tests/partition-harness`), the state each
class starts from. `scenarios/pending.tsv` lists no scenario, and every class passes G3
from main's partition-harness run 47869696945 (#2689):

| Class | Harness today | What blocks it |
|---|---|---|
| 1 New rows | NetBird setup keys and service users pass. The portal's derived ids are built (schema version 5, §5.1); `portal-c1-topic-create-both-sides` passes, one row under one id. The console's class 1 scenarios (`console-c1-*`) pass; both in run 47869696945 | nothing in the harness |
| 2 Owned records | Kratos owner-only edit and hub transfer pass, and the owner's re-assert after heal (island-mode-write-inventory.md §11) converges an owner's change that another site's later save crossed: the four `kratos-c2-*-at-b` scenarios pass across the cut and with `HARNESS_MODE=delay`. `console-c2-claim-both-runners` passes with the owner-filtered claim; without it, a runner at each site claims and mints the same proposal (two setup keys, two identities), as C7 predicts | the rest of §3.1 class 2 (the owner check on decisions and edits, `owner_site` on the other console records and the portal's, slot ranges, `ownership_takeovers`); the other class 2 scenarios |
| 3 Revocations | NetBird key revoke and peer delete, Kratos deactivate and delete pass with the ADR 1193 guard; a NetBird role demotion passes as a role cap, ledger kinds `netbird.user.role*`, re-granted only by an explicit reinstatement (inventory rule X6) | P1 rolled out; the portal and console ledgers (§3.1 class 3) |
| 4 Unique by value | Kratos same email at both sites passes, resolved by a hub directive | the `value_collisions` view and the console's resolution queue (§4) |
| 5 Global derived state | NetBird declared state, warrant membership and policy regeneration pass (`netbird-c5-policy-regenerate-no-duplicates`: the access-rule cutover's cut-off mode updates existing policy ids only, GB-295); Hydra client passes | the portal and console class 5 scenarios |

| Class | Turned on | Also set | Checked on the goatnet | Rollback |
|---|---|---|---|---|
| 1 | `1` in `island_write_classes` | none | a write of each class 1 kind at the new site appears at every other site; no exception rows for those tables | remove `1`; rows written stay, as they are new rows no other site claims |
| 2 | `2` | the site's name in every surface (P5), at the hub first, then the other sites. A row with no owner is the hub's, so only the hub claims it | a claim or edit at a site that does not own the record is refused; each runner claims only its site's work | remove `2`, then the hub takes over each record the closed site owns (an `ownership_takeovers` row per record, §3.1), so none is left with an owner that may not write |
| 3 | `3` | none | a revoke at the new site reaches every site's ledger and is in force there; ledger row counts equal at every pair | remove `3`; ledger rows stay, by design (ADR 1193): undoing a revoke is a reinstatement at the hub naming it. Rolling a site back to a guard without a staged ledger kind: run that kind's remove script at every site (`revocation-guard/netbird-role-caps-remove.sql`, `revocation-guard/netbird-subject-remove.sql`, `revocation-guard/netbird-hold-remove.sql`, `revocation-guard/netbird-rebuild-hold-remove.sql`, `revocation-guard/kratos-identity-group-remove.sql`, `revocation-guard/kratos-sessions-remove.sql`, `revocation-guard/kratos-rebuild-hold-remove.sql`), then install the older guard at each. A site whose guard is replaced without the script turns that kind (`netbird.user.role*`, `netbird.subject`, `netbird.hold`, `netbird.rebuild_hold`, `kratos.identity.group`, `kratos.sessions`, `kratos.identity.rebuild_hold`) off by itself: its older apply does not act on the kind, so it records no cap, subject, hold or removal there and offers the kind to no peer; until each peer's next reconcile, a row of that kind replicated from a peer is refused at that site |
| 4 | `4` | the resolution queue reachable at the hub | a value created at two sites appears once in the queue; alert on an unresolved entry older than 1 h (§4) | remove `4`; the hub resolves what is in the queue |
| 5 | `5` | the cut-off mode of each regeneration job | a regeneration at a cut-off site updates existing ids only; creates and deletes happen at the hub after heal | remove `5`; regeneration runs at the hub only, as today |

### 9.4 What this does not cover

- The outbound mail queue (program step 7) and per-site SPIRE (step 8). A class opened
  without them still needs mail and workload identity from the hub.
- Drills (gate G4) run once the classes their writes use are open at every site; a drill
  with every class open is a later step.

---

## Related

- [`island-mode-preminted-certificates.md`](island-mode-preminted-certificates.md) — a pre-minted certificate batch for a site that holds no signing key, such as a phone (designed, not built)
- [`island-mode-write-inventory.md`](island-mode-write-inventory.md) — every write path of the four stores with its class and harness scenario, and the corrections to this doc (program step 5)
- [`portal-console-multisite-readiness.md`](portal-console-multisite-readiness.md) — the 2026-09-06 review §2.1 replaces
- [`hub-spoke-admit-split.md`](hub-spoke-admit-split.md) §2 — the write taxonomy class 3 adopts
- [`replication-consistency-observability.md`](replication-consistency-observability.md) — conflict and resolution monitoring
- `ha-multi-site.md` §6 DDL, §17 fallback
- `zenoh-storage-taxonomy-sharding.md` — slot storage
