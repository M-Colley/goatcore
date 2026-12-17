# ADR 1319 — A site rebuild is hygiene or eviction; eviction carries identities and recorded hardware passkeys only, and configuration is never carried

| Field | Value |
|---|---|
| Status | Accepted (2026-12-10); amended (Amendment 1 2026-12-17: a recovery code's sessions end one at a time, each by its own time; Amendment 2 2026-12-17: the sweeper finds them in Kratos's list of active sessions, not by the mint record). Built in part: passkeys as the first factor (decision 11) in the `ory` role, off by default, with the deletion of stored password hashes built and measured on one database, and the recovery-code mint record built ([`passkey-first-factor.md`](../design/passkey-first-factor.md)); the mode signed into the extract with each passkey's `is_passwordless` ([`phoenix-site-extract.md`](../design/phoenix-site-extract.md)); and the root-of-trust check of decision 8 as `goatbuilder rebuild-check` ([`phoenix-root-of-trust.md`](../design/phoenix-root-of-trust.md)). Each design doc names its built and designed rows. Designed, not built: the per-goatnet switch, the import's handling of the two modes, the drift report, the eviction re-issue, the passkey ceremony record, the re-enrolment intents and the rest of the recovery-code rules, the data-only check and the privileged review page. Built parts it reuses: `goatbuilder extract` (in part) and the release checks of ADRs 1252, 1316 and 1317 (in part) |
| Date | 2026-12-10 |
| Deciders | maintainer |
| Repo scope | goat core (goatbuilder `extract` and `import`, the identity, mesh and workload-identity planes, the portal registry) |
| Amends | [ADR 1237](1237-a-site-is-rebuilt-from-nothing-and-a-combed-extract-of-its-identities.md) (D1, D4, D5, D6, D8 and two consequences; the sentences are listed under "Changes to ADR 1237") |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 0208](0208-phoenix-native-peer-discipline.md) (phoenix-native peers) · [ADR 1205](1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md) (the hub; sever and restore, D4) · [ADR 1193](1193-revocations-are-absorbing-on-replicated-mesh-and-identity-tables.md) (the revocation ledger) · [ADR 1252](1252-goatbuilder-trusts-a-declared-list-of-release-signers-and-a-signer-change-overlaps.md), [ADR 1316](1316-every-release-artifact-is-rebuilt-in-a-clean-environment-and-must-match-before-it-is-signed.md), [ADR 1317](1317-each-release-carries-one-offline-verification-bundle-checked-from-the-trust-goatbuilder-holds.md), [ADR 1318](1318-every-binary-and-image-carries-a-signed-sbom-and-provenance-checked-before-use.md) (release trust) · [`phoenix-site-extract.md`](../design/phoenix-site-extract.md), [`phoenix-provenance.md`](../design/phoenix-provenance.md), [`phoenix-import.md`](../design/phoenix-import.md), [`phoenix-drill.md`](../design/phoenix-drill.md) |

## TL;DR (for a layperson)

People sign in to a goatnet with a passkey alone, and no password needs to exist: a person without a
passkey gets a one-time recovery code from their sponsor and registers one. A site can be rebuilt for two
different reasons, and the rebuild now says which. A **hygiene rebuild** is routine upkeep: the site is
rebuilt from nothing, its people, machines and services come back after the usual checks, and they keep
the passkeys and machine keys that pass those checks, so people sign in as they did before. An **eviction
rebuild** follows a suspected break-in: only the list of who belongs and what role they hold comes back.
Every key, certificate and service identity is made new, and every device must prove it is clean before
it rejoins. A person whose hardware security key was registered in a witnessed ceremony keeps it and
signs straight back in with it; everyone else gets a new recovery code from their sponsor, after the
sponsor has checked who they are outside the goatnet. Administrators always go through that check. In both modes, settings such as network groups, access rules, routes and DNS are never
copied from the old site: they are applied again from the goatnet's written configuration, and anything
the old site had that the configuration does not is listed in a report and stays out until someone
changes the configuration on purpose.

## Context

ADR 1237 rebuilds a site from nothing plus a signed extract of the identities it owns, and combs each
identity again before it acts. It decided what is carried and how each element is checked. It did not
distinguish why the site is being rebuilt, so it carries the same set whatever the cause: passkeys and
machine keys that pass the comb stay valid. That is right for routine rebuilds and wrong after a
compromise, where a key that passes a comparison against the hub's record may still be in an intruder's
hands.

Established practice for recovering from an identity compromise treats every credential, key and trust
relationship inside the affected scope as suspect, and removes the intruder in one coordinated action
rather than piece by piece:

| Source | What it contributes here |
|---|---|
| CISA Analysis Report AR21-134A, *Eviction Guidance for Networks Affected by the SolarWinds and Active Directory/M365 Compromise* (2021) | Eviction as a planned, whole action in phases (pre-eviction, eviction, post-eviction): rebuild affected hosts from known-good media, and reset or re-issue the credentials, keys and secrets of the affected identity systems, rather than cleaning them in place |
| Microsoft, *Recover from systemic identity compromise* (Microsoft Learn, security operations) | Regain a trusted administrative position first, from administrative workstations and accounts the intruder cannot reach, before remediating the identity system itself; review privileged accounts and replace credentials and trust relationships |
| NIST SP 800-61 Revision 3 (2025), incident response as a CSF 2.0 Community Profile | Places recovery under the CSF 2.0 Recover function, including verifying the integrity of backups and restoration assets before use (RC.RP-03) and of restored assets before returning to service (RC.RP-05) |
| NIST SP 800-184, *Guide for Cybersecurity Event Recovery* (2016) | Recovery is planned and exercised before it is needed, and measured |

