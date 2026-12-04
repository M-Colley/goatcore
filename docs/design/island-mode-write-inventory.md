# Island mode write inventory: every write to the four admin stores, with its class

**Status:** Written 2026-10-29, read from code at `8591afeb7` (branch `track/island-multiwriter-plan`) and the NetBird fork `USAREUR-AF/netbird` at `274076d5f`. Every rule in §8 is Designed; none is built, except that with a site configured the console's claims (C7, C18), its decisions, edits, results and invite edits (C4, C5, C6, C8, C9, C13, C18, C20) and its requeue and archive sweeps (the reaper half of X10: C15, C19) act only on rows the site owns, an action queued for a proposal (C16) takes the proposal's owner, and the class 2 decisions on ssh keys, operator keys, reactivation requests and orgs (C22, C24, C27, C32) are made only at the owner site (design §3.1), and X1, X8 and X9 are built for the portal registry (schema version 5, design §5.1). Step 5 of `island-mode-program.md`. Design: [`island-mode-multi-writer.md`](island-mode-multi-writer.md). Decision: [ADR 1165](../adr/1165-island-mode-multi-writer-every-site-admits.md).

Island mode lets every site of a goatnet change admin state while cut off from the others, and
it is safe only if every write is shaped so the merge after the link returns loses nothing. The
design sorts writes into five classes, each with a rule. This document lists every place goat
writes to the portal registry, the id console, NetBird management or Kratos/Hydra, gives each
one class, names the schema change it needs and the partition-harness scenario that proves it.
144 write paths fit as follows: 19 in class 1, 32 in class 2, 18 in class 3, 14 in class 4,
24 in class 5, 6 local-only, and 31 that fit no class as the code stands. §8 names 15 shapes
that break the model: 12 cover those 31 paths, and 3 more (X2, X4, X14) break paths that are
otherwise in classes 2 and 3. Each shape has a rule that resolves it. §9 lists what the design
doc states wrongly.

---

## 1. How to read the tables

Each row is one write path: the HTTP route, CLI verb, playbook task or timer that writes, with
the function it reaches. **Class** holds exactly one value:

| Value | Meaning (design §3) |
|---|---|
| **1** | New row with a site-unique id |
| **2** | Change to a record one owner writes; others take ownership through a logged takeover |
| **3** | Revocation: any site, append-only ledger, revoked if any site revoked until an attributed reinstatement |
| **4** | Unique by value: any site; a collision goes to the resolution queue |
| **5** | Derived or declared state: regenerated from its source; the hub regenerates once after heal |
| **L** | Site-local; never replicated (design §3.2) |
| **X1-X15** | Fits no class as written; see §8 for the rule that makes it fit |

**Scenario** is the name of the partition-harness case (design §6) that proves the row:
`<store>-c<class>-<case>` for a class rule, `<store>-x<n>-<case>` for a §8 rule. §10 lists every
scenario once. "Both sides" in a scenario name means the write is made at site A and at site B
while the Spock subscriptions between them are disabled, then the subscriptions are re-enabled.

Counts per store:

| Store | 1 | 2 | 3 | 4 | 5 | L | X | Total |
|---|---|---|---|---|---|---|---|---|
| Portal (§3) | 12 | 18 | 3 | 3 | 7 | 6 | 11 | 60 |
| Console (§4) | 4 | 12 | 9 | 9 | 3 | 0 | 10 | 47 |
| NetBird, writes made by goat (§5) | 3 | 0 | 3 | 0 | 7 | 0 | 6 | 19 |
| Kratos and Hydra, outside the console (§6) | 0 | 2 | 3 | 2 | 4 | 0 | 4 | 15 |
| Scripts that write SQLite directly (§7) | 0 | 0 | 0 | 0 | 3 | 0 | 0 | 3 |
| **All** | **19** | **32** | **18** | **14** | **24** | **6** | **31** | **144** |

Eight more scripts open the SQLite files read-only (§7).

---

## 2. Who writes what

**Plain:** goat's admin writes come from five places, and three of them are not the service
that owns the store.

| Writer | Writes to | Single-writer assumption today |
|---|---|---|
| Portal (`ops/goat-zenoh-portal`) | `registry.db`; NetBird setup keys and peers (machine enrolment and revoke); router config and admin space | ADR 1084 D3; `portal-deploy.yml:40` "single-homed BY INTENT"; `assert-admin-write-host.yml` |
| Id console (`ops/goat-id-console`) | `onboard.db`, `orgs.db`, the in-memory invite map; Kratos admin API. **No NetBird write and no Hydra write** | ADR 1084 D3; `SetMaxOpenConns(1)` used as a lock (`onboardstore/store.go:45`, `orgstore/store.go:141`) |
| onboard-runner (`ops/onboard-runner`) | Nothing directly. It claims console work and runs `goat admin onboard … --native` (`ops/onboard-runner/runner.go:758`, `:554`; `offboard.go:71`) and `lifecycle-sweep.py --lane release` (`ops/onboard-runner/runner.go:448`) | `onboard-runner-deploy.yml:33`: "Two runners on one goatnet would each auto-execute the same intake queue" |
| goat-cli (`crates/goat-cli`) | NetBird through `panoscope-core/src/netbird.rs`; Kratos over SSH (`admin.rs:6463,6509`); the console machine API | No host guard |
| Playbooks, timers and scripts under `ops/` | NetBird policies, groups, DNS, users; Hydra clients; Kratos identities; two SQLite backfills | `warrant-membership.yml`, `peerview-deploy.yml`, `netbird-admin-reconcile.yml` and the ACL and DNS playbooks do not include `assert-admin-write-host.yml` |

---

## 3. Portal (`ops/goat-zenoh-portal`, `registry.db`)

All SQL is in `internal/registry`. Paths below are relative to `ops/goat-zenoh-portal/`. Routes
registered through `dualRoute` (`internal/api/server.go:585`) answer on both `/api/vendors…` and
`/api/orgs…`; the `/api/orgs` form is shown. `pubsub-apply` (`cmd/pubsub-apply`) calls these same
routes over HTTP (`internal/pubsubstate/client.go`) and is not a separate path.

The slot pool is not a set of new rows. `InitializeSlotPool` (`internal/registry/slots.go:76`)
inserts every slot once, with id `sha256(salt:k)[:32]`, and a claim is an `UPDATE` of the lowest
free row (`slots.go:229`). The per-site slot range (design §3.1) therefore makes a claim a class 2
write on a row its range owner holds, not a class 1 insert.

### 3.1 HTTP handlers

| # | Route → handler | Registry call | Tables | Today | Class | Schema change | Scenario |
|---|---|---|---|---|---|---|---|
| P1 | `POST /api/orgs` → `createVendor` `internal/api/handlers.go:299` → `onboardSlotSystem` `:443` | `AllocateSlot` / `AllocateSlotIn` `slots.go:152,170` (`allocateSlot` `:178`), `CreateVendor` `registry.go:625`, `StampSlotIdentity` `slots.go:260`, `ClearSlotCert` `:397`, `MarkBundle` `registry.go:838`, `StampSlotCert` `slots.go:372`, `SetMachineGrant` `machines.go:450` | `slots`, `vendors`, `machine_grants`, `envelopes` | Lowest free `idx` fleet-wide; alias uniqueness checked inside the tx (`slots.go:187`) | **2** | `slot_ranges(site, lo, hi)`; the claim adds `AND idx BETWEEN lo AND hi`. The `vendors` row is keyed by the anchor (class 1); the alias stays a class 4 value | `portal-c2-slot-claim-both-sides`, `portal-c4-alias-both-sides` |
| P2 | `POST /api/orgs` on a per-vendor goatnet (no slot pool) → `createVendor` `handlers.go:299-421` | `CreateVendor`, `SetVendorLabels` `labels.go:128`, `MarkBundle` | `vendors` (PK = human prefix) | Uniqueness by error string (`registry.go:635`) | **4** | SQLSTATE `23505` | `portal-c4-prefix-both-sides` |
| P3 | `PATCH /api/orgs/{vendor}` → `updateVendor` `handlers.go:1099` | `UpdateVendorDisplayName` `registry.go:761` | `vendors` | — | **2** | `vendors.owner_site` | `portal-c2-vendor-edit-owner-only` |
| P4 | `POST /api/orgs/{vendor}/sponsorship` → `setVendorSponsorship` `handlers.go:1159` | `UpdateVendorSponsorship` `registry.go:782` | `vendors` | — | **2** | as P3 | `portal-c2-vendor-edit-owner-only` |
| P5 | `PUT /api/orgs/{vendor}/labels` → `handleSetLabels` `labels.go:73` | `SetVendorLabels` `registry/labels.go:128` | `vendors` | — | **2** | as P3 | `portal-c2-vendor-edit-owner-only` |
| P6 | `POST /api/orgs/{vendor}/rotate` → `rotateVendor` `handlers.go:771` → `rotateAnchor` `:783`; `POST /api/orgs/{vendor}/rekey` → `rekeyVendor` `rekey.go:26`; `POST /api/orgs/rotate` → `rotateByIdentity` `rotate_by_identity.go:28` | `UpdateVendorAPIKey` `registry.go:705` (`portal_rotate_api_key`, `0005_multi_writer.sql:379`), `MarkBundle`, `StampSlotCertAt` | `vendor_api_keys`, `goat_revocations`; bundle columns; `slots` | A new key is a new `vendor_api_keys` row and each older key of the org is retired by a `goat_revocations` row, in one transaction; nothing is overwritten | **X1** | built (schema version 5): `vendor_api_keys` insert-only; retiring a key is a ledger row | `portal-x1-rotate-at-a-edit-at-b` |
| P7 | `POST /api/orgs/collect` → `collectFabricCredential` `collect.go:81` | `RequireSlotOwner` `:174`, `UpdateVendorAPIKey` `:257`, `MarkBundle` `:270`, `StampSlotCertAt` `:274`, `StampSlotCollectedAt` `:302` (`portal_collect_slot`, `0005_multi_writer.sql:578`) | `vendor_api_keys`, `vendors`, `slots` | Collect-once: refused when the slot's round is already collected or minted, then refused at a site whose range does not hold the slot (`portal_require_slot_owner`) | **2** | built (schema version 5): refused off the range owner unless taken over | `portal-c2-collect-once-both-sides` |
| P8 | `DELETE /api/orgs/{vendor}` → `deleteVendor` `handlers.go:1214` | `DeleteVendor` `registry.go:1021` (hard delete; `ON DELETE CASCADE` to `topics`, `topic_schemas`, `topic_code_examples`, `envelopes`, `vendor_progress`), `RevokeAssignedSlot` `slots.go:435`, ACL `RemoveVendor` `internal/acl/acl.go:218` | `vendors` + 5 cascaded, `slots` | Hard delete; the slot returns to the pool in place | **3** | Ledger row `portal.vendor`; rows tombstoned, purged locally after heal; slot reuse per X2 | `portal-c3-offboard-at-a-edit-at-b` |
| P9 | `POST /api/machines/enroll` → `enrollMachine` `machine_enroll.go:361`; `POST /api/machines/enroll-bulk` → `enrollMachinesBulk` `machine_enroll_bulk.go:57` | `AllocateSlot` `machine_enroll.go:236`, `RecordMachineEnrollment` `:250`, `CreateVendor` `:295`, `MarkBundle` `:309`, `StampSlotCert` `:312`; NetBird `MintScoped` `:216` | `slots`, `vendors`; NetBird `setup_keys` | Custodian quota re-checked inside the claim (`:234`) | **2** | as P1; the quota is X3 | `portal-c2-machine-enroll-both-sides`, `portal-x3-quota-both-sides` |
| P10 | `POST /api/machines/{anchor}/mesh-key` → `machineMeshKey` `machine_mesh_key.go:48` | NetBird `POST /api/setup-keys` (`internal/netbirdkeys/netbirdkeys.go:251`) | NetBird `setup_keys` | — | **1** | — | `netbird-c1-setup-key-both-sides` |
| P11 | `DELETE /api/machines/{anchor}` → `machineRevoke` `machine_revoke.go:71` | `CutMachine` `netbirdkeys.go:353` (lists keys and peers, deletes name matches), `DeleteVendor` `:150`, `RevokeAssignedSlot` `:159` | NetBird `setup_keys`, `peers`, `group_peers`; `vendors`, `slots` | Revokes what this site can list at that moment | **X5** | Ledger row keyed on the machine handle | `portal-x5-revoke-at-a-mint-at-b` |
| P12 | `POST /api/machines/grant` → `grantMachineQuota` `machine_grant.go:52` | `SetMachineGrant` `:91`, `SetMachineQuota` `:107,134`, `SetNetworkAdmin` `:117` (`registry/machines.go:420,450,505`) | `machine_grants` (PK `custodian`) | One row holds quota, affiliation, site and the `network_admin` privilege | **X6** | `owner_site` for quota fields; `network_admin` grant and removal as ledger rows | `portal-x6-network-admin-remove-at-a-edit-at-b` |
| P13 | `POST /api/machines/affiliation/repair` → `repairMachineAffiliation` `affiliation_repair.go:10` | `RepairAffiliations` `registry/affiliation_repair.go:140` | `slots`, `machine_grants`, `audit_events` | Bulk rewrite of every machine | **5** | — (hub only, after heal) | `portal-c5-affiliation-repair-hub-only` |
| P14 | `PUT /api/slots/{anchor}/identity` → `handlePutSlotIdentity` `budgets.go:193` | `StampSlotIdentity` `slots.go:260` | `slots.identity_id` | — | **2** | slot owned by range | `portal-c2-slot-claim-both-sides` |
| P15 | `PUT /api/slots/{anchor}/custody` → `handlePutSlotCustody` `slot_custody.go:53` | `RecordMachineEnrollment` `:89` | `slots` | — | **2** | as P14 | `portal-c2-slot-claim-both-sides` |
| P16 | `PUT /api/slots/{anchor}/lifecycle` → `handlePutSlotLifecycle` `budgets.go:162` | `SetSlotLifecycleClass` `registry/budgets.go:121` | `slots.lifecycle_class` | — | **2** | as P14 | `portal-c2-slot-claim-both-sides` |
| P17 | `PUT` and `DELETE /api/budget-grants/{owner}` → `handlePutBudgetGrant` `budgets.go:122`, `handleDeleteBudgetGrant` `:144` | `UpsertTopicBudget` `registry/budgets.go:58`, `DeleteTopicBudget` `:91` | `topic_budgets` (PK `owner`) | Upsert; hard delete | **2** | `owner_site`; delete becomes a row state | `portal-c2-budget-edit-owner-only` |
| P18 | `PUT /api/orgs/{vendor}/envelope` → `putEnvelope` `envelope.go:62` | `UpsertEnvelope` `registry/envelope.go:202`, `EnsureDefaultEnvelope` `:183` (`INSERT OR IGNORE` `:187`) | `envelopes` (PK `anchor`) | Written with the org's own key | **X7** | `ON CONFLICT DO NOTHING` for the default | `portal-x7-subject-edit-either-side` |
| P19 | `POST /api/orgs/{vendor}/topics` → `createTopic` `handlers.go:903`; `POST …/topics/import` → `importTopics` `bulk.go:141` (`:258`) | `CreateTopic` `registry.go:896` | `topics` (INTEGER AUTOINCREMENT; `UNIQUE(vendor_prefix, key_pattern)`) | `LastInsertId` `:911`; error-string check `:906` | **1** | `topics.id` = hash of `(vendor_prefix, key_pattern)`, so one topic registered at two sites is one row | `portal-c1-topic-create-both-sides` |
| P20 | `PATCH …/topics/{id}` → `updateTopic` `handlers.go:964`; import `bulk.go:272`; schema upload `schemas.go:288` | `UpdateTopic` `registry.go:941` | `topics` | Written with the org's own key | **X7** | — | `portal-x7-subject-edit-either-side` |
| P21 | `DELETE …/topics/{id}` → `deleteOrRetireTopic` `handlers.go:1306`; import `bulk.go:282` | `RetireTopic` `registry.go:956`, or `DeleteTopic` `:970` (hard delete, cascades) | `topics`, `topic_schemas`, `topic_code_examples` | Hard delete when never published | **X7** | `DeleteTopic` removed; retire only | `portal-x7-subject-edit-either-side` |
| P22 | `POST …/topics/{id}/schemas` → `uploadSchema` `schemas.go:81` | `InsertSchema` `registry/schemas.go:84` | `topic_schemas` (INTEGER; `UNIQUE(topic_id, version)`); file at `<SchemaDir>/<topic_id>/` | `LastInsertId` `schemas.go:108`; file on local disk | **1** | `(topic_id, version)` as the key; file in `bytea` (design §5 B4) | `portal-c1-schema-upload-both-sides` |
| P23 | `PUT` and `DELETE …/topics/{id}/examples/{lang}` → `putCodeExample` `code_examples.go:52`, `deleteCodeExample` `:173` | `UpsertCodeExample` `registry/code_examples.go:62`, `DeleteCodeExample` `:121` | `topic_code_examples` (`UNIQUE(topic_id, language)`) | Upsert on the pair | **X7** | `(topic_id, language)` as the PK | `portal-x7-subject-edit-either-side` |
| P24 | `POST /api/access/requests` → `handleCreateAccessRequest` `data_access.go:152` | `CreateRequest` `requests.go:62` | `data_access_requests` (`dar-<hex>`) | — | **1** | — | `portal-c1-access-request-both-sides` |
| P25 | `POST /api/access/requests/{id}/approve` → `data_access.go:217`; `…/decline` → `:263` | `CreateGrant` `:241`, `DecideRequest` `:245,274` (`requests.go:145`) | `grants`, `data_access_requests` | `WHERE status = 'pending'` | **2** | `owner_site` on requests; grant id derived from the request id | `portal-c2-decide-off-owner-refused` |
| P26 | `POST /api/access/grants` → `handleCreateGrant` `data_access.go:318`; `POST /api/access/co-publish` → `:502` | `CreateGrant` `grants.go:143` | `grants` (`grant-<hex>`) | — | **1** | — | `portal-c1-grant-both-sides` |
| P27 | `POST /api/access/grants/{id}/revoke` → `handleRevokeGrant` `data_access.go:678` | `RevokeGrant` `grants.go:309` (`goat_revoke('portal.grant', …)` `:327`) | `goat_revocations`; status read from `grants_effective` (`0005_multi_writer.sql:408`) | The `grants` row is insert-only; a revocation is a ledger row | **3** | built (schema version 5): ledger row `portal.grant` (design §3.1) | `portal-c3-grant-revoke-both-sides` |
| P28 | `POST /api/access/multipub-topics` → `handleCreateMultipubTopic` `data_access.go:399` | `CreateMultipubTopic` `multipub_topics.go:161` → `EnsureOrgMultipubPool` `:114` | `multipub_topics`, `org_multipub_pools` (random `pool_handle`, `org UNIQUE`) | First topic of an org mints a random handle | **X8** | `pool_handle` = hash(salt, org) | `portal-x8-first-multipub-both-sides` |
| P29 | `POST /api/access/govern-admins` → `handleNominateGovernAdmin` `data_govern_admins.go:191` | `NominateGovernAdmin` `govern.go:56` | `govern_admins` (`gadm-<hex>`) | — | **1** | — | `portal-c1-govern-nominate-both-sides` |
| P30 | `POST /api/access/govern-admins/{id}/remove` → `handleRemoveGovernAdmin` `data_govern_admins.go:278` | `RemoveGovernAdmin` `govern.go:132` | `govern_admins` | Refuses removing an org's last active admin by a count (`govern.go:142`) | **X3** | Ledger row; zero-admin check in `value_collisions` | `portal-x3-remove-last-admins-both-sides` |
| P31 | `POST /api/access/probation` → `handleProbationHold` `access_probation.go:50` | `HoldProbation` `probation.go:91` | `probation` (partial unique on `ref` while open, `schema.sql:546`) | — | **4** | `value_collisions` covers the partial index | `portal-c4-probation-hold-both-sides` |
| P32 | `POST /api/access/probation/{id}/decide` → `handleProbationDecide` `access_probation.go:84` | `DecideProbation` `probation.go:178` | `probation.disposition` | `WHERE disposition = 'probation'` | **2** | `owner_site` | `portal-c2-decide-off-owner-refused` |
| P33 | `POST`, `PATCH`, `DELETE /api/admin/trashgoat/specs…` and `/activate`, `/pause`, `/retire`, `/cleanse` → `trashgoat.go:158,203,269,298-317` | `trashgoat.go:90-288` | `trashgoat_specs` | — | **L** | `portal_local` (design §3.2) | — |
| P34 | `GET /api/org-bundle` → `handleVendorBundle` `handlers.go:1532` | `RecordBundleDownload` `registry.go:751` | `vendors.bundle_download_count`, `bundle_downloaded_at` | A counter on the replicated `vendors` row | **L** | moves to `portal_local` (design §3.2); until it does, it has the X9 shape | `portal-x9-runtime-write-vs-rekey` |
| P35 | Every API call authenticated by bcrypt → `resolvePrincipal` `internal/api/auth.go:192` | `LearnAPIKeyDigest` `registry.go:603` (called at `auth.go:273`) | `vendor_api_key_digests` (`0005_multi_writer.sql:331`), a local table (`LocalTables`) | Records the digest of the key used, at the site the caller reached, in a table that is not replicated | **X9** | built (schema version 5): the digest is local, beside the key in `vendor_api_keys` (X1) | `portal-x9-runtime-write-vs-rekey` |

