# Phoenix site extract: `goatbuilder extract` and `goat-site-extract/v1`

| Field | Value |
|---|---|
| Status | **Built in part.** `goatbuilder extract` (`crates/goatbuilder/src/extract.rs`, `ops/ansible/site-extract.yml`, `ops/ansible/files/site-extract/*.sql`) is built for people (§2.1), machines, both slots and mesh peers (§2.2), processes (§2.3), the exclusions (§3), the file (§4) with the rebuild's mode signed into it (ADR 1319 decision 1; GB-672) and each passkey's `is_passwordless`, the signature (§6), with `--at-site`, and the drift report beside it (§4.1, ADR 1319 decision 5), which compares policies by name: comparing their rules is designed, not built. It refuses (GB-651) while any live mesh peer has no provenance row ([`phoenix-provenance.md`](phoenix-provenance.md) §3). A person's `created_site` is read from `metadata_admin.created_site` ([`phoenix-provenance.md`](phoenix-provenance.md) §2) and a slot's from `slots.claimed_site` (§2.2), each reported as a site id. A person's last activity is read from `goat_identity_seen` ([`phoenix-provenance.md`](phoenix-provenance.md) §4). **Not built:** the `created_site` record of §5 for processes. It designs decisions D1 and D2 of [ADR 1237](../adr/1237-a-site-is-rebuilt-from-nothing-and-a-combed-extract-of-its-identities.md). ADR 1237 and [ADR 1319](../adr/1319-a-site-rebuild-is-hygiene-or-eviction-and-configuration-is-never-carried-in-the-extract.md), which amends it, are Accepted. |
| Gate | Not a gate row. ADR 1237 is listed under "Fast follow after 1.0" in [`goatbuilder-v1-gate.md`](goatbuilder-v1-gate.md) |
| Companions | [`phoenix-architecture.md`](phoenix-architecture.md) (the phoenix-native discipline, ADR 0208); [`island-mode-write-inventory.md`](island-mode-write-inventory.md) (every write to the admin stores, and which tables replicate) |
| Audience | Whoever builds `goatbuilder extract`, whoever designs `goatbuilder import` and its checks (ADR 1237 D4), and the reviewer of the sever-and-restore drill |

## 1. What the extract is

**Plain.** When a site is rebuilt, the extract is the only thing carried over from the old site. It is
one signed file listing the people, machines and processes the site owns, with their roles and the
public halves of their keys, and nothing that could let an intruder's foothold come back: no secret,
hash, session, log or data row.

**Detail.** `goatbuilder extract <site>` reads the hub's copy of the site's records over the replicated
tables and writes `<site>-<UTC time>.extract.json` (schema `goat-site-extract/v1`) beside a detached
signature `<site>-<UTC time>.extract.json.sig`. It changes nothing: every database read runs in one
`REPEATABLE READ READ ONLY` transaction per database, so each store is read at one instant. The file is
input to `goatbuilder import` (ADR 1237 D3 and D4), whose design is slice 3 (§7).

A second form, `goatbuilder extract <site> --at-site`, reads the site's own stores and writes the same
schema with `"source": "site"`. ADR 1237 D2 makes that file evidence only: the import lists every
difference between it and the hub's extract as an indicator of concern and never creates anything from it.

## 2. What is carried, and where each field is read at the hub

**Plain.** Each carried field is read from named tables, and those tables must reach the hub by replication.
Most fields exist on `main` today. The ones that do not are listed in §5 and appear in the file as
`{"unrecorded": "<reason>"}`, never as a guessed value.

The replicated sets are `ory_spock_inclusion_tables` (Kratos and Hydra,
`ops/ansible/roles/ory-narrow-repset/defaults/main.yml:79`) and the NetBird, portal and console sets in
`ops/ansible/roles/spock-mesh-peering/defaults/main.yml:215` (`spock_mesh_netbird_mgmt_tables`), `:292`
(`spock_mesh_portal_registry_tables`) and `:338` (`spock_mesh_id_console_onboard_tables`).

### 2.1 People (Kratos `identities`, database `kratos`)

A person belongs to the site when `metadata_admin.owner_site` names it. An identity with no `owner_site`
belongs to the hub (`ops/ansible/filter_plugins/kratos_owner.py`, ADR 1205 D5).

