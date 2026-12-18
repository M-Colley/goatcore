# Offboarding — one driver over every plane

**Status:** Driver built (`ops/scripts/offboard.sh`, plan-only by default). In
apply mode every plane is executed and read back, and an atomic JSON receipt is
saved on both success and failure. Decision: ADR 1187.
**Departure record, reason class, confirmation, result table:** built
([ADR 1272](../adr/1272-every-offboarding-writes-a-departure-record-and-sweeps-declared-external-accounts.md), Proposed).
**External accounts** (declaration, plug-in contract, `manual` rows, plug-ins `pagerduty`, `aws-iam` and `iac-map`): built; the plug-ins are unmeasured against the live services.
**Id console:** the Offboard button takes the reason and day and `/departures` is the register: built. The console running every plane and every goatnet: designed, not built.
**Access review** (`/access-review` in the id console): built.
**`goat admin offboard`:** designed, not built.
**Not this document:** granting or demoting a platform admin is [platform-admin-lifecycle.md](platform-admin-lifecycle.md) (ADR 1182). This is for a person who has LEFT. Credential inventory and rotation runbooks live in the private `goat-credentials` repo.

## The question this answers

*Is this person fully off?* Before this driver the answer was somebody's
recollection of about fifteen commands. Now it is one receipt, one exit code,
and every plane read back.

## The departure record

A departure is written down before access is removed: who left, why, who
confirmed it, and what each plane's result was. `--apply` refuses without
`--reason` and `--confirmed-by`.

```bash
goat admin offboard <handle> --all-goatnets                          # the CLI avenue: the same driver, the same arguments
ops/scripts/offboard.sh <handle> --all-goatnets                      # plan
ops/scripts/offboard.sh <handle> --all-goatnets --apply \
  --reason left-service --confirmed-by <handle>                      # remove
python3 ops/scripts/offboard_departure.py list                       # who has left; which records are open
python3 ops/scripts/offboard_departure.py close <handle> <row> --by <handle>
```

| Flag | Meaning |
|---|---|
| `--reason new-position` | moved to another military or government position. Return is a new sponsorship at the tier the new position warrants. The record keeps a `handover` row open: people the person sponsored, an organisation's sharing authority, memberships that move with the position |
| `--reason left-service` | left the service. No return path. The record keeps a `purge-decision` row open (ADR 1031) |
| `--reason other --reason-text "<why>"` | anything else |
| `--confirmed-by <handle>` | who confirmed the departure. A checkout that declares `goat_offboard_confirmers: "a,b"` in `ops/ansible/group_vars/all.yml` accepts only those handles |
| `--effective YYYY-MM-DD` | the day the departure took effect; today when omitted |
| `--yes` | remove without the typed confirmation, for a run with no terminal |
| `--record-as <handle>` | a person with a second handle: run the driver for the second handle and write the run into the first handle's open record, which lists the second under `other_handles`. Refused when the first handle has no record |

Every reason class removes all access. The class sets how the person may
return and which follow-on row stays open.

The record is `ops/departures/<handle>-<effective date>.yml` in the checkout
the driver runs from (`--departure-dir` moves it), schema `goat-departure/v1`.
It names the person by handle, holds one entry per run with one row per plane,
and never holds a login email or a credential: failure text has the login
replaced before it is written. It is `complete` when the latest run verified
every row and every by-hand row is closed. The driver writes the file; commit
it by pull request. A second run for the same departure adds a run to the same
record; a run giving a different reason for an open record is refused.

**Audit before removal.** The last preflight step writes one
`offboard.preflight` operator-action entry on each selected goatnet. When that
write fails the run stops with nothing removed: a run that cannot write its
audit entries would remove access it cannot attribute.

**Confirmation.** After the preflight has read every plane and before the first
removal, the driver prints the handle and login, the reason, the goatnets and
in how many places access was found, then takes the handle typed back. With no
terminal and no `--yes`, nothing is removed.

**One table per run.** The run ends with one row per plane per goatnet and one
per team-wide plane and one per external account: where, what, found, result
(`removed`, `none held`, `kept for teammates`, `removed, login unbound`,
`removed, audit not recorded`, `FAILED`, `NOT RUN`, `do by hand`), whether
it was read back, whether its audit entry reached the fabric, and why when
either did not. A removal that was read back but whose audit entry did not
reach the fabric shows `removed, audit not recorded`: the removal is verified,
the run still fails, and the departure record gains the by-hand row
`audit-entries`, closed once the entries are re-emitted from the local
fallback log with `goat audit emit`.

