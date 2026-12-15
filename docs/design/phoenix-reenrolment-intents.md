# Phoenix re-enrolment intents: how a machine that passed the comb gets back on

| Field | Value |
|---|---|
| Status | **Designed; the document is built.** The intent document, its signing, verification and the redemption field checks are built (`ops/goat-zenoh-portal/internal/intent`); everything else here is designed, not built (§6). It designs decision 7 of [ADR 1319](../adr/1319-a-site-rebuild-is-hygiene-or-eviction-and-configuration-is-never-carried-in-the-extract.md) for machines; the recovery codes decision 7 gives people are designed in [`passkey-first-factor.md`](passkey-first-factor.md) §4 |
| Gate | Not a gate row. ADR 1237 is listed under "Fast follow after 1.0" in [`goatbuilder-v1-gate.md`](goatbuilder-v1-gate.md) |
| Companions | [`phoenix-import.md`](phoenix-import.md) (the comb, the holds, the validation record this document binds to); [`phoenix-site-extract.md`](phoenix-site-extract.md) (the extract and its `--mode`); the machine enrolment an intent replaces, `ops/goat-zenoh-portal/internal/api/machine_enroll.go` |
| Audience | Whoever builds the intent in the portal and the import, a machine's custodian, and the reviewer of the sever-and-restore drill |

## 1. What an intent is

**Plain.** When a site is rebuilt in eviction mode, every machine's old keys are dropped. A machine that
passes the comb must still get back on the mesh and the fabric, and doing that by hand for hundreds of
machines would make eviction take days. The hub signs a short-lived, single-use note for each passing
machine, saying exactly what it may come back as. The machine makes new keys and hands in the note with
its new public keys; the portal checks the note and admits the machine only as the note says.

**Detail.** For each machine with the verdict `released` in a validation record (`phoenix-import.md` §8),
the import writes one intent: in eviction mode for every such machine, in hygiene mode only for one whose
key check failed (ADR 1319 decision 7). A machine that is held gets none. A person never gets an intent;
people re-bind with a recovery code.

## 2. The document

An intent is a JSON document, `goat.reenrolment.intent/v1`, in the canonical form every signed document of
the portal uses: keys sorted, no insignificant whitespace (`Canonical`,
`ops/goat-zenoh-portal/internal/carriage/carriage.go:94`).

| Field | Value |
|---|---|
| `schema` | `goat.reenrolment.intent/v1` |
| `goatnet` | the goatnet's name; an intent for another goatnet is refused |
| `element` | the machine's slot anchor, the id the extract and the validation record use |
| `class` | the machine's node class as born (the slot's registry record), which fixes the groups it may hold |
| `groups` | the mesh groups the comb passed for it, never more than its class's ceiling (`phoenix-import.md` §5) |
| `owner_site` | the site the machine enrols at; the only portal that redeems it (§5) |
| `generation` | the slot generation the hold advanced to (`phoenix-import.md` §2); the redeemed leaf is minted at it |
| `validation_record` | the SHA-256 of the validation record whose `released` verdict the intent rests on |
| `mode` | `eviction` or `hygiene`, as signed into the extract |
| `custodian` | the identity id of the machine's custodian (§4); only that person's session redeems it (§5) |
| `endpoint_evidence` | in eviction mode, the SHA-256 of the machine's ADR 1319 decision 6 record (a fresh-install record or a boot-state quote) that the import accepted; absent in hygiene mode |
| `nonce` | 32 random bytes, base64url, from the signer's random source |
| `not_after` | issue time plus 24 hours, RFC 3339 UTC; the lifetime of a person's recovery code (ADR 1319 decision 7) |
| `signer`, `signature` | the signer certificate's common name; an ECDSA P-256 signature over a fixed prefix and the canonical document without `signature`, as `carriage.Signer` signs (`carriage.go:161`, `:279`) |

An intent is a credential and is handled as one, as a machine's setup key is today: it is never written to
disk in the clear, it is shown once, and the validation record keeps only each intent's SHA-256. A copy in
the wrong hands is still not enough on its own to enrol: redemption also needs the custodian's own session
at the owner site (§5).

## 3. Who signs it

The hub's portal signs, as the enrolment authority that mints slot leaves (`mintSlotLeaf`,
`ops/goat-zenoh-portal/internal/api/slot_leaf.go:30`). It signs with a key of its own for intents, never
the carriage signer's key: a key leaked from one kind of document must not sign the other. The key and its
certificate come from the deployment's configuration, as the carriage signer's do (`LoadSigner`,
`carriage.go:171`); with none configured, the import refuses to write intents and names what to supply.