None of these sources prescribes goat's mechanism. This ADR takes three points from them: the
administrative path is made trustworthy before the rebuild, credentials inside the scope are replaced
rather than compared, and restored material is checked before it is used.

Two further gaps in ADR 1237 matter in both modes. The extract carries a machine's mesh groups
(`phoenix-site-extract.md` §2.2), and nothing stops configuration that drifted on the old site (a
NetBird group or policy made by hand, a route, a DNS entry) from returning through a carried
membership or a re-seed. And ADR 1237 D4 asks for a signed approval per privileged element, which on a
site with many privileged elements spreads one review over many separate signatures with no single
place an approver sees the whole set.

## Decision

Decisions here are numbered 1 to 11. ADR 1237's decisions are always written "ADR 1237 D*n*".

### 1 — Every rebuild declares its mode, and the mode is signed into the extract

**Plain.** The person who takes the extract says whether this is a hygiene or an eviction rebuild. The
mode is part of the signed file, so the import cannot be run in a weaker mode than the one declared.

**Detail.** `goatbuilder extract` takes `--mode hygiene` or `--mode eviction` (designed, not built). The
file gains `mode`, and for eviction `scope` (the sites presumed compromised) and `compromised_since` (the
earliest time the compromise is presumed to have begun, RFC 3339). The import refuses an extract with no
mode, and refuses to run a mode other than the extract's. A site severed under ADR 1205 D4 is always
rebuilt in eviction mode. When the hub is in an eviction scope, the environment is rebuilt in ADR 1237
D8's everything-down order; the rolling order is used for an eviction only when the hub is outside the
scope.

**Reason.** The two modes differ in what is trusted; a mode chosen at import time, after the extract was
reviewed, would let a rebuild quietly become the cheaper one. A hub inside the scope cannot comb the
sites it may have helped compromise, so it must not stay up to do so.

### 2 — A hygiene rebuild carries people, machines and processes, and keeps keys that pass the comb

**Plain.** A hygiene rebuild is ADR 1237 as accepted, plus decision 5 on configuration. It is meant to be
cheap enough to run often.

**Detail.** People keep passkeys whose credential id and public key match the hub's record; machines keep
their mesh key and fabric certificate when the comb validates them against the hub's record (ADR 1237 D4,
`phoenix-import.md` §5). Endpoints are not touched. A machine whose key fails the comb receives a
re-enrolment intent (decision 7). When to run hygiene rebuilds stays the operator's choice per site (ADR
1237 D6).

**Reason.** Routine rebuilds exist to remove accumulated drift and to keep the rebuild path exercised
(ADR 0208). Forcing every person and device to re-enrol on a routine rebuild would make it too costly to
run, and the comb already removes the accounts the rebuild is meant to remove.

### 3 — An eviction rebuild carries identities only and re-issues every key

**Plain.** After a suspected compromise only the record of who and what belongs comes back. Every secret
and every key inside the scope is made new.

**Detail.** Carried, per element: the identity id, handle, roles, affiliation, owner site, sponsor, and
the hub's record of what existed (the fields of `phoenix-site-extract.md` §2, by reference). Dropped:

| Authenticator or key | In eviction mode |
|---|---|
| Passkeys | dropped, except those decision 4 keeps |
| Passwords, TOTP, recovery codes | never carried (ADR 1237 D1); the person re-binds (decision 4) |
| A machine's mesh (WireGuard) key | dropped: the device generates a new key on re-enrolment (decision 7); the old peer is revoked through the ADR 1193 ledger (`netbird.peer.deleted`) |
| A machine's fabric certificate | dropped: the slot keeps its id, its generation is advanced with no leaf minted (`phoenix-import.md` §2), and a leaf is minted only for the new key |
| Workload identities (SPIFFE) | re-issued: the rebuilt site's SPIRE server starts with a new CA, and every other site replaces its trust bundle for the rebuilt site in the same change |
| OAuth client secrets, NetBird service-user tokens, Hydra signing keys | re-minted by the deploy, never read from the old site |
| An issuing key that lived on any host in scope | not carried: generated new by the rebuild, with every other site's trust in the old key removed |

**Reason.** A key that matches the hub's record proves only that it is the key the hub saw, not that only
its owner holds it. Inside a compromised scope that is the distinction that matters, so every key there
is replaced and the record of membership is the only thing trusted.

### 4 — In eviction mode a person keeps a hardware passkey registered in a recorded ceremony; everyone else re-binds through their sponsor