### 3.2 Boot, timers and side effects

| # | Trigger | Call | Tables | Class | Change | Scenario |
|---|---|---|---|---|---|---|
| P36 | Boot, `cmd/portal/main.go:132` | `InitializeSlotPool` `slots.go:76` | `slots` (identical rows at every site) | **5** | Pool baked once at the hub; other sites receive it | `portal-c5-slot-pool-init-once` |
| P37 | Boot, `registry.Open` `registry.go:158` | `normalizeMachineCustodians` `machines.go:36`, `backfillPublishCounts` `registry.go:436`, `addColumnIfMissing` `:461` | `slots`, `machine_grants`, `vendor_progress`; DDL | **5** | Data backfills move into the versioned migration table, run once at the hub through `coordinated-upgrade.yml` | `portal-c5-boot-migration-once` |
| P38 | Timer, `RunGovernReconcile` `govern_seed.go:198` (5 min, `cmd/portal/main.go:293`) → `seedExistingOrgsAllMembers` `:151`, `reconcileFirstMember` `:178` | `NominateGovernAdmin` `:126`, `GovernMetaSet` `:172` | `govern_admins`, `govern_meta` | **X8** | `gadm-` id = hash(org, identity); `govern_meta` replicates (§9 D5) | `portal-x8-govern-reconcile-both-sides` |
| P39 | Timer, `netbirdpoll.Poll` `internal/netbirdpoll/netbirdpoll.go:185` | `MarkL2` `progress.go:26` | `vendor_progress` | **L** | `portal_local`; FK to `vendors` dropped (§9 D6) | — |
| P40 | Timer, `audittail.Tailer.Run` `internal/audittail/audittail.go:91` | `ApplyAuditObject` `progress.go:245` | `vendor_progress`, `audit_replay_cursor` | **L** | as P39 | — |
| P41 | Every handler | `LogAuditEvent` `registry.go:1037` | `audit_events` | **L** | `portal_local` | — |
| P42 | Org create and delete (`handlers.go:1462`, `:1278`, `:677`) | ACL `Render` `internal/acl/acl.go:113`, `RemoveVendor` `:218`, `AdminREST.AddStorage` `internal/acl/adminrest.go:142` | Router config file + `SIGHUP`; router admin space (not a store) | **5** | — (each site renders from its own registry) | `portal-c5-acl-render-after-heal` |

### 3.3 Tables that registry versions 2 to 4 added

`slot_leaves` (version 2, `internal/registry/leaves.go`) and the five carriage tables
(versions 3 and 4, `internal/registry/carriage.go`) were made for one site. Their classes
below are designed, not built; [island-mode-multi-writer.md](island-mode-multi-writer.md)
§5.3 gives the schema each needs. Registry paths are under `internal/registry/`, handlers
under `internal/api/`.