The certificate chains to the goatnet's offline CA root, the trust anchor `certmint` already puts in every
bundle. Every leaf of that CA chains to the same root, so the chain alone does not say a certificate is the
intent signer's: each portal's configuration also pins the SHA-256 fingerprint of the intent signer's
certificate, and a signature by any other certificate is refused. In an eviction the hub is outside the evicted scope by
definition (ADR 1237); when the hub itself is rebuilt (`phoenix-import.md` §9), machines enrol again from
the start and no intent is written.

## 4. Issue and handover

1. `goatbuilder import <site> --extract <file>` writes the validation record and releases what passes
   (`phoenix-import.md` §2, §8).
2. For each machine released, the import asks the hub's portal to sign an intent, with the record's SHA-256.
   The portal refuses when the record does not name the machine as `released`, when the slot's generation
   is not the one the hold set, when `groups` exceeds the class's ceiling, or, in eviction mode, when the
   record holds no accepted decision 6 evidence for the machine (a machine without it stays held, ADR 1319
   decision 6).
3. The portal keeps each signed intent for the console and returns only its SHA-256, which the import
   writes into the validation record's summary. No intent is written beside the record.
4. The console shows each intent once to the machine's custodian, the person the intent names: the person
   in `slots.enrolled_by` for a machine enrolled through the portal, or the owner of its mesh peer. The
   custodian carries it to the machine as they carry a machine's setup key today (`machine_enroll.go`).

## 5. Redemption

On the machine, enrolment makes a new mesh key and a new fabric key pair. The custodian, signed in to the
owner site's portal in their own session, submits the intent and the two public keys, as they submit a
machine enrolment today (the custodian gate of `machine_enroll.go`). The portal admits the machine only
when all of these hold, in this order, and otherwise refuses with the reason:

1. the signature verifies against a certificate that chains to the offline CA root, and that
   certificate's fingerprint is the pinned intent signer's (§3);
2. the signed-in person is the intent's `custodian`;
3. `goatnet` is this goatnet and `owner_site` is this site;
4. `not_after` has not passed;
5. the nonce has not been redeemed: the portal inserts it into a table of redeemed nonces, keyed by nonce,
   in the same transaction as the mint, and a second redemption fails on the key;
6. the slot is still at `generation`, so a rotation or a later hold since the intent was signed voids it.

It then mints the fabric leaf for the presented public key at the slot's generation, and mints a one-off
setup key whose groups are the intent's `groups`, as the mesh-key re-mint does today for a machine's
born-as class (`ops/goat-zenoh-portal/internal/api/machine_mesh_key.go`).

Redemption happens only at the owner site, so the nonce table needs no replication to stay single-use:
one portal is the only place an intent can be spent. The table, `portal_intent_redeemed` (schema
version 31), is site-local, a local table in no replication set (`registry.LocalTables`); the
validation record and the slot's leaves are what the other sites read.

## 6. What the build needs

| Part | Status |
|---|---|
| The intent document, its signer, sign and verify against the pinned signer, and the checks of §5 that need no database (custodian, goatnet, site, expiry) | built: `ops/goat-zenoh-portal/internal/intent/intent.go`, tested in `intent_test.go` (a leaf of the same root that is not pinned, a widened group list, an unknown field, a reader who is not the custodian, another site, expiry) |
| The redeemed-nonce table and the generation check: `RedeemIntent` spends the nonce under the registry write lock only while the slot is at the intent's generation | built: `ops/goat-zenoh-portal/internal/registry/intent_redeemed.go`, migration `0031_intent_redeemed_site_local.sql`, tested in `intent_redeemed_test.go` (spent once, an earlier generation, a slot moved on, an unknown slot) |
| The routes that issue and redeem, and their row in `island-mode-write-inventory.md` | designed here, not built |
| A mint of a fabric leaf for a public key the device made. Today the portal makes the private key and hands it out in the bundle (`ops/goat-zenoh-portal/internal/certmint/certmint.go`) | designed here, not built |
| The import asking for intents after the validation record is written | designed here, not built; needs the import of `phoenix-import.md` |
| The console's custodian view of an intent | designed here, not built |
| The intent signer's key and certificate at the hub, and its pinned fingerprint at every portal, in each goatnet's configuration | designed here; not in any goatnet |
| The decision 6 evidence the import accepts for a machine in eviction mode | `goatbuilder endpoint-evidence verify` (PHOENIX P5a, in progress); the intent binds that record's SHA-256 |
| The netbird side: the old peer deleted through the ledger (`netbird.peer.deleted`) and the new peer admitted into the intent's groups | the deletion is ADR 1319's table; the admission reuses the setup-key mint above |
