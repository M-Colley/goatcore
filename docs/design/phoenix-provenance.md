# Phoenix provenance: where an identity was created, which site holds a machine, when a person was last active

| Field | Value |
|---|---|
| Status | **Built in part.** §3, the site a mesh peer enrolled at, is built: `goat_peer_provenance` and its triggers in `ops/postgres/spock/network-serial/netbird.sql`, a `netbird_mgmt` member installed by `spock-mesh-peering`, the backfill in `ops/ansible/roles/spock-mesh-peering/tasks/peer-provenance-backfill.yml`, unit cases in `ops/postgres/spock/tests/network-serial/peer-provenance.sh` and the harness scenario `netbird-c1-peer-provenance-both-sides`. §2, a person's creating site, is built: `metadata_admin.created_site`, written by `goat_owner_stamp` and kept by `goat_owner_only` in `ops/postgres/spock/hub-authority/kratos.sql`, unit cases in `ops/postgres/spock/tests/hub-authority/unit.sh` and the harness scenario `kratos-c4-created-site-both-sides`, and read by `goatbuilder extract` (`ops/ansible/files/site-extract/kratos.sql`) as the person's `created_site`, a site id. §4, a person's last activity at each site, is built: the table in `ops/postgres/spock/identity-seen/kratos.sql`, its trigger and `goat_identity_seen_start()` in `ops/postgres/spock/hub-authority/kratos.sql`, an `ory_narrow` member installed by `ory-narrow-repset`, which turns the trigger on in `tasks/identity-seen.yml`, unit cases in `ops/postgres/spock/tests/hub-authority/identity-seen.sh`, the harness scenario `kratos-c2-identity-seen-both-sides`, and the extract's `last_active`. §5, the site that claimed a portal slot, is built: `slots.claimed_site` in `ops/goat-zenoh-portal/internal/registry/migrations/0030_slot_claimed_site.sql`, written by `allocateSlot`, with unit cases in `slot_claimed_site_test.go`, and read by `goatbuilder extract` as the slot's `created_site`. It designs the provenance records that [ADR 1237](../adr/1237-a-site-is-rebuilt-from-nothing-and-a-combed-extract-of-its-identities.md) lists under its consequences ("Identities need provenance"). ADR 1237 and [ADR 1319](../adr/1319-a-site-rebuild-is-hygiene-or-eviction-and-configuration-is-never-carried-in-the-extract.md), which amends it, are Accepted; ADR 1319's passkey ceremony record is designed, not built |
| Gate | Not a gate row. ADR 1237 is listed under "Fast follow after 1.0" in [`goatbuilder-v1-gate.md`](goatbuilder-v1-gate.md) |
| Companions | [`phoenix-architecture.md`](phoenix-architecture.md); [`island-mode-write-inventory.md`](island-mode-write-inventory.md) (the write classes every new write below must fit) |
| Audience | Whoever builds the records below, whoever designs `goatbuilder extract` and `goatbuilder import`, and the reviewer of the island-mode classes they use |

## 1. What is needed, and what main already records

**Plain.** ADR 1237 rebuilds a site from a short extract of its identities and checks each one again.
Several of those checks ask where an identity came from and when it was last used. Most of the answers
are already recorded at the hub. Three are not, and this document adds a record for each.

The facts the checks read (ADR 1237 D4 indicators), by kind:

| Fact | People | Machines: portal slot | Machines: mesh peer |
|---|---|---|---|
| Owner site | built: `metadata_admin.owner_site`, stamped at insert (`ops/postgres/spock/hub-authority/kratos.sql:403`) | built: the site whose `slot_ranges` row holds `slots.idx` | built: `goat_peer_provenance.created_site` (§3) |
| Site that created it | built: `metadata_admin.created_site` (§2) | built: `slots.claimed_site` (§5) | built: `goat_peer_provenance.created_site` (§3) |
| Sponsor | built: `onboard_proposals.sponsor` (`ops/goat-id-console/internal/onboardstore/schema.sql:23`) | built: `slots.enrolled_by` | built: `peers.user_id` |
| Last activity | **at the hub only**: §4 | n/a | built: `peers.peer_status_last_seen`, replicated |
| Certificate or key | built: passkey public keys in `identity_credentials` | built: `slot_leaves.serial` (`ops/goat-zenoh-portal/internal/registry/leaves.go:46`) | built: `peers.key` |

Process identities need none of these. On `main` every SPIFFE entry, OAuth client and NetBird service user
is declared in configuration (`spire_registration_entries`, the hub-only Hydra client writers, and
`ops/netbird/service-identities.yaml`), and a declared identity is rebuilt from its declaration, not
carried (ADR 1237 D1).