**Plain.** A person whose hardware security key was registered in a witnessed enrolment, with its maker's
attestation checked and recorded at that time, keeps that key and signs in with it alone, as every person
does once passkeys are the first factor (decision 11). Any other passkey is dropped, and the person
re-binds: their sponsor confirms them over a channel outside the goatnet and hands them a recovery
code, with which they register a new passkey. Privileged people always re-bind, whatever key they hold.

**Detail.** A passkey is kept in eviction mode only when all of these hold:

- a **ceremony record** exists for its credential id, written when it was registered (designed, not
  built): the credential id, the WebAuthn attestation statement and the authenticator's AAGUID as
  verified against the FIDO Metadata Service at registration, the backup-eligible flag, the handle of the
  witness, and the time. Kratos's own stored credential is not enough: the record is goat's, written by
  the enrolment step and replicated to the hub with the identity;
- the attestation chained to a hardware authenticator model on the goatnet's declared list, and the
  backup-eligible flag was clear, so a synced passkey never qualifies;
- the ceremony is older than `compromised_since`;
- Kratos registered it as a passwordless credential (`is_passwordless`, decision 11). The extract carries
  this per passkey, read by JSON path from the credential's `config` beside its `id` and `public_key`;
- the credential id and public key match the hub's record (the ADR 1237 D4 check).

Every other passkey is dropped, including any added after the ceremony, any without a ceremony record,
and every synced passkey. The person then **re-binds**: the sponsor confirms the person by a channel
independent of the goatnet (in person, or a call to a number the sponsor holds outside the goatnet),
records that check on the import, and the person receives a recovery code for their carried identity
(decisions 7 and 11). Where the sponsor is absent, held or inside the scope, a person on
`goatnet_rebuild_approvers` makes the check.

A privileged person (the privileged tier of `phoenix-import.md` §4) always re-binds, kept passkey or
not, and their check is made by a person on `goatnet_rebuild_approvers` other than themselves. An
eviction rebuild therefore needs at least two people on that list.

**Reason.** A hardware authenticator whose key cannot leave it, registered in a ceremony that predates
the compromise, is the one credential an intruder in the site's stores cannot have copied or added.
Because a passkey is a first factor (decision 11), keeping it lets its holder sign straight back in, with
no code, no sponsor and no password. A passkey added later could have been added by the
intruder through a session they held, and a synced passkey lives in an account outside the goatnet.
Privileged people re-bind anyway, because the cost of one wrong administrator is the whole goatnet and
the number of them is small.

### 5 — Configuration is never carried; the extract writes a drift report, and the drift count is the site's rebuildability measure

**Plain.** Settings are not identities. In both modes, NetBird groups, access policies, routes, DNS,
posture checks and every other setting are applied again from the goatnet's written configuration, never
copied. Anything the old site had that the configuration does not is listed, and comes back only through
a reviewed change to the configuration.

**Detail.** `goatbuilder extract` writes, beside the extract, `<site>-<UTC time>.drift.json` (designed,
not built), signed with the extract. It lists every item present in the site's stores (read at the hub
as ADR 1237 D2 requires, and from `--at-site` as evidence) and absent from the declared configuration at
the commit the rebuild runs from:

| Kind | Read from | Declared in (on `main`) |
|---|---|---|
| NetBird groups | `groups` | `ops/ansible/netbird_acl_taxonomy.yml`, or the overlay's equivalent |
| NetBird policies and rules | `policies`, `policy_rules` | the overlay's rule matrix, applied by `ops/ansible/netbird-acl-cutover.yml` |
| Routes and networks | `routes`, `networks`, `network_routers`, `network_resources` | the overlay's group_vars |
| Nameserver groups and DNS | `name_server_groups`, `zones`, `records`, the account's DNS settings in `accounts` | the overlay's group_vars, `ops/ansible/goat-coredns.yml` |
| Posture checks, setup keys | `posture_checks`, `setup_keys` (names and groups only, never `key`) | the overlay's group_vars |
| Any other non-identity setting in a replicated store (`spock_mesh_netbird_mgmt_tables`, `ops/ansible/roles/spock-mesh-peering/defaults/main.yml`) | its table | its role's defaults and the overlay |

A machine's membership of a group is carried as part of its role only when the group is declared; a
membership naming an undeclared group is a drift line and is not carried. The extract's machine field
`mesh_groups` keeps declared groups only.

Nothing in the drift report is applied by the import or by any later step. An item returns only when a
reviewed pull request adds it to the configuration, and the next deploy applies it. The number of lines
in the drift report is recorded in the validation record (`phoenix-import.md` §8) as the site's drift
count; a site with a drift count of zero rebuilds to exactly its declared state.

**Reason.** Configuration already has a source of truth and a review path; carrying it in the extract
would make the extract a second, unreviewed source, and the channel through which an intruder's rule or
route survives the rebuild. Counting the drift turns "can this site be rebuilt" into a number each rebuild
reports.

### 6 — In eviction mode an endpoint re-enrols only after a fresh install or an attestation of its boot state

**Plain.** Laptops, phones, field devices, network gear and the firmware under servers may carry an
intruder past a rebuild. In an eviction rebuild a device rejoins only after it is reinstalled from known
good media or proves with its hardware that it booted known software. Network gear and firmware are
reflashed, or named on the review page as an accepted risk.