## External accounts

Accounts outside the goatnets (a password manager account, a rescue network, a
paging service, cloud accounts, device and site logins) are declared per
deployment and swept after the goatnet planes. Built: the declaration, the
plug-in contract, `manual` accounts, the driver's rows, and two plug-ins
(`pagerduty`, `aws-iam`, `iac-map`).

**Declare.** `ops/offboard/accounts.yaml`, schema `goat-offboard-accounts/v1`
(start from `ops/offboard/accounts.yaml.example`). No file means no accounts.

| Key | Meaning |
|---|---|
| `id` | the row's name in the table and the record |
| `type` | the plug-in, `ops/offboard/plugins/<type>`; or `manual` |
| `match` | who the person is there: `email` (login email), `github` (the manifest-bound GitHub login), or `declared` |
| `credential_env` | the **names** of the variables the plug-in reads its credential from; never a value |
| `options` | passed to the plug-in unchanged |
| `what` | for `manual`: the work to do by hand |

**Match.** Never by a name pattern. A person's handle in an account goes in
their manifest as `identity.accounts.<id>` (one handle or a list, for a person
with more than one identity there; `"-"` states they hold none), or on the
command line as `--account-handle <id>=<handle>`. An account that matches by
`declared` with no handle from either place fails the run before any removal.

**Run.** The preflight calls every plug-in's `check` before anything is
removed; the counts in the confirmation include the accounts. After the goatnet
planes, each account with something held gets `remove`, then `check` again;
anything still held fails the run. Each account emits one `OperatorActionV1`
per selected goatnet, action `offboard.account.<id>`.

| Case | Result |
|---|---|
| plug-in file missing or not executable | `NOT RUN`; the run fails before any removal |
| a `credential_env` variable is unset | `NOT RUN`; the run fails before any removal |
| plug-in exits non-zero, prints no JSON, or breaks the answer contract | `NOT RUN` at preflight, `FAILED` after removal |
| type `manual` | table row `do by hand`, "not automated: do by hand"; an open by-hand row in the departure record; the run's exit code is unaffected and the record cannot reach `complete` until the row is closed |

The plug-in contract (verbs, JSON in and out, rules) is `ops/offboard/README.md`.

**Plug-ins shipped.** Each is tested against a synthetic peer
(`ops/offboard/test_plugins.py`); none has been run against the live service.