Every record below follows one rule: **the site that makes the change writes the record, in the same
transaction, and replication carries it to the hub.** A record never names a site other than the one
writing it, so no site can claim another's work.

## 2. A person's creating site

**Status: built** in the store (`ops/postgres/spock/hub-authority/kratos.sql`) and read by the extract,
which shows a person with none as unrecorded.

**Plain.** Each new identity records the site where it was created, and that value never changes. The
owner is recorded too, and the owner can move.

**Detail.**

- **Where:** `metadata_admin.created_site` on the Kratos identity, beside `owner_site`.
- **Writer, first insert only:** `goat_owner_stamp`, the `BEFORE INSERT` trigger on `public.identities`
  (`hub-authority/kratos.sql:403`), sets it to `goat_this_site()`, whatever the insert named, in the same
  statement that sets `owner_site`. The stamp is not `ENABLE ALWAYS`, so it fires only for an insert made in
  the default replication role, which is how Kratos creates an identity. Every re-insert of an existing
  identity runs with `session_replication_role = replica`: `goat_identity_reissue` sets it
  (`revocation-guard/kratos.sql:606`) before it deletes and re-inserts the row (`:619-620`), and both
  re-issue paths go through it, the owner's resave (`:596`) and the owner's re-assert after heal
  (`hub-authority/kratos.sql:1175`). A re-issue at a new owner therefore carries `created_site` in the
  copied row and the stamp does not run. Any later path that re-inserts an identity must run the same way;
  the build adds the tests below.
- **One-site goatnet:** `goat_owner_stamp` returns at once when `goat_local_node()` is NULL
  (`hub-authority/kratos.sql:406`), so no `created_site` is written where there is one site and no
  provenance question.
- **Kept:** `goat_owner_only`, the `BEFORE UPDATE` trigger (`hub-authority/kratos.sql:418`), puts the old
  value back on any update that changes or drops it, at every site, before its owner checks. An update
  that adds a `created_site` to an identity that has none loses it, since none is guessed. Today it already keeps `owner_site`
  when an update drops it, such as a Kratos `PUT` without `metadata_admin`; for `created_site` it keeps
  the value on every change, since no directive ever moves it.
- **Replication:** neither trigger is `ENABLE ALWAYS`, so neither fires when Spock applies a change from
  another site. The value is written once, at the creating site, and reaches every site unchanged with
  the `identities` row, which is already replicated.
- **Class:** part of the insert, which is class 4 today (unique by email, rows K1 and K9 of the write
  inventory). No new write path.
- **Tests in the build:** an identity re-issued at a site that is not its creator, after
  `goat_transfer_owner` moved it there, keeps `created_site` at every site; the same for a resave; and a
  create that names another site in `created_site` gets the creating site's.
- **Identities created before this change:** no value, and none is guessed. `owner_site` cannot stand
  in for it, because ownership may have moved through `goat_transfer_owner`, whose record
  (`goat_owner_txn`) stays at each site. The extract shows such an identity's `created_site` as
  unrecorded.

## 3. Which site created and holds a mesh peer

**Plain.** A mesh peer records the site where it enrolled. NetBird itself has no such column, so goat
keeps it in its own small table beside NetBird's, in the same database. Without it the hub cannot tell
which machines belong to which site.

**Detail.**

- **Where:** a new table in the `netbird` database:

  ```sql
  CREATE TABLE public.goat_peer_provenance (
      peer_id      text        PRIMARY KEY,   -- peers.id
      account_id   text        NOT NULL,
      created_site text        NOT NULL,      -- this site's Spock node name at enrolment
      created_at   timestamptz NOT NULL DEFAULT now()
  );
  ```

- **Writer:** an `AFTER INSERT` trigger on `public.peers`. NetBird inserts the row when a device logs in
  with a setup key (row N19 of the write inventory). The trigger inserts `(NEW.id, NEW.account_id,
  goat_local_site())` and does nothing where `goat_local_site()` is null (a goatnet of one site). It is
  a plain trigger, not `ENABLE ALWAYS`, so it fires only at the site where NetBird inserted the peer and
  not when Spock applies that insert elsewhere. It follows `goat_setup_key_used_record`, the trigger that already counts a site's enrolments from a key
  (`ops/postgres/spock/network-serial/netbird.sql:118`), and goes in the same file. `spock-mesh-peering`
  installs that file (`ops/ansible/roles/spock-mesh-peering/defaults/main.yml:426`). The file creates
  the trigger disabled, and only when it does not exist yet. `peer-provenance-backfill.yml` enables it
  once every peer's `netbird` database has the table, because the rows replicate and a site that applies
  a row for a table it lacks stops its subscription. A peer enrolled while it is off is placed by the
  backfill below.