| # | Trigger → handler | Registry call | Tables | Today | Class | Schema change | Scenario |
|---|---|---|---|---|---|---|---|
| P43 | Collect `collect.go:265`, onboard `handlers.go:700`, rotate `handlers.go:864`, machine enrolment `machine_enroll.go:354`, each through `mintSlotLeaf` `slot_leaf.go:30` | `RecordSlotLeaf` `leaves.go:200` | `slot_leaves` (`BIGINT` identity id) | Minted only at the site that owns the slot, which is why the reuse quarantine (`slotReusableSQL` `leaves.go:143`) holds with the table unreplicated | **1** | Text id made at the writing site; rows replicate, so the quarantine also holds at a site that later holds the slot's range | `portal-c1-leaf-quarantine-after-range-move` |
| P44 | Collect and rotate (`BumpSlotGeneration` `leaves.go:159`), claim (`allocateSlot` `slots.go:281`), relink (`RelinkSlotIdentity` `slots.go:441`), revoke (`RevokeSlot` `slots.go:627`, `RevokeAssignedSlotListing` `slots.go:673`), `rr3p-reissue` (`ApplyReissue` `reissue.go:350`) | `supersedeLeaves` `leaves.go:185` | `slot_leaves.superseded_at` | Set once, from `NULL`, in the same transaction as the slot change | **2** | Rides with the slot write that owns it (P1, P7, P14); a trigger refuses any other change to a leaf row; a revoke off the owner is X2 | `portal-c1-leaf-quarantine-after-range-move` |
| P45 | Start fills, versions 7 and 10 (`0007_start_fills_at_hub.sql:70`, `0010_slot_enrolment_owner_site.sql:210`) | `portal_start_normalize_custodians` | `slot_leaves.issued_for_custodian` | Runs only at the hub (`portal_at_hub()`) | **5** | — | `portal-c5-boot-migration-once` |
| P46 | `portal rr3p-reissue --apply` `cmd/portal/main.go:671` | `RecordBundleLeaves` `leaves_backfill.go:109` | `slot_leaves` | Reads the onboarding tarballs on this site's disk | **5** | Run at the hub only | — |
| P47 | `POST /api/carriage/pods` → `handleRegisterCarriagePod` `carriage.go:288` | `RegisterCarriagePod` `carriage.go:307` | `carriage_pods` (PK `pod_slot`) | Insert, or update `local_authority` | **2** | Owner = the site that owns the pod's slot (`portal_slot_owner`); `GP001` elsewhere | `portal-c2-carriage-generation-owner-only` |
| P48 | `GET /api/carriage/pods/{pod_slot}/generation` → `handleCarriageGeneration` `carriage.go:785` | `IssueCarriageGeneration` `carriage.go:768` | `carriage_pods.generation`, `content_hash`, `issued_at` | A read that numbers a new generation at whichever site the pod reaches | **2** | Numbered only at the pod's owner site; another site serves the stored number when its own rendering has the stored hash, and otherwise answers 409 `not_owner_site` | `portal-c2-carriage-generation-owner-only` |
| P49 | The same read, and `POST …/ledger` → `handleCarriageLedger` `carriage.go:896` | `RecordCarriagePull` `carriage.go:802`, `RecordCarriageLedger` `:813` | `carriage_pods.last_pulled_at`, `last_pulled_generation`, `last_ledger_at` | Counters on the replicated pod row | **L** | Move to `portal_local` (design §3.2) | — |
| P50 | `POST /api/carriage/rules` → `createCarriageRule` `carriage.go:403`; a ratified allow `carriage.go:1186` | `CreateCarriageRule` `carriage.go:419` | `carriage_rules` (`cr_` + 16 random hex digits, `carriage.go:269`) | — | **1** | — | `portal-c1-carriage-rule-both-sides` |
| P51 | An org rule: `CreateCarriageRule` with kind `org`, and the one `RegisterCarriagePod` writes `carriage.go:364` | as P47, P50 | `carriage_rules_one_org_rule` (one live org rule per `source_org`) | Partial unique index | **4** | `value_collisions` covers the partial index | `portal-c4-org-rule-both-sides` |
| P52 | `POST /api/carriage/rules/{id}/accept` `carriage.go:495`; `…/extend` `:555`; a ratified extend `:1178` | `AcceptCarriageRule` `carriage.go:536`, `ExtendCarriageRule` `:556` | `carriage_rules.state`, `accepted_by`, `until` | `WHERE state = 'proposed'`, `WHERE state <> 'archived'` | **2** | `carriage_rules.owner_site`, the site that made the rule; `GP001` elsewhere | `portal-c2-carriage-rule-edit-owner-only` |
| P53 | `POST /api/carriage/rules/{id}/revoke` `carriage.go:595`; a ratified revoke `:1208` | `RevokeCarriageRule` `carriage.go:585` | `carriage_rules.state`, `archive_reason` | Column write | **3** | Ledger row `portal.carriage_rule`; state read from a view, as `grants_effective` | `portal-c3-carriage-revoke-at-a-extend-at-b` |
| P54 | `POST /api/carriage/rules/{id}/reactivate` `carriage.go:622` | `ReactivateCarriageRule` `carriage.go:610` (insert `:677`) | `carriage_rules` (new row, `reactivated_from`) | — | **1** | — (an org rule is P51) | `portal-c1-carriage-rule-both-sides` |
| P55 | `GET /api/carriage/rules` and every rule change, through `ListCarriageRules` `carriage.go:484` | `ArchiveExpiredCarriageRules` `carriage.go:523` | `carriage_rules` | A read archives every rule past its end date, with `updated_at` = now | **5** | `updated_at` = the rule's end date, so every site writes the same row | `portal-c5-carriage-expiry-both-sides` |
| P56 | Ratifying a pod's local revoke `carriage.go:1212` | `CreateCarriageExclusion` `carriage.go:950` | `carriage_rules` | — | **1** | — | `portal-c1-carriage-rule-both-sides` |
| P57 | `PUT /api/carriage/sources/{slot}/org-rule` → `handleCarriageOptOut` `carriage.go:663` | `SetCarriageOptOut` `carriage.go:690` (insert or delete) | `carriage_opt_outs` (PK `source_slot`) | Hard delete to opt back in | **2** | Owner = the site that owns the source slot; the delete becomes a row state | `portal-c2-carriage-rule-edit-owner-only` |
| P58 | Enrolling a keyless source → `enrollKeyless` `machine_enroll_carriage.go:88` | `RecordKeylessSource` `carriage.go:716` | `carriage_keyless` (PK = the slot just claimed) | Insert only | **1** | — (the key is a slot claimed from this site's range, P9) | `portal-c2-machine-enroll-both-sides` |
| P59 | `POST /api/carriage/pods/{pod_slot}/ledger` → `handleCarriageLedger` `carriage.go:896` | `RecordLocalRule` `carriage.go:858` | `carriage_local_rules` (`lr_` + random hex; `UNIQUE (pod_slot, seq)`) | A line sent to two sites gets two ids | **1** | Id derived from `(pod_slot, seq)`; a different line at one `seq` is a collision in `value_collisions` | `portal-c1-ledger-line-both-sides` |
| P60 | `POST /api/carriage/local-rules/{id}/ratify` `carriage.go:1144`, `…/lapse` `:1234`; lapses after a revoke `lapseLocalRulesCoveredBy` `:1037` | `DecideLocalRule` `carriage.go:979` | `carriage_local_rules.state`, `decided_*` | `WHERE state = 'pending'` | **2** | One insert-only decision row per line, unique on the line (as `data_access_decisions`); made at the pod's owner site | `portal-c2-local-rule-decide-owner-only` |

---

## 4. Id console (`ops/goat-id-console`)

Paths are relative to `ops/goat-id-console/`. Routes are registered in
`internal/handlers/handlers.go:294-581`. Gates: **m** machine API key, **og** onboarding admin,
**ag** admin, **ss** self-service, **pub** none. The console reads NetBird
(`meshstate.go:307,373,407`, `enrollwatch.go:252,275`) and Hydra (`hydra/client.go:62`) and writes
neither; mesh changes for a person go through `onboard_actions` and proposal claims that the
onboard-runner executes (§5).

### 4.1 `onboard.db`

| # | Route → store call | Tables | Today | Class | Schema change | Scenario |
|---|---|---|---|---|---|---|
| C1 | `POST /api/onboard/intake` m (`onboard_api.go:1033`), `POST /api/onboard/intake/batch` m (`onboard_batch.go:103`) → `CreateProposal` `onboardstore/proposals.go:258` | `onboard_proposals` (`prop-<hex>`) | No email uniqueness in the DB | **4** | `value_collisions`: two live proposals with one `lower(email)` | `console-c4-same-email-both-sides` |
| C2 | `POST /public/onboard/submit` pub (`onboard_public.go:578`) → `ConsumeInvite` `invites.go:341` | `onboard_invites`, `onboard_proposals` | Not one transaction; the rollback relies on `SetMaxOpenConns(1)` (`invites.go:394`); email check-then-insert at `onboard_public.go:493` | **4** | One transaction; the token is single-use by value. With a site configured the invite is consumed only at its owner site, and the proposal it makes is owned there | `console-c4-invite-token-both-sides` |
| C3 | `POST /api/onboard/register` m (`onboard_register.go:75`) → `RegisterMintedProposal` `register.go:35` | `onboard_proposals` | Check-then-insert on `lower(email)` or `(handle, env)`; two statements | **4** | as C1 | `console-c4-same-email-both-sides` |
| C4 | `POST /onboarding/{id}/{action}` og, `POST /api/onboard/proposals/{id}/{sponsor-approve,sponsor-reject,approve,reject}` m → `decideProposal` `onboarding.go:1804-1881` → `RecordSponsorApproval` `proposals.go:421`, `DecideProposal` `:438` | `onboard_proposals.status` | Status checked in the handler; the `UPDATE … WHERE id = ?` has no status guard. With a site configured the handler and the `UPDATE` refuse a site that does not own the row | **2** | `owner_site`; each transition becomes `WHERE id = ? AND status = ? AND owner_site = current_site()` | `console-c2-decide-off-owner-refused` |
| C5 | `POST /onboarding/{id}/fields` og, `/api/onboard/proposals/{id}/fields` m, `/onboarding/{id}/org-attach`, `/org-new` og → `UpdateProposalManifest` `proposals.go:675`, `SetProposalOrgSource` `:702`, `UpdateDraftNote` `drafts.go:43`, `CompleteProposal` `drafts.go:15` | `onboard_proposals.manifest_json` | Read-modify-write in the handler; the guard checks status. With a site configured the handler refuses a site that does not own the row before a draft is completed or the org registry is written, and each `UPDATE` carries the owner filter | **2** | as C4 | `console-c2-decide-off-owner-refused` |
| C6 | `POST /github` ss, `/onboarding/{id}/github` og, `/api/onboard/proposals/{id}/github` m, `/repo-access` m → `SetProposalGitHub` `github.go:30`, `SetProposalRepoGrants` `proposals.go:607`, `SetProposalRepoOverrides` `:627` | `onboard_proposals` | No status guard on the grant columns. With a site configured only the owner site writes them, and a GitHub grant is made only there | **2** | as C4 | `console-c2-decide-off-owner-refused` |
| C7 | `POST /api/onboard/proposals/{id}/claim` m (`onboard_api.go:488`) → `ClaimProposal` `proposals.go:650` | `onboard_proposals.status`, `claimed_at` | CAS `approved → onboarding` | **2** | The claim adds `AND owner_site = current_site()`; without it a runner at each site claims the same proposal and both mint a setup key and a Kratos identity | `console-c2-claim-both-runners` |
| C8 | `POST …/{id}/onboarded` m (`onboard_api.go:464`) → `SetProposalStatus` `:552`; `POST …/{id}/result` m (`:617`), `POST /onboarding/{id}/welcome/resend` og (`onboard_welcome.go:235`) → `SetProposalResult` `:571` | `onboard_proposals` (`status`, `setup_key`, `handset_key`, `bundle_path`) | No status guard in the `UPDATE`. With a site configured only the owner site writes it; the offboard leg's result (`offboarded`, `offboard-failed`) is written at any site, as C11 | **2** | `setup_key`, `handset_key` to `console_local` (design §3.2) | `console-c2-claim-both-runners` |
| C9 | `POST /api/onboard/proposals/{id}/archive` m → `ArchiveProposal` `:729`; restore and retry (`onboarding.go:1411,1785`, `onboard_api.go:1201,1225`) → `reenterApproved` `:779` | `onboard_proposals` | Guarded on status. With a site configured only the owner site archives, restores or retries | **2** | as C4 | `console-c2-decide-off-owner-refused` |
| C10 | `POST /onboarding/{id}/offboard` og, `/api/onboard/proposals/{id}/offboard` m → `MarkOffboardedFrom` `proposals.go:465`; `POST /onboarding/{id}/offboard-cut` og → `RequestOffboard` `:499` | `onboard_proposals`, `onboard_actions` | guarded tx | **3** | Ledger row `console.person` keyed on the Kratos identity id | `cross-c3-offboard-at-a-reissue-at-b` |
| C11 | `POST /api/onboard/proposals/{id}/offboard-claim` m (`onboard_api.go:524`) → `ClaimOffboard` `:521` | `onboard_proposals` | CAS + lease | **3** | Any site's runner may run an offboard: the NetBird and Kratos revokes are idempotent and land in the ADR 1193 ledgers. The claim moves to `console_local.offboard_claims(proposal_id, site)` | `console-c3-offboard-runs-at-both-sites` |
| C12 | `POST /onboarding/invite` og (`onboarding.go:939`), `POST /api/onboard/invite` m (`onboard_api.go:823`) → `MintInvite` `invites.go:163` | `onboard_invites` (`inv-<hex>`) | — | **1** | — | `console-c1-invite-mint-both-sides` |
| C13 | `…/invite/email/verify`, `/email/send`, `/email/eml` og → `AddressInvite` `invites.go:274`, `RecordInviteSend` `:290` | `onboard_invites` | No status guard. With a site configured only the owner site writes the row; at another site the mail is still sent or composed and the row is not written | **2** | `owner_site` | `console-c2-invite-edit-owner-only` |
| C14 | `POST /onboarding/invite/{id}/revoke` og, `/api/onboard/invites/{id}/revoke` m → `RevokeInvite` `invites.go:312` | `onboard_invites.status` | guarded | **3** | Ledger row `console.invite` | `console-c3-invite-revoke-vs-consume` |
| C15 | `GET /onboarding`, `GET /public/onboard/preview`, `GET /api/onboard/invites/{id}` → `lazyExpire` `invites.go:409`; hourly timer `cmd/console/main.go:192` → `ArchiveStaleInvites` `:548` | `onboard_invites.status` | A read flips status at whichever site served it | **X10** | Expiry computed at read; archive only where `owner_site = current_site()` | `console-x10-expiry-is-derived` |
| C16 | `POST /onboarding/{id}/handset-key/reissue`, `/device-key/reissue` og → `queueFollowUp` `onboard_actions.go:92` → `EnqueueActionWithParams` `actions.go:171` | `onboard_actions` (`act-<hex>`) | One pending action per proposal by `COUNT` inside a tx; no index. With a site configured an action is queued only at the proposal's owner site and takes its `owner_site`; at any other site the queue is refused | **X3** | Partial unique index `(proposal_id, kind) WHERE status IN ('queued','claimed')`, reported through `value_collisions` | `console-x3-two-reissues-both-sides` |
| C17 | `POST /holds/{peer}/release` ag (`hold_release.go:260`) → `EnqueueHoldAction` `actions.go:110` | `onboard_actions` | `COUNT` on `json_extract` of the peer and hold | **3** | A release is a `reinstate` row naming the hold it ends (X14) | `cross-c3-hold-at-a-release-at-b` |
| C18 | `POST /api/onboard/actions/{id}/claim` m (`onboard_actions.go:148`) → `ClaimAction` `actions.go:283`; `POST …/{id}/result` m (`:274,293,316`) → `SetReleaseActionResult` `:343`, `BeginReissueDelivery` `reissue_lifecycle.go:50`, `RecordActionDelivery` `:118` | `onboard_actions`, `onboard_proposals`, `probation_reactivation_requests` | CAS on `claim_token`; `finishReissue` writes first to take the SQLite writer lock (`reissue_lifecycle.go:68`). With a site configured the claim and each result write require the action's owner site, and a reissue result also requires the proposal's | **2** | The claim adds `owner_site = current_site()` | `console-c2-claim-both-runners` |
| C19 | Timer every minute `cmd/console/main.go:238` → `RequeueStaleClaims` `proposals.go:960`; on `GET /api/onboard/actions` and every `EnqueueHoldAction` → `requeueStaleReleaseClaimsAt` `actions.go:251` | `onboard_proposals`, `onboard_actions` | Timer and read path at every site | **X10** | Acts only on rows with `owner_site = current_site()` | `console-x10-lease-reaper-owner-only` |
| C20 | `enrollwatch` timer `cmd/console/main.go:168` → `MarkEnrolled` `proposals.go:885`; boot sweep `cmd/console/main.go:135` → `CompleteProposal` | `onboard_proposals` | Every site runs both. With a site configured each acts only on proposals its site owns and passes over the rest without a write | **2** | Filter on `owner_site` | `console-c2-decide-off-owner-refused` |
| C21 | `POST /__goat/probation/request` pub (`probation.go:152`) → `RequestReactivation` `probation.go:47` | `probation_reactivation_requests` (`UNIQUE(peer_id, hold_entered_at)`) | Upsert on the pair, with an id derived from it (`ReactivationRequestID` `probation.go:39`) | **1** | built: the derived id makes both sites write one row | `console-c1-reactivation-request-both-sides` |
| C22 | `POST /reactivation-requests/{id}/decline` ag → `DeclineReactivationRequest` `probation.go:117`; `GET /reactivation-requests` ag → `CloseReactivationRequest` `:134` | `probation_reactivation_requests` | Close runs on a GET. With a site configured the decline is refused at a site that does not own the request, and the close on a GET is stored only at the owner site | **X10** | Close derived from the hold state; decline is class 2 by `owner_site` | `console-x10-expiry-is-derived` |
| C23 | `POST /ssh-key` ss, `POST /api/onboard/ssh-keys` m → `SubmitSSHKey` `sshkeys.go:166` | `ssh_keys` (`UNIQUE(handle, key_body)`) | Check-then-insert; the row's id is derived from `(handle, key_body)` (`SSHKeyID`), so both sites write one row | **4** | `(handle, key_body)` as the key; the second write is an `insert_exists` resolution in `value_collisions` | `console-c4-ssh-key-both-sides` |
| C24 | `POST /ssh-keys/{id}/{approve,reject}` og, `/api/onboard/ssh-keys/{id}/…` m → `setSSHKeyState` `sshkeys.go:298`; `…/installed` → `MarkSSHKeyInstalled` `:334`; `…/skip-report` → `RecordSSHKeySkip` `:373` | `ssh_keys` | Installer reports arrive from hosts at every site and write the same row a revoke writes. With a site configured approve and reject are refused at a site that does not own the key; installer reports are accepted at every site | **X9** | Reports move to `console_local.ssh_key_installs(key_id, host)`; approve and reject are class 2 | `console-x9-installer-report-vs-revoke` |
| C25 | `…/ssh-keys/{id}/revoke` → `RevokeSSHKey` `sshkeys.go:347` | `ssh_keys.status` | guarded | **3** | Ledger row `console.ssh_key` | `console-x9-installer-report-vs-revoke` |
| C26 | `POST /operator-key` ss, `POST /api/onboard/operator-keys` m → `RequestOperatorKey` `operatorkeys.go:259` | `operator_keys` (partial unique `(handle, env)` while live at one site; with a site, schema version 4 drops the index and the request checks for a live key under a lock on the pair), and `operator_key_requesters`, who filed the request, in the same transaction | Single-site, a raw constraint error. With a site, both sites' requests replicate and only one can be approved. The filer row is class 1 (a new row under the request's random id) and insert-only: a trigger enabled `ALWAYS` refuses its `UPDATE` and `DELETE` at every site, replicated changes included (`TRUNCATE` is not refused). It replicates through `onboardstore.ReplicatedTables`, which `store-migrate` never copies, and an import refuses a non-empty filer table, so a request imported from a SQLite checkpoint has no filer and cannot be decided | **4** | `value_collisions`: two live keys for one `(handle, env)` | `console-c4-operator-key-both-sides` |
| C27 | `POST /operator-keys/{id}/approve` ag, `/api/onboard/operator-keys/{id}/approve` m → `ApproveOperatorKey` `operatorkeys.go:306`; reject `:335`; `GET /operator-key/collect/{id}` ss, `GET /api/onboard/operator-keys/{id}/collect` m → `CollectOperatorKey` `:360` | `operator_keys` (`status`, `secret`, `fingerprint`, `delivered_at`) | No status guard on the `UPDATE`. With a site configured approve, reject and collect are refused at a site that does not own the request, before anything is minted. The two-person rule reads the request's filer (C26) at the deciding site; a key row whose filer row has not arrived there is refused as unverifiable, never decided under a weaker rule | **2** | `owner_site`; `secret` to `console_local` (design §3.2) | `console-c2-operator-key-approve-owner-only` |
| C28 | `POST /operator-keys/{id}/revoke` ag, `/api/onboard/operator-keys/{id}/revoke` m → `RevokeOperatorKey` `operatorkeys.go:386` | `operator_keys.status` | unguarded | **3** | Ledger row `console.operator_key` | `console-c3-operator-key-revoke-both-sides` |
| C29 | `opkeys.Dir.Write` / `Remove` (`operatorkeys_api.go:233,249`, `operatorkeys_page.go:230,251`); `POST /api/onboard/operator-keys/reconcile` (`operatorkeys_api.go:319`) | Key directory on the host, read by the portal | Written only at the site that approved | **5** | Each site reconciles its key directory from the replicated rows on a timer | `console-c5-operator-key-dir-converges` |
| C30 | Boot, `onboardstore.Open` `store.go:39` (`backfillOrgSource` `:133`) | `onboard_proposals` | Every start, every site | **5** | Versioned migration, hub only | `portal-c5-boot-migration-once` |

### 4.2 `orgs.db`

| # | Route → store call | Tables | Today | Class | Schema change | Scenario |
|---|---|---|---|---|---|---|
| C31 | `POST /api/org-registry/orgs` m (`org_registry.go:174`), `POST /onboarding/{id}/org-new` og (`org_match_review.go:476`) → `CreateOrg` `orgstore/store.go:303` | `orgs` (PK = slug) | Uniqueness by error string (`store.go:361`); alias-namespace check not atomic | **4** | `value_collisions`: the `insert_exists` resolution with the slug; resolved by org merge | `console-c4-org-slug-both-sides` |
| C32 | `POST /api/org-registry/orgs/{id}/update` m → `UpdateOrg` `store.go:640` | `orgs` | In place. With a site configured the edit is refused at a site that does not own the org | **2** | `orgs.owner_site` | `console-c2-org-edit-owner-only` |
| C33 | `POST /api/org-registry/orgs/{id}/parent` m (`org_registry.go:236`), create, org-new → `SetParent` `store.go:552`, `ClearParent` `:604` | `org_parent_edges` (INTEGER AUTOINCREMENT; partial unique "one open edge per org") | Cycle check outside the tx | **X3** | Text id (design §3.1); one open edge is a class 4 value; a cycle check in `value_collisions` | `console-x3-parent-cycle-both-sides` |
| C34 | `POST /api/org-registry/orgs/{id}/aliases` m, org-attach → `AddAlias` `store.go:685` | `org_aliases` (PK = alias) | Error-string check (`:709`) | **4** | `value_collisions`: the `insert_exists` resolution with the alias | `console-c4-org-slug-both-sides` |
| C35 | `POST /api/org-registry/orgs/{id}/merge` m → `MergeOrg` `merge.go:28`; `…/unmerge` → `UnmergeOrg` `merge.go:131` | `orgs`, `org_aliases` (unmerge deletes), `org_parent_edges` | Status, kind and nation read outside the tx | **X12** | Refused while any `orgs` subscription is not `replicating` | `console-x12-merge-refused-while-cut-off` |
| C36 | `org_registry.go:198`, `org_match_review.go:502` → `RecordNegativePair` `match.go:212` | `org_match_overrides` (PK `(name_norm, org_id)`) | `ON CONFLICT DO NOTHING` | **1** | — | `console-c1-negative-pair-both-sides` |
| C37 | Boot, `orgstore.Open` `store.go:135` (`backfillNationAlpha3` `:198`, `backfillSectorFromKind` `:245`) | `orgs` | Every start | **5** | Versioned migration, hub only | `portal-c5-boot-migration-once` |

### 4.3 In-memory invite store (`internal/store/invites.go`)

| # | Route → method | Today | Class | Change | Scenario |
|---|---|---|---|---|---|
| C38 | `POST /invites` ag (`handlers.go:2371`) → `Create` `:70` | Process map, lost on restart | **1** | Postgres table (design §5 B3) | `console-c1-invite-mint-both-sides` |
| C39 | `POST /invites/{token}/accept` pub (`candidate_invites.go:81`) → `GetForAccept`, Kratos `CreateIdentity`, recovery mint, then `MarkUsed` `:139` | `MarkUsed` runs after the identity exists; its failure is only logged | **4** | Mark used first, in the same transaction as the read | `console-c4-invite-token-both-sides` |
| C40 | `POST /invites/{token}/revoke` ag (`handlers.go:2404`) → `Revoke` `:160` | in memory | **3** | Ledger row `console.invite` | `console-c3-invite-revoke-vs-consume` |

### 4.4 Kratos admin writes from the console (`internal/kratos/client.go`)

Replicated Kratos tables are listed in §6.