| Field | Source at the hub | On main |
|---|---|---|
| Identity id | `identities.id` | present |
| Handle and name | `identities.traits.email`, `traits.name` (`ops/ansible/roles/ory/templates/ory/identity-schema.json.j2:10`) | present |
| Roles | `traits.groups` (`identity-schema.json.j2:42`) and `metadata_public.groups`; NetBird `users.role` for the same person | present |
| Affiliation | `traits.aff`, `traits.org` (`identity-schema.json.j2:73`) | present |
| Owner site | `metadata_admin.owner_site` | present |
| Sponsor | `onboard_proposals.sponsor` of the proposal that onboarded the identity (`ops/goat-id-console/internal/onboardstore/schema.sql:23`) | present for identities onboarded through the console; none for the bootstrap admin or Ansible onboarding |
| Created at | `identities.created_at` | present |
| Created at which site | `metadata_admin.created_site`, written once at creation ([`phoenix-provenance.md`](phoenix-provenance.md) §2) | present for identities created since it was built; **unrecorded** for older ones and in a goatnet of one site |
| Last active | the latest `goat_identity_seen.seen_on` of the identity over every site, a date ([`phoenix-provenance.md`](phoenix-provenance.md) §4); `sessions` is never read | present where a site has recorded a login; **unrecorded** where none has, and on a goatnet of one site, which has no such table |
| Last credential change | the latest `identity_credentials.updated_at` of the identity | present |
| Passkeys, by reference | from each `identity_credentials` row of type `webauthn`, only each credential's `id`, `public_key` and `is_passwordless` (false where Kratos recorded no flag; ADR 1319 decisions 4 and 11) | present |

### 2.2 Machines (NetBird `peers`, database `netbird`; the portal registry's `slots`)

The portal registry is an admin store: the extract reads it wherever `admin_stores_shared_database` places it (ADR 1296).

A machine has up to two records: its mesh peer and, if it publishes on the fabric, its portal slot.

| Field | Source at the hub | On main |
|---|---|---|
| Enrolment identity | `slots.slot_id`, the fabric certificate's CN (`ops/goat-zenoh-portal/internal/registry/schema.sql:300`); `peers.id` | present |
| Class | `slots.node_class`; the peer's mesh groups | present |
| Mesh groups | `group_peers` rows for the peer; only the groups the configuration declares are carried, an undeclared one is a drift line (§4.1) | present |
| Owner site | for a slot, the site of the `slot_ranges` row whose `lo`..`hi` holds `slots.idx`, else the hub (`ops/goat-zenoh-portal/internal/registry/migrations/0005_multi_writer.sql:486`); for a peer, the site its `goat_peer_provenance` row names ([`phoenix-provenance.md`](phoenix-provenance.md) §3) | present |
| Sponsor | `slots.enrolled_by`, the custodian (`schema.sql:317`); `peers.user_id`, the person whose device it is | present where set; `enrolled_by` is empty on a developer self-slot |
| Created at | `slots.assigned_at`; `peers.created_at` | present |
| Created site | `slots.claimed_site`, the Spock node of the site that claimed the slot (portal registry version 30, [`phoenix-provenance.md`](phoenix-provenance.md) §5); for a peer, the site its `goat_peer_provenance` row names | present; unrecorded for a slot claimed before version 30, at a portal with no site, or read from a registry below 30 |
| Last seen | `peers.peer_status_last_seen` where NetBird has no `peer_connections` table; with it, last seen is local to the site a peer connects to and the field is **unrecorded**. `peers.last_login` | present, except as said |
| Mesh public key, by reference | `peers.key` (the WireGuard public key) | present |
| Fabric certificate, by reference | the slot's current `slot_leaves` row (`superseded_at` empty): `serial`, `generation`, `not_after` (`ops/goat-zenoh-portal/internal/registry/leaves.go:46`), written at each mint by `mintSlotLeaf`. A serial is unique under the issuing CA, so no fingerprint is needed to name the certificate | present |
| Platform workloads | `slots.workloads` (`schema.sql:321`), from which `ops/identity/gen-platform-spire-entries.py` derives the SPIRE entries | present |

A site's peers are those whose `goat_peer_provenance` row names the site's Spock node. While any live
peer has no row, the extract refuses (GB-651), names each such peer and the fix (re-enrol or delete), and
writes nothing. In a goatnet of one site (no Spock node) the hub's extract carries every peer and any other
site is refused. A site whose Spock node name (from its group_vars) is not a node of the `netbird`
database read is refused too (GB-651), never given an empty list of peers. The first two rules are [`phoenix-provenance.md`](phoenix-provenance.md) §3. Built: the peer fields
of this table and both refusals. A peer's record in the file has `kind` `mesh_peer`; the setup key it
enrolled with is never read.