| Type | Matches by | `check` reports | `remove` does | Status |
|---|---|---|---|---|
| `pagerduty` | `email`, compared exactly | the account's users with that login | deletes each user; a user still on a schedule or escalation policy is refused by the service and the run fails with its reason | built, unmeasured |
| `aws-iam` | `declared` (the IAM user name) | a console password and each Active access key | deletes the console password and sets every access key Inactive; the IAM user and its policies are kept, and deleting the user is a separate decision. `options.aws_command` names the command, so a deployment can wrap it | built, unmeasured |
| `iac-map` | `declared` (the entry's key in the code) | the person's entry in any access map of `options.path` in `options.repo`, read through the GitHub CLI on `options.base` | opens a pull request moving the entry to `options.to_map` (the no-access tier) or out, and answers `pending` with its address; an open pull request for the person is reused; the live account is never touched | built, unmeasured |

Not built: a password-manager member account, a rescue network. Declare
those `manual`. GitHub enterprise teams are part of the GitHub plane (below).

**Accounts whose users are managed as code (built: plug-in `iac-map`).** Where a
deployment declares an account's people in infrastructure code, for example a
Terraform map of cloud users with a tier that holds no access, the plug-in's
`remove` opens a pull request on that repository that moves the person to the
no-access tier, and answers `pending` with the pull request's address. The
driver writes `pending` as an open by-hand row, "merge and apply"; the record
stays open until the code is applied and a later `check` reads the person as
not holding access. The plug-in never changes the live account behind the
code. An account not yet managed as code is declared `manual` until it is
(ADR 1272 §3). The run's table shows such a row as `change proposed`, the record
gains the by-hand row `<id>-apply`, and the run ends `incomplete`, never
`success`, until a later run reads the person as gone. A plug-in may answer
`pending` only to `remove`, and only while the person is still held.

## In the id console

One click on a person starts the offboarding; `/departures` shows where every
one stands. ADR 1272 §6.

**Built.** The Offboard button on the onboarding page (`POST
/onboarding/{id}/offboard-cut`) takes three fields: `reason_class`
(`new-position`, `left-service`, `other`), `reason_text` (required for
`other`, one line, 300 characters at most) and `effective` (`YYYY-MM-DD`, today
when empty). A cut without a valid reason is refused with HTTP 400 before the
step-up and before anything is queued. The three values are written to the
proposal row (`offboard_reason_class`, `offboard_reason_text`,
`offboard_effective`) in the same guarded update as the requester, reach the
runner, and go into the `admin.offboard` operator-action record as
`reason=<class> effective=<day>`. A re-queue after a failed cut keeps the
recorded reason. `GET /departures` (admins) lists every person whose cut was
queued, is running, finished or failed: handle, reason, day, state, who asked,
and a link to `/offboard-verify`. It shows no login email.

**The split executor (ADR 1272 §6, built).** A departure has two steps, and
`/departures` shows both.

| Step | Who runs it | What it removes | Credentials |
|---|---|---|---|
| The cut | the goatnet's runner, at the click | NetBird devices, setup keys and user, the fabric slot, the Ory login and sessions, operator keys (`goat admin onboard --revoke --native`) | that goatnet's own, already on its runner |
| The finish | an admin, once, on their own computer: `ops/scripts/offboard.sh <handle> --finish` | every plane of this document on every goatnet that holds the person's manifest (re-reading what the cut removed), host SSH keys, both directories, the password manager, the secrets store, GitHub, and every declared account | the admin's own logins; no server holds them |

**Only the runner claims a cut (built).** The runner takes a queued cut with
`POST /api/onboard/proposals/{id}/offboard-claim` before it revokes anything,
and skips a cut whose claim it did not win. The console gives that claim only to
a service operator key: the runner's own handle (`onboard-runner`,
`onboard-runner-<site>`), one of the other built-in service handles (`operator`,
`onboard-api`, `id-console`), or a handle listed in
`ONBOARD_SERVICE_OPERATOR_HANDLES`. A per-person operator key is refused with
HTTP 403 for every proposal, its holder's own included, whatever tier the person
holds; the refusal is written to the audit log with the key's handle, and the
cut stays queued for the runner. The route answers the refusal and the store
runs the same check at the write. A claim the runner does not finish is
re-queued by the stale-claim sweep, and the same rule applies to the re-queued
cut.

`--finish` implies `--apply`. It reads the departure (reason, text, day, who
asked) from each goatnet's console through the machine API
(`GET /api/onboard/departures?handle=`), using the operator profile of context
`<goatnet>-op` (`onboard_endpoint` in `profile.toml`, the key in
`portal.token`). In a multi-site deployment use the hub's
`onboard_endpoint`. The hub confirms the departure has arrived and closes
the invitation queue before the workstation verifies GitHub access. A value
on the command line wins. With no departure on any console and no `--reason`
it refuses: it completes a departure, it does not start one. After the run it
records the outcome (`success`, `failed` or `incomplete`) and one line of
summary on each console that holds the departure
(`POST /api/onboard/proposals/{id}/offboard-finish`). A departure is closed on
the register only when the cut landed and the finish reported `success`.

Host SSH keys are removed in the finish, not by the runner: removing them
takes an Ansible play over ssh to every host, and a server holding a key that
can edit every host's `authorized_keys` is the standing broad credential the
split executor exists to avoid. The click cuts the goatnet it was made on;
the finish covers the other goatnets, because one goatnet's console queuing
work on another's would need a credential that crosses goatnets.

## A change of role or organisation

Not every move is a departure. A person may stay as an outside contributor, step
down from platform admin to developer, or move to another organisation; a
contractor may hold platform admin. ADR 1272 §8 records these as a
**transition**: a record with `kind: transition` and the role and organisation
the person moves to. Every plane is read; access the new role does not grant is
removed with this driver's machinery; the new role is granted the normal way
(onboarding grants, `goat admin platform-admin`, the membership transfer) under
the new sponsor's ceiling. Affiliation never grants or denies a role on its own.