| # | Call | Triggered by | Tables | Class | Change | Scenario |
|---|---|---|---|---|---|---|
| C41 | `CreateIdentity` `:467`: `POST /admin/identities` | `POST /users/new` ag (`handlers.go:2091`), invite accept (`candidate_invites.go:69`) | `identities`, `identity_credentials`, `identity_credential_identifiers`, `identity_verifiable_addresses`, `identity_recovery_addresses` | **4** | `value_collisions` over `identity_credential_identifiers.identifier` | `kratos-c4-same-email-both-sides` |
| C42 | `MintRecoveryLink` `:657`: `POST /admin/recovery/code` (fallbacks `/admin/recovery/link/code/admin`, `/admin/recovery/link`) | `POST /users/new`, `POST /users/{id}/recovery-link` ag, invite accept, `GET /onboarding/{id}/welcome` og, welcome resend, runner result | `selfservice_recovery_flows`, `identity_recovery_tokens` / `codes` (not replicated) | **X13** | Link names the issuing site's host; the welcome GET stops minting | `kratos-x13-recovery-link-other-site` |
| C43 | `PatchGroups` (`ops/goat-id-console/internal/kratos/client.go:383`): `PATCH /admin/identities/{id}` adding `/metadata_public/groups`, then a read-back | `POST /users/{id}/groups` ag, `POST /api/users/groups` m (`group_change.go:119`) | `identities.metadata_public` | **X6** | Group removal recorded as ledger kind `kratos.identity.group`, guarded; re-granted only by `goat_reinstate_identity_group` (built: `ops/postgres/spock/revocation-guard/kratos.sql`; host step `goat-reinstate-identity --group`); the console reads the groups back and answers 409 naming that step when a removal held one; a change Kratos accepted is finished whatever the read-back says (sessions revoked as asked, operator keys checked), and one whose read-back failed is answered `landed_unread` | `kratos-x6-group-remove-at-a-edit-at-b` |
| C44 | `PatchState` `:440`: `PATCH /admin/identities/{id}` `/state` | `POST /users/{id}/state` ag (`handlers.go:2242`), `POST /api/users/state` m (`users_api.go:225`) | `identities.state` | **3** | `inactive` is ADR 1193 `kratos.identity`; `active` must call `goat_reinstate`. A revoked identity's `state_changed_at` is the latest revoke event in the ledger, set by the guard on every write and when a revoke event arrives, so a deactivation at both sites leaves one row (built). An identity revoked at both sites before the guard had this rule keeps its two stamps until its row is next written | `kratos-c3-deactivate-at-a-edit-at-b` |
| C45 | `DeleteIdentity` `:504`: `DELETE /admin/identities/{id}` | `POST /users/{id}/delete` ag (`handlers.go:2007`) | `identities` + cascades | **3** | ADR 1193 `kratos.identity.deleted` | `kratos-c3-delete-at-a-edit-at-b` |
| C46 | `DeleteIdentityCredential` `:517`: `DELETE /admin/identities/{id}/credentials/{totp,webauthn,lookup_secret}` | `POST /users/{id}/reset-2fa` ag (`reset_2fa.go:67`) | `identity_credentials` | **2** | Owner is `metadata_admin.owner_site` on the identity (ADR 1205 D5); the hub's edits go as a directive carried out by the owner (D3) | `kratos-c2-reset-2fa-owner-only` |
| C47 | `RevokeIdentitySessions` (`ops/goat-id-console/internal/kratos/client.go:670`): `DELETE /admin/identities/{id}/sessions` | `POST /users/{id}/revoke-sessions` ag (`handlers.go:2049`), after a group change (`group_change.go:206`) | `sessions` (not replicated) | **X11** | Ledger kind `kratos.sessions` (built, staged: `ops/postgres/spock/revocation-guard/kratos.sql`): Kratos's delete of an identity's unexpired sessions is recorded at that site, and the row's arrival ends every session the identity holds at each other site. A revoke at a site where the identity holds no session deletes nothing there (Kratos answers 404) and is not recorded: recording it needs the console to write the event itself, designed, not built | `kratos-x11-session-revoke-reaches-b` |

The console also writes three systems outside the four stores, each a single instance reached
across sites: portal routes (P6, P7, P14), Kanidm `GET /v1/person/{h}/_credential/_update_intent/{ttl}`,
which creates an intent token (`kanidmdoor/client.go:171`, from `POST /setup-code` ss), and GitHub
`PUT /repos/{o}/{r}/collaborators/{u}` (`repoaccess.go:370`). A cut-off site cannot reach them;
they belong with the outbound effects of program step 7.

---

## 5. NetBird management writes made by goat

Every table these paths write is in the 20-table repset `spock_mesh_netbird_mgmt_tables`
(`ops/ansible/roles/spock-mesh-peering/defaults/main.yml:119-139`) except `setup_keys_audit`, a
goat-made table written by two manual scripts. NetBird's activity events go to its separate
events database, which is not replicated. The API-to-table mapping is
read from the fork (`management/server/group.go:153-166`, `management/server/policy.go:86,240`, `management/server/peer.go:484,784`,
`management/server/user.go:675`, `management/server/nameserver.go:76,127`, `management/server/store/sql_store.go:3378`).

| API call | Tables written | Bumps `accounts.network_serial` |
|---|---|---|
| `POST /api/setup-keys`; `PUT` (only `auto_groups`, `revoked`, `updated_at`); `DELETE` | `setup_keys` | no |
| `PUT /api/groups/{id}` | `groups` (name, `resources` JSON); `group_peers` insert/delete of the diff against the stored row | yes |
| `POST /api/groups`; `DELETE` | `groups`, `group_peers` | yes |
| `POST`, `PUT`, `DELETE /api/policies[/{id}]` | `policies`, `policy_rules` (sources, destinations, ports as JSON) | yes, unless unchanged |
| `DELETE /api/peers/{id}` | `group_peers`, `policies` and `policy_rules` naming the peer, `peers` | yes |
| `PUT /api/users/{id}` | `users` (role, blocked, `auto_groups` JSON); `peers` when blocked; `group_peers` when groups propagate | when peers change |
| `POST /api/users`, `POST /api/users/{id}/tokens` | `users`, `personal_access_tokens` | no |
| `POST`, `PUT /api/dns/nameservers[/{id}]` | `name_server_groups` (`groups` list replaced whole) | yes |
| Client enrolment (gRPC Login with a setup key) | `peers` insert, `group_peers`, `users.last_login`, `setup_keys.used_times` | yes |

Every goat group-membership write is a read-modify-write of the whole peer list
(`PUT /api/groups/{id}`) with no `If-Match`. The server applies only the diff, so a PUT built from
a stale list removes peers another writer added.

| # | Surface (file:line) | Trigger | Call | Class | Change | Scenario |
|---|---|---|---|---|---|---|
| N1 | `crates/goat-cli/src/cmd/admin.rs:5570` `provision_netbird_native`, `:5757` `mint_handset_key`; `ops/ansible/operator-onboard.yml:1049`; `ops/scripts/replace-single-use-setup-keys.sh:158`; `ops/scripts/rosenpass_revoke_and_reinvite.py:257` | `goat admin onboard <h> --native` (run by the onboard-runner `ops/onboard-runner/runner.go:758`); playbook; manual | `POST /api/setup-keys` | **1** | — | `netbird-c1-setup-key-both-sides` |
| N2 | `admin.rs:6001` `reissue_handset_key_native`, `:6245,6251` `reissue_device_key_native` | `--reissue-{handset,device}-key` (runner `ops/onboard-runner/runner.go:554`, from console C16/C18) | `PUT /api/setup-keys/{id}` revoked, then `POST` | **1** | The new key is a new row; the old key's revoke is N3. A reissue at B after an offboard at A is X5: the offboard's subject revocation (N5) revokes the reissued key at both sites | `cross-c3-offboard-at-a-reissue-at-b` |
| N3 | `admin.rs:5664` `revoke_keys` (after a failed mint); `ops/scripts/lifecycle-sweep.py:1230` (purge lane, also empties `auto_groups`); `ops/ansible/scripts/setup-key-auto-revoke.sh`, `revoke-setup-key.sh` (SQL `UPDATE setup_keys SET revoked`) | CLI; manual | `PUT /api/setup-keys/{id}` `revoked: true`; direct SQL | **3** | ADR 1193 `netbird.setup_key` captures both the API and the SQL path | `netbird-c3-key-revoke-at-a-use-at-b` |
| N4 | `admin.rs:2998` `run_peer`; `ops/peer-cleanup.sh:35`; `lifecycle-sweep.py:1763` (revoke lane) | `goat admin peer cut <sel>`; manual | `DELETE /api/peers/{id}` by id | **3** | ADR 1193 `netbird.peer.deleted` | `netbird-c3-peer-delete-at-a-connect-at-b` |
| N5 | `admin.rs:7872,7898` `revoke_one`; `operator-onboard.yml:2117,2149`; `rosenpass_revoke_and_reinvite.py:275` | `goat admin onboard <h> --revoke --native` (runner `offboard.go:71`; `ops/scripts/offboard.sh:122`) | Lists peers and keys, deletes peers and revokes keys whose name matches the handle (`revoke_peer_matches`) | **X5** | Ledger kind `netbird.subject` keyed on the name stem the revoke selector anchors on (`peer-<handle>[-<org tag>]-<goatnet>`); recording and arrival re-run the cut (built: `goat_revoke_netbird_subject`, `ops/postgres/spock/revocation-guard/netbird.sql`). The offboard and the portal's machine cut do not call it yet: they act through the NetBird API, and the step that records the subject from them is designed, not built | `cross-x5-revoke-at-a-mint-at-b` |
| N6 | `crates/goat-cli/src/cmd/platform_admin.rs:1403` `step_nb_role` | `goat admin platform-admin grant\|revoke [--full]` | `PUT /api/users/{id}` `{role, auto_groups, is_blocked}`, `auto_groups` echoed from an earlier read | **X6** | Role demotion as a role cap, ledger kinds `netbird.user.role*`, guarded; re-granted only by `goat_reinstate_netbird_role` (built: `ops/postgres/spock/revocation-guard/netbird.sql`; host step `goat-reinstate-netbird-role`); the step reads the role back and fails naming that step when a cap held it | `netbird-x6-role-demote-at-a-login-at-b` |
| N7 | `ops/ansible/netbird-role-realign.yml:163` | playbook | `PUT /api/users/{id}` | **5** | — (declared roles, hub only) | `netbird-c5-declared-state-hub-only` |
| N8 | `roles/netbird-admin-reconcile/files/netbird-admin-reconcile.sh:214` (timer, 5 min); `ops/ansible/dashboard-deploy.yml:299` | timer; deploy | SQL `UPDATE users SET role = …` (promotion only) | **5** | — (same result at every site) | `netbird-c5-declared-state-hub-only` |
| N9 | `crates/goat-cli/src/cmd/warrant_membership.rs:2415,2434` `apply_plan` | `goat warrant apply --membership` from `warrant-membership.timer` (`roles/warrant-membership/templates/warrant-membership.timer.j2:8`) | `PUT /api/groups/{id}`, fresh read per group | **5** | — (warrant files are the source; both sites compute the same membership) | `netbird-c5-warrant-membership-both-sides` |
| N10 | `platform_admin.rs:1466,1492` `apply_mesh` | `goat admin platform-admin grant\|revoke` on an ungoverned scope | `PUT /api/groups/{id}`: add, verify, remove | **X6** | No ledger kind: NetBird keeps membership as one `group_peers` row per pair, and a group save writes only the pairs it adds (`AddPeerToGroup`, `ON CONFLICT DO NOTHING`), never one the site already holds, so a removal at one site is not undone by an edit at another (measured, §11) | `netbird-x6-group-remove-at-a-edit-at-b` |
| N11 | `crates/goat-cli/src/cmd/members.rs:827,858,882` `run_move` | `goat members move --apply` | `PUT /api/groups/{id}` built from the plan-time snapshot | **X6** | as N10; the PUT re-reads the group first | `netbird-x6-group-remove-at-a-edit-at-b` |
| N12 | `lifecycle-sweep.py:1371` (hold record to `/var/lib/peerview/hold-records.jsonl`, host-local `flock`), `:1373 → 705`, `:1385,1447 → 723` | `lifecycle-sweep.py --apply --lane quarantine` (manual) | JSONL append; `PUT /api/groups/{id}` into `<SITE>-PROBATION-<role>` and out of every prior group | **X6** | The hold is ledger kind `netbird.hold` (peer, prior groups, probation group): built in the guard; the lane's call to `goat_netbird_hold` in place of the JSONL record is designed, not built (design §5 B3) | `cross-c3-hold-at-a-release-at-b` |
| N13 | `lifecycle-sweep.py:1580,1698,1702` (groups), `:1585,1695,1707` (JSONL) | `--lane release`, run by the onboard-runner `ops/onboard-runner/runner.go:448` from console C17 | `PUT /api/groups/{id}` back into prior groups; JSONL rewrite | **3** | A `reinstate` row naming the hold (X14), `goat_netbird_hold_release`: built in the guard; the lane's call to it is designed, not built | `cross-c3-hold-at-a-release-at-b` |
| N14 | `ops/scripts/external-service-finish.py:612` | `external-service.yml` | `PUT /api/groups/{id}`, fresh read | **5** | — | `netbird-c5-declared-state-hub-only` |
| N15 | `ops/ansible/netbird-acl-cutover.yml:649,693,720,820,839,1204,1214` | playbook | `POST`, `PUT` (full body), `DELETE /api/policies…`; `DELETE /api/groups/{id}` on teardown | **5** | A cut-off site may `PUT` existing policy ids only; `POST` and `DELETE` wait for heal (§9 D8) | `netbird-c5-policy-regenerate-no-duplicates` |
| N16 | `ops/ansible/netbird-acl-bootstrap.yml:195`; `zagros-bootstrap.yml:151`; `zagros-prod-bootstrap.yml:288` | standup | `POST /api/groups` | **5** | A cut-off site creates no group: `netbird-acl-bootstrap.yml -e cut_off=true` refuses a missing group with GB-295 before any write; the create waits for heal (hub only) | `netbird-c5-declared-state-hub-only` |
| N17 | `goat-coredns.yml:246,271,346,370`, `mesh-coredns.yml:119,146`, `mgmt-host-dns.yml:132`, `nethost-dns.yml:66`; `ops/relay/deploy-relay.sh:234,240` | playbooks; relay deploy | `POST`, `PUT /api/dns/nameservers[/{id}]` | **5** | as N15 | `netbird-c5-declared-state-hub-only` |
| N18 | `ops/scripts/netbird-service-identities.py:356,361` | `--mint`, at standup | `POST /api/users` (service user), `POST /api/users/{id}/tokens` | **1** | — | `netbird-c1-service-user-both-sides` |
| N19 | `netbird up --setup-key` on every enrolling device, from a key goat minted (N1, N2, P10); `admin.rs:3207` PQC toggle re-login | client | gRPC Login | **X15** | Serial kept from going down and converged on the highest any site served, and a per-key usage view (rule X15: designed, not built; what makes management push maps after heal is an open question) | `netbird-x15-enrol-both-sides-serial` |

Not in the table: test harnesses that write NetBird SQL directly (`ops/wave3/*`,
`ops/wave-33/tier-4b/inchworm.sh`, `ops/ansible/cgnat-validation.yml:223,311`).

---

## 6. Kratos and Hydra writes made by goat outside the console

The portal makes no Kratos or Hydra write (`ops/goat-zenoh-portal/internal/kratosadmin/client.go:123,155`
are GETs). goat-cli reaches Kratos with curl over SSH; `goat admin role set|deactivate|reactivate`
and `goat admin platform-admin revoke` call the console machine API (C43, C44).

Replicated, per `ops/ansible/roles/ory-narrow-repset/defaults/main.yml:65-77`: Kratos
`identities`, `identity_credentials`, `identity_credential_identifiers`, `identity_credential_types`,
`identity_recovery_addresses`, `identity_verifiable_addresses`, `networks`; Hydra `hydra_client`,
`hydra_jwk`, `networks`. Excluded (`:86-113`): every self-service flow table, `sessions`,
`session_devices`, `courier_messages`, and every `hydra_oauth2_*` table. Recovery and verification
tokens and codes are on neither list and are not replicated.

