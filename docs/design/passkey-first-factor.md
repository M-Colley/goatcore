# Passkeys as the first factor

| Field | Value |
|---|---|
| Status | **Built in part.** Built: the role variables `ory_kratos_passwordless`, `ory_kratos_password_enabled` and `ory_self_service_recovery`, the configuration and identity schema they render, the role's two refusals before passwords go off, the render check and the probe of §3; the deletion of stored password hashes, measured on one database; and the record of every recovery code minted. Every other row of §5 is designed, not built. No goatnet has turned it on |
| Decision | ADR 1319 decision 11 (Accepted, goatcore #3145) |
| Companions | [`identity-access-and-onboarding-reference.md`](identity-access-and-onboarding-reference.md) (the credential planes); [`phoenix-import.md`](phoenix-import.md) (the re-bind a rebuild uses) |
| Audience | Whoever turns this on for a goatnet, whoever builds the remaining rows, and reviewers of the `ory` role |

## 1. What changes for a person

**Plain.** A person signs in with a passkey alone: no password. A person who has no passkey yet is given a
single-use recovery code by their sponsor, in person or over a channel outside the goatnet; the code signs
them in once and opens the settings page, where they register a passkey. Losing every passkey is handled
the same way, with a second person approving the code. Nobody sets or resets a password, and there is no
recovery by email.

**Detail.** With `ory_kratos_passwordless: true` the `ory` role renders
`selfservice.methods.webauthn.config.passwordless: true` in `kratos.yaml`
(`ops/ansible/roles/ory/templates/ory/kratos.yaml.j2`). The login page then offers the WebAuthn method on
the email identifier (`webauthn.identifier` in `identity-schema.json.j2`). The same setting turns the
recovery flow on with the `code` strategy and the `code` method, whatever `ory_recovery_enabled` says,
because enrolment and re-binding both use an admin-minted recovery code (`POST /admin/recovery/code`,
which goat-id-console's recovery-link button already calls). It also renders the identity schema's email
trait without a recovery address (`identity-schema.json.j2`), so the self-service recovery page has
nowhere to send a code; `ory_self_service_recovery: false` does the same on a goatnet that keeps
passwords.

## 2. Turning it on for a goatnet

All three variables default to the sign-in every goatnet runs today: `ory_kratos_passwordless: false`,
`ory_kratos_password_enabled: true`, `ory_self_service_recovery: true`. A goatnet changes only when its
own overlay sets them, and the change climbs the release ladder from the development goatnet upward.

| Step | Overlay sets | Effect |
|---|---|---|
| 1 | `ory_kratos_passwordless: true` | Passkeys sign in alone; recovery by email stops. Passwords still work, so a person who has only a password signs in and registers a passkey. A WebAuthn credential registered before this step is a second factor (`is_passwordless` false) and does not sign in alone, so every person registers a passkey after it |
| 2 | `ory_kratos_password_enabled: false`, once every person has a passwordless passkey | Kratos accepts no password |

Before step 2 renders anything, the role refuses (`tasks/main.yml`, "Refuse passwords off while passkeys
are not a first factor", and the "Passwords off" tasks):

- without step 1, since Kratos would then offer no first factor;
- on a site that runs no `kratos.yaml` yet: its bootstrap administrators get passwords and no passkey,
  so passwords go off only on a running goatnet, after enrolment;
- on the run that turns passwords off at a site, while `files/ory-passkey-gaps.sh` lists any active
  identity in that site's `kratos` database with no passwordless WebAuthn credential, or cannot read the
  database. It reads named columns (the `is_passwordless` field of each `webauthn` credential, by JSON
  path) and prints Kratos identity ids only, never an email, since the refusal lands in play output.
- on that run, while no active identity in that database holds a passwordless WebAuthn credential (a
  site with no active identity at all, say): nobody could sign in, and only the id console mints the
  recovery code that would let someone in. `ory-passkey-gaps.sh` exits 3 for it.

The check runs once per site, on the run where the overlay says off and the `kratos.yaml` the site runs
still accepts passwords; later runs do not check, so a person still waiting on a first recovery code after
the switch does not block the role. Each site checks its own database, which holds every person who signs
in there, so the order in which a rolling deploy reaches the sites does not matter; the hub's database
holds every site's people by replication. A person missed after the switch cannot sign in and returns by a
recovery code. `tests/test_passwords_off_tasks.py` runs these tasks under Ansible against a stand-in for
the script, for each case above.

## 3. Measured

`ops/ansible/roles/ory/tests/passwordless-probe/run.sh` starts the role's pinned image (`ory_kratos_image`,
`goat-ory-kratos-fips`) on a throwaway Postgres with passkeys as the first factor and passwords off, once with the
schema's recovery address and once without, and runs `probe.py` beside it. It does not run goat's
self-service UI and cannot register a passkey, which needs a browser and an authenticator.

Measured on 2026-12-10 against `ghcr.io/usareur-af/goat-ory-kratos-fips:sha-5e257e9` (Kratos v1.3.1, the
role's pin), `run.sh 420`, and again with `run.sh 30` for the `ory-passkey-gaps.sh` row:

| Case | Schema with a recovery address | Schema without one |
|---|---|---|
| Recovery addresses on a new identity | 1 | 0 |
| Browser login flow groups | `default`, `webauthn` | `default`, `webauthn` |
| Admin recovery code (`expires_in: 24h`) minted for an identity with no credential | yes | yes |
| The code signs that identity in | yes | yes |
| Its settings flow offers `webauthn_register` / a `password` group | yes / no | yes / no |
| Self-service recovery submitted for the identity's email: courier messages queued | 1 | 0 |
| State after 420 s of an identity with no credential, and of one with a password only | — | both `active` |
| `files/ory-passkey-gaps.sh` against its database | exit 1, both listed; after a passwordless WebAuthn credential is inserted for the credential-less identity, only the password-only one | the same |

So the admin recovery code needs no recovery address, and without one the self-service page sends
nothing. The deactivation the template's earlier comment recorded did not occur on this image within
seven minutes.

## 4. Recovery codes

A recovery code is the one way into an account without a passkey, so ADR 1319 decision 11 (Accepted)
sets rules for minting one:

- an explicit 24-hour `expires_in` (`ory_recovery_lifespan`);
- a first code only from the person's sponsor; a re-bind of an existing account, and any code for an
  administrator, only with a second person's approval;
- a record of every mint (minter, subject, time, expiry, reason, approver) in an append-only table that
  replicates with the identity;
- a notice to the subject's address of record, carrying no code, and for 30 days after an email change
  also to the previous address;
- handover in person or over a channel outside the goatnet, never email;
- the sessions the code opened end once the passkey is registered, through a Kratos web hook on settings
  after WebAuthn (`selfservice.flows.settings.after.webauthn.hooks`) that calls goat-id-console, and a
  console sweeper ends them one hour after the code was used if no passwordless passkey exists.

## 5. What is built and what is not

| Part | State |
|---|---|
| `ory_kratos_passwordless`, `ory_kratos_password_enabled`, `ory_self_service_recovery`; the configuration, recovery flow and identity schema they render | built |
| The refusals before passwords go off, including `files/ory-passkey-gaps.sh` against each site's own `kratos` database | built; the probe of §3 runs it against Kratos's own schema, before its exit 3 (no active identity holds a passwordless passkey) was added |
| `ops/ci/check-kratos-config-renders.sh` renders every goatnet a second time with passkeys only and passwords off, and Kratos must accept it | built |
| `tests/test_kratos_passwordless_render.py`: the defaults render today's sign-in and schema; each variable renders its keys | built |
| `tests/passwordless-probe/`: the probe of §3 | built |
| `ory_kratos_passwordless` in each goatnet's `goatnet.toml` (roles/goat-get); `goat admin onboard` allows a passkey without a password only where it is `true`, and refuses where it is false or absent (`E_PASSKEY_NEEDS_PASSWORD`) | built |
| The same key in onboard-runner's goat profile (its role's env file and `docker-entrypoint.sh`), so the runner's stage 3 allows a passkey alone on a passwordless goatnet; until then the runner refuses it as when the key is absent | designed, not built |
| The record of every recovery code minted, insert-only and replicated (`recovery_code_mints`, `ops/goat-id-console/internal/onboardstore/recovery_mints.go`), written by every mint in goat-id-console | built |
| The other recovery-code rules of §4 in goat-id-console: notices, second approval, the settings `after.webauthn` hook and the session sweeper ([`recovery-code-approval.md`](recovery-code-approval.md)) | designed, not built |
| Deleting stored password hashes after step 2: SQL in each owner site's `kratos` database (ADR 1205 D6) deleting the `identity_credentials` rows of the `password` type, and their identifiers, for the identities it owns, carried to every site by replication since `public.identity_credentials` replicates (`ory-narrow-repset` defaults); done when the hub reads zero `password` rows. The Kratos admin API cannot delete a password credential. The `ory` role runs it once `ory_kratos_password_enabled` is false, after Kratos runs with the password method off (`tasks/password-purge.yml`): `files/kratos-password-purge.sh` at every site, reading ownership with `goat_identity_owner` and `goat_is_this_node` (one site owns every identity where they or a Spock node are absent), and deleting nothing while any identity it would purge is active and holds no passwordless WebAuthn credential (checked in the same transaction, for exactly those identities, so a site the passwords-off check did not run at is still covered), and at the hub `files/kratos-password-rows.sh`, the done check, which lists each row left with its owner site | built; measured on one database (`tests/password_purge_probe.py`, the pinned image's schema: one site deletes every password row and its identifiers and leaves WebAuthn and TOTP; an active identity it would purge with a password only makes it refuse and delete nothing, until that identity holds a passwordless passkey; with two owners, zagros_a deletes only its identities' rows, the done check names zagros_b's row and owner, and after zagros_b runs it reads zero). The delete's replication to other sites is not measured |
| User verification at passkey sign-in: Kratos v1.3.1's WebAuthn configuration renders no user-verification setting (`kratos.yaml.j2`); ADR 1319 requires it, so a browser test on the pinned image confirms what the passwordless mode asks the authenticator for before a goatnet turns step 1 on | designed, not built |
| One passkey across a goatnet's sites: the relying party is per site (`rp.id` is `auth.<site_id>.<site_dns_zone>`), so a passkey registered at one site signs in only there | designed, not built: a goatnet-wide relying-party id |
| Bootstrap administrators created without a password, given a recovery code instead (`tasks/bootstrap-admin.yml` generates a password today) | designed, not built |
| goat-id-console onboarding hands a recovery code as the first sign-in, never a password | designed, not built |
| The enrolment ceremony record and the attestation request for hardware authenticators (ADR 1319 decision 4) | designed, not built |