| Case | What changes |
|---|---|
| organisation member to outside collaborator | **built:** `offboard.sh <handle> --transition outside-collaborator --goatnet <g> --confirmed-by <handle> --apply` converts the person in each organisation of `goat_offboard_github_orgs` (`PUT /orgs/{org}/outside_collaborators/{login}`): GitHub removes the membership and every team and keeps the repositories granted directly or through a team; read back: not a member, an outside collaborator. Goatnet access is untouched. A conversion GitHub refuses (an enterprise team that grants the membership, an enterprise policy) fails the run with GitHub's reason |
| platform admin to developer | **built:** `ops/scripts/offboard.sh <handle> --transition developer --goatnet <g> --confirmed-by <handle> --apply` runs the demote of `goat admin platform-admin revoke` (no `--full`) on each goatnet, reads back that nothing of the admin role remains and the login is still active, and writes `ops/departures/<handle>-<day>-transition.yml` with `kind: transition` |
| move to another organisation (designed; `--transition organisation` is refused by name) | affiliation and organisation changed; membership moved; sponsorship re-checked |
| contractor holding platform admin | an ordinary platform-admin grant, the affiliation noted in the record |

## Access review

A read-only report per goatnet, in the id console: `GET /access-review`
(admins; `?idle_days=N`, default 90; `&format=json` for the same data as JSON).
Built. It reports and never removes. ADR 1272 §5.

| Finding | Derived from |
|---|---|
| `idle` | an active login with no live session issued in the last N days. The identity service lists live sessions only, so a person whose session has ended reads as idle, with the last session shown as "not known". Left out when the session list cannot be read |
| `sponsor-left` | the sponsor on the account's onboarding row has a departure in the console's register |
| `inactive-no-departure` | the identity service marks the login inactive and the register holds no departure for the person |
| `departed-still-active` | a finished cut is in the register and the login is active |
| `admin` | an active login holding the platform-admin group or any group named `<PLANE>-ADMIN` |

## Where a person's access lives

Twelve places, none of which knows about the others. The first seven are
per-goatnet; the last five are team-wide or per-store.

| # | Plane | What it is | Cut by |
|---|---|---|---|
| 1 | Host SSH keys | `authorized_keys` on every inventory host **and every INFRA-class mesh peer** | `platform-admin revoke --full`, matched on key body |
| 2 | Operator keys | the `op_` key that authorizes `goat admin` | portal operator-key API; the key file leaves the portal's directory |
| 3 | NetBird devices | the person's laptops, phones and boxes | **deleted** — regrouping is not enough |
| 4 | Setup keys | keys naming the person, which can enrol new devices | revoked |
| 5 | NetBird user | dashboard role and login | role `user`, blocked, auto-groups emptied |
| 6 | Fabric | Zenoh org slot, shared certificate bundle, ACL subject | `onboard --revoke`; the org remains when another active manifest on that goatnet shares its tag |
| 7 | Sponsorship | the right to invite and vouch | `goat admin sponsorship --revoke` |
| 8 | Ory | login, groups, sessions | login inactive and sessions ended; groups unchanged; driver verifies inactive and zero active sessions |
| 9 | Collaboration Kanidm | chat, files, Outline | account **deleted** by `onboard-runner -collab revoke` |
| 10 | Public-door Kanidm | the public front door directory | account expiry set |
| 11 | 1Password | the team's shared secrets | group removal |
| 11b | Team credential store (OpenBao) | sessions in the self-hosted store, where the operator's host is pointed at one (`BAO_ADDR`) | `ops/secrets/openbao/revoke-person` ends every token of the person's store identity (`--openbao-user`), then a dry run reads back zero; the next sign-in is already stopped by plane 9's Kanidm groups ([ADR 1212](../adr/1212-team-secrets-never-decryptable-on-the-server.md), which keeps the store's Kanidm sign-in) |
| 12 | GitHub | org membership, team membership, per-repo grants, pending org and repository invitations | manifest-bound login; org, collaborator, and invitation APIs |

**Order is part of the design.** Credentials that work without a login go
first: a shell, an API key, a device. The login goes later, so nothing the
person holds becomes useful while the run is in progress.

## Subject resolution

Run the driver from the repository containing the operator manifests. Python 3
and PyYAML are required, as for the existing operator validation tools.
Each selected goatnet needs `ops/operators/<goatnet>/<handle>.yml` with an
`identity.handle` matching the filename and a valid `identity.email`. When
present, `identity.github` must be a valid bare GitHub login or `"-"`.

The driver resolves either input form against these local manifests before any
revocation begins. Every selected goatnet must resolve uniquely to the same
login email. Multiple handles for one email, missing manifests, malformed YAML
or conflicting identity fields refuse the entire run. Correct or synchronize
the registry through the existing manifest workflow, validate it, and run the
plan again. The driver does not fetch, create or overwrite manifests.

