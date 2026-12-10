# Passkey ceremony record: the hardware passkeys an eviction rebuild may keep

| Field | Value |
|---|---|
| Status | **Designed, not built.** No part of this document is in code. It designs the ceremony record of ADR 1319 decision 4 (ADR 1319 is proposed together with ADR 1237's amendment) |
| Companions | [`phoenix-site-extract.md`](phoenix-site-extract.md) (§2.1, the passkeys the extract carries), [`phoenix-import.md`](phoenix-import.md) (§4 tiers, §8 the validation record), [`island-mode-write-inventory.md`](island-mode-write-inventory.md) (the write class of the new table) |
| Audience | Whoever builds the record, the extract and import fields that read it, and the Kratos image patch; the reviewer of the new replicated table |

## 1. What the record is for

**Plain.** After a suspected compromise, a site is rebuilt and every passkey is dropped except one kind: a
hardware security key that was registered in front of a witness, with its maker's attestation checked at
that moment, before the compromise began. The ceremony record is goat's proof that a given passkey is of
that kind. Without it the passkey is dropped and its holder re-binds through their sponsor.

**Detail.** ADR 1319 decision 4 keeps a passkey in eviction mode only when all of these hold: a ceremony
record exists for its credential id; the attestation chained to a hardware authenticator model on the
goatnet's declared list and the backup-eligible flag was clear; the ceremony is older than the extract's
`compromised_since`; Kratos registered it as passwordless; and its id and public key match the hub's
record. This document designs the first two and the time; the passwordless flag and the hub match are read
from Kratos's own credential by the extract (`phoenix-site-extract.md` §2.1).

Decision 4 keeps these keys because an intruder in the site's stores cannot have copied or added one. The
record therefore takes nothing on the site's word. The witness signs the ceremony with their own FIDO2 key,
which never leaves them, and the import checks that signature against the goatnet's configuration, not
against any database. It also verifies the attestation again from the hub's copy of the credential. A row
an intruder inserts or alters carries no valid signature, so the import drops that passkey.

## 2. What Kratos stores today, and what it does not collect

**Plain.** Kratos already keeps the attestation and the authenticator's model id for every passkey, but it
asks the browser for no attestation, so what it keeps cannot show which device made the key.

**Detail.** Kratos v1.3.1 (the version `ops/ory-fips/Dockerfile` builds, `.github/workflows/ory-fips-image.yml:75`)
stores per WebAuthn credential, in `identity_credentials.config` (`identity/credentials_webauthn.go:139-171`
in the Kratos source):

| Field | Holds |
|---|---|
| `id`, `public_key` | the credential |
| `attestation_type`, `attestation.object`, `attestation.client_data_hash`, `attestation.authenticator_data` | the attestation as the browser returned it |
| `authenticator.aaguid` | the authenticator model id |
| `flags.backup_eligible`, `flags.backup_state` | whether the key can be synced, and whether it is |
| `is_passwordless`, `added_at` | the first-factor flag (decision 11) and when it was added |

Its go-webauthn configuration (`driver/config/config.go:1480-1512`, `WebAuthnConfig` and `PasskeyConfig`)
sets no `AttestationPreference`, so registration asks for the WebAuthn default, `none`. With `none` the
browser returns an attestation of format `none` and may replace the AAGUID with zeros, so no record made
from today's credentials can name a hardware model.

## 3. The design

### 3.1 Kratos asks for direct attestation

**Plain.** The goat Kratos image is changed to ask the authenticator for its attestation, so the key's
maker vouches for the model at registration.

**Detail.** The image build already patches Kratos sources (`ops/ory-fips/Dockerfile:98-103`,
`graceful-patch.sh`). A patch of the same kind sets `AttestationPreference: protocol.PreferDirectAttestation`
in both configurations of `driver/config/config.go`, when the Kratos configuration enables it:
`ory_kratos_passkey_attestation: direct` in the `ory` role, rendered into `kratos.yaml.j2`. Off by default,
so a goatnet that keeps no ceremony records registers as today. Direct attestation changes nothing Kratos
verifies at sign-in; it only changes what Kratos stores.

### 3.2 The witness records the ceremony in goat-id-console

**Plain.** The person registers their hardware key in the normal Kratos settings page, in front of an
administrator. The administrator then opens the person in the identity console, picks the key just
registered, and records the ceremony. The console checks the attestation before it writes anything.

**Detail.** A new action in `ops/goat-id-console`, open to the groups that already edit identities:

1. lists the person's WebAuthn credentials added in the last 15 minutes (`added_at`), passwordless or not;
2. for the one the witness picks, verifies the stored attestation: the attestation object against the stored
   client data hash and authenticator data (go-webauthn's `protocol` package, the library Kratos uses), the
   statement's certificate chain to the attestation root that the FIDO Metadata Service (MDS3) lists for the
   statement's AAGUID, and the authenticator data's backup-eligible flag clear;
3. refuses, writing nothing, when any check fails, when the format is `none`, or when the AAGUID is not on
   the goatnet's declared list (§3.4), and names the check that failed;
4. builds the ceremony statement, a JSON object in RFC 8785 form: `goatnet`, `identity_id`, `credential_id`,
   `aaguid`, `attestation_sha256`, `witness` and `recorded_at` (the console's clock at this step);
5. has the witness sign it on their own workstation with their FIDO2 SSH key,
   `ssh-keygen -Y sign -f <witness's FIDO2 key> -n goat-passkey-ceremony <statement file>`, and verifies the
   signature against the allowed-signers file built from `goatnet_rebuild_approvers`
   (`phoenix-import.md` §3): the witness must be a rebuild approver, and the console refuses a witness
   recording a ceremony for themselves;
6. writes the record (§3.3), statement and signature included, only after every check above has passed.

The console verifies from what Kratos stored, so no second WebAuthn registration path exists in goat.

### 3.3 The record

**Plain.** One row per recorded passkey, in the Kratos database beside the identity, so it replicates to
the hub with the identity and the extract reads both in one place.

**Detail.** Table `public.goat_passkey_ceremony` in the `kratos` database:

| Column | Holds |
|---|---|
| `identity_id` | the person (references `identities.id`, deleted with it) |
| `credential_id` | the WebAuthn credential id, as Kratos stores it |
| `aaguid` | the model id the attestation verified |
| `attestation_format` | `packed`, `tpm`, `fido-u2f` or another verified format |
| `attestation_sha256` | SHA-256 of the stored attestation object, so a later read can tell the record still describes the same credential |
| `mds_blob_serial` | the serial number of the MDS3 blob the chain was verified against |
| `backup_eligible` | false, always (a true value is refused in §3.2) |
| `witness` | the witness's approver handle |
| `recorded_at` | the time of the ceremony |
| `statement` | the signed statement of §3.2 step 4, byte for byte |
| `signature` | the witness's `ssh-keygen -Y sign` signature over `statement`, namespace `goat-passkey-ceremony` |

The columns other than `statement` and `signature` exist for reading and for the console. The import reads
only the signed statement and the hub's own credential (§3.5).

Insert-only: no update; a row is deleted only with its identity. It is added to
`ory_spock_inclusion_tables.kratos` (`roles/ory-narrow-repset/defaults/main.yml:79-89`), and the insert is
an owner-site write under ADR 1205 D6, the same rule `goat_owner_creds` applies to credentials
(`ops/postgres/spock/hub-authority/kratos.sql`). The table gets its class row in
`island-mode-write-inventory.md` when it is built.

### 3.4 The declared models and the metadata blob

**Plain.** Each goatnet declares which hardware key models it accepts and supplies a copy of the FIDO
metadata at deploy time; nothing about either is compiled into the console.

**Detail.** `goatnet_passkey_models`, a list of AAGUIDs with a display name each, in the goatnet's
configuration, mounted into the console. The MDS3 blob (a JWS signed under the FIDO Alliance root) is a
deploy-time file, `goatnet_fido_mds_blob`. The console checks its signature and `nextUpdate` when it
starts, and refuses to record a ceremony with no blob or an expired one. The import reads the same two
values from the configuration (§3.5). A site with no outside
reach records ceremonies against the blob it was deployed with.

### 3.5 What the extract and the import read

**Plain.** The extract carries the ceremony record with each passkey it lists, and the import keeps a
passkey only when decision 4's conditions all hold.

**Detail.** `goat-site-extract/v1`'s per-passkey entry (`phoenix-site-extract.md` §2.1, today `id` and
`public_key`) gains `is_passwordless` and, where a row exists, `ceremony`: the row's `statement` and
`signature`. For a person in eviction mode (`phoenix-import.md` §5), the import keeps a passkey only when all
of these hold:

| Check | Read from |
|---|---|
| `ssh-keygen -Y verify -n goat-passkey-ceremony` passes for `statement` and `signature` against the allowed-signers file from `goatnet_rebuild_approvers`, and the signer is not the person | the goatnet's configuration, never a database |
| The statement's `goatnet`, `identity_id`, `credential_id` and `attestation_sha256` match the hub's identity and its stored credential | the hub |
| The attestation, verified again from the hub's stored credential (attestation object, client data hash, authenticator data), chains to the MDS3 root for its AAGUID; that AAGUID is on `goatnet_passkey_models`; backup-eligible is clear | the hub's credential, the MDS3 blob and model list in the configuration (§3.4) |
| The statement's `recorded_at` is earlier than `compromised_since` | the signed statement |
| `is_passwordless` is true, and the id and public key match the hub's record | the hub |

The row's own `aaguid`, `attestation_format` and `recorded_at` columns are not read. A passkey with no
`ceremony`, or one that fails any check, is dropped and its holder re-binds. Each check is one row named
`passkey_ceremony` in the person's `checks[]` in the validation record (§8), with the credential id and the
failed check in its detail. A failed check drops that passkey and never holds the person. The time is the
witness's signed word: the witness is a rebuild approver, trusted as approvals are (`phoenix-import.md` §7).
A privileged person re-binds whatever this says (ADR 1319 decision 4).

## 4. Order of work

| Step | What | Status |
|---|---|---|
| 1 | Kratos image patch and `ory_kratos_passkey_attestation` (§3.1) | designed, not built |
| 2 | `goat_passkey_ceremony`, its owner rule and its repset entry (§3.3) | designed, not built |
| 3 | `goatnet_passkey_models`, the MDS3 blob, and the console's checks, signed statement and action (§3.2, §3.4) | designed, not built |
| 4 | The extract's `is_passwordless` and `ceremony` fields, and the import's checks, signature and attestation re-verification (§3.5) | designed, not built |