A slot's owner is read with the rule of `portal_slot_owner` written out in the read
(`files/site-extract/portal.sql`): the function takes the caller's `search_path`, and the read runs with
`pg_catalog` only.

### 2.3 Processes

On `main` every process identity is declared or derived, so ADR 1237 D1 carries none of them as an
element. The extract still lists the hub's rows by reference so the import can find any that no
declaration explains:

| Kind | Declared by | What the extract lists |
|---|---|---|
| SPIFFE workload entries | `spire_registration_entries` (`ops/ansible/roles/spire/defaults/main.yml:212`), and platform entries derived from `slots.workloads` (`:210`) | nothing: the SPIRE datastore is per site and not replicated, and every entry is rebuilt from those two sources |
| OAuth clients | Each Hydra client writer is a playbook that runs at the hub only (row K15 of [`island-mode-write-inventory.md`](island-mode-write-inventory.md)). A site's own clients are named `<surface>-<site_id>` | `hydra_client.id`, `scope`, `redirect_uris` of each client whose id ends in `-<site_id>` and not in `-<other site_id>` for a longer site id of the goatnet that itself ends in `-<site_id>` (site `lab`'s extract leaves out `portal-field-lab`). Never `client_secret` |
| NetBird service users | `ops/netbird/service-identities.yaml`, minted by `ops/scripts/netbird-service-identities.py` | `users.id` and `service_user_name` of each row with `is_service_user` set. Never a personal access token |

The import runs after the rebuilt site has been deployed, and by then every declared client and service
user has been created again. A listed row the deploy did not create is undeclared, and the import shows
it with the indicator "no declaration or sponsor explains it" (ADR 1237 D4).

## 3. What the extractor never reads

**Plain.** The extractor reads named columns only. It never reads a whole row and drops the secrets
afterwards, so a column added later cannot leak into an extract.

The columns it must never select, with the reason each would be dangerous:

| Table | Columns never read | What they hold |
|---|---|---|
| Kratos `identity_credentials` | `config` of type `password`, `totp`, `lookup_secret` or `oidc` | a password hash, a TOTP shared secret, recovery codes, an upstream provider's access, refresh and ID tokens (OIDC is on where `icam_federation` lists providers, `ops/ansible/roles/ory/templates/ory/kratos.yaml.j2:221`) |
| Hydra `hydra_client` | `client_secret` | the client secret's hash |
| Hydra `hydra_jwk` | all | signing keys |
| NetBird `setup_keys`, `personal_access_tokens` | `setup_keys.key`, `personal_access_tokens.hashed_token` | enrolment and API credentials |
| Console `operator_key_secrets`, `onboard_proposal_keys` | all | site-local secrets, not replicated (`spock-mesh-peering/defaults/main.yml:397`) |

The build PR carries a test that runs the extractor against a fixture that holds a value in each of these
columns and fails if any appears in the output.

## 4. The file

**Plain.** One JSON document per site, with a fixed byte form, so the same records always produce the
same bytes and the signature covers exactly what a reader sees.

```json
{
  "schema": "goat-site-extract/v1",
  "goatnet": "<goatnet>",
  "site": "<site>",
  "source": "hub",
  "read_at": "<site the records were read at>",
  "taken_at": "<RFC 3339 UTC>",
  "signer": "<handle on goatnet_rebuild_approvers>",
  "mode": "hygiene | eviction",
  "scope": ["<site>", "..."],
  "compromised_since": "<RFC 3339 UTC>",
  "people":   [ { "id": "...", "fields": { "...": "..." } } ],
  "machines": [ { "id": "...", "fields": { "...": "..." } } ],
  "processes":[ { "kind": "oauth_client", "id": "...", "fields": { "...": "..." } } ]
}
```

- `source` is `hub` or `site`; `read_at` names the site whose database was read.
- `mode` is the rebuild's mode (ADR 1319 decision 1), given as `--mode hygiene` or `--mode eviction`;
  `scope` (the sites presumed compromised, sorted, naming the site being rebuilt and only sites the
  goatnet declares) and `compromised_since` (written in UTC) are present for an eviction only. The
  extract refuses (GB-672), before reading anything, a missing or other mode, an eviction without its
  scope or start time, and a hygiene run given either. Built.
- Arrays are sorted by `id`; keys are sorted; the bytes are the JSON Canonicalization Scheme (RFC 8785).
- A field with no source on `main` holds `{"unrecorded": "<reason>"}`. The import shows that to the
  approver as it stands.
- Apart from `taken_at`, the file holds nothing that differs between two reads of unchanged records.

