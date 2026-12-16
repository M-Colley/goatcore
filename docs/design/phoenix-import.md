# Phoenix import: `goatbuilder import`, the comb, the validation record and approvals

| Field | Value |
|---|---|
| Status | **Built in part.** Built: the person's and the mesh peer's hold and release of §2 (ledger kinds `kratos.identity.rebuild_hold` and `netbird.rebuild_hold`: `goat_rebuild_hold_identity` and `goat_rebuild_release_identity` in `ops/postgres/spock/revocation-guard/kratos.sql`, `goat_netbird_rebuild_hold` and `goat_netbird_rebuild_release` in `netbird.sql`); `goatbuilder import` (`crates/goatbuilder/src/import.rs`), report-only: the extract's signature and identity (§3, GB-675), tiers (§4), the checks of §5 the extract alone answers (credentials unexpired, a machine's and a person's dormancy, a sponsor recorded) and, from the hub's copy, still enrolled and not revoked (`import-read.yml`; `--offline` records them not run); a sponsor's presence and ceiling are reported `not_run`, the indicators of §6 the extract carries, and the signed validation record (§8) with `report_only: true`; it holds and releases nothing yet. **Not built:** the hub read, the import's holds and releases, approvals, `--element`, `--evidence`, `--offline`. It designs decisions D3, D4 and D8 of [ADR 1237](../adr/1237-a-site-is-rebuilt-from-nothing-and-a-combed-extract-of-its-identities.md). ADR 1237 and [ADR 1319](../adr/1319-a-site-rebuild-is-hygiene-or-eviction-and-configuration-is-never-carried-in-the-extract.md), which amends it, are Accepted. The parts ADR 1319 adds here (the two rebuild modes, the eviction re-issue, re-enrolment intents and recovery codes, the root-of-trust and data-only checks, and the review page that replaces the per-element approvals of §7) are designed, not built, and are not yet written into this document |
| Gate | Not a gate row. ADR 1237 is listed under "Fast follow after 1.0" in [`goatbuilder-v1-gate.md`](goatbuilder-v1-gate.md) |
| Companions | `phoenix-site-extract.md` (slice 1, pull request #2900: the extract the import reads); [`phoenix-reenrolment-intents.md`](phoenix-reenrolment-intents.md) (the intents the import writes for machines it releases, ADR 1319 decision 7); `phoenix-provenance.md` (slice 2, pull request #2908: the provenance records the indicators read); [`island-mode-write-inventory.md`](island-mode-write-inventory.md) |
| Audience | Whoever builds `goatbuilder import`, the approvers named in `goatnet_rebuild_approvers`, and the reviewer of the sever-and-restore drill |

## 1. What the import does

**Plain.** After a site is rebuilt from nothing, the import goes through the site's extract one entry at a
time. Each person, machine and process is checked again; an ordinary account is checked by machine, and
anyone with high privilege also needs a named person to approve them. Until an entry passes, it cannot
sign in or reach anything. An entry that fails stays shut off and is never deleted.

**Detail.** `goatbuilder import <site> --extract <file>` runs at the hub, after the rebuilt site has been
deployed and joined (`goatbuilder join-node`, ADR 1237 D3). It verifies the extract's signature (§3), sorts
every element into a tier (§4), runs the tier's machine checks (§5), computes the element's indicators of
concern (§6), takes the approvals a privileged element needs (§7), writes the signed validation record
(§8), and releases each element that passes (§2). It writes nothing for an element that does not pass.

**Built.** `goatbuilder import <env> --site <site> --extract <file> --signer <handle> --key <path>` runs
report-only: it verifies the extract, combs every element, and writes
`<site>-<UTC time>.validation.json` (`goat-rebuild-validation/v1`, RFC 8785 bytes, signed
`-n goat-rebuild-validation` by a person on `goatnet_rebuild_approvers`). Each element carries `kind`, `id`,
`tier`, `tier_reason`, `checks` (each `{name, result: pass|fail|not_run|unrecorded, detail}`), `indicators`
and `verdict` (`released`, `held`, `not_created`); the record carries the extract's file name, SHA-256,
signer and mode, and the drift count from the signed drift report paired with it. A routine element is
`released` only when every check passed and it has no indicator, so while the hub's checks are `not_run`
no element is released. `--dry-run` combs and writes nothing.

**Built.** Unless `--offline`, the import first reads the hub's copy of every element with
`ops/ansible/import-read.yml` at the hub's inventory group (router_role A), one read-only transaction per
store (`files/import-read/*.sql`): for a person, whether Kratos still holds the identity and every
revocation kind standing for it (subject the id, or `<id>/...`) other than `kratos.identity.rebuild_hold`;
for a mesh peer, the same in NetBird with its WireGuard key and every kind but `netbird.rebuild_hold`; for a
slot, whether it is assigned and not revoked and its current leaf's serial. `still_enrolled` passes when the
hub holds the element with the extract's key or serial; `not_revoked` passes when nothing stands but the
import's own hold, and is `unrecorded` where the hub carries no ledger. The sponsor's presence and the
ceiling check still need reads not built, so while they are `not_run` no routine element is released.

## 2. How an element comes to exist only on a pass

**Plain.** A rebuilt site is filled from the hub's copy of the goatnet's records, as every new site is, so
its old people and machines arrive with that copy. They therefore arrive shut off: before the old site is
burnt down, the hub shuts off every element of the extract, and the import turns each one back on only
when it passes.

**Detail.** The join seeds a site from the hub's whole identity and mesh state, unfiltered
(`ops/ansible/site-seed-from-peer.yml`, pass 2 of the three-pass join), and ADR 1237 D5 keeps that seed.
The identity and mesh tables replicate to every site, so a severed site's people and peers are present at
the hub and at every other site before the import runs. Inserting an element on a pass would collide with
those rows. The import therefore holds each element through the revocation ledger (ADR 1193), which any
site, the hub included, may write for any identity (ADR 1205 D6), under **kinds of its own**:

| Element | Held by (designed) | Released by (designed) | Built today, which the hold copies |
|---|---|---|---|
| Person | built: a `revoke` of kind `kratos.identity.rebuild_hold`, subject the identity id, by `goat_rebuild_hold_identity(identity, 'phoenix-import-hold:<extract SHA-256>')`: the identity is set `inactive` at every site and its sessions end, as for `kratos.identity`, and the state change is not recorded as a `kratos.identity` revoke | built: `goat_rebuild_release_identity(identity, 'phoenix-import:<validation record SHA-256>')`, a `reinstate` of that kind whose `cancels` names the holds this site holds; it returns whether no kind holds the identity any more, and the import then sets it active through the Kratos admin API | `goat_revoke_identity`, `goat_reinstate_identity` (`ops/postgres/spock/revocation-guard/kratos.sql:707`, `:632`) |
| Mesh peer | built: by `goat_netbird_rebuild_hold(peer, groups, hold group, 'phoenix-import-hold:<extract SHA-256>')`, a `revoke` of kind `netbird.rebuild_hold`, subject `<peer>/<group>` per group and `<peer>/+<hold group>`: the peer is taken out of every group into the import's own hold group | built: `goat_netbird_rebuild_release(peer, 'phoenix-import:<validation record SHA-256>')`, a `reinstate` of that kind naming only its own events; it returns the groups no standing `netbird.hold` keeps the peer out of, and the peer goes back only into those. Both holds and both releases take one lock per peer (`goat_netbird_peer_lock`), and a release reads the peer's holds once after it and cancels only the hold events it read (`goat_netbird_hold_cancel_read`). `goat_netbird_hold_release` returns the group of every hold it cancels; `goat_netbird_rebuild_release` returns those groups less any a standing `netbird.hold` still covers. Of two releases of one peer at once the second sees the first and returns a group neither kind holds any more. The lock is one site's: if the two releases run at different sites before either's cancels replicate, each reads the other's hold as standing: `goat_netbird_rebuild_release` leaves the group out of its result, and `goat_netbird_hold_release` returns it, but the guard drops the restore because the rebuild hold still stands at that site. Either way the peer stays out of the group after both holds end. That fails closed; an operator puts the peer back into the group through the NetBird management API, which the guard admits once no hold of the peer stands. A hold replicated in from another site takes no lock here: one that lands after a release's read is not among the events the release cancels, so it stands and the guard keeps the peer out | `goat_netbird_hold`, `goat_netbird_hold_release` (`ops/postgres/spock/revocation-guard/netbird.sql:637`, `:732`) |
| Portal slot | the slot's generation is advanced and no leaf is minted, so the router stops admitting the CN of every leaf issued before (zenoh matches a leaf only by its CN, `<anchor>.g<N>`). A registry step that advances the generation without minting is designed here, not built | a new leaf at the new generation, by `mintSlotLeaf` | `ops/goat-zenoh-portal/internal/registry/leaves.go:19-25`; `mintSlotLeaf`, `ops/goat-zenoh-portal/internal/api/slot_leaf.go:30` |
| Process | nothing to hold: every declared process is created again by the deploy (slice 1 §2.3). An undeclared one is listed and never created | — | — |

**Why kinds of its own.** The built functions act on every event of their kind for the subject.
`goat_reinstate` cancels every standing revoke of the kind and subject visible at the site
(`revocation-guard/kratos.sql:223-231`), and `goat_netbird_hold_release` reinstates every hold of the peer,
the ADR 1089 probation hold included (`netbird.sql:732-739`). `goat_revoke_identity` writes no row for an
identity whose `kratos.identity` revoke already stands (`kratos.sql:715-717`). Had the import held people
with `kratos.identity`, an offboard made while a person was held would leave no row of its own, and the
release would undo it. With the import's own kinds:

- an offboard made during the hold finds no standing `kratos.identity` revoke, writes its own row, and that
  row stands after the release;
- an ADR 1089 probation hold, or any other hold or revoke the import did not make, is of another kind and
  is untouched by the release;
- the guards treat an element as revoked while **any** of its kinds stands, so the release turns an element
  back on only when nothing else holds it.

A person who must not come back is offboarded through the ledger while held: `goat_revoke_identity` writes
their own `kratos.identity` row, which stands after the release. A deactivation through the Kratos admin API
cannot do that: the held identity is already `inactive`, so the write changes nothing and records nothing,
and the database cannot tell it from an admin's save of the held row. The ID console's state change (web
and `/api/users/state`, which `goat admin deactivate` and the platform-admin revoke use) and goat-cli's
offboard without `GOAT_KRATOS_REVOKER_DSN` therefore refuse to deactivate an identity Kratos already holds
inactive, naming the ledger path. Built.

A mesh peer's groups are put back from the release's answer, the groups the hold kept it out of. A
change made to the peer's groups by hand during the hold is not recorded: a group added to a held group
list is dropped by the guard, and the release returns the groups as they were when the hold was made.

Every hold row's `actor` is `phoenix-import-hold:<extract SHA-256>`, and every release row's is
`phoenix-import:<validation record SHA-256>` (§8). The two kinds are added expand-only, staged until every
peer's copy of the ledger accepts them, by the rollout the ledger already uses for a new kind
(`goat_revocation_kinds_reconcile`, `netbird.sql:104-110`).

The order, for one site:

1. The hub takes the site's extract (`goatbuilder extract <site>`, slice 1).
2. `goatbuilder import <site> --extract <file> --hold` writes a hold for every person and peer in the
   extract and advances every slot's generation. The ledger rows replicate to every running site at once, so the site's people and machines are
   shut off everywhere, not only on the rebuilt site.
3. The site is burnt down and joined again (`goatbuilder teardown`, `goatbuilder join-node`). The seed
   carries the held rows and the ledger that holds them.
4. `goatbuilder import <site> --extract <file>` combs every element and releases each one that passes.
5. The hub issues `restore_site` (ADR 1205 D4) only when step 4 has finished.

The ledger's guards keep a hold standing against any later write, local or replicated, until a release
names it (ADR 1193), so a stale write from anywhere cannot turn an element back on.

An element that fails stays held. A person who should return after a failure is combed again
(`goatbuilder import <site> --extract <file> --element <id>`) once the cause is fixed; onboarding them as
new would collide with the held identity's email (ADR 1205 D7).

ADR 1237 D4 says the import "creates the element only once the result is a pass" and that a failed element
"returns by onboarding or enrolment as if new". Under the seed of D5, holding and releasing is how an element
exists only on a pass, and a re-comb replaces new onboarding for a held person. The two readings differ in
wording, not in what may act before it is checked. ADR 1237 is not rewritten; this reading is stated to the
maintainer with the decision to accept it.

## 3. The extract's signature

The import refuses an extract whose signature does not verify:

`ssh-keygen -Y verify -f <allowed signers> -I <extract's signer> -n goat-site-extract -s <file>.sig < <file>`

The allowed-signers file is built from `goatnet_rebuild_approvers` in the goatnet's configuration: one line
per approver, their handle and their SSH public key (key types `sk-ssh-ed25519@openssh.com` and
`sk-ecdsa-sha2-nistp256@openssh.com`, as slice 1 §6). It is never read from a database, because the
everything-down case (§9) has no database to read. The import also refuses an extract whose `goatnet` or
`site` is not the one named on the command line, and one whose `source` is `site` (ADR 1237 D2: a
severed site's own extract is evidence only, §6).

## 4. Tiers

**Plain.** An entry is privileged when a mistake in admitting it would hand over control: an
administrator, or anything that holds a key or a signing right. Everything else is routine.

| Tier | Element is in it when | Read from |
|---|---|---|
| Privileged | a person whose groups hold `PLATFORM-ADMIN` or `IAM-ADMIN` | `metadata_public.groups` (the hub ceiling reads the same, `ops/postgres/spock/hub-authority/kratos.sql:3`) |
| Privileged | a person authorized to sponsor at `iam-admin` or above | `vendors.sponsor_max_tier` (`ops/goat-zenoh-portal/internal/registry/schema.sql:68`), tier ranks in `ops/goat-id-console/web/static/admin/onboard-intake-form.json` (`iam-admin` 3, `platform-admin` 4) |
| Privileged | a NetBird user whose `users.role` is `admin` or `owner` | NetBird `users.role` |
| Privileged | a person on `goatnet_rebuild_approvers`, or holding an operator key | the goatnet's configuration |
| Privileged | a person who can write the hub's overrides (ADR 1205 D2 to D4): a directive is a row any session in the hub's `netbird` database can insert, and no grant on main narrows it (`actor` defaults to `current_user`, `ops/postgres/spock/hub-authority/netbird.sql:40`), so this is everyone with a shell on the hub's management host | the hub management host's `authorized_keys`, which `ops/ansible/platform-admin-ssh-keys.yml` manages |
| Privileged | a machine whose class is `PLATFORM` or `infra`, the classes that run the goatnet's own services | `slots.node_class` (`schema.sql:318`) |
| Routine | every other person and machine | — |

"Anything that holds a key" (ADR 1237 D4) is read as a key other identities trust: every machine holds its
own mesh and fabric keys, so a machine is privileged by its class, not by holding those.

An element whose tier cannot be read (a missing group list, an unknown tier name) is privileged: the
import never lowers a tier for lack of data.

## 5. The machine checks

Every element runs these, privileged ones included. A routine element passes when all pass. A
privileged element that passes them still waits for its approval (§7).

| Check (ADR 1237 D4) | Pass when | Read from, at the hub |
|---|---|---|
| Declared or sponsored | a person's sponsor is a person who is present and not held, or the person is named in the goatnet's configuration (the bootstrap admin, a cohort manifest); a machine's `slots.enrolled_by` or `peers.user_id` names such a person | slice 1 §2.1 and §2.2 fields; the goatnet's configuration |
| Still enrolled at the hub | the hub's copy holds the element with the same id and, for a machine, the same mesh public key and fabric certificate serial as the extract | Kratos `identities`, NetBird `peers.key`, `slot_leaves` |
| Not revoked | no standing revoke or hold of the element in the ledger of any kind other than the import's own (`kratos.identity.rebuild_hold`, `netbird.rebuild_hold`), whatever its actor; an offboard or probation hold made during the hold window counts | `goat_revoked(kind, subject)` (`revocation-guard/kratos.sql:191`, `netbird.sql:286`) |
| Credentials unexpired | a machine's current fabric certificate's `not_after` is in the future | `slot_leaves.not_after` |
| Seen within the dormancy threshold | last active (person) or last seen (machine) within the goatnet's ADR 1089 threshold, default 14 days. A person's last activity is ADR 1089's signal: the later of their latest login and the latest last seen of the mesh peers whose `peers.user_id` is theirs. A date after today fails. Where NetBird keeps last seen in `peer_connections` (local to each site), the mesh part is unrecorded, and a login older than the threshold reads `unrecorded`, not `dormant`. Where no login is recorded, a mesh peer last seen within the threshold passes, and one older than it reads `unrecorded`, not `dormant` | slice 2 §4 (`goat_identity_seen`); `peers.peer_status_last_seen` |
| Within the class's ceiling | a person's tier is no higher than their sponsor's cap; a machine's mesh groups are within its class's ceiling | the tier ranks of §4 and `vendors.sponsor_max_tier`. No table on main lists the groups a machine class may hold (§10) |

A field the extract marks `{"unrecorded": ...}` fails the check that needs it, for a routine element. For a
privileged one it is shown to the approver as unrecorded.

## 6. Indicators of concern

Each element carries a list of indicators. A routine element with any indicator fails. A privileged element
shows them to its approver, who approves with them in view.

| Indicator (ADR 1237 D4) | Computed from | On main |
|---|---|---|
| No declaration or sponsor explains it | the first check of §5; for a process, a row the deploy did not create (slice 1 §2.3) | present |
| A privilege above its sponsor's or its class's ceiling | the last check of §5 | present for people (tier ranks); the actor graph of ADR 1065 is Proposed and not built, so no graph check |
| Created at a severed site, or at a site that is not its owner | `created_site`, `owner_site`, the `sever_site` directives in `goat_hub_directives` (`ops/postgres/spock/hub-authority/netbird.sql:27`) | `owner_site` present; `created_site` designed in slice 2 |
| In the severed site's own extract but not in the hub's, or different there | a `--evidence <site extract>` file compared element by element | designed here |
| Unused past its class's dormancy threshold | the dormancy check of §5 | present: a machine's last seen; a person's later of `last_active` (`goat_identity_seen`) and their mesh peers' last seen in the extract. In the `peer_connections` mode the mesh part is absent, and an old login alone gives no indicator |
| A credential, key or group changed shortly before the extract or the sever | last credential change, the element's ledger rows (`goat_revocations.at`), and ADR 1088's move markers on the identity, within 7 days before the extract's `taken_at` or the site's `sever_site` | present |
| Revoked | the ledger | present |

The 7-day window is the import's default and a flag (`--recent-change-days`).

## 7. Approvals

**Built: the one-page review of ADR 1319 decision 10, which replaces the per-element signatures below.**
`goatbuilder import` writes, beside the validation record, `<site>-<UTC time>.review.json`
(`goat-rebuild-review/v1`, RFC 8785 bytes): every privileged element with its tier reason, checks and
indicators (a person with their handle), the drift count, the extract's and the validation record's SHA-256,
and, for an eviction, the sections the later checks fill (passkey ceremonies, endpoints, accepted risks,
root of trust; empty until those are built). One approver signs the whole page:
`goatbuilder import <env> --site <site> --extract <file> --signer <approver> --key <path> --approve <page>
[--strike <id>,...]` checks that the page is canonical, of this goatnet and site, and names this extract; that
the validation record it names, beside it, has that SHA-256 and verifies as signed by an approver; and that the
page is exactly the one that record gives (the page is rebuilt from it), so an edited page is refused;
that the approver is on `goatnet_rebuild_approvers`, did not sign the extract and is no person on the page
(by handle, or by an email handle's part before `@`); and that each struck id is on the page. It writes
`<page>.approval.json` (`goat-rebuild-approval/v1`: the page's SHA-256, the extract's, the approver, the
approved ids and the struck ones, which stay held) and signs it `-n goat-rebuild-review`. An approval is
never overwritten. Refusals are GB-681. Not built: the second page for an approver who is on the first,
and the release that reads the approval (P2c).

A privileged element is released only with an approval by a person on `goatnet_rebuild_approvers` who is
neither the element itself nor the extract's signer (ADR 1237 D4). The import prints, for each such element,
its fields, its check results and its indicators, and the approver signs:

`ssh-keygen -Y sign -f <approver's FIDO2 key> -n goat-rebuild-approval <element file>`

where the element file is the element's entry in the extract (RFC 8785 bytes) followed by the extract's
SHA-256, so an approval cannot be moved to another extract. `goatbuilder import --approve <element id>`
runs this on the approver's own machine, where their key is plugged in; the import verifies the signature
against the allowed-signers file of §3 before it counts.

## 8. The validation record

One file per import, beside the extract: `<site>-<UTC time>.validation.json`, RFC 8785 bytes, signed by the
person who ran the import (`-n goat-rebuild-validation`). For each element it holds the tier, every check
with its result, every indicator, the approval signatures, and the verdict (`released`, `held`,
`not_created` for a process). It names the extract by SHA-256.

Each release in the ledger names the record: the `actor` of the reinstate row is
`phoenix-import:<validation record SHA-256>`. An assessor holding the record can check that every element
present and not held on the rebuilt site has a `released` verdict in a record the ledger names (ADR 1237,
Assessor view).

The file is kept with the goatnet's configuration (the same repository as `goatnet_rebuild_approvers`),
because that is what survives the everything-down case.

## 9. Everything down at once (ADR 1237 D8)

Every site's extract is taken before any site is burnt down. The hub is rebuilt first with
`goatbuilder standup`; there is then no running hub to hold the old rows or to check "still enrolled at the
hub" against, and the new hub's stores are empty, so nothing arrives by a seed and nothing needs a hold.

For the hub's own extract, `goatbuilder import <hub> --extract <file> --offline` creates each element only
after a person on `goatnet_rebuild_approvers` approves it (§7), routine or privileged. The "still enrolled"
and "not revoked" checks are marked not run, and the approver sees that. A person is created through the
Kratos admin API with the extract's traits and admin metadata, keeping the extract's id where the API allows it (§10); a machine is not created and enrols
again, as ADR 1237 lets it. Each other site then joins and imports as in §2, with the rebuilt hub combing it.

## 10. What the build needs, and what is not decided here

| Item | State |
|---|---|
| `goatbuilder import` with `--hold`, `--element`, `--approve`, `--evidence`, `--offline` | `--offline` built (the hub read skipped, its checks recorded not run); `--approve` built as the one-page review of ADR 1319 decision 10 (§7); the others designed here, not built |
| `goatnet_rebuild_approvers` in each goatnet's configuration | designed (slice 1 §6, here §3); not in any goatnet |
| The ledger kinds `kratos.identity.rebuild_hold` and `netbird.rebuild_hold`, their guards and re-apply, and the import's hold group beside ADR 1089's probation group | both kinds built (staged; `revocation-guard/kratos-rebuild-hold-remove.sql` and `netbird-rebuild-hold-remove.sql` before a rollback); the import's hold group is the one `goatbuilder import --hold` names, designed here (§2), not built |
| A registry step that advances a slot's generation without minting a leaf | designed here (§2); not built |
| Creating a person with a given id and a passkey through the Kratos admin API (§9) | to be confirmed against the pinned Kratos release before the build |
| The groups each machine class may hold, for the ceiling check of §5 | not recorded on main; until it is, the check is unrecorded, which fails a routine machine (§5) |
| The endpoint evidence each machine needs before it re-enrols in eviction mode (ADR 1319 decision 6) | `goatbuilder endpoint-evidence verify`, built in part: [`phoenix-endpoints.md`](phoenix-endpoints.md) |
| The root-of-trust check an eviction import runs first (ADR 1319 decision 8) | `goatbuilder rebuild-check`, built in part: [`phoenix-root-of-trust.md`](phoenix-root-of-trust.md) |
| The data-only check on each restore an eviction import loads (ADR 1319 decision 9) | `goatbuilder restore-check --kind files|postgres`, built in part: [`phoenix-restore-check.md`](phoenix-restore-check.md) |

## 11. Order of work

| Slice | Content | Kind | State |
|---|---|---|---|
| 1 | The extract (`phoenix-site-extract.md`) | design | written |
| 2 | Provenance (`phoenix-provenance.md`) | design | written |
| 3 | This document | design | written |
| 4 | The drill of ADR 1237 D7 on gate row I5's two-site goatnet | design | not written |
| 5 | `goatbuilder extract`, the provenance records, `goatbuilder import` | code | `goatbuilder extract` built in part; the provenance records and `goatbuilder import` not built |