`platform-admin revoke` and `platform-admin status` receive the resolved email;
`onboard --revoke` receives the resolved handle. Plan mode shows both identifiers
and creates no receipt directory. This check establishes local mapping
consistency; it does not prove that the registry matches current live identity
state or that every offboarding plane is implemented.

The driver passes the manifest-resolved login to `platform-admin revoke` as
`--github`, so that login's current public keys define the GitHub part of the
host SSH key set. If the newest portal proposal names a different login, the
revoke reports both names but does not fetch or act on the proposal login's
keys. An old login can have been reassigned to another person, so key removal
must not follow stale proposal data.

The GitHub login is resolved before any plane can mutate. All selected
manifests that name a login must agree case-insensitively. A supplied
`--github-user` must match a manifest-bound login. The driver verifies that a
resolved login exists on GitHub during preflight.

New console intake may store `identity.github_username_hint`. An operator
verifies the GitHub account and records its current login as `identity.github`
through the manifest workflow. For an explicit security-notice invitation,
the operator-only finish preparation returns every repository and verified
numeric account ID recorded on the departure's proposal. The workstation
checks those accounts even when the manifest names a different login. It
removes direct access and pending invitations on each bound repository and
requires a fresh readback before reporting success. Each repository's
organization must be among the workstation sweep targets.

If the person holds no GitHub account, set `identity.github: "-"` on every
selected manifest. The driver still cancels and verifies pending organization
invitations addressed to their login email. Host SSH removal uses console
records and any supplied public keys, with host readback. A declared external
account using `match: github` can still specify its own handles.

An omitted binding requires review. Plan mode prints the resolved login and
source, or the explicit no-account declaration.

An operator-supplied login acknowledged with `--github-user-unverified` is
removed and read back, but its GitHub and host SSH rows are
`removed-login-unbound`, not verified. The receipt outcome is `incomplete` and
the command exits non-zero because the login is not independently bound to the
person. Add `identity.github` to every selected manifest and run the driver
again; there is no second binding mechanism.

If the person renamed their GitHub account, correct `identity.github` in their
local operator manifest on every selected goatnet to the current login, then
run the driver again. A deleted account cannot pass while a manifest names a
login that no longer exists. Remove `identity.github` and re-run with
`--github-user <login> --github-user-unverified` only when a live login is
known; otherwise, offboarding a deleted GitHub account is a known limit.

## The rules

**A plane it cannot run is a failure.** No leg may defer because a credential
is missing. `--apply` exits non-zero, names the plane and the credential, and
the receipt marks it `UNRUN`. This is the whole reason the driver exists:
`goat admin onboard --revoke` reported `peers_cut=0` and success while its
NetBird leg had no token and four devices stayed enrolled.

**`0` must mean two different things distinguishably.** "owned no devices" and
"did not look" are different facts. The receipt separates them.

**No notice to the subject.** A person who has left hears it from their
employer. Where a plane's API mails on its own — the console's group patch does
— the driver takes the path that does not.

**Read every plane back.** A plane whose `after` is not empty fails the run,
except that a fabric org is `retained-for-teammates` when the pre-revoke census
found another active manifest with the same `org.short_tag` (or legacy
`vendor.short_tag`) directly in that goatnet's operator directory. The census
skips unreadable and malformed files, ignores subdirectories and non-active
manifests, and excludes the subject by handle. The retained org is verified and
its shared certificate bundle is reported for separate assessment; without an
active teammate, a present org still fails the run.

The collaboration Kanidm account is deleted, matching `onboard-runner -collab
revoke`, whose provider issues `DELETE /v1/person`. This deliberately differs
from issue #1569's word "disabled": the existing collaboration revoke contract
is deletion. The public-door account is retained for reversibility and disabled by
setting `account_expire` to the Unix epoch. The driver identifies each account
by its mail attribute and reads it back after the write. It uses
`COLLAB_KANIDM_URL` plus `COLLAB_KANIDM_IDM_ADMIN_PW` for the collaboration
door (the onboarding service token cannot delete people), and
`PUBLIC_DOOR_KANIDM_URL` plus `GOAT_IDM_ADMIN_PW` for the public door; when
`GOAT_IDM_ADMIN_PW` is unset it reads the variable the checkout names as
`public_door_idm_admin_pw_env` in `ops/ansible/group_vars/all.yml`. The GitHub
organisations are `GOAT_OFFBOARD_GITHUB_ORGS`, else `goat_offboard_github_orgs`
in the same file.