| # | Surface (file:line) | Trigger | Call | Tables | Class | Change | Scenario |
|---|---|---|---|---|---|---|---|
| K1 | `crates/goat-cli/src/cmd/admin.rs:6981` (`provision_ory_native` `:6797`) | `goat admin onboard <h> --native` | `POST /admin/identities` | Kratos identity tables | **4** | as C41 | `kratos-c4-same-email-both-sides` |
| K2 | `admin.rs:6876 → 6910` (`identity_resync_patch` `:6742`) | same verb, identity exists | GET, then JSON `PATCH` of traits and metadata | `identities` | **2** | owner as C46 | `kratos-c2-trait-edit-owner-only` |
| K3 | `admin.rs:6688` `mint_recovery_link` | same verb with a passkey | `POST /admin/recovery/link` | recovery flow and token (local) | **X13** | as C42 | `kratos-x13-recovery-link-other-site` |
| K4 | `admin.rs:8131 → 8170` (`revoke_ory_identity` `:8111`, from `revoke_one` `:7912`); `ops/scripts/offboard.sh:122` | `goat admin onboard <h> --revoke --native` | JSON `PATCH /state` = `inactive` | `identities.state` | **3** | ADR 1193 `kratos.identity` | `kratos-c3-deactivate-at-a-edit-at-b` |
| K5 | `admin.rs:8156` | same verb, `--purge` | `DELETE /admin/identities/{id}` | `identities` + cascades | **3** | ADR 1193 `kratos.identity.deleted` | `kratos-c3-delete-at-a-edit-at-b` |
| K6 | `crates/goat-cli/src/cmd/members.rs:939 → 1172` (`apply_identity_leg`) | `goat members move` | GET; a JSON `PATCH` adding the target group, read back; then a JSON `PATCH` swapping groups and markers | `identities.metadata_public`, `traits` | **X6** | as C43; the move adds the target group first and reads it back, and fails before removing anything, naming `goat-reinstate-identity --group`, when a removal held it | `kratos-x6-group-remove-at-a-edit-at-b` |
| K7 | `ops/scripts/ory-group-mirror.sh:19,38,44` | manual, `APPLY=1` | Bulk JSON `PATCH` of the whole `metadata_public`, `test`-guarded | `identities.metadata_public` | **5** | — (hub only, after heal) | `kratos-c5-bulk-backfill-hub-only` |
| K8 | `ops/identity/backfill-aff-trait.py:266`, `backfill-verified-addresses.py:194`, `backfill-authz-traits-to-metadata.py:158`, `backfill-vendor-to-org-trait.py:134` | manual one-shots | JSON `PATCH` | `identities`, `identity_verifiable_addresses` | **5** | — | `kratos-c5-bulk-backfill-hub-only` |
| K9 | `ops/ansible/operator-onboard.yml:1262` | Ansible onboard | `POST /admin/identities` | Kratos identity tables | **4** | as C41 | `kratos-c4-same-email-both-sides` |
| K10 | `operator-onboard.yml:1396` | Ansible onboard | `POST /admin/recovery/link` | recovery flow and token (local) | **X13** | as C42 | `kratos-x13-recovery-link-other-site` |
| K11 | `operator-onboard.yml:2290,2309` | Ansible revoke, `--purge` | `PATCH /state`; `DELETE /admin/identities/{id}` | `identities` | **3** | ADR 1193 | `kratos-c3-deactivate-at-a-edit-at-b` |
| K12 | `ops/ansible/operator-tier-onboard.yml:331` | playbook | JSON `PATCH` adding to `metadata_public/groups` | `identities.metadata_public` | **2** | owner as C46 | `kratos-c2-trait-edit-owner-only` |
| K13 | `ops/ansible/roles/ory/tasks/bootstrap-admin.yml:9` | ory role, bootstrap admin (a founder site only) | `POST /admin/identities` | Kratos identity tables | **5** | — (standup, hub only) | `kratos-c5-bulk-backfill-hub-only` |
| K14 | `ops/scripts/revoke-stale-consent.sh:65-73,87-90`; `roles/ory/tasks/main.yml:575` | manual; ory role | `DELETE /admin/oauth2/auth/sessions/consent?subject=…`; `DELETE /admin/oauth2/tokens?client_id=…` | `hydra_oauth2_flow`, `_access`, `_refresh` (not replicated) | **X11** | Ledger kind `hydra.consent` in the `hydra` database | `hydra-x11-consent-revoke-reaches-b` |
| K15 | `ops/ansible/external-service.yml:402,412,441,460`; `ops/ansible/grafana-oidc-client-at-hub.yml` (a joining site's Grafana client, `grafana-<site_id>`, written at the hub); `ops/ansible/dashboard-oidc-client-at-hub.yml` (a joining site's NetBird dashboard client, `netbird-dashboard-<site_id>`, a public client with that site's management audience, written at the hub through `roles/netbird-dashboard/tasks/oidc-client.yml`); `ops/ansible/site-oidc-client-at-hub.yml` (a joining site's isitup, consistency-console, relay-health or compliance-proxy client, `<surface>-<site_id>`, written at the hub through `roles/site-oidc-client-at-hub`); `zagros-prod-oidc-clients.yml:164,215`; `trust-sandbox-oidc-client.yml:104`; `roles/panoscope/tasks/main.yml:365`; the `*-oidc-client` roles (`netvis`, `microscope`, `grafana`, `minio`, `oauth2-proxy-id-console`, `openobserve`, `herd`, `forgejo`, `oauth2-proxy-dashboard`, `isitup`), `oauth2-proxy-surface`, `netbird-dashboard`, `relay-health` | ansible, per deploy | GET, then `POST /admin/clients` or full `PUT /admin/clients/{id}`; `PUT …/lifespans`; `DELETE` | `hydra_client` | **5** | — (declared in group_vars; one site, replicates) | `hydra-c5-client-declared-state` |

`ops/scripts/operator-idp-enroll.sh:134,162` writes the separate operator IdP Kratos (port 4436,
own Postgres on 5436), which is not replicated and not in scope.

---

## 7. Scripts that open the SQLite files directly

Three scripts write and eight read. After step A each one reads Postgres or calls the portal or
console API; a script never writes a replicated table directly, because it would bypass the
`owner_site` check.

| # | Script | R/W | Tables | Trigger | Class | After step A |
|---|---|---|---|---|---|---|
| S1 | `ops/scripts/backfill-invite-recipients.py:148` (write `:203-206`) | write | `onboard_invites` | manual, `--apply` | **5** | One-shot SQL at the hub |
| S2 | `ops/goat-id-console/scripts/retro-backfill.py:265` (writes `:303-304`, `:376-381`) | write | `onboard_proposals` | manual, `--apply` | **5** | as S1 |
| S3 | `ops/goat-zenoh-portal/cmd/pubsub-export/main.go:33,45` | opens read-write; `registry.Open` runs the schema statements | all | manual | **5** | Read-only DSN; no migration from a CLI |
| — | `ops/scripts/reap-orphans.py:87,111` | read | `onboard_proposals`, `slots` | manual | — | Postgres or API read |
| — | `ops/scripts/sync-slot-anchors.py:62` | read | `slots` | manual (writes `group_vars/*/zenoh-lazy-storage.yml`) | — | as above |
| — | `ops/goat-id-console/scripts/slot-identity-backfill.py:81` | read | `slots`, `onboard_proposals` | manual | — | as above |
| — | `ops/zenoh-trial-peers/budget-notify/budget-notify.py:92` | read | `slots` | timer (`roles/budget-notify`) | — | as above |
| — | `ops/identity/register-drift.sh:92,97` | read | `onboard_proposals` | manual | — | as above |
| — | `ops/ansible/roles/goat-zenoh/tasks/main.yml:193` | read | `slots` | ansible preflight | — | as above |
| — | `ops/identity/identity-usage.py:52,74-80` | read | `onboard_proposals` | manual | — | as above |
| — | `ops/scripts/rosenpass_revoke_and_reinvite.py:341-346` | read | `onboard_proposals` | manual | — | as above |

`ops/relay/health/registry-wal-signals.py` (`os.stat` at `:72-89`) and
`ops/compose/goat-obs/prometheus/rules/registry-wal.yml` open no database; both are deleted with
step A (design §5 A1).

---

## 8. Paths that fit no class, and the rule for each

**Plain:** each shape below, placed in the nearest class, would still lose a write or bring a
revoked thing back after a partition. X2, X4 and X14 affect paths classed 2 or 3 above; the
other twelve are the class of the 31 paths marked X. Each rule below turns the shape into one of
the five classes, or adds a rule the design does not yet state.