- **Kept:** an `ENABLE ALWAYS` trigger refuses any `UPDATE` of the table, as
  `goat_hub_directives_immutable` does for the hub's ledger (`ops/postgres/spock/hub-authority/netbird.sql:44`).
  A deleted peer's row stays; the extract joins on `peers`, so it is never read.
- **Replication:** the table joins `spock_mesh_netbird_mgmt_tables`
  (`spock-mesh-peering/defaults/main.yml:215`). Its key is the peer's own id, which is unique, so two
  sites never write the same row.
- **Class:** 1, a new row with a site-unique id.
- **Owner site:** the creating site, always. Nothing moves a peer between sites; a machine that moves
  enrols again at its new site and gets a new peer row.
- **Peers enrolled before this change:** no row. Each site backfills its own peers once, from NetBird's
  activity store, which is not replicated and so holds only that site's events: every peer-added event
  whose peer still exists (`PeerAddedWithSetupKey` or `PeerAddedByUser`, the peer's id as the event's target) gets a row with that site's name. A peer the backfill cannot place has no row.
  The backfill, like the trigger, writes only once every peer's `netbird` database has the table; until
  then the next run of `spock-mesh-peering` at that site writes it. A site with no `netbird_events` database places no peer. A site whose `netbird_events` database has no `events` table yet (NetBird makes it when its activity store first opens, so a joining node in its first pass with Spock has none) places no peer on that run and says so; the next run after NetBird has started backfills (built, unit cases in `peer-provenance.sh` and `tests/test_spock_mesh_peer_provenance_events_table.py`).
- **Read by `goatbuilder extract`:** a site's peers are the live `peers` rows whose `goat_peer_provenance`
  row names the site's Spock node (`ops/ansible/files/site-extract/netbird.sql`). The extract fails closed:
  while any live peer has no row, or a row naming a node no longer in `spock.node` (a removed site), it refuses (GB-651) and writes nothing, naming each such peer by id and
  name and the fix, which is to re-enrol the device at its site (the new peer gets a row) or delete the
  peer. No peer is left out of every extract unnoticed. Built.
- **A goatnet of one site:** with no Spock node there is no site to record, so no row is written. The
  hub's extract carries every peer as the hub's, created at the hub, and an extract of any other site is
  refused (GB-651). Built.

## 4. A person's last activity at each site

**Plain.** ADR 1089 counts a person as dormant from their last login. Kratos sessions stay at the site
where the person logged in, so the hub sees only logins at the hub. Each site records, once a day at
most, the date of each person's latest login there, and that small row is replicated.

**Status.** Built, as below, with two differences from the first design. The trigger is created disabled, and `ory-narrow-repset` turns it on with `goat_identity_seen_start()` (which also seeds the rows, in the same transaction) once every peer's `kratos` database has the table and subscribes to this site, and this site holds no more Spock slots in `kratos` than the peers it checked, so a run narrowed to fewer peers (a join's founder pass, a peer that did not answer) does not start it while an unchecked site subscribes here: a site that applies a replicated row for a table it lacks stops its subscription, as for `goat_peer_provenance` (§3). And the extract reads no `sessions` (phoenix-site-extract.md §3): on a goatnet of one site, which has no Spock and no table, `last_active` is unrecorded.

**Detail.**

- **Where:** a new table in the `kratos` database (`ops/postgres/spock/identity-seen/kratos.sql`):

  ```sql
  CREATE TABLE public.goat_identity_seen (
      identity_id uuid NOT NULL,
      site        text NOT NULL,   -- goat_this_site() of the writing site
      seen_on     date NOT NULL,
      PRIMARY KEY (identity_id, site)
  );
  ```

- **Writer:** an `AFTER INSERT` trigger on `public.sessions` upserts `(NEW.identity_id, goat_this_site(),
  NEW.issued_at::date)`, and updates only when the new date is later. It is a plain trigger, not
  `ENABLE ALWAYS`, so it fires only at the site where the person logged in. It returns without writing when
  `goat_local_node()` is NULL, as `goat_owner_stamp` does: on a one-site goatnet `goat_this_site()` is NULL
  (`hub-authority/kratos.sql:348`), and a NULL `site` would fail the insert and with it the login. There
  the reader takes the site's own `sessions`, which hold every login. The build's test logs in on a
  goatnet of one site and of two. A person who logs in many times a
  day causes one replicated write per day per site. `public.sessions` already carries a goat trigger,
  `goat_capture_sessions` (`ops/postgres/spock/revocation-guard/kratos.sql:527`). The new trigger goes in
  `hub-authority/kratos.sql`, which `ory-narrow-repset` installs.