**Detail.**

| Device | Re-enrols in eviction mode when | Otherwise |
|---|---|---|
| Laptop, phone, field device, server | it was freshly installed from media whose digest is in the configuration, recorded by its custodian on the import; or it presents a TPM 2.0 quote over its measured-boot PCRs, signed by an attestation key registered at its first enrolment and matching a reference value in the configuration (designed, not built) | held: its peer stays in the import's hold group (`netbird.rebuild_hold`, `phoenix-import.md` §2) and no leaf is minted |
| Network gear (switches, routers, firewalls), BMC and other firmware | reflashed from an image whose digest or vendor signature is in the configuration, recorded on the import | listed by name (device, model, owner, reason) on the privileged review page (decision 10) as an accepted risk, approved with the page |

A device class with no attestation built re-enrols by fresh install only. In hygiene mode endpoints are
not touched.

**Reason.** Rebuilding a site's servers does not remove an implant in a laptop that later rejoins, or in
a switch the rebuilt servers sit behind. A fresh install or a hardware-rooted boot measurement is the
evidence that the device is clean; anything that can give neither is either replaced or carried as a
risk a named person accepted.

### 7 — Re-enrolment is issued automatically for every machine that passes the comb; people get a recovery code for their identity

**Plain.** Re-enrolment must not be the slow part. The hub issues each passing machine a signed
instruction to re-enrol, and the device makes its own new key. Each person who re-binds gets a recovery code
that attaches a new passkey to their existing identity, not a new account.

**Detail.** For each machine that passes the comb (in eviction mode, every passing machine; in hygiene
mode, only one whose key failed), the import writes a **re-enrolment intent** (designed, not built):
the element id, its class, its declared groups, its owner site, the validation record's SHA-256, a
single-use nonce and an expiry of 24 hours, the same lifetime as a person's recovery code, signed by the hub's enrolment authority, the portal
that mints slot leaves (`mintSlotLeaf`). The console hands the intent to the machine's custodian
(`slots.enrolled_by` or `peers.user_id`). On the device, which in eviction mode has passed decision 6,
enrolment generates a new mesh key and a new fabric key and presents the intent with the new public
halves; the portal mints a leaf at the slot's new generation and the mesh admits the new peer into the
intent's groups.

For a person, the import mints a recovery code for the carried identity id, under the rules of
decision 11 (lifetime, record, notice, handover, second person). In eviction mode the code is minted
only after the out-of-band check of decision 4 is recorded, and the sponsor or approver who made the
check hands it over.

**Reason.** In a site of hundreds of machines, a manual re-enrolment per device would make eviction
take days and tempt people to skip it. An intent signed by the hub and bound to the validation record
lets each device re-enrol as soon as it is clean, without granting anything the comb did not pass. A recovery
code for the carried identity keeps the person's history, ownership and grants, which a new account
would lose.

### 8 — The root of trust is verified before an eviction rebuild starts

**Plain.** An eviction rebuild is only as trustworthy as the software, configuration and keys it is
rebuilt from, and the computer it is run from. Each is checked before the first site is burnt down, and
the results go on the review page.

**Detail.** `goatbuilder extract --mode eviction` and `goatbuilder import --mode eviction` refuse to run until
each check below passes (designed, not built):

| What | Verified how | Built |
|---|---|---|
| The goat release the rebuild runs | `goatbuilder update verify-release` with the release's offline bundle (ADR 1317): both `SHA256SUMS` signatures against `RELEASE_SIGNERS` (ADR 1252), each binary's signature and SLSA provenance; the binary was reproduced before signing (ADR 1316) | in part: the verification for `goat` and `goatbuilder`; reproduction for both on Linux |
| Every image the deploy runs | pinned by digest, with provenance and SBOM checked before use (ADR 1318) | digests pinned; the check before use not built |
| The configuration commit | every commit of the overlay since the last reviewed baseline is signed by a key on the overlay's allowed-signers list, checked with `git verify-commit` | not built |
| The extract signer and every approver | each key on `goatnet_rebuild_approvers` is a FIDO2 hardware key (GB-652, built); the list is read at a signed commit older than `compromised_since`, and a change to it after that time carries a second approver's signature; each approver records that their token was not used on a host in scope | FIDO2 check built; the rest not built |
| The goatnet's offline CA | its custody record shows it was never on a host in scope; otherwise it is rotated before the rebuild | not built |
| The administrative workstation | installed from known-good media for this rebuild, never joined to the goatnet's mesh before the rebuild, running the goatbuilder verified above; its operator records this on the review page | not built |

**Reason.** Rebuilding from a tampered release, an unsigned configuration change, an approver key the
intruder can use, or a workstation the intruder controls would rebuild the compromise. These are the
points from which every later check takes its trust, so they are checked first.

### 9 — In eviction mode, data restored by its own designs is data only

**Plain.** Application data, audit records and other stores come back, if at all, through their own
restore designs (ADR 1237 D6). In an eviction rebuild each restore must first pass a check that it holds
data only: no programs, scripts, keys or identities.

**Detail.** `goatbuilder restore-check <dataset>` (designed, not built) passes a dataset only when:

| Store | Refused content |
|---|---|
| Postgres | anything other than rows of declared tables: functions, triggers, roles, grants, extensions, `COPY ... PROGRAM`; any row of an identity table (Kratos `identities` and `identity_credentials`, NetBird `users`, `peers` and `setup_keys`, Hydra clients and keys, the portal registry's slots and leaves) |
| Object and file stores | executables and scripts (ELF, Mach-O, PE headers, a `#!` line), PEM or OpenSSH private keys and certificates, SSH `authorized_keys`, container images, systemd units, cron entries |

The check writes its result into the validation record, and each restore design calls it before loading
in eviction mode. In hygiene mode restores run as their own designs say.

**Reason.** A restore is the other path by which material from the compromised site reaches the rebuilt
one. Identity returns only through the comb, and code returns only through the release path; a restore
that carried either would bypass both.

### 10 — Privileged elements are approved on one signed review page per site

**Plain.** Every privileged element of a site is listed on one page with its warning signs, and a named
approver reviews and signs the whole page in one sitting. The approver is neither the extract's signer
nor anyone listed on the page.

**Detail.** The import writes `<site>-<UTC time>.review.json` (RFC 8785 bytes) and renders it for
reading (designed, not built). It lists, per privileged element, the reason for its tier, every check
result and every indicator of concern (`phoenix-import.md` §4 to §6); in eviction mode also the
out-of-band checks of decision 4, the endpoint outcomes and accepted risks of decision 6, the
root-of-trust results of decision 8 and the drift count of decision 5. The approver may strike any
element, which then stays held, and signs the page once:

`ssh-keygen -Y sign -f <approver's FIDO2 key> -n goat-rebuild-review <site>-<time>.review.json`

The page names the extract's SHA-256, so the signature cannot be moved to another extract. The import
refuses a signature by the extract's signer or by any person listed on the page. An approver who is
themselves a privileged element of the site is put on a second page that another approver signs. The
signed page replaces the per-element approval of `phoenix-import.md` §7. In ADR 1237 D8's
everything-down case the hub's page lists every element of the hub's extract, routine or privileged.

**Reason.** One page shows the approver the whole set, so a pattern across elements (five admins
created the same week by the same sponsor) is visible, and one sitting avoids approvals drifting apart in
time. The separation rules keep ADR 1237 D4's rule that no one approves themselves or their own extract.

### 11 — Passkeys are the first factor on every goatnet, and no password needs to exist

**Plain.** A person signs in with a passkey alone. A new person, or one who has lost every passkey, is
given a one-time recovery code by their sponsor in person or over a channel outside the goatnet; the code
signs them in once, for long enough to register a passkey. Every code minted is recorded and the person
it is for is told; a code for anyone who already had an account, and for any administrator, needs a
second person. No flow sets or resets a password, and recovery by email is off. Passwords that exist today keep working until a check shows every
active person has a passkey; they are then switched off and the stored hashes are deleted.

**Detail.** Each part below is designed, not built, unless its row says otherwise. Each goatnet turns
the decision on in its own overlay, and the change climbs the release ladder from the dev goatnet upward;
no goatnet's sign-in changes before its overlay sets `ory_kratos_passwordless`. Today `kratos.yaml.j2`
renders `passwordless: false` and the password method on.

| Part | Decision |
|---|---|
| Sign-in | Kratos's WebAuthn method runs passwordless (`selfservice.methods.webauthn.config.passwordless: true`), set by the `ory` role variable `ory_kratos_passwordless`, default false. The login page looks the person up by their email identifier and asks for a passkey. Kratos marks each WebAuthn credential passwordless or not at registration (`is_passwordless`), and only a passwordless one signs in alone, so a passkey registered as a second factor before the switch does not count: each person registers one after it |
| Recovery code | minted by goat-id-console through `POST /admin/recovery/code` with an explicit `expires_in` equal to `ory_recovery_lifespan` (24 hours by default), for one identity, single use. The person it is for registers a passkey with it on the settings page. Two parts end the sessions the code opened (`DELETE /admin/identities/{id}/sessions`): a Kratos web hook on settings after WebAuthn (`selfservice.flows.settings.after.webauthn.hooks`) calls the console as soon as the passkey is registered, and a console sweeper revokes, every minute, the sessions of any identity whose code was used more than one hour ago and which holds no passwordless WebAuthn credential |
| Who may mint, and the record | for a first enrolment, the person's sponsor only; for a re-bind, the sponsor or an identity administrator. Every mint writes a record (minter, subject, time, expiry, reason, approver) to an append-only table that replicates with the identity, and sends the subject a notice at their address of record that a code was minted and by whom. The notice carries no code. When the email trait of an identity changes, the notice of every later mint, and a notice of the change itself, also go to the previous address for 30 days. A first enrolment needs only the sponsor. A re-bind (any identity that has signed in before), and any code for a privileged subject (the privileged tier of `phoenix-import.md` §4), is released only after a second person approves the mint: an identity administrator for a routine re-bind, a person on `goatnet_rebuild_approvers` for a privileged subject; never the minter or the subject. One lifetime applies to every code: 24 hours (`ory_recovery_lifespan`) |
| Handover | in person, or by the sponsor over a channel independent of the goatnet (a call to a number the sponsor holds outside it). The goatnet never sends a code by email. In eviction mode the out-of-band check of decision 4 comes first |
| Self-service recovery | a per-goatnet switch, `ory_self_service_recovery`, on by default as every goatnet runs it today, and off whenever `ory_kratos_passwordless` is on. Off, the identity schema renders the email trait without `recovery.via`, so Kratos holds no recovery address and the self-service recovery page has nothing to send a code to; admin-minted codes, which name the identity id, are unaffected. In eviction mode it is off regardless of the switch: `goatbuilder import --mode eviction` refuses while the rebuilt site renders a recovery address. Before the build, a probe on the deployed image confirms both halves |
| Turning passwords off | the overlay sets `ory_kratos_password_enabled: false`. The role refuses it unless `ory_kratos_passwordless` is true, and, at each site on the run that turns passwords off there, unless a read of that site's own `kratos` database finds zero active identities without a passwordless WebAuthn credential. The hub's read covers every site's people by replication; each other site reads its own because its database holds every person who signs in there, including one created there and not yet replicated to the hub, so neither replication lag nor the order in which a rolling deploy reaches the sites skips anyone. The read uses named columns: `identities.id` and `state`, and for each `identity_credentials` row of type `webauthn` the JSON path `config -> 'credentials' -> n ->> 'is_passwordless'`; the refusal lists each such identity by id. A site that runs no Kratos yet is refused, since its bootstrap administrators have only passwords. A person missed by that check, or created later without completing enrolment, cannot sign in with a password and returns by a recovery code from their sponsor |
| The stored hashes | deleted once passwords are off. `public.identity_credentials` replicates to every site (`ory_spock_inclusion_tables`, `ops/ansible/roles/ory-narrow-repset/defaults/main.yml`), so a rebuilt site seeded from the hub would receive them again; the delete therefore runs as a write at each identity's owner site (ADR 1205 D6), and replication carries it to every site. The Kratos admin API cannot delete a password credential, so the write is SQL in the owner site's `kratos` database, run by a play: delete the `identity_credentials` rows whose `identity_credential_type_id` names the `password` type in `identity_credential_types`, for identities whose `owner_site` is that site, and their `identity_credential_identifiers` rows. It is done when the hub reads zero `password` rows. A site rebuilt before then receives the remaining rows by its seed and loses them when the delete reaches it. The extract never reads them (ADR 1237 D1) |

The template comment in `kratos.yaml.j2` records that passwordless mode deactivated fresh password-only
identities within minutes. Measured on 2026-12-10 against the role's pinned image
(`goat-ory-kratos-fips:sha-5e257e9`, Kratos v1.3.1) on Postgres, with passkeys as the first factor and
passwords off, by a probe that is not yet on `main` (it ships with the role change, under
`ops/ansible/roles/ory/tests/`); goat's self-service UI was not part of it:

- an identity with no credential and one with only a password both stayed `active` after seven minutes;
- the login flow offered WebAuthn on the identifier;
- an admin recovery code with `expires_in: 24h` signed a credential-less identity in, and its settings
  flow offered passkey registration and no password;
- with the identity schema's recovery address removed, the admin code still worked, and a self-service
  recovery request for the same email queued no message (with the address, it queued one).

Until the probe is on `main`, each part above stays designed, not built.

**Reason.** A password is the credential an intruder can phish, reuse or set through a compromised
mailbox; a passkey is bound to the goatnet's sign-in origin and its private key stays on the device. With
a passkey as the first factor, the fast path of decision 4 means what it says: the holder of a kept
hardware key signs in with nothing else. Without it, every person would still need a new password after
every rebuild (ADR 1237's consequences), so a kept passkey would save the sponsor's check and nothing
more. A recovery code is then the one way into an account that needs no passkey, so whoever can mint one
can take the account over; the record, the notice to the holder and the second person for administrators
make every mint visible, and no single person can take over an existing account or an administrator.

## Amendment 1 (2026-12-17) — a recovery code's sessions end one at a time, each judged against its own time

Decision 11's Recovery code row says: "Two parts end the sessions the code opened (`DELETE /admin/identities/{id}/sessions`): a Kratos web hook on settings after WebAuthn (`selfservice.flows.settings.after.webauthn.hooks`) calls the console as soon as the passkey is registered, and a console sweeper revokes, every minute, the sessions of any identity whose code was used more than one hour ago and which holds no passwordless WebAuthn credential." This amendment changes which sessions end and when; the rest of the row stands.

1. **Which sessions end.** Each session the code opened, one at a time (`DELETE /admin/sessions/{id}`), in place of all of the identity's sessions. A session the code opened is one whose authentication methods include `code_recovery`.
2. **When.** Such a session ends when a passwordless WebAuthn credential was added after its `code_recovery` method completed (the credential's `added_at` against that method's `completed_at`), or one hour after that completion, whichever comes first. The hook applies this to the identity it names; the sweeper applies it every minute to each identity with a code minted within the recovery lifespan plus one hour plus Kratos's session lifespan. A code used at the end of its lifespan opens a session that is due to end one hour later, so the extra session lifespan keeps the identity in view for as long as that session can live, a console outage included.
3. **Why.** Under the row as written the sweeper spares any identity that holds a passwordless credential, so a passkey registered before the code was used, the person's own or one added by someone else, keeps the code's session open with no end. Judged against the session's own time, only a passkey added after the code signed the person in ends the session early, and nothing keeps it past the hour.
4. **Where it is built.** The hook's route and the rule: goatcore #3292. The sweeper: goatcore #3296. The Kratos `web_hook`, its network and its token are designed, not built ([`recovery-code-approval.md`](../design/recovery-code-approval.md) §4b, step 4b2); goatcore #3295 designs their deployment.

## Amendment 2 (2026-12-17) — the sweeper reads Kratos's active sessions, not the mint record

Amendment 1 item 2 says: "the sweeper applies it every minute to each identity with a code minted within the recovery lifespan plus one hour plus Kratos's session lifespan." This amendment changes how the sweeper finds the sessions. Which sessions end, and when, stays as Amendment 1 decides.

1. **What the sweeper lists.** Every minute, the active sessions of every Kratos the console is configured with, the tenant's and, where there is one, the operator's. It applies the rule to each session whose authentication methods include `code_recovery`.
2. **Why.** The mint record does not say which Kratos holds the identity, so it cannot lead to an operator's session. A window on the mint's age can also lose a live session: a later sign-in in the same session moves its expiry, and a lowered recovery lifespan shortens the window for codes already given out. The session itself carries all the rule needs.
3. **A pass that could not read everything.** A Kratos that cannot be listed does not stop the sweep of the other. The pass is reported as incomplete, with the count of what it could not read or end, and the next pass tries again.
4. **What it covers.** Sessions opened by a recovery code, at the sites that run the console; a site without the console has no sweeper. The `ory` role does not enable recovery links, so no session can start from one.

## Changes to ADR 1237

ADR 1237 is not rewritten. Its D2, D3 and D7 stand unchanged, and so do D1, D4, D5, D6 and D8 except
for the sentences below. ADR 1237's accepted reading of D4 (hold and release) stands.

| ADR 1237 | Sentence as written | Read under this ADR |
|---|---|---|
| D1, table, People, "By reference only" | "public credential identifiers (a passkey's id and public key)" | In hygiene mode unchanged. In eviction mode only passkeys that decision 4 keeps, each with its ceremony record's id |
| D1, table, Machines, "Carried" | "mesh groups" | Memberships of declared groups only; a membership of an undeclared group goes to the drift report (decision 5) |
| D1, paragraph after the table | "Not carried: … or anything the deployment's configuration already declares" | Also never carried, in either mode: any configuration that is not identity, declared or not (decision 5) |
| D1, same paragraph | "The file is signed by the person who ran the extract, with their hardware-held operator key, and names them." | The signed file also names the mode, and for eviction the scope and `compromised_since` (decision 1); in eviction mode the signer's key passes decision 8 |
| D4, table, Privileged, "Validation" | "The approval is signed and recorded with the element" | Approval is the signed review page of decision 10 |
| D5, first sentence | "A site severed under ADR 1205 D4 returns by D2 to D4" | A severed site returns by an eviction rebuild (decision 1) through D2 to D4 |
| D6, first bullet | "Application data, audit records and stores are restored, if at all, by their own retention and offload designs." | In eviction mode each such restore passes the data-only check of decision 9 first |
| D8, "Rolling, the default" | "Rolling, the default: one site at a time, while the goatnet keeps running." | Not used for an eviction whose scope includes the hub; that environment is rebuilt in the everything-down order (decision 1) |
| Consequences, first bullet | "People with only a password set a new one. No password or hash is carried, so after a rebuild such a person uses the recovery flow." | On a goatnet with decision 11 on, such a person receives a recovery code and registers a passkey, and no password is set. Without it, the sentence stands |
| Consequences, first bullet | "A person with a passkey keeps it if the comb passes." | Hygiene mode. In eviction mode, decision 4 |
| Consequences, second bullet | "A machine may need to re-enrol. It keeps its key only when the comb validates it against the hub's record; otherwise it enrols again." | Hygiene mode. In eviction mode every machine re-enrols with a new key (decisions 3, 6 and 7) |

## Alternatives considered

| Alternative | Why not |
|---|---|
| Carry every passkey that matches the hub's record, in eviction mode too | An intruder holding a session could register a passkey of their own, which then matches the hub's record; a synced passkey's private key lives in an account outside the goatnet |
| Drop every passkey in eviction mode, attested hardware keys included | Every person waits on a sponsor's out-of-band check, which for a large site turns an eviction into days, while a hardware key registered in a witnessed ceremony before the compromise cannot have been copied or added by the intruder |
| Keep the password as the first factor and the passkey as a second factor | Every person needs a new password after every rebuild, because no password is carried; a kept hardware key then saves only the sponsor's check, and a phishable, reusable credential stays the way in |
| Carry configuration (groups, policies, routes, DNS) in the extract | Makes the extract a second source of configuration with no review, and carries back any rule or route the intruder added; the declared configuration already rebuilds it |
| One mode, always eviction | Routine rebuilds become too costly to run, so the rebuild path stops being exercised (ADR 0208) |
| One mode, always hygiene | Leaves every key inside a compromised scope valid after the rebuild |
| Per-element approval signatures (ADR 1237 D4 as written) | The approver never sees the privileged set as a whole, and approvals spread over time |

## Consequences

- **An eviction rebuild costs people time.** Everyone without a ceremony-registered hardware passkey,
  and every privileged person, re-binds through a sponsor or approver. Every device is reinstalled or
  attested, and network gear is reflashed or listed.
- **A hardware-key enrolment ceremony becomes worth running for everyone.** Its record is what lets a
  person keep their key through an eviction. The enrolment step gains the attestation request and the
  ceremony record.
- **Sign-in changes on each goatnet that turns decision 11 on.** People sign in with a passkey and are
  enrolled by a recovery code. Until a goatnet's overlay sets `ory_kratos_passwordless`, its sign-in is
  unchanged: WebAuthn remains a second factor after a password, as `kratos.yaml.j2` has rendered it.
- **Drift becomes visible.** Each rebuild reports its drift count; a hand-made group or rule that nobody
  declared disappears at the next rebuild of either mode unless it is added to the configuration.
- **`goatnet_rebuild_approvers` needs at least two people** for an eviction rebuild.
- **The design documents gain these parts when this ADR is accepted:** the mode, scope and drift report
  in `phoenix-site-extract.md`; the ceremony record in `phoenix-provenance.md`; the eviction re-issue,
  re-enrolment intents and recovery codes, root-of-trust check, data-only check and review page in
  `phoenix-import.md`; an eviction run in `phoenix-drill.md`.
- **New commands and records, none built:** `--mode` on `goatbuilder extract` and `goatbuilder import`,
  the drift report, the ceremony record, the re-enrolment intent, `goatbuilder restore-check`, the
  review page, the TPM attestation path for endpoints; and for decision 11, `ory_kratos_passwordless`,
  `ory_kratos_password_enabled` and the role's passkey check, the recovery-code mint record, notice and
  second approval, `ory_self_service_recovery`, the settings `after.webauthn` hook and the console sweeper that end code
  sessions, the notice to a previous email address, `is_passwordless` in the extract, the schema without `recovery.via`, and the
  owner-site delete of password credentials.
- **Every recovery code becomes visible.** Each mint is recorded and its subject told, so a code minted
  without the person's knowledge shows up at once.

## Assessor view (SCA-R)

| Control (NIST SP 800-53 Rev. 5) | How this ADR meets it |
|---|---|
| CP-10 System Recovery and Reconstitution | Reconstitution to the declared state, with a mode that matches the event; the drill of ADR 1237 D7 exercises it |
| IR-4 Incident Handling | Eviction mode is the eradication and recovery step for a suspected compromise of a site |
| AC-2 Account Management | Every account is combed at reconstitution (ADR 1237 D4); in eviction mode every account re-binds or keeps only a ceremony-registered authenticator |
| IA-2 Identification and Authentication (Organizational Users) | Decision 11, once built and turned on, will meet IA-2(1) and IA-2(2): sign-in is by a passkey, a device-bound authenticator, and the passkey must verify the user (WebAuthn user verification required at sign-in and registration); privileged users re-establish it after an out-of-band identity check and a second person's approval of the recovery code |
| IA-5 Authenticator Management | No password-based authenticator once a goatnet turns passwords off and deletes the hashes; every recovery code is recorded, time-limited and notified to its subject; authenticators inside the scope are changed on suspected compromise; the ceremony record ties each kept authenticator to verified attestation at issue |
| SI-7 Software, Firmware, and Information Integrity | Release signatures, reproduction and provenance checked before the rebuild; endpoints reinstalled or attested by measured boot; firmware reflashed from verified images; restores checked for data only |
| CM-2 Baseline Configuration, CM-3 Configuration Change Control | Configuration is re-applied from the declared baseline only, and anything outside it returns only through a reviewed change; the drift count measures the distance from baseline |
| SR-11 Component Authenticity | Hardware authenticators are accepted only with attestation to a declared model; firmware images by digest or vendor signature |
| AC-5 Separation of Duties | The review page's approver is neither the extract's signer nor an element on the page |

An assessor can ask, for any rebuilt site, for the extract with its mode, the drift report, the validation
record and the signed review page, and check that every element present on the site has a released
verdict and every accepted risk a named approver.

## Trigger conditions for revisit

- A goatnet that turns decision 11 on finds imported identities going inactive, or a surface that cannot
  complete a passkey sign-in.
- A recovery-code mint record shows a code minted for a person who did not ask for it.
- An eviction drill or a real eviction shows the sponsor re-binding takes longer than the site can be out
  of service.
- A hardware authenticator model on the declared list is found to allow key extraction or attestation
  forgery.
- WebAuthn or the FIDO Metadata Service changes how hardware-bound and synced passkeys are distinguished.
- A store gains a kind of configuration the drift report does not read.
- Remote attestation becomes available for a device class that today re-enrols by fresh install only.
