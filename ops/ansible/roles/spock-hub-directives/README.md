# spock-hub-directives

Carries out the goatnet hub's directives at this site ([ADR 1205](../../../../docs/adr/1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md)).

The hub is the goatnet's highest-echelon site, named by `goatnet_hub_site` (a Spock node
name) in the goatnet's group_vars. It acts on other sites only by inserting rows into
`goat_hub_directives` in the `netbird` database, which spock-mesh-peering installs
(`ops/postgres/spock/hub-authority/netbird.sql`) and replicates. A 30-second timer runs
`spock-hub-directives.sh` at each site:

| Directive | What this site does |
|---|---|
| `sever_site <node>` | Disables its subscriptions from `<node>` in every Spock database. The hub's admin revokes the severed site's mesh peers through the ADR 1193 ledger by hand |
| `restore_site <node>` | Re-enables them, after the site was re-seeded from the hub |
| `admit_site <node>` (`body.reason`, `body.expires`) | Records the hub's admission of `<node>` until `expires` (RFC 3339 with its offset). Before this site creates a subscription from `<node>`, `spock-mesh-peering` and `ory-narrow-repset` read `goat_hub_authorized('<node>')` and refuse with GB-646 unless it is true ([ADR 1309](../../../../docs/adr/1309-a-join-is-checked-at-the-site-it-enters.md)). A body with no reason, or an expiry without an offset or already past, is recorded `failed`. It does not readmit a severed node: only a later `restore_site` does |
| `identity_edit <id>` (`body.patch`) | Kratos `PATCH`, only if this site owns the identity |
| `identity_delete <id>` | Kratos `DELETE`, only if this site owns the identity |
| `identity_resave <id>` | Re-issues the identity's Kratos rows with the same ids (`goat_identity_resave`), only if this site owns it |
| `transfer_owner <id>` (`body.site`) | Sets `metadata_admin.owner_site` through `goat_transfer_owner` in the Kratos database (the store refuses any other move of it), only if this site owns it now |
| `netbird_push <account id>` | Makes this site's NetBird management push the account's network map to its peers after a partition heals (inventory rule X15): creates a disabled policy over the All group through the management API and deletes it. Carried out at every site, the hub included, once this site's netbird subscription from every peer is replicating and the peer's slot for it has confirmed the peer's current WAL; until then it stays pending. A disabled subscription (a severed site) is not waited on |

`netbird_push` calls this site's management (`spock_hub_directives_netbird_url`, by default
`https://<public_mgmt_fqdn>`) with the site's existing NetBird API token, `<SITE>_NB_API_TOKEN`
from the operator's environment when the role runs, which the role writes to
`/etc/spock-hub-directives.netbird-token` (root, 0600); the env file names only the file.
A run with no token removes that file, so a token an earlier run wrote is not used.
With no URL or token the directive is recorded `refused` with GB-575, counted in
`goat_hub_directives_unconfigured_total`, and the run exits 2: supply the token, re-run the
role, and issue a new `netbird_push` at the hub. Every site installs the ledger SQL that
lists the kind before the hub issues one: a row of a kind a site does not list fails at
that site's apply.

A directive whose commit came from a node other than the hub is recorded `refused_origin`
and counted in `goat_hub_directives_refused_total`. One whose origin cannot be read yet is
left pending (`goat_hub_directives_pending`) and retried on the next run. Each site's verdicts are in its own
`goat_hub_directive_applied` table, which is not replicated:

```sql
SELECT d.kind, d.subject, a.verdict, a.origin, a.detail, a.at
  FROM goat_hub_directives d JOIN goat_hub_directive_applied a USING (id) ORDER BY a.at DESC;
```

Admit a site at the hub before it joins:

```bash
goatbuilder admit-site zagros --site zagros_c --reason 'third site, approved' --expires 2026-12-31T00:00:00+00:00 --ack <your handle>
```

Issue any other directive at the hub only:

```sql
INSERT INTO goat_hub_directives (kind, subject, actor) VALUES ('sever_site', 'zagros_b', '<your handle>');
```

Right after a `sever_site`, list at the hub what the severed site committed since a stated time
([ops/postgres/sever-list](../../../postgres/sever-list/README.md), ADR 1205 D11), and revoke each
listed row through the ADR 1193 ledger or a directive. The list is taken at the sever: Postgres
keeps a commit's origin only while it keeps that commit's timestamp.

With `spock_hub_directives_owner_reassert: true` each run also re-issues the identities
this site queued after a partition healed: an identity this site owns, or owned before a
transfer the other site had not seen, for which it rejected another site's row
(`goat_owner_reassert`, in `ops/postgres/spock/hub-authority/kratos.sql`). Each re-issue
is its own transaction and removes the identity's queue entry; a failed attempt is
counted and retried on the next run, and an identity with 3 attempts in one hour waits.
The log line names the identity id, the queue reason, the result and the attempt number
only.

The same run, where the portal registry is in Postgres (`spock_hub_directives_portal_db`,
set from goat-zenoh-portal-store's `portal_db_database` when `portal_store` is `postgres`, and
`spock_hub_directives_portal_schema`, its `portal_db_tables_schema`: the `portal_registry`
database and `public` while `admin_stores_shared_database` is false, `goat_admin` and schema
`portal_registry` while it is true, ADR 1296), also writes again each slot
this site owns that a hub re-stamp of an earlier assignment arrived for
(`portal_slot_reassert()`, registry schema version 25): the slot's row then reaches the
hub later than the re-stamp, so the newer assignment stands at both sites. Each slot is
written on its own: one a local guard refuses stays queued, is named in a warning and
counts as a failed re-issue, and the others are still written. A registry without that
function is skipped; a failed call counts as a failed re-issue.

The flag is off by default: turn it on once every site runs the receiving triggers in
that file. The owner's rule for credentials (within one cut its rows win) applies from
install, so until the flag is on, the owner and another site each keep their own
credentials of an identity whose save crossed the owner's, and the identity waits in the
queue. Each run exports, whether or not the flag is on:

| Metric | Counts |
|---|---|
| `goat_owner_reassert_pending` | identities queued to re-issue |
| `goat_owner_reassert_capped` | queued identities with 3 attempts in the last hour; alert `GoatOwnerReassertCapped` |
| `goat_owner_reassert_failing` | queued identities with a failed attempt; three failures reach the cap within three runs, so `GoatOwnerReassertCapped` covers it |
| `goat_owner_reship_short` | re-issues received here in the last day that left an identity without a first-factor credential, an identifier or an address it had here (`goat_owner_reship_short` in the Kratos database names them); alert `GoatOwnerReshipShort` |
| `goat_owner_reassert_counts_ok` | 1 when the run read these counts, 0 when the query failed; alert `GoatOwnerReassertCountsFailing` |

`goat_hub_directives_last_run_seconds`, written at the end of every run, feeds
`GoatHubDirectivesStale`: a stopped runner leaves its last file, and every gauge above
keeps its last value. The rules are in `ops/compose/mgmt-host/monitoring/rules/spock.yml`.

`site-bootstrap.yml` applies the role at every site that replicates with Spock and names
its hub; run it alone with `--tags hub-directives`. The role refuses to run without `goatnet_hub_site`. psql runs inside the local Postgres
container as `postgres`, so the env file holds no password. The partition harness
(`ops/postgres/spock/tests/partition-harness`) runs this same script.