- **Replication:** the table joins `ory_spock_inclusion_tables` for `kratos`
  (`ops/ansible/roles/ory-narrow-repset/defaults/main.yml:79`). `sessions` stays out of every replication
  set.
- **Class:** 2. Each row has one writer, the site it names, so two sites never change the same row.
- **Kept:** a deleted identity's rows stay at every site; the extract joins on `identities`, so they are never read. Removing them when an identity is deleted is not built ([#3708](https://github.com/USAREUR-AF/goatcore/issues/3708)).
- **Reading it:** a person's last activity is the latest `seen_on` over all sites. ADR 1089's dormancy
  signal is `max(NetBird peer last_seen, Kratos last session)` with a threshold in days (default 14), so
  a date is precise enough.
- **Before this change:** each site seeds its rows once from its own `sessions` (the latest `issued_at`
  per identity), so the record starts with the sessions each site still holds.

## 5. A portal slot's claiming site

**Plain.** A slot is owned by the site whose range holds it, and only that site can claim it. The ranges
come from configuration and can be cut again, so the owner today may not be the site that made the
claim. The claim records its site.

**Detail.** Built (schema version 30).

- **Where:** `slots.claimed_site TEXT COLLATE "C" NOT NULL DEFAULT ''`, in
  `ops/goat-zenoh-portal/internal/registry/migrations/0030_slot_claimed_site.sql`.
- **Writer:** the claim's `UPDATE slots SET assigned_to = …` in `allocateSlot`
  (`ops/goat-zenoh-portal/internal/registry/slots.go`) sets it to `portal_site()`, the portal's own site.
  The two frees, `RevokeSlot` and `RevokeAssignedSlotListing`, empty it with `assigned_to`. A reissue
  keeps the assignment, and so the site that claimed it. The trigger `slots_claimed_site` stamps the same
  values on any other write of this site that claims or frees a slot, and refuses a value naming another
  site or a change outside a claim or a free.
- **Replication:** `slots` is already in `spock_mesh_portal_registry_tables`. A row that carries the column
  cannot be applied at a site whose table lacks it, so the portal registry's floor in `spock_mesh_schema_floor` is 30.
- **Class:** part of the claim, which is class 2 (a claim updates a row its range owner holds). No new write
  path. At apply, `slots_apply` takes a free's empty value from any site, as version 12 lets any site free
  a slot; any other value only from the slot's owner, and only empty or naming the sender.
- **A portal with no site name** (a one-site goatnet) records `''`, as people and peers there record none.
- **Slots claimed before this change:** `''`, shown as unrecorded.
- **Read by `goatbuilder extract`:** `ops/ansible/files/site-extract/portal.sql` reads it as
  `to_jsonb(s)->>'claimed_site'`, so a registry below version 30 reads null. The extract reports the slot's
  `created_site` as the site id whose group_vars name that Spock node, as it reports every site field
  ([`phoenix-site-extract.md`](phoenix-site-extract.md) §4); `''` or null is unrecorded, with the reason. Built.

## 6. What each record needs

| Record | File it goes in | Installed by | New replicated table | Test |
|---|---|---|---|---|
| `created_site` (people) | `ops/postgres/spock/hub-authority/kratos.sql` | `ory-narrow-repset` | no | `ops/postgres/spock/tests/hub-authority/unit.sh`: stamped at insert, kept on update, ignored when an insert names another site; a partition-harness scenario that the value written at site A arrives unchanged at B |
| `goat_peer_provenance` | `ops/postgres/spock/network-serial/netbird.sql` | `spock-mesh-peering` | yes, netbird | a partition-harness scenario: a device enrols at A and at B while cut apart; after the link returns both rows exist with their own site names |
| `goat_identity_seen` | `ops/postgres/spock/hub-authority/kratos.sql` | `ory-narrow-repset` | yes, kratos | unit: a login writes one row per day; a partition-harness scenario: logins at A and B while cut apart; the hub reads both dates after the link returns |
| `slots.claimed_site` | built: `ops/goat-zenoh-portal/internal/registry/migrations/0030_slot_claimed_site.sql` | the portal at start | no | built: `slot_claimed_site_test.go`: the claim sets it, a free empties it, a one-site portal records none, a write outside a claim or a free is refused, apply takes it only from the owner as itself, and a free from any site empties it at apply |

The two new tables change two replication sets. Each set change follows the ADR 1084 rule already in
`spock-mesh-peering`: membership is added table by table with `synchronize_data := false`, after every
site has installed the file that creates the table.