| # | Shape | Paths | What goes wrong across a partition | Rule |
|---|---|---|---|---|
| X1 | A credential stored in a column and rotated in place | P6 | A rotates a leaked key; B, cut off, writes any column of the same `vendors` row (P3-P5, P34, P35). Spock replicates the whole new row, so B's later commit puts the old key hash back at both sites | Credentials are rows: `vendor_api_keys` insert-only (class 1); retiring a key is a class 3 ledger row. The `vendors` row holds no secret |
| X2 | A revoked slot returns to the pool by an in-place `UPDATE`, and reuse clears `revoked_at` | P8, P11 (`slots.go:413,435`, `:229`) | The revoke clears `assigned_to` on a row the owner keeps stamping (P7, P14-P16), so last-write-wins undoes it. Reuse hands the same anchor, which is the certificate CN, to a new tenant while the old leaf is still valid | Each claim gets an `assignment_id` (xid); the revocation is a ledger row naming the `assignment_id`. Only the range owner reuses a slot, and only after the revocation is in its ledger and the old leaf has expired or is on the CRL |
| X3 | An invariant across rows, checked at write time | P9 quota (`machine_enroll.go:234`), P30 last admin (`govern.go:142`), C16 one pending action (`actions.go:171`), C33 no parent cycle (`orgstore/store.go:552`) | Each site checks only its own rows; together they exceed a quota, remove every admin, queue two reissues or form a cycle | Keep the local check. Add each invariant as a query in `value_collisions`, so a violation after heal is in the resolution queue. Never auto-undo |
| X4 | Partner slot blocks are fixed `idx` ranges | P1 partner path (`internal/api/handlers.go:472-490`, `zenoh_partner_slot_blocks`) | Per-site ranges and partner blocks cut the same `idx` space; a block no single site owns is claimed from both sides | Split each partner block into per-site sub-ranges: `slot_ranges(site, lane_set, lo, hi)`. The router render is unchanged because it pre-renders every slot in the block |
| X5 | A revoke that acts only on what this site can list | P11 `CutMachine` (`netbirdkeys.go:353`); N5 `revoke_one` (`admin.rs:7872,7898`); the design §6 case "a revoke at A while B reissues the key" (N2) | A key minted or a peer enrolled at the other site during the partition has a different NetBird id. ADR 1193 keys its ledger on row ids, so those rows survive the heal | Record the revocation against the subject and re-run the cut when the ledger row arrives at each site, as ADR 1193 decision 4 does for sessions. The guard refuses a new key whose name matches a revoked subject. Built: kind `netbird.subject`. A subject is one of three forms, checked by a ledger constraint on every row however it arrives: an operator stem `peer-<handle>[-<org tag>]-<goatnet>`, the anchor `belongs_to` uses (`ops/identity/peer-name-grammar.yaml`), or a machine key stem `machine-<handle>`, each matching a name that is the stem or starts with the stem and `-`; or `=<name>`, matching that exact name (a machine renamed to its bare handle, which `CutMachine` also cuts). Any other subject (`peer`, `peer-<handle>`, a blank, a bare word) is refused. The recording step records every form a principal's names take: both the tagged and the untagged stem when the org tag is the handle; for a machine, its key by exact name (`=machine-<handle>`, since one machine's handle can begin another's), its peers by the key stem, the match `CutMachine` uses, and its bare handle. Recording is refused in a transaction under REPEATABLE READ or SERIALIZABLE, whose snapshot cannot see a key that commits while the cut waits. A peer renamed out of every form while the sites are cut off is out of reach, as it is for the one-site selector: a peer carries no setup key id to tie it back. `goat_revoke_netbird_subject(subject, actor)` records it once and returns 1, or 0 when it already stood. Recording, and the row landing at any site, waits for peers and keys being written there to commit, then deletes the subject's peers and revokes its keys there. While it stands, a local new key or peer of the subject, or a rename into it, is refused; a replicated key of it is stored revoked and a replicated peer dropped, so every site ends with no usable key and no peer of the subject. A subject recorded and then reinstated at one site while the sites are cut off leaves the other site's cut in place and this site's rows kept; drift-watch reports the difference, and recording and reinstating the subject again after heal makes the sites equal. `goat_reinstate('netbird.subject', subject, actor)` is the re-grant; a revoke the reinstating site had not seen still stands. The kind is staged, made live by `spock-mesh-peering` once each peer's guard accepts it; `revocation-guard/netbird-subject-remove.sql` is the step before rolling a site back to a guard without it, and a site whose guard is replaced without it turns the kind off by itself and stops enforcing it. A site whose `peers` and `setup_keys` have no `name` column records no subject. The offboard and the portal's machine cut do not call it yet: they act through the NetBird API, and the step that records the subject from them is designed, not built. Measured by `cross-x5-revoke-at-a-mint-at-b` and `cross-c3-offboard-at-a-reissue-at-b`, which record the subject as that step would |
| X6 | A privilege removed by editing a row or list other writes also rewrite | P12 `network_admin`; C43, K6 `metadata_public.groups`; N6 `users.role`; N10, N11 group membership; N12 a hold, which is a group removal | Removing a privilege is a revocation stored as a field edit; a concurrent write of the same row at the other site restores it. NetBird's `SaveUserLastLogin` is a full-row save on every login (ADR 1193 context), so a demotion is undone by the next login at B. ADR 1193 covers `setup_keys.revoked`, `users.blocked`, `identities.state` and deletes of peers, keys and identities only | Privilege removals are class 3: ledger kinds `portal.network_admin`, `kratos.identity.group`, `netbird.user.role`, `netbird.hold`, each with a guard that refuses re-adding without a `reinstate`. An extension of ADR 1193. Only an explicit `reinstate` re-grants: a write that carries the privilege back, local or replicated, stays under the revocation, since a whole-row save of a stale read (NetBird's login, a dashboard page loaded before the demotion) looks the same as a grant. Built for NetBird roles: kinds `netbird.user.role` and `netbird.user.role.<role>` (auditor, network_admin, admin) cap a user at the role a demotion left them, roles ordered by the permissions NetBird gives each, owner included (an owner who hands ownership on is capped at the role kept, and a local transfer of ownership to a capped user is refused); `goat_reinstate_netbird_role` is the re-grant. A cap lowers an owner like any other role, so a demotion always holds; a transfer to a user that crosses that user's demotion at another site leaves the account with no owner. `goat_netbird_role_report()` lists such accounts and every user held above a cap; `spock-drift-watch` publishes both counts per peer and `NetBirdAccountOwnerCount` (critical) and `NetBirdRoleHeldAboveCap` alert on them. NetBird refuses a transfer while an account has no owner, so the repair is a person's decision: `goat-reinstate-netbird-role --set-owner` (`goat_netbird_set_owner`) lifts that user's caps and makes it owner, refused while the account has an owner and for a service or blocked user; NetBird management at that site is then restarted, as `goat-netbird-owner-promote.yml` does. The re-grant is the privileged host step `goat-reinstate-netbird-role` (`revocation-guard/reinstate_netbird_role.py`, installed by `spock-mesh-peering` on each NetBird site host), which calls `goat_reinstate_netbird_role` and writes no role. The grant paths read the role back, since NetBird answers a write the cap lowered with success: `goat admin platform-admin grant` reads the role and block back and fails its NetBird step naming that step (`--unblock` after a full revoke), and `netbird-admin-reconcile` logs the person as `HELD`, not `PROMOTED`, and publishes `netbird_admin_reconcile_held_by_revocation`. Built. A ledger kind added after the first release is staged: a site records it only while every peer's guard accepts it, re-checked on every `spock-mesh-peering` run, which fails when a peer records a kind the site's guard does not accept; `revocation-guard/netbird-role-caps-remove.sql` is the step before rolling a site back to a guard without the role kinds; a site whose guard is replaced without it turns the role kinds off by itself, since the older apply does not act on them. Built for Kratos login groups: kind `kratos.identity.group`, subject `<identity id>/<group>`, recorded when a local write takes a group out of `metadata_public.groups`; the guard stores every later write of the identity, local or replicated, without a group whose removal stands, and a removal from another site takes the group off when its ledger row lands. A removal does not end the person's sessions. `goat_reinstate_identity_group` is the re-grant, through the privileged host step `goat-reinstate-identity --group` (`revocation-guard/reinstate_identity.py`, installed by `ory-narrow-repset` on each Kratos site host), which writes no group. The grant paths read the groups back: the console answers 409 naming that step (`goat admin platform-admin grant` fails its Ory step with that message), and `goat members move` adds the target group before it removes the old one, so a held target fails the move with nothing removed. A change Kratos accepted is finished at the console whatever its read-back says: sessions are revoked as asked and operator keys are checked; one whose read-back failed is answered `landed_unread`, which `grant` reports as landed with its read-back failed. The guard matches group names as exact strings in the `groups` array, the form every reader of the groups uses. A whole-row save at a site built from a read taken before a replicated grant arrived drops that group, and is recorded as its removal; the next grant of it is held, naming the reinstatement. A removal made at a site before the kind is live there is not recorded. The kind is staged, made live by `ory-narrow-repset` on every run once each peer's guard accepts it; `revocation-guard/kratos-identity-group-remove.sql` is the step before rolling a site back to a guard without it; a site whose guard is replaced without it turns the kind off by itself, since the older apply does not act on it. NetBird group membership (N10, N11) needs no kind: it is one `group_peers` row per pair, which another site's group save never rewrites, measured by `netbird-x6-group-remove-at-a-edit-at-b` Built for NetBird holds: kind `netbird.hold`. `goat_netbird_hold(peer, groups, probation group, actor)` records one row per group the peer is held out of, subject `<peer id>/<group id>`, and one for the probation group it is kept in, `<peer id>/+<group id>`. Every call records new events, so a release at the other site that saw only an earlier hold does not end a later one; a ledger check refuses a hold subject of any other shape, and recording is refused under REPEATABLE READ or SERIALIZABLE. Recording, and the rows landing at any site, wait for group saves in flight there to commit, take the peer out of each held group and put it in the probation group where the peer and the group exist; while the hold stands, a write putting the peer back in a held group, local or replicated, is dropped rather than refused, so the rest of a group save stands, and a delete or move of the peer's probation row, local or replicated, is written back when its transaction commits if the peer and the group still exist, so a release at one site that crossed a new hold at the other cannot leave the peer in probation at one site only. `goat_netbird_hold_release(peer, actor)` is the release (rule X14): it names the hold events this site holds and returns the groups to put the peer back into; a hold the releasing site had not seen still stands. The kind is staged, made live by `spock-mesh-peering`; `revocation-guard/netbird-hold-remove.sql` is the step before a rollback, and a site whose guard is replaced without it stops enforcing the kind. `lifecycle-sweep.py` does not call it yet: its quarantine and release lanes still record the hold in a host-local JSONL file, and recording the hold through these functions is designed, not built. Measured by `cross-c3-hold-at-a-release-at-b`, which records the hold as the lanes would |
| X7 | A record edited by its subject, not by a site | P18, P20, P21, P23: the org's own API key, accepted at whichever site it reaches | Class 2 with a site owner refuses the org's own edits at the other site | Class 2 ownership may be held by a principal. A subject-owned row accepts the subject's writes at any site; a conflict needs the same credential used on both sides at once, and lands in `spock.resolutions` |
| X8 | Writes made automatically at every site with random ids | P38 govern reconcile; P28 `EnsureOrgMultipubPool` | Both sites nominate the same first member under two `gadm-<hex>` ids, or mint two pool handles for one org; the losing pool's topics have no pool after heal | Ids of derived rows are a hash of their inputs (`gadm-` = hash(org, identity); `pool_handle` = hash(salt, org)), so both sites write the same row |
| X9 | A runtime write to a row that also holds an admin decision | P35 digest backfill; C24 installer reports; P34 until it moves | The F-573 shape inside portal and console: a routine write at the cut-off site carries the whole row and undoes the other site's admin write | Runtime writes go to per-site tables (`portal_local`, `console_local`); replicated admin rows are written only by admin paths |
| X10 | State changed by a read or a timer at every site | C15, C19, C22 | Every site makes the transition on its own, and a GET at a non-owner site writes an owned row | Time-derived status is computed at read (`expires_at < now()`), never stored; reapers act only on `owner_site = current_site()` |
| X11 | A revocation whose effect lives in an unreplicated table | C47 Kratos sessions; K14 Hydra consent and tokens | The delete runs at one site; sessions and OAuth2 tokens at the other site stay valid. ADR 1193 ends sessions only as a side effect of `kratos.identity` | Ledger kinds `kratos.sessions` and `hydra.consent` whose arrival re-runs the delete at that site. Built for Kratos sessions: kind `kratos.sessions`, subject `<identity id>`, recorded at the origin when a delete removes sessions of an identity that still exists: Kratos's admin revoke-all, expired rows included. Kratos's expiry cleanup, the one statement that selects sessions by `expires_at`, removes only expired rows and records nothing; a single revoke sets `active = false`; an identity's delete or deactivation ends its sessions under its own kind. When the row lands at a site, every session the identity holds there ends, including one started while the sites were cut off; an import of the event (`goat_revocations_merge`) counts as its arrival. A later re-apply ends only sessions issued up to the latest revoke, comparing the revoking database's clock with this site's Kratos clock, so under clock skew it can end a login made just after the event arrived. The kind is staged, made live by `ory-narrow-repset` once each peer's guard accepts it; `revocation-guard/kratos-sessions-remove.sql` is the step before rolling a site back to a guard without it, and a site whose guard is replaced without it turns the kind off by itself. Hydra consent: designed, not built |
| X12 | A merge that rewrites many rows | C35 | Merging X into Y at A and Y into X at B leaves a cycle of absorbed orgs; unmerge deletes aliases the other site still uses | Org merge and unmerge are refused while any `orgs` subscription is not `replicating`. A merge resolves a class 4 collision, which exists only after heal, so a cut-off site loses nothing it needs. This is the one write not available to a cut-off site |
| X13 | A credential handed to a person that only one site can redeem | C42, K3, K10 | A welcome link minted at A fails at B's Kratos, before and after heal | The link URL names the issuing site's host; the outbound mail queue (step 7) records the site; `GET /onboarding/{id}/welcome` stops minting on read |
| X14 | Revoke and reinstate at two sites, ordered by clock | Every class 3 path, including C17 and N13: `goat_revoked` takes the latest event by `ORDER BY at DESC, id DESC` (PR #1538, `ops/postgres/spock/revocation-guard/netbird.sql:67-71`) | A revoke at A and a reinstate at B while cut off are ordered by the two sites' clocks | A `reinstate` row names the revoke event ids it cancels. A subject is revoked while any revoke event is not named by a reinstate. Set membership, no clock **Resolved in code** 2026-10-29 by PR #2077: a reinstate row carries `cancels uuid[]`, and `goat_revoked` is set membership with no timestamp. |
| X15 | A counter on a shared row | N19: `accounts.network_serial` (bumped by every group, policy, nameserver and peer change and every enrolment; `IncrementNetworkSerial` `sql_store.go:3378`); `setup_keys.used_times` | Both sites increment from the same value and last-write-wins keeps one. The serial can then go backwards for peers at the other site, and the client ignores any network map whose serial is below the one it holds (NetBird `client/internal/engine.go`, `e.networkSerial > serial`); a map with an equal serial is taken. A one-off key can enrol a peer at each site | Designed, not built: (a) a BEFORE UPDATE trigger on `accounts`, enabled ALWAYS, keeps `network_serial` from going down at a site. Alone it does not converge: last-writer-wins drops an incoming update older than the local row without firing a trigger, so a site that wrote last with a lower serial keeps it, and the sites differ for good. (b) A table `goat_network_serial_served(site, account_id, serial)`, one row per site, written by each site only for itself, so its rows never conflict, in the `netbird_mgmt` set. (c) When another site's row lands, a trigger enabled ALWAYS raises the local `network_serial` to the highest any site served, under the replica role so the raise does not replicate; both sites end on that value. Open question: a write that arrives by replication does not make that site's management push network maps, so after heal a peer learns the other site's changes only at the next change its own management makes; what makes each site's management push after heal is not designed. Peers enrolled from one key above its `usage_limit`: a view over peers per setup key, feeding the resolution queue as `value_collisions` does for the console and portal stores; the NetBird store has no such view (designed, not built) |

Measured by the partition harness (PR #2083), not covered by a rule above: Kratos rewrites an
identity's credential rows with fresh ids on every admin write, so C41, C44, K4 and K11 at two
cut-off sites never converge (F-590);
N15 POSTed a missing warrant policy at each cut-off site (F-591). **Built** 2026-11-14:
`netbird-acl-cutover.yml -e cut_off=true` only `PUT`s existing policy ids, and refuses with GB-295,
before any write, a run that would create or delete a policy; the scenario models that mode.

Found in passing, not an island-mode issue: `update_group_peers`
(`crates/panoscope-core/src/netbird.rs:564`) sends only `{name, peers}`, and NetBird sets
`resources` to empty when the field is absent (fork
`management/server/http/handlers/groups/groups_handler.go:152`), so N6, N9, N10 and N11
erase any network resources attached to the group they edit.

---

## 9. What the design doc stated wrongly

All twelve were applied to `island-mode-multi-writer.md` §2.1, §3, §6, §7 and to ADR 1165 on 2026-10-29. The table stays as the record of what changed.

| # | Design doc says | Code shows | Change to the design |
|---|---|---|---|
| D1 | §3 class 1: slots are new rows from a per-site range | Slots are pre-baked; a claim is an `UPDATE` (`slots.go:76,229`) | Slot claim is class 2 with the range owner as owner; pool initialisation is class 5 (P1, P36) |
| D2 | §3 class 3, NetBird: "disable/delete peer, remove group membership"; console: "mesh hold" | ADR 1193 has no kind for group membership, user role or holds; a hold is a group removal (N12) | Add the X6 ledger kinds to ADR 1193's scope before class 3 is turned on |
| D3 | §3 class 4: `topics(vendor, key_pattern)` | The pair is owned by one org; a hashed id makes two registrations one row | Topic create is class 1 with a derived id (P19) |
| D4 | §3 class 2 lists "runner claims and leases"; §3.2 lists "runner lease columns" as local | A runner at each site would each win the CAS on its own copy and mint twice (C7) | Leases stay on the replicated row; what prevents a double mint is the `owner_site` filter on every claim |
| D5 | §3.2: `govern_meta` local | Its marker gates a one-time migration of `govern_admins` (P38); local, every site runs it once | `govern_meta` replicates, and the migration's ids are derived (X8) |
| D6 | §3.2: `vendor_progress` and `vendor_topic_activity` local | Both have `REFERENCES vendors(prefix) ON DELETE CASCADE` (`internal/registry/schema.sql:184,205`); a foreign key cannot cross databases. `vendor_topic_activity` has had no writer since `internal/registry/progress.go:233` | Drop the FK on `vendor_progress`; drop `vendor_topic_activity` instead of moving it |
| D7 | §7: "Classes 1-3 and 5 do not depend on timestamps" | Class 3 orders by `at` (X14); class 5's `network_serial` is a counter (X15) | Adopt the X14 and X15 rules, or state the dependency |
| D8 | §3 class 5: warrant ACL policies "regenerate locally while cut off" | `netbird-acl-cutover.yml:646` POSTs a missing policy and NetBird assigns the id; two sites regenerating create two copies | While cut off, regeneration only `PUT`s existing ids; `POST` and `DELETE` run at the hub after heal. **Built** 2026-11-14: `netbird-acl-cutover.yml -e cut_off=true` (GB-295) |
| D9 | §2.1: 10 scripts open the files, 2 write | 11 open them and 3 write (`pubsub-export` runs migrations); 2 of the 10 open nothing | §7 of this document |
| D10 | ADR 1165 Evidence: onboarding writes a NetBird setup key from the console (`onboard_api.go`, `onboard_actions.go`) | The console never writes NetBird; the onboard-runner runs `goat admin onboard --native`, which does (N1) | The harness (design §6) runs the onboard-runner and goat-cli as the NetBird writers |
| D11 | §3 has no Hydra row | `hydra_client` is replicated and declared (K15); consent and tokens are not replicated (K14) | Add Hydra: clients class 5, consent revoke X11 |
| D12 | §6 harness: portal, console, NetBird management and Kratos on each node | The double-claim case (C7) needs two onboard-runners | Add an onboard-runner per node |

---

## 10. Harness scenarios

Each name below is one case in the partition harness (design §6). Every case writes at site A
and site B with the subscriptions disabled, re-enables them, and passes when drift-watch reports
every table equal, every exception is in the resolution queue, and no slot, key or identity is
issued to two subjects.

| Scenario | Proves rows | Pass condition beyond the common one |
|---|---|---|
| `portal-c1-topic-create-both-sides` | P19 | One `topics` row |
| `portal-c1-same-topic-both-sides-loss-reported` | P19 | Where last-write-wins replaced a row on heal (a `spock.resolutions` `insert_exists` or `update_update` row whose two versions differ), drift-watch reports a loss for that table at each site, though its compare reports the sites equal |
| `portal-c1-schema-upload-both-sides` | P22 | Both versions present; schema bytes readable at both sites |
| `portal-c1-access-request-both-sides` | P24 | Two request rows |
| `portal-c1-grant-both-sides` | P26 | Two grant rows |
| `portal-c1-govern-nominate-both-sides` | P29 | Both nominations present |
| `portal-c2-slot-claim-both-sides` | P1, P14-P16 | Each claim is from its own site's range; no anchor assigned twice |
| `portal-c2-enrolment-owner-only` | P9, P15 | An enrolment asked at a site that does not own the slot is refused; the owner's enrolment record stands at both sites (design [island-mode-multi-writer.md](island-mode-multi-writer.md) §5.2, version 10) |
| `portal-c2-slot-claim-off-range-refused` | P1, P14, P16 | A claim of a slot in the other site's range, a change of that site's slot's identity and of its lifecycle class, each asked at the site that is not the slot's stored owner, are refused there; the owner's slot is unchanged by them at both sites (design [island-mode-multi-writer.md](island-mode-multi-writer.md) §5.2, version 12) |
| `portal-c2-custody-restamp-by-hub` | P15 | A custody re-stamp at a site that is not the hub is refused; the hub's re-stamp overrides the owner's enrolment within one assignment, at both sites |
| `portal-c2-restamp-after-reallocation` | P15 | A re-stamp of an assignment the owner has since revoked and re-allocated is not applied; the new assignment's record stands |
| `portal-c2-vendor-edit-owner-only` | P3-P5 | The non-owner edit is refused |
| `portal-c2-collect-once-both-sides` | P7 | One collection; the second site refuses |
| `portal-c2-machine-enroll-both-sides` | P9 | Two machines on two anchors |
| `portal-c2-budget-edit-owner-only` | P17 | The non-owner edit is refused |
| `portal-c2-decide-off-owner-refused` | P25, P32 | The non-owner decision is refused |
| `portal-c3-offboard-at-a-edit-at-b` | P8 | Org revoked at both sites after B's edit |
| `portal-c3-grant-revoke-both-sides` | P27 | Grant revoked once in effect, two ledger rows |
| `portal-c4-alias-both-sides` | P1 | One queue entry for the alias |
| `portal-c4-prefix-both-sides` | P2 | One queue entry |
| `portal-c4-probation-hold-both-sides` | P31 | One queue entry |
| `portal-c5-slot-pool-init-once` | P36 | Pool rows identical; no exception |
| `portal-c5-boot-migration-once` | P37, C30, C37 | Migration applied once |
| `portal-c5-affiliation-repair-hub-only` | P13 | Repair runs at the hub only |
| `portal-c5-affiliation-repair-off-hub-refused` | P13 | The grant half of the repair asked away from the hub is refused there; the hub's repair stands at both sites (design §5.2, version 12) |
| `portal-c5-acl-render-after-heal` | P42 | Router config equal at both sites |
| `portal-x1-rotate-at-a-edit-at-b` | P6 | Old key refused at both sites |
| `portal-x3-quota-both-sides` | P9 | Over-quota custodian in the queue |
| `portal-x3-remove-last-admins-both-sides` | P30 | Zero-admin org in the queue |
| `portal-x5-revoke-at-a-mint-at-b` | P11 | B's key and peer cut after heal |
| `portal-x6-network-admin-remove-at-a-edit-at-b` | P12 | `network_admin` off at both sites |
| `portal-x7-subject-edit-either-side` | P18, P20, P21, P23 | The org's edit accepted at the non-creating site |
| `portal-c1-leaf-quarantine-after-range-move` | P43, P44 | A leaf minted at A for a slot in A's range; the hub moves the range to B; B does not hand the slot out until the leaf's `not_after` |
| `portal-c2-carriage-generation-owner-only` | P47, P48 | Only the pod's owner site numbers a generation; the pod is never served a number lower than one it holds |
| `portal-c1-carriage-rule-both-sides` | P50, P54, P56 | Both rules present |
| `portal-c4-org-rule-both-sides` | P51 | The second org rule for one org is in `value_collisions` |
| `portal-c2-carriage-rule-edit-owner-only` | P52, P57 | The non-owner accept, extend and opt-out are refused |
| `portal-c3-carriage-revoke-at-a-extend-at-b` | P53 | Rule revoked at both sites after B's extend |
| `portal-c5-carriage-expiry-both-sides` | P55 | Both sites archive the same rule; no row in `spock.resolutions` differs |
| `portal-c1-ledger-line-both-sides` | P59 | One row for a line sent to both sites |
| `portal-c2-local-rule-decide-owner-only` | P60 | The non-owner decision is refused |
| `portal-x8-first-multipub-both-sides` | P28 | One pool handle |
| `portal-x8-govern-reconcile-both-sides` | P38 | One nomination row |
| `portal-x9-runtime-write-vs-rekey` | P34, P35 | Rekey survives B's runtime writes |
| `console-c1-invite-mint-both-sides` | C12, C38 | Two invites |
| `console-c1-reactivation-request-both-sides` | C21 | One request row |
| `console-c1-negative-pair-both-sides` | C36 | One override row |
| `console-c2-decide-off-owner-refused` | C4-C6, C9, C20 | The non-owner transition is refused |
| `console-c2-claim-both-runners` | C7, C8, C18 | One runner claims; one setup key and one identity minted |
| `console-c2-invite-edit-owner-only` | C13 | The non-owner edit is refused |
| `console-c2-operator-key-approve-owner-only` | C27 | One secret issued |
| `console-c2-org-edit-owner-only` | C32 | The non-owner edit is refused |
| `console-c3-offboard-runs-at-both-sites` | C11 | Both sites' runners finish; no error from the second |
| `console-c3-invite-revoke-vs-consume` | C14, C40 | Token refused at both sites after heal |
| `console-c3-operator-key-revoke-both-sides` | C28 | Key revoked; key directory without it at both sites |
| `console-c4-same-email-both-sides` | C1, C3 | One queue entry for the email |
| `console-c4-invite-token-both-sides` | C2, C39 | One queue entry for the token |
| `console-c4-ssh-key-both-sides` | C23 | One queue entry |
| `console-c4-operator-key-both-sides` | C26 | One queue entry |
| `console-c4-org-slug-both-sides` | C31, C34 | One queue entry, resolved by org merge after heal |
| `console-c5-operator-key-dir-converges` | C29 | Key directory equal at both sites |
| `console-x3-two-reissues-both-sides` | C16 | The reissue at the non-owner site is refused; one pending action at both sites |
| `console-x3-parent-cycle-both-sides` | C33 | Cycle in the queue |
| `console-x9-installer-report-vs-revoke` | C24, C25 | SSH key revoked at both sites |
| `console-x10-expiry-is-derived` | C15, C22 | No write at the non-owner site |
| `console-x10-lease-reaper-owner-only` | C19 | Only the owner's reaper acts |
| `console-x12-merge-refused-while-cut-off` | C35 | Merge refused while cut off; accepted after heal |
| `cross-c3-offboard-at-a-reissue-at-b` | C10, N2 | Person offboarded; B's reissued key revoked at both sites. Built for N2 (the NetBird store); C10's console row is measured by `console-c3-offboard-runs-at-both-sites` |
| `cross-c3-hold-at-a-release-at-b` | C17, N12, N13 | Release names the hold; result does not depend on site clocks |
| `cross-x5-revoke-at-a-mint-at-b` | N5 | Keys and peers minted at B for the handle are cut |
| `netbird-c1-setup-key-both-sides` | P10, N1 | Two keys |
| `netbird-c1-service-user-both-sides` | N18 | Two users |
| `netbird-c3-key-revoke-at-a-use-at-b` | N3 | Key revoked at both sites (PR #1538 `sk-late`, `sk-del`) |
| `netbird-c3-peer-delete-at-a-connect-at-b` | N4 | Peer absent at both sites (PR #1538 `p-del`) |
| `netbird-c5-declared-state-hub-only` | N7, N8, N14, N16, N17 | Equal at both sites after the hub run |
| `netbird-c5-warrant-membership-both-sides` | N9 | Membership equal at both sites |
| `netbird-c5-policy-regenerate-no-duplicates` | N15 | One policy per warrant rule |
| `netbird-x6-role-demote-at-a-login-at-b` | N6 | Role stays demoted after B's login and after a stale save at B; the hub's reinstatement and grant after heal is the role at both sites |
| `netbird-x6-group-remove-at-a-edit-at-b` | N10, N11 | Peer stays out of the group |
| `netbird-x15-enrol-both-sides-serial` | N19 | Every peer receives a network map after heal |
| `kratos-c2-trait-edit-owner-only` | K2, K12 | The non-owner edit is refused |
| `kratos-c2-reset-2fa-owner-only` | C46 | The non-owner reset is refused |
| `kratos-c2-owner-edit-at-a-save-at-b` | K2, K12 | The owner's trait edit and credentials are the value at both sites after a later password change at a non-owner in the same cut, which is lost at heal |
| `kratos-c2-transfer-at-a-group-remove-at-b` | K2, C43 | The hub's transfer, carried out by the owner, holds at both sites after a later group removal at the other site, which also holds |
| `kratos-c2-reset-2fa-at-a-save-at-b` | C46 | The owner's second-factor reset holds at both sites after a later group removal at a non-owner, which also holds |
| `kratos-c2-reissue-crosses-save-at-b` | K2, C46 | A password change at a non-owner that crosses the owner's re-issue holds at both sites |
| `kratos-c2-admin-recovery-owner-only` | C42, K3, K10 | An administrator's recovery code is made at A, the owner, and refused at B, which holds none for the identity; the person's own password change at B succeeds, and after heal both sites hold the password B saved (ADR 1205 D6). |
| `kratos-c2-hub-edit-carried-out-by-owner` | ADR 1205 D3 | The hub's edit, issued while cut off, is carried out by the owner after heal and is the value at both sites |
| `kratos-c2-transfer-owner-by-hub` | ADR 1205 D5 | The hub's `transfer_owner` is carried out by the current owner; both sites then hold the new `owner_site`, the login identifier still resolves, and the new owner's edit is the value at both |
| `kratos-c2-platform-admin-grant-hub-only` | ADR 1205 D10 | A grant of `PLATFORM-ADMIN` (in `metadata_public.groups`) made at B is refused there; grants B writes anyway, by UPDATE and by INSERT, arrive at the hub without the group, the other groups kept, and are logged in `goat_ceiling_refused` with the groups as received and B's commit timestamp; the hub's own grant reaches B, except while B forwards origins, when B strips and logs it too |
| `kratos-roundtrip-probe-cleans-up` | tutorial 2 checkpoint 3 | `ops/validation/identity-roundtrip.sh`, the opt-in write probe: cut off, it creates at A, gives up at its timeout, deletes what it created and exits 1, and after heal neither site holds a probe identity; linked, it refuses without `--write` and for an address that exists (exit 2, nothing written), and passes (exit 0) with its identity gone at both sites |
| `hub-directive-from-non-hub-refused` | ADR 1205 D2 | A directive committed at a non-hub site is refused at every site; nothing severed, nothing edited |
| `hub-sever-site-stops-its-writes` | ADR 1205 D4 | After the sever nothing the severed site writes reaches the hub; after re-seed and `restore_site` replication resumes without replaying the severed writes |
| `kratos-c3-deactivate-at-a-edit-at-b` | C44, K4, K11 | PR #1538 identity `late` |
| `kratos-c3-delete-at-a-edit-at-b` | C45, K5 | Identity absent at both sites |
| `kratos-c4-same-email-both-sides` | C41, K1, K9 | One queue entry |
| `kratos-c5-bulk-backfill-hub-only` | K7, K8, K13 | Runs at the hub only |
| `kratos-x6-group-remove-at-a-edit-at-b` | C43, K6 | Group stays removed |
| `kratos-x11-session-revoke-reaches-b` | C47 | No session at B |
| `kratos-x13-recovery-link-other-site` | C42, K3, K10 | A recovery link and a recovery code minted at A are refused by B's Kratos while cut off and after heal (no such flow at B), and redeemed at A. Not checked: the link naming A's host, and the mail queue (rule X13's other half, not built) |
| `hydra-c5-client-declared-state` | K15 | `hydra_client` equal at both sites |
| `hydra-x11-consent-revoke-reaches-b` | K14 | No consent or token for the subject at B |

## 11. Verdicts for the NetBird, Kratos, Hydra, portal and id console paths (gate row I6)

Gate row I6 asks for a measured verdict for every write path to a replicated store: **safe at
every site**, or **one site only**, and, for a one-site-only path, a harness scenario in which the
write made at a second site is refused. Each path is measured three ways:

- **across a cut:** the scenario of §10, with both subscriptions disabled while each site writes;
- **inside the replication delay:** the same writes at both sites while replication runs, late,
  so each site writes before it has seen the other's change, and each change then arrives while
  the other site is live;
- **refused elsewhere:** for a one-site-only path, the write attempted at the second site and
  refused there by the store or the service, not by a convention.

The delay is built: `ops/postgres/spock/tests/lib/replication-delay.sh` holds each site's changes
back from the other for a given number of seconds, both ways, without a cut. It sets each
subscription's `sub_apply_delay` in `spock.subscription` and restarts its apply worker, since
Spock 5.0 sets the delay only at `sub_create`. `lib/test-replication-delay.sh` proves it in the
partition harness job: a row written at either site is not at the other half-way through the
delay and is there after it; the same key written at both sites inside the window is accepted at
each; cleared, a row crosses at once. `HARNESS_MODE=delay` runs a scenario of §10 inside the delay instead of across a cut (`run.sh`): both subscriptions stay on, `write_a` and `write_b` run inside the window (a scenario whose writes take longer than the delay fails), and the delay is then cleared once every held change is applied, since restarting the apply worker while it holds a change back replays that transaction, which the apply discards as a duplicate. The partition harness job runs every scenario of this table that is built across a cut this way: N1-N18 for NetBird, K1-K13 for Kratos, and K15 for Hydra.

The refusal for a person's identity at a site that does not own it (K2, K12, C46; ADR 1205 D6)
is built in the Kratos store, `ops/postgres/spock/hub-authority/kratos.sql`, by ordinary
triggers, which fire on the site's own writes and not inside Spock's apply, so the owner's changes
reach every site unchanged:

| Trigger | At a site that is not the owner |
|---|---|
| `goat_owner_stamp`, before insert | (any site) a new identity gets the creating site's name as `metadata_admin.owner_site`, whatever the insert named (D5) |
| `goat_owner_only`, before update | refused, naming the owner: a change of `traits` or `metadata_admin`; a change of `metadata_public` other than its groups; an added group, except `PLATFORM-ADMIN` added or removed at the hub (D10). Allowed: a group removed (a revocation, class 3), and every other column Kratos writes (`state`, `available_aal`, `updated_at`). SQL NULL, JSON `null` and `{}` are the same metadata (Kratos saves an absent column back as `null`), and groups compare only when every element is a string. At the owner: `owner_site` moves only through `goat_transfer_owner` (the hub's `transfer_owner` directive, D5), which also adds one to `owner_epoch`; an update that drops or empties `owner_site` or drops `owner_epoch` keeps it, and one naming another site or another `owner_epoch` is refused. `goat_transfer_owner` runs as `goat_owner_transfer`, a role no one logs in as, which alone may move the two; EXECUTE on it is revoked from PUBLIC, so only the installer calls it (built) |
| `goat_owner_receive` (always, inside Spock's apply), before update | (any site) a row whose sending node is not the identity's owner as this site holds it: this site's `traits`, `metadata_admin` and `metadata_public` other than its groups are kept; the groups, `state` and every other column are taken as received. A row from the owner is taken whole, unless its `owner_epoch` is below this site's (written before its sender knew of the latest transfer) |
| `goat_owner_receive_creds` (always, inside Spock's apply), before credential insert | (any site) from a node that is not the owner: a credential of a type the identity did not hold here when the transaction began is dropped, with its identifiers; a type it held is taken |
| `goat_owner_creds`, deferred to commit, after a credential delete | refused, naming the owner: a transaction that leaves the identity without a credential type it had (a second-factor reset). Allowed: Kratos's save, which deletes every credential row and inserts them again (a password change, a rehash at login, a lookup secret marked used), and the identity's own deletion |
| `goat_owner_recovery_code` and `goat_owner_recovery_token`, before insert | refused, naming the owner: a recovery code or recovery-link token an administrator issued (`code_type` or `token_type` 1). Allowed: the person's own recovery (type 2) (ADR 1286) |

The owner is `metadata_admin.owner_site`; an identity with none is the hub's, by the hub's name in `goat_hub_site` (ADR 1285). `goat_identity_resave` is refused at a site that is not the owner. The store cannot tell an administrator's credential change from the person's own (Kratos v1.3.1 writes both through the same save), so every caller of the Kratos admin API refuses an administrator's credential change at a non-owner (ADR 1286): the id console's `adminTargetGate` refuses `mint_recovery_link` and `reset_2fa` with 409 `not_owner` and its welcome package mints no link for another site's identity; `operator-onboard.yml` stops before the recovery-link mint (`kratos_owner_refusal`); `goat admin` onboard mints no link for an identity that already exists and records an owner site, at every site, the owner included, naming the owner, whose id console mints it (built); comparing the owner with the site the CLI reaches, from site and hub fields in the goat context, is designed, not built; a create followed by a link is at the owner, because the store stamps the creating site. `ops/ci/check-kratos-admin-callers.py` fails on a caller of those endpoints not listed in `ops/ci/kratos-admin-callers.yaml` with its owner check. Built: all of these; `kratos-c2-admin-recovery-owner-only` measures the store's refusal and the person's own password change at a non-owner. Built: the triggers above. Built: the owner's re-assert after a partition heals, so owner-held fields and credentials converge. Spock keeps the later commit of a row at the site that made it, so another site's allowed save made later in the cut keeps that site's copy there. The site that rejects such a row (above) queues the identity when it is the owner, or when the row names it as owner at a lower `owner_epoch` than it stores (the former owner, after a transfer the row's sender had not seen); a site that is neither queues nothing, so only one side of a disagreement acts (`goat_reassert_side`, read from the stored row only). Within one cut the owner's credential rows win, with no clock compared: a credential row from another site, of a type the owner saved again in the same cut, is dropped at the owner, and a lookup code used in the dropped row stays used. A credential change another site made in the cut is therefore lost at heal, and the person makes it again; without such a crossing, the person's own change at another site is taken as before. This rule applies from install; the re-issue that carries the owner's rows to the other site runs only once `spock_hub_directives_owner_reassert` is true (default false, until every site runs the receiving triggers), so until then the owner and the other site each keep their own credentials of such an identity, and the identity waits in the queue, counted in `goat_owner_reassert_pending`. With the flag on, `spock-hub-directives` runs `goat_owner_reassert` for each queued identity: it re-issues the identity's rows with the same ids (`goat_identity_reissue`, in the revocation guard) and removes the queue entry in the same transaction; a failed attempt is counted, and an identity with 3 attempts in an hour, failed or not, waits, counted in `goat_owner_reassert_capped` (failures in `goat_owner_reassert_failing`); `GoatOwnerReassertCapped` alerts when capped is above 0 (`ops/compose/mgmt-host/monitoring/rules/spock.yml`). Its log names the identity id, the reason, the result and the attempt only. The platform-admin ceiling (D10) takes a re-issued row that held `PLATFORM-ADMIN` as held, at the owner and at every receiver; a re-issue that adds the group is refused as before. A site receiving a re-issue from the owner by its stored row drops its own credential, identifier and address rows of the identity first, so the owner's rows land whole; at commit it records in `goat_owner_reship_short`, counted in `goat_owner_reship_short`, a re-issue that left the identity without its password (or another first factor) or a credential without its identifier, or without a verifiable or recovery address it had, which a change it could not apply would cause; `GoatOwnerReshipShort` alerts when that count is above 0. `GoatHubDirectivesStale` alerts when the runner has not completed a run in 5 minutes, and `GoatOwnerReassertCountsFailing` when it cannot read these counts. A re-issue from any other site is taken as `goat_owner_receive` takes any row from it: the receiver keeps its owner-held fields. At every site, a lookup code used in a lookup_secret row that a transaction deletes, or in a row of that type the site still holds, stays used in the row of that type the transaction inserts, whether the transaction was received or made at the site; so a re-issue or a save from the owner that has not yet seen the code used, or a save made from a read taken before the use, does not make it usable again. The owner, having re-issued an identity in the last hour, queues it again when another site's save of it arrives, a credential save or a save of the identity row alone, so a save that crossed the re-issue reaches every site. The bound is that hour: a save that reaches the owner more than an hour after the owner's last re-issue of the identity is taken at the owner and not queued. The re-assert's tables are local, owned by `goat_owner_receiver`, a role no one logs in as, and written only through its functions, whose EXECUTE is the installer's alone except for `goat_owner_txn_add_used` and `goat_owner_txn_used`: every save calls those two, Kratos's own included, to note and read the used lookup codes of its own transaction, and a note can only mark more codes used, so a Kratos login keeps EXECUTE on them. What a transaction notes is read by that transaction only and cleared at its commit. Measured: `kratos-c2-owner-edit-at-a-save-at-b`, `kratos-c2-reset-2fa-at-a-save-at-b`, `kratos-c2-transfer-at-a-group-remove-at-b` and `kratos-c2-reissue-crosses-save-at-b`, across the cut and with `HARNESS_MODE=delay`. Measured on the
harness's Kratos at the non-owner site: a login writes only its session; an admin edit of traits,
a self-service profile edit and a password change each update the whole identity row and delete
and insert its credentials in one transaction. A hub edit of an identity another site owns goes
as an `identity_edit` directive the owner carries out (`kratos-x6-group-remove-at-a-edit-at-b`
grants the reinstated group that way).

The **Verdict** column is designed: it is the verdict the path's class (§1) gives, or its §8 rule.
It becomes measured when the path's scenario passes both across the cut and inside the delay,
and, for a one-site-only path, when its refusal scenario passes.

| # | Class | Verdict (designed) | Across a cut | Inside the delay | Refused at the second site |
|---|---|---|---|---|---|
| N1 | 1 | every site | `netbird-c1-setup-key-both-sides`: built | `netbird-c1-setup-key-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| N2 | 1 | every site | `cross-c3-offboard-at-a-reissue-at-b`: built (the offboard's subject revocation, ledger kind `netbird.subject`, revokes the key B reissued while cut off, at both sites) | `cross-c3-offboard-at-a-reissue-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| N3 | 3 | every site | `netbird-c3-key-revoke-at-a-use-at-b`: built | `netbird-c3-key-revoke-at-a-use-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| N4 | 3 | every site | `netbird-c3-peer-delete-at-a-connect-at-b`: built | `netbird-c3-peer-delete-at-a-connect-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| N5 | X5 | every site, by the X5 rule | `cross-x5-revoke-at-a-mint-at-b`: built (ledger kind `netbird.subject`; B's key and peer for the operator are cut at both sites, an org-mate's kept; the offboard does not record the subject yet: designed, not built) | `cross-x5-revoke-at-a-mint-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| N6 | X6 | every site, by the X6 rule | `netbird-x6-role-demote-at-a-login-at-b`: built (role caps, ledger kinds `netbird.user.role*`; a stale save at B after heal stays capped; the hub's reinstatement and grant holds at both sites) | `netbird-x6-role-demote-at-a-login-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| N7 | 5 | one site only: the hub | `netbird-c5-declared-state-hub-only`: built | `netbird-c5-declared-state-hub-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | not built |
| N8 | 5 | one site only: the hub | `netbird-c5-declared-state-hub-only`: built | `netbird-c5-declared-state-hub-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | not built |
| N9 | 5 | one site only: the hub | `netbird-c5-warrant-membership-both-sides`: built | `netbird-c5-warrant-membership-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | not built |
| N10 | X6 | every site, with no ledger kind (§8 X6) | `netbird-x6-group-remove-at-a-edit-at-b`: built | `netbird-x6-group-remove-at-a-edit-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| N11 | X6 | every site, with no ledger kind (§8 X6) | `netbird-x6-group-remove-at-a-edit-at-b`: built | `netbird-x6-group-remove-at-a-edit-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| N12 | X6 | every site, by the X6 rule | `cross-c3-hold-at-a-release-at-b`: built (ledger kind `netbird.hold`; a release at B crossing A's new hold leaves the peer out of the role group and in probation at both sites; the quarantine lane does not record the hold yet: designed, not built) | `cross-c3-hold-at-a-release-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| N13 | 3 | every site | `cross-c3-hold-at-a-release-at-b`: built (the release names the hold events it saw; the release lane does not call it yet: designed, not built) | `cross-c3-hold-at-a-release-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| N14 | 5 | one site only: the hub | `netbird-c5-declared-state-hub-only`: built | `netbird-c5-declared-state-hub-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | not built |
| N15 | 5 | one site only: the hub | `netbird-c5-policy-regenerate-no-duplicates`: built | `netbird-c5-policy-regenerate-no-duplicates` with `HARNESS_MODE=delay`: built, run in the partition harness job | not built |
| N16 | 5 | one site only: the hub | `netbird-c5-declared-state-hub-only`: built | `netbird-c5-declared-state-hub-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | not built |
| N17 | 5 | one site only: the hub | `netbird-c5-declared-state-hub-only`: built | `netbird-c5-declared-state-hub-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | not built |
| N18 | 1 | every site | `netbird-c1-service-user-both-sides`: built | `netbird-c1-service-user-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| N19 | X15 | every site, by the X15 rule | `netbird-x15-enrol-both-sides-serial`: designed (pending) | not measured | n/a |
| K1 | 4 | every site, a collision to the resolution queue | `kratos-c4-same-email-both-sides`: built | `kratos-c4-same-email-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| K2 | 2 | one site only: the record's owner | `kratos-c2-trait-edit-owner-only`: built | `kratos-c2-trait-edit-owner-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: B's Kratos refuses it for an identity A owns, by the store, naming the owner (`hub-authority/kratos.sql` `goat_owner_only`, ADR 1205 D6), in the same scenario, which also has B refuse a self-service profile edit |
| K3 | X13 | one site only: the issuing site (X13) | `kratos-x13-recovery-link-other-site`: built | `kratos-x13-recovery-link-other-site` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: B's Kratos refuses the link and the code A minted, in the same scenario (the recovery flow and its token or code are in no repset) |
| K4 | 3 | every site | `kratos-c3-deactivate-at-a-edit-at-b`: built | `kratos-c3-deactivate-at-a-edit-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| K5 | 3 | every site | `kratos-c3-delete-at-a-edit-at-b`: built | `kratos-c3-delete-at-a-edit-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| K6 | X6 | every site, by the X6 rule | `kratos-x6-group-remove-at-a-edit-at-b`: built (group removals, ledger kind `kratos.identity.group`; a stale save at B after heal stays without the group; the hub's reinstatement and grant holds at both sites) | `kratos-x6-group-remove-at-a-edit-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| K7 | 5 | one site only: the hub | `kratos-c5-bulk-backfill-hub-only`: built | `kratos-c5-bulk-backfill-hub-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | not built |
| K8 | 5 | one site only: the hub | `kratos-c5-bulk-backfill-hub-only`: built | `kratos-c5-bulk-backfill-hub-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | not built |
| K9 | 4 | every site, a collision to the resolution queue | `kratos-c4-same-email-both-sides`: built | `kratos-c4-same-email-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| K10 | X13 | one site only: the issuing site (X13) | `kratos-x13-recovery-link-other-site`: built | `kratos-x13-recovery-link-other-site` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: B's Kratos refuses the link and the code A minted, in the same scenario (the recovery flow and its token or code are in no repset) |
| K11 | 3 | every site | `kratos-c3-deactivate-at-a-edit-at-b`: built | `kratos-c3-deactivate-at-a-edit-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| K12 | 2 | one site only: the record's owner | `kratos-c2-trait-edit-owner-only`: built (the added group) | `kratos-c2-trait-edit-owner-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: B's Kratos refuses it for an identity A owns, by the store, naming the owner (`hub-authority/kratos.sql` `goat_owner_only`, ADR 1205 D6), in the same scenario, which also has B refuse a self-service profile edit |
| K13 | 5 | one site only: the hub | `kratos-c5-bulk-backfill-hub-only`: built | `kratos-c5-bulk-backfill-hub-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | not built |
| K14 | X11 | every site, by the X11 rule | `hydra-x11-consent-revoke-reaches-b`: designed (pending) | not measured | n/a |
| K15 | 5 | one site only: the hub | `hydra-c5-client-declared-state`: built | `hydra-c5-client-declared-state` with `HARNESS_MODE=delay`: built, run in the partition harness job | not built |
| P1 | 2 | one site only: the record's owner | `portal-c2-slot-claim-both-sides`: built | `portal-c2-slot-claim-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `portal-c2-slot-claim-off-range-refused` (the claim of a slot in the other site's range, and a change of its identity or lifecycle class, asked at the site that is not the slot's stored owner, is refused by the store, schema version 12) |
| P6 | X1 | every site, by the X1 rule | `portal-x1-rotate-at-a-edit-at-b`: built | `portal-x1-rotate-at-a-edit-at-b` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| P7 | 2 | one site only: the record's owner | `portal-c2-collect-once-both-sides`: built | `portal-c2-collect-once-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `portal-c2-collect-once-both-sides` (the collection asked at the site whose range does not hold the slot is refused by `portal_require_slot_owner`) |
| P9 | 2 | one site only: the record's owner | `portal-c2-machine-enroll-both-sides`: built (also `portal-c2-enrolment-owner-only`) | `portal-c2-machine-enroll-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `portal-c2-enrolment-owner-only` (the enrolment asked at the site that does not own the slot is refused by `portal_require_slot_owner`) |
| P13 | 5 | one site only: the hub | `portal-c5-affiliation-repair-hub-only`: built | `portal-c5-affiliation-repair-hub-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `portal-c5-affiliation-repair-off-hub-refused` (the grant half of the repair asked away from the hub is refused by the store, `portal_repair_grant_affiliation`, schema version 12) |
| P14 | 2 | one site only: the record's owner | `portal-c2-slot-claim-both-sides`: built | `portal-c2-slot-claim-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `portal-c2-slot-claim-off-range-refused` (the claim of a slot in the other site's range, and a change of its identity or lifecycle class, asked at the site that is not the slot's stored owner, is refused by the store, schema version 12) |
| P15 | 2 | one site only: the record's owner | `portal-c2-slot-claim-both-sides`: built (also `portal-c2-enrolment-owner-only`) | `portal-c2-slot-claim-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `portal-c2-enrolment-owner-only` (the enrolment asked at the site that does not own the slot is refused by `portal_require_slot_owner`) |
| P16 | 2 | one site only: the record's owner | `portal-c2-slot-claim-both-sides`: built | `portal-c2-slot-claim-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `portal-c2-slot-claim-off-range-refused` (the claim of a slot in the other site's range, and a change of its identity or lifecycle class, asked at the site that is not the slot's stored owner, is refused by the store, schema version 12) |
| P18 | X7 | every site, by the X7 rule | `portal-x7-subject-edit-either-side`: built | `portal-x7-subject-edit-either-side` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| P19 | 1 | every site | `portal-c1-topic-create-both-sides`: built (also `portal-c1-same-topic-both-sides-loss-reported`) | `portal-c1-topic-create-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| P20 | X7 | every site, by the X7 rule | `portal-x7-subject-edit-either-side`: built | `portal-x7-subject-edit-either-side` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| P21 | X7 | every site, by the X7 rule | `portal-x7-subject-edit-either-side`: built | `portal-x7-subject-edit-either-side` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| P23 | X7 | every site, by the X7 rule | `portal-x7-subject-edit-either-side`: built | `portal-x7-subject-edit-either-side` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| P24 | 1 | every site | `portal-c1-access-request-both-sides`: built | `portal-c1-access-request-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| P26 | 1 | every site | `portal-c1-grant-both-sides`: built | `portal-c1-grant-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| P27 | 3 | every site | `portal-c3-grant-revoke-both-sides`: built | `portal-c3-grant-revoke-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| P29 | 1 | every site | `portal-c1-govern-nominate-both-sides`: built | `portal-c1-govern-nominate-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| P30 | X3 | every site, by the X3 rule | `portal-x3-remove-last-admins-both-sides`: built | `portal-x3-remove-last-admins-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| P31 | 4 | every site, a collision to the resolution queue | `portal-c4-probation-hold-both-sides`: built | `portal-c4-probation-hold-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| P34 | L | every site, a counter of each site (on the replicated `vendors` row until it moves to `portal_local`, with the X9 shape) | `portal-x9-runtime-write-vs-rekey`: built | `portal-x9-runtime-write-vs-rekey` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| P35 | X9 | every site, by the X9 rule | `portal-x9-runtime-write-vs-rekey`: built | `portal-x9-runtime-write-vs-rekey` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| C1 | 4 | every site, a collision to the resolution queue | `console-c4-same-email-both-sides`: built | `console-c4-same-email-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| C2 | 4 | every site, a collision to the resolution queue | `console-c4-invite-token-both-sides`: built | `console-c4-invite-token-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| C3 | 4 | every site, a collision to the resolution queue | `console-c4-same-email-both-sides`: built | `console-c4-same-email-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| C4 | 2 | one site only: the record's owner | `console-c2-decide-off-owner-refused`: built | `console-c2-decide-off-owner-refused` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `console-c2-decide-off-owner-refused` (409 `not_owner`) |
| C5 | 2 | one site only: the record's owner | `console-c2-decide-off-owner-refused`: built | `console-c2-decide-off-owner-refused` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `console-c2-decide-off-owner-refused` (409 `not_owner`) |
| C6 | 2 | one site only: the record's owner | `console-c2-decide-off-owner-refused`: built | `console-c2-decide-off-owner-refused` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `console-c2-decide-off-owner-refused` (409 `not_owner`) |
| C7 | 2 | one site only: the record's owner | `console-c2-claim-both-runners`: built | `console-c2-claim-both-runners` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `console-c2-claim-both-runners` (a claim asked at the site that does not own the proposal: 409 `not_owner`) |
| C8 | 2 | one site only: the record's owner | `console-c2-claim-both-runners`: built | `console-c2-claim-both-runners` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `console-c2-claim-both-runners` (a claim asked at the site that does not own the proposal: 409 `not_owner`) |
| C9 | 2 | one site only: the record's owner | `console-c2-decide-off-owner-refused`: built | `console-c2-decide-off-owner-refused` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `console-c2-decide-off-owner-refused` (409 `not_owner`) |
| C12 | 1 | every site | `console-c1-invite-mint-both-sides`: built | `console-c1-invite-mint-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| C13 | 2 | one site only: the record's owner | `console-c2-invite-edit-owner-only`: built | `console-c2-invite-edit-owner-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `console-c2-invite-edit-owner-only` (409 `not_owner`) |
| C15 | X10 | one site only: the record's owner, by the X10 rule | `console-x10-expiry-is-derived`: built | `console-x10-expiry-is-derived` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `console-x10-expiry-is-derived` (the second site's read answers expired and leaves its copy of the row unwritten) |
| C16 | X3 | one site only: the record's owner, by the X3 rule | `console-x3-two-reissues-both-sides`: built | `console-x3-two-reissues-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `console-x3-two-reissues-both-sides` (the reissue asked at the site that does not own the record is refused) |
| C18 | 2 | one site only: the record's owner | `console-c2-claim-both-runners`: built | `console-c2-claim-both-runners` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `console-c2-claim-both-runners` (a claim asked at the site that does not own the proposal: 409 `not_owner`) |
| C19 | X10 | one site only: the record's owner, by the X10 rule | `console-x10-lease-reaper-owner-only`: built | not measured in the partition harness job: the scenario waits 65 s for the minute sweep, longer than the job's 15 s delay; it passes inside a 90 s delay | built: `console-x10-lease-reaper-owner-only` (the second site's sweep leaves the owner's stale claim alone) |
| C20 | 2 | one site only: the record's owner | `console-c2-decide-off-owner-refused`: built | `console-c2-decide-off-owner-refused` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `console-c2-decide-off-owner-refused` (409 `not_owner`) |
| C21 | 1 | every site | `console-c1-reactivation-request-both-sides`: built | `console-c1-reactivation-request-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| C23 | 4 | every site, a collision to the resolution queue | `console-c4-ssh-key-both-sides`: built | `console-c4-ssh-key-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| C26 | 4 | every site, a collision to the resolution queue | `console-c4-operator-key-both-sides`: built | `console-c4-operator-key-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| C27 | 2 | one site only: the record's owner | `console-c2-operator-key-approve-owner-only`: built | `console-c2-operator-key-approve-owner-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `console-c2-operator-key-approve-owner-only` (409 `not_owner`) |
| C31 | 4 | every site, a collision to the resolution queue | `console-c4-org-slug-both-sides`: built | `console-c4-org-slug-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| C32 | 2 | one site only: the record's owner | `console-c2-org-edit-owner-only`: built | `console-c2-org-edit-owner-only` with `HARNESS_MODE=delay`: built, run in the partition harness job | built: `console-c2-org-edit-owner-only` (409 `not_owner`) |
| C34 | 4 | every site, a collision to the resolution queue | `console-c4-org-slug-both-sides`: built | `console-c4-org-slug-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| C36 | 1 | every site | `console-c1-negative-pair-both-sides`: built | `console-c1-negative-pair-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| C38 | 1 | every site | `console-c1-invite-mint-both-sides`: built | `console-c1-invite-mint-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |
| C39 | 4 | every site, a collision to the resolution queue | `console-c4-invite-token-both-sides`: built | `console-c4-invite-token-both-sides` with `HARNESS_MODE=delay`: built, run in the partition harness job | n/a |

The portal and console paths (§3, §4) get the same three columns once their stores are at the
multi-writer schema (gate rows I1, I2).

## Related

- [`island-mode-multi-writer.md`](island-mode-multi-writer.md): the design this inventory applies
- `island-mode-program.md`: step 5
- [ADR 1165](../adr/1165-island-mode-multi-writer-every-site-admits.md); ADR 1193 (PR #1538); [ADR 1084](../adr/1084-block-64r-mgmt-repset-and-two-node-federation.md) D3
- [`hub-spoke-admit-split.md`](hub-spoke-admit-split.md) §2: the admit/revoke taxonomy class 3 adopts