The driver enumerates every 1Password group, including built-in groups, tries
to remove the person from every group where they appear, and enumerates every
group again. If the CLI refuses a built-in-group removal, the run fails closed;
this behavior has not been exercised against a live account. The CLI
documentation provides no safe named exception proving that a built-in group
cannot grant vault access, so the driver silently skips none. GitHub organisations
are set with `GOAT_OFFBOARD_GITHUB_ORGS`. GitHub removal first removes the person
from every team of each enterprise named in `GOAT_OFFBOARD_GITHUB_ENTERPRISES`, else
`goat_offboard_github_enterprises`, and reads each team back: while an enterprise
team grants organisation membership, an organisation owner cannot remove it (GitHub
answers 403). Reading enterprise teams needs a signed-in GitHub account that owns
the enterprise and a token with `admin:enterprise`; without them the preflight fails
and nothing is removed. With no enterprise declared, an enterprise-granted membership
fails the organisation removal and the error names the setting. It then removes organisation
membership, then removes the resulting outside-collaborator grant so direct
repository access cannot remain. It also enumerates pending organisation
invitations (matching login or the subject's email) and every owned repository's
pending invitations (matching login), deletes matches, and reads both lists
back. Any unreadable list or remaining invitation fails the plane. The GitHub
receipt row records the exact login and its source. Its per-plane audit event
carries the same login and source.

Each receipt has one row for every plane under every selected goatnet. A row is
`removed-and-checked`, `not-applicable-no-keys`,
`removed-login-unbound`, `not-run`, or `check-failed`, and carries separate
`before` and `after` values. `unknown` means the driver did not obtain evidence;
`absent` means it looked and found no access. Pass the operator's kebab-case
handle with `--operator` (or `GOAT_OPERATOR_HANDLE`). Each row records the
method, operator, service identity, and verification result. The driver emits
one `OperatorActionV1` for every plane on every selected goatnet under the
operator handle given by `--operator` or `GOAT_OPERATOR_HANDLE`. If an audit
emit fails, that plane is `check-failed` and the run fails even when removal was
verified: an unattributed removal does not meet ADR 1187 section 6. Its row
keeps the read-back `before` and `after` values and says in `detail` that the
audit emit failed.

`not-applicable-no-keys` is verified and counts as passing, but only with a
complete zero-key record: the pre-removal SSH status was readable; the console
had zero SSH rows in every status; no `--pubkey-file` key was supplied; the
manifest-bound login was passed as the authoritative `--github` value; its
GitHub key read succeeded and returned zero keys; and therefore the host
playbook received zero keys and did not run. The row records that login, both
zero counts, and the readback time. Any missing or contradictory fact is
`check-failed`; an operator-unverified login is always
`removed-login-unbound` instead.

The receipt is the detailed per-plane record (`before`, `after`, `how`, and
`verified`). It is saved privately on the computer that ran the driver under
`$GOAT_PROFILE_DIR/offboard/`, or `~/.goat/offboard/` when that variable is
unset or empty; `--receipt` overrides the path. The tamper-resistant evidence
an auditor can rely on is the per-plane `OperatorActionV1` events on each
goatnet, encrypted to the operator roster and retained in that goatnet's audit
store. The operator provides the local receipt to an auditor when asked.

**Shared credentials are reported, never rotated here.** A shared secret the
person could know (the portal's legacy `PORTAL_OPERATOR_API_KEY`, a goatnet CA
age recipiency, or an org fabric certificate bundle retained for active
teammates) has a blast radius beyond the person, so rotation is its own decision
with its own owner. The driver prints and records them so they cannot be
forgotten.

## Limits, stated

- **Enterprise-managed GitHub membership** needs an enterprise owner's
  account. Org-owner rights are refused by GitHub; the driver names the owner
  rule and the `admin:enterprise` scope. Built, not run against a live
  enterprise.
- **The driver needs every plane's credential on the host that runs it.** That
  is deliberate. A partial run is the failure this design exists to prevent.
- **A key installed by hand cannot always be attributed.** If it has no console
  row, was not supplied with `--pubkey-file`, and is not published by the
  person's current GitHub account, the driver makes no claim that it found or
  removed that key. Host matching remains by key body because key comments are
  not reliable identity evidence.
- **A new plane must be added here and in the driver.** A goatnet that grows an
  access surface the driver does not know about is not covered by it, and the
  driver cannot detect that on its own — the plane list is a human decision,
  reviewed like any other.