Built. The keys under `fields`: a person has `handle`, `name`, `roles` (`groups`, `metadata_groups`,
`netbird_role`), `affiliation` (`aff`, `org`), `owner_site`, `sponsor`, `created_at`, `created_site`,
`last_active`, `last_credential_change` and `passkeys`; a slot has `kind`, `class`, `owner_site`, `sponsor`,
`created_at`, `created_site`, `fabric_certificate` and `workloads`; an `oauth_client` has `scope` and
`redirect_uris`, a `netbird_service_user` its `service_user_name`. Every `owner_site` and `created_site` is a
site id, so the two compare: a store that records a site by its Spock node name (a person's `owner_site`, a
slot's `claimed_site`) is reported as the site id whose group_vars name that node
(`site_field` in `crates/goatbuilder/src/extract.rs`); a node no site names, or more than one site names, is
unrecorded, with the node under `node`. `goatbuilder import` gives a person whose `owner_site` names such a
node the `owner_site` indicator with that reason, since an owner that is no single site is not this site. A person onboarded by more than one
console proposal lists every sponsor. A store the read host does not carry (no ID console) leaves its
fields unrecorded; no portal registry means no slots. `tests/test_site_extract_reads.py` runs the reads
and the play against a Postgres holding a value in every column of §3 and fails if one appears.

### 4.1 The drift report

**Plain.** Settings are never carried. Beside the extract, goatbuilder writes a list of every NetBird
setting the site's store holds that the goatnet's configuration does not declare. Nothing applies it; a
setting on the list comes back only through a reviewed change to the configuration (ADR 1319 decision 5).

**Detail.** Built. `goatbuilder extract` writes `<site>-<UTC time>.drift.json` next to the extract, in the
same byte form (§4), and signs it the same way (§6):

```json
{
  "schema": "goat-site-drift/v1",
  "goatnet": "<goatnet>", "site": "<site>", "source": "hub", "read_at": "<site>",
  "taken_at": "<RFC 3339 UTC>", "signer": "<handle>",
  "extract": "<the extract's file name>", "extract_sha256": "<hex>",
  "declared_at": "<commit of the tree goatbuilder ran from>",
  "acl_site": "<the taxonomy and matrix entry read>",
  "drift_count": 0, "unread_tables": [], "policy_rules_compared": false,
  "lines": [ { "kind": "...", "id": "...", "name": "...", "detail": "..." } ]
}
```

The settings are read in `files/site-extract/netbird-config.sql`, named columns only, in one read-only
transaction. The declared side is what the same tree's deploy applies:

| Kind | Read from | A line when | Declared in |
|---|---|---|---|
| `group` | `groups` (not `All`, not issued by a sign-in or an integration) | its name is not declared | `netbird_acl_taxonomy.yml`, the entry of the goatnet's ACL site (a joiner's `join_founder_site`) and of each exercise hosted on it, expanded by `tasks/netbird-exercise-expand.yml` |
| `group_membership` | the site's mesh peers' groups (§2.2) | the group is not declared; the membership is left out of the extract's `groups` | as for `group` |
| `policy` | `policies` | its name is not a rule of the matrix entry (an exercise's rules named `<prefix> · <rule>`, as `netbird-acl-cutover.yml` names them) | `netbird_acl_matrix.yml` |
| `name_server_group` | `name_server_groups` | its name is no site's `<site_id>-mesh-dns` or `mesh_dns_nameserver_group` | each site's group_vars (`goat-coredns.yml`, `mgmt-host-dns.yml`) |
| `route`, `network`, `network_router`, `network_resource`, `posture_check`, `dns_zone`, `dns_record` | `routes`, `networks`, `network_routers`, `network_resources`, `posture_checks`, `zones`, `records` | always: no playbook on `main` writes one | nothing on `main` |
| `setup_key` | `setup_keys`: `id`, `name`, `revoked`, `auto_groups` (never `key`) | it is not revoked and puts its peers in an undeclared group | as for `group` |
| `dns_setting` | `accounts.dns_settings_disabled_management_groups` | it names any group | nothing on `main` |

Two limits, stated in the report itself. A policy is compared by its name only: `policy_rules` content
(sources, destinations, ports, protocol, action, enabled) is not compared with the matrix, so a declared
policy whose rules were widened gives no line; `"policy_rules_compared": false` says so, and a drift count
of zero does not yet mean the site holds exactly its declared state (ADR 1319 decision 5): comparing rules
is designed, not built. A table the read cannot find is named: when a core table (`accounts`, `groups`,
`policies`, `policy_rules`, `setup_keys`) is absent the read reached another database or schema, and the
extract refuses (GB-652) and writes nothing; any other absent table (one an older NetBird lacks) is listed
under `unread_tables`, and no count is claimed over it.

The other replicated `netbird` tables are identities, their credentials or goat's own records, never
settings: `peers`, `group_peers`, `users`, `personal_access_tokens`, `user_invites`, `account_onboardings`,
`jobs`, `policy_rules` (a policy's rules, which the drift report names by their policy), and the `goat_*` tables. `drift_count` is the number of
lines; ADR 1319 decision 5 has the import record it in the validation record (`phoenix-import.md` §8), which is not built.

## 5. Provenance gaps on main

**Plain.** ADR 1237's checks need to know where each identity was created, who sponsored it and when it
was last used. Three of those facts are not recorded at the hub today. Recording them is the second
design slice; until then the extract marks them unrecorded.

| Gap | Why it matters (ADR 1237 D4 indicator) | Where it would be recorded (designed in slice 2) |
|---|---|---|
| The site that created a person, machine or process (`created_site`) | "Created at a severed site, or at a site that is not its owner" | for a person, `metadata_admin.created_site` ([`phoenix-provenance.md`](phoenix-provenance.md) §2), built and read by the extract; for a slot, built: `slots.claimed_site` (§2.2); for a process, none: a declared process is rebuilt from its declaration |
| The site a mesh peer belongs to | the extract cannot select a site's peers at all (§2.2) | `goat_peer_provenance` in the `netbird` database ([`phoenix-provenance.md`](phoenix-provenance.md) §3); the extract reads it (§2.2) |
| A person's last activity at another site | "Unused for longer than its class's dormancy threshold" | built: `goat_identity_seen` in the `kratos` database ([`phoenix-provenance.md`](phoenix-provenance.md) §4); the extract reads it (§2.1); `sessions` stays local |

## 6. The signature

**Plain.** The person who runs the extract signs it with the SSH key on their hardware token, and the
import accepts only signatures from people named in the goatnet's configuration.

**Detail.** The signature is `ssh-keygen -Y sign -n goat-site-extract` with the operator's FIDO2 key
(`sk-ssh-ed25519@openssh.com` or `sk-ecdsa-sha2-nistp256@openssh.com`, key types goatbuilder already accepts for an image's authorized keys,
`crates/goatbuilder/src/authorized_keys.rs:23`). The import checks it with `ssh-keygen -Y verify` against
an allowed-signers list made from `goatnet_rebuild_approvers`: one entry per person, a handle and an SSH
public key, held in the goatnet's configuration and not in any database (ADR 1237 D8). The signer of an
extract must be on that list. ADR 1237 D4 already stops them approving elements of their own extract.

Built: `goatbuilder extract <env> --site <site> --signer <handle> --key <path> --mode hygiene|eviction` reads
`goatnet_rebuild_approvers` from the site's group_vars, else `group_vars/all`, as a list of
`{handle, ssh_key}`. Before reading anything it refuses (GB-652) a signer not on the list, a listed key that
is not a FIDO2 type, and a `--key` whose public half is not the listed key. After signing it checks the
signature with `ssh-keygen -Y verify` against the whole list, and removes the file when signing fails.

The two signing paths already in goatbuilder do not fit. The bundle signature (`cosign sign-blob`,
`crates/goatbuilder/src/bundle.rs:533`) is keyless and needs the public Sigstore service, which an
environment with every site down may not reach. `intent-sign` (`ops/enrollment/cmd/intent-sign`) signs
with the goatnet's offline-CA key, which names the goatnet and not a person, and ADR 1237 D1 requires the
extract to name who took it.

## 7. Order of work

| Slice | Content | Kind | State |
|---|---|---|---|
| 1 | This document: the extract's fields, sources, exclusions, file and signature | design | written |
| 2 | Provenance: the three records of §5, each with its writer and its replication | design | not written |
| 3 | `goatbuilder import`: the per-element checks, the validation record, approvals | design | not written |
| 4 | The drill of ADR 1237 D7 on gate row I5's two-site goatnet, step by step with its pass condition | design | not written |
| 5 | `goatbuilder extract`, then the provenance records, then `goatbuilder import` | code | `goatbuilder extract` built, mesh peers and the drift report included; the peer provenance record built, the other provenance records and `goatbuilder import` not built |

Slices 1 to 4 change no code and no running system. `goatbuilder extract` only reads.
