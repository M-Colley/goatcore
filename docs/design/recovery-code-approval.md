# Recovery code approval: a second person before a re-bind code is released

| Field | Value |
|---|---|
| Status | **Built in part**: the classification and the facts it reads (§5 steps 1a, 1b), the store and its decision check (2a), the administrator's request, approval and release routes (2b), the approver list's configuration and its rendering by the role (3a, 3b), the lifespan every mint sends to Kratos (3c), the queue page (4), the notice of every mint to the current address (4a), the console's passkey hook route and the session rule (4b1), and the sweeper (4b3). It uses the record of every mint, `recovery_code_mints` (`ops/goat-id-console/internal/onboardstore/recovery_mints.go`, inventory C48) |
| Decides | how goat-id-console applies ADR 1319 decision 11's second approval |
| Companions | [`phoenix-import.md`](phoenix-import.md) (§4 tiers, §7 approvals), [`island-mode-write-inventory.md`](island-mode-write-inventory.md) (§4.3a) |

## 1. What it is for

**Plain.** A recovery code signs a person into their account without a passkey, so whoever holds one
holds the account. A person's first code, for an account that has never been used, needs only their
sponsor. A code for an account that has been used, or for an administrator, needs a second person to
approve it before anyone sees it.

**Detail.** ADR 1319 decision 11: "A first enrolment needs only the sponsor. A re-bind (any identity
that has signed in before), and any code for a privileged subject (the privileged tier of
`phoenix-import.md` §4), is released only after a second person approves the mint: an identity
administrator for a routine re-bind, a person on `goatnet_rebuild_approvers` for a privileged subject;
never the minter or the subject."

## 2. Which mints need an approval

The console reads the subject from Kratos (`GET /admin/identities/{id}?include_credential=…`) and from
its own store before it mints:

| Subject | Read as | Approval |
|---|---|---|
| First enrolment, not privileged | all three hold: the identity holds no credential of any type, a type the console does not know included, other than the two Kratos makes on its own (the WebAuthn placeholder with no enrolled key, and the code method's identifier); `recovery_code_mints` holds no earlier mint for it; and Kratos created it less than `ory_recovery_lifespan` (24 hours) ago (`created_at`) | none: the sponsor's mint is released at once, as today |
| Routine re-bind | any other subject that is not privileged | an identity administrator (`IAM-ADMIN` or `PLATFORM-ADMIN`) |
| Privileged | any row of the person rows below, first enrolment or not ("any code for a privileged subject") | a person on `goatnet_rebuild_approvers` |

**First enrolment cannot be manufactured.** An administrator can delete an identity's credentials
(`DELETE /admin/identities/{id}/credentials/{type}`), so "no credential" alone would let one
administrator turn a used account into a first enrolment and mint with no second person. The two other
conditions are ones no administrator can reset: `recovery_code_mints` is insert-only and replicated, so
any earlier code for the identity, at any site, shows; and Kratos's `created_at` is set once. Removing
credentials therefore never lowers the rule. An identity created before the record existed and older
than 24 hours is a re-bind. Two mints at once cannot both be a first: an administrator's mint holds a
lock on the subject at the owning site (`LockRecoverySubject`, a Postgres transaction's advisory lock)
from reading the earlier mints until its own mint is recorded, so a second mint waits, then sees the
first one's record and becomes a request. Only the owning site mints (ADR 1205 D6), so a lock at that
site is enough. At most four mints hold a lock at once, so lock holders never take the console's
whole connection pool (8) while each waits for the second connection its reads and record need.

**Privileged** follows `phoenix-import.md` §4's person rows, each read by the console from where it lives:

| §4 row | The console reads |
|---|---|
| groups hold `PLATFORM-ADMIN` or `IAM-ADMIN` | `metadata_public.groups` from Kratos |
| a NetBird user whose role is anything but `user` or `auditor` (`admin`, `owner`, `network_admin`, `billing_admin`, or a role the console does not know) | the person's NetBird user, matched by its id (the Kratos identity id, as `netbird-admin-reconcile` links them) or else by address, the highest role of every match counting, through the NetBird management API the console already holds for enrolment watching (`NOTIFY_MGMT_URL`, `ENROLL_WATCH_NB_TOKEN`); a service user never matches |
| a handle on `goatnet_rebuild_approvers` | `GOATNET_REBUILD_APPROVERS` (§3), whose entries carry each approver's sign-in address, compared with the person's |
| holding an operator key | an active operator key whose address is the person's, in the onboarding store (`operator_keys`); an active key recorded with no address leaves this row unread |
| authorized to sponsor at `iam-admin` or above | the portal registry's `vendors.sponsor_max_tier`, which the console does not read: see below |
| able to write the hub's overrides (a shell on the hub's management host) | not a property of an identity: see below |

A row the console cannot read for this subject (Kratos or NetBird does not answer, the NetBird API is not
configured, the groups or credentials are missing from the answer) makes the subject privileged: the
console never lowers the rule for lack of data. A goatnet whose console has no NetBird management API
configured therefore approves every code as privileged.

The last two rows live outside the console's reach. They decide the tier where it matters most, in an
eviction: the import's comb reads every §4 row, and its re-bind request (§4) carries the comb's tier, so
a person the comb finds privileged is approved as privileged. Outside a rebuild, the console's tier
covers the first four rows; a person privileged only by the last two (a sponsor at `iam-admin` who holds
neither admin group, or a hub shell holder without either) is approved as a routine re-bind, by an
identity administrator who is neither the requester nor the person.

The three paths that mint right after creating the identity (an administrator's create, an invite's
accept, the onboarding welcome package) read the subject too. A new identity meets the three first
enrolment conditions, so a routine one is minted at once as today; a new privileged identity (an
administrator created with an admin group) gets a request, as any privileged subject does.

For a goatnet's own accounts, nothing outside the console mints a code, so nothing goes around this
classification, the record or the notice. The separate operator IdP has its own Kratos and is outside this
design: `ops/scripts/operator-idp-enroll.sh` mints a code there.
`goat admin onboard` and `operator-onboard.yml` create an identity and mint no recovery code or
link. Each refuses, before anything is created, a passkey asked for without a password
(`E_PASSKEY_NEEDS_PASSWORD`; the enroll leg refuses any passkey), and the person adds a passkey on the
settings page after signing in with the password. The one exception is `goat admin onboard` on a
goatnet whose `goatnet.toml` says `ory_kratos_passwordless = "true"`: it creates the identity with no
password, and the person's one-time sign-in code comes from this console. An identity the CLI finds already in place is pointed
at the id console, at its owner site when it records one. Built.

## 3. Request, approval, release

**Plain.** The administrator who asks for a re-bind code gets a request, not a code. A second person
approves the request. Then the administrator who asked mints the code and hands it over.

**Detail.**

1. **Request.** `POST /users/{id}/recovery-link` on a subject that needs an approval writes a row of
   `recovery_mint_requests` (random id, subject, requester's address and identity id (`requester_id`, added
   by every console's Open to a table made before it, empty on earlier rows), reason, whether the subject is privileged,
   requested time, an expiry 24 hours later, site) and mints nothing. The request is shown on a queue
   page beside the operator-key requests. A session with no identity id is refused the request (403,
   `ErrRecoveryRequesterUnknown`): an address can change and change back, so the two-person rule is held
   on identity ids.
2. **Approval.** `POST /recovery-requests/{id}/approve`, behind step-up, writes a row of
   `recovery_mint_approvals` (request id, approver, time, site). The store answers whether this person may
   approve, in one function that the page and the route both call, as
   `OperatorKeyDecisionCheck` does for operator keys (`internal/onboardstore/operatorkeys.go`): the approver
   is neither the requester nor the subject, compared after case, plus-address and lookalike folding
   (`selfcheck.Same`), and by identity id, so a requester whose address changed is still the requester; an approver who cannot be told apart from either is refused,
   and so is an approval when the session or the request has no identity id (a row made before
   `requester_id` existed is never approved: ask again). For a routine subject
   the approver holds `IAM-ADMIN` or `PLATFORM-ADMIN`; for a privileged subject the approver's handle is on
   `goatnet_rebuild_approvers`, which the console reads from the goatnet's configuration
   (`GOATNET_REBUILD_APPROVERS`, comma-separated `handle=email` pairs, set by its role from the goatnet's
   `goatnet_rebuild_approvers`, whose entries carry `email` beside the `handle` and `ssh_key` that
   `goatbuilder extract` reads; an entry without `email` fails the render). With that unset, every subject is privileged and every privileged
   approval is refused, with a message naming the variable.
3. **Release.** `POST /recovery-requests/{id}/mint`, by the requester only (compared exactly, never folded,
   since this check admits a person: by identity id alone, so a request that records none is released to
   no one; `IsRecoveryRequester`, which the page also calls), behind step-up every time (as a
   direct mint), in the identity provider the request recorded, on a request that is approved and not
   expired, mints the code through `mintRecoveryRecorded` with the approver in the record, writes a
   row of `recovery_mint_request_uses` (request id, site) and shows the code once. A request is used once:
   a second mint at the same site is refused. The release checks the subject as it is now, since it can
   be promoted while the request is open: the requester's tier ceiling, as for a direct mint (both the
   direct mint's `targetOutranksActor` and the admin-bearing rank), and the
   §2 class again, so a request approved as routine is refused once its subject is privileged and a new
   request goes to a rebuild approver. The use is written before the mint; if the mint then fails,
   the request stays used, no code was shown, and the administrator asks again.

All three tables are insert-only, made by every `Open` of the onboarding store and replicated with its
other tables. Two sites cut off from each other can each approve or use the same request; the
approvals and uses have the key (request id, site), as `admin_invite_uses` does, so both rows replicate
and a request used at two sites is a resolution-queue entry (`value_collisions`), with both mints in
`recovery_code_mints`.

## 4. The eviction re-bind

The import's re-bind of a released person (ADR 1319 decisions 4 and 7) is a request of §3 with the
reason `eviction re-bind`, written only after the out-of-band check is recorded. The approval and the
release follow §3. A privileged person's check and approval are by two different people on
`goatnet_rebuild_approvers`, neither of them the person.

## 4a. The notice of every mint

**Plain.** Whenever a recovery code is made for an account, its owner gets an email saying so, who made
it and who approved it; the email never carries the code.

**Detail.** After the mint is recorded, `mintRecoveryApproved` (`internal/handlers/recovery_mint.go`)
sends the notice to the address Kratos holds for the identity, through the console's mailer, and audits
the send (`recovery_mint_notice`). A notice that cannot be sent (no mailer, no address, a refused send)
is audited as an error; the mint stands, because its record is already written. ADR 1319 decision 11
also sends the notice to an identity's previous address for 30 days after its email trait changes; that
part is designed, not built.

## 4b. Ending the sessions a code opened

**Plain.** A recovery code signs a person in so they can register a passkey. Once they have, or an hour
after they used the code without doing so, the sessions the code opened end, so a code never leaves a
long-lived session behind.

**Detail.** ADR 1319 decision 11, its Recovery code row: "Two parts end the sessions the code opened
(`DELETE /admin/identities/{id}/sessions`): a Kratos web hook on settings after WebAuthn
(`selfservice.flows.settings.after.webauthn.hooks`) calls the console as soon as the passkey is
registered, and a console sweeper revokes, every minute, the sessions of any identity whose code was
used more than one hour ago and which holds no passwordless WebAuthn credential." [ADR
1319](../adr/1319-a-site-rebuild-is-hygiene-or-eviction-and-configuration-is-never-carried-in-the-extract.md)
Amendment 1 changes which sessions end and when: each session the code opened ends on its own, by the
rule of item 4, and a passwordless credential older than the session never spares it.

1. **The hook.** The `ory` role renders, when `ory_kratos_passwordless` is on, a `web_hook` under
   `selfservice.flows.settings.after.webauthn.hooks`: `POST` to the console's
   `/internal/recovery/passkey-registered` with the body `{"identity_id": "<id>"}` (a Jsonnet body,
   `ctx.identity.id`), response ignored, so a console that does not answer never blocks the person's
   settings flow. The console reads the identity from Kratos (never trusting the body for anything but
   the id) and applies the rule of item 4 to each of its `code_recovery` sessions: a session ends
   (`DELETE /admin/sessions/{id}`, `session/handler.go:77`) when a passwordless WebAuthn credential was
   added after the code signed it in. A passkey the person already held does not count. The person signs in again with
   the passkey they registered. The hook is designed for the tenant's Kratos only (step 4b2): a body that
   names another identity provider in `idp` is refused with 400, and an identity the tenant's Kratos does
   not have is answered with 404.
2. **The hop.** Kratos and the console run on one machine, so the hop is in ADR 1323's same-machine
   category: kernel-isolated, caller identity checked. No TLS on this hop, per ADR 1323 decision 1.
   - *Designed (step 4b2, not built).* Kratos and the console share a Docker network with
     `internal: true` that only those two join (ADR 1323 decision 5's shape), named `kratos-console-hook`, and
     the route is reached only on that network, not on `mgmt` or the front door. The caller's identity
     is the network's membership and the bearer token below; the token comes from the secret store as
     `ory_recovery_hook_token`.
   - *Built (step 4b1).* The route is token-gated: Kratos sends a bearer token in `Authorization`,
     which the console compares in constant time with `RECOVERY_HOOK_TOKEN`; a call without it is
     refused with 401, and a console with no token configured answers 503. Until step 4b2 is built, the
     route is served on the console's existing listener. A caller holding the token can only make the
     console apply item 4's rule to an identity's `code_recovery` sessions, so it ends only what that
     rule ends.
   - *How it is deployed (step 4b2, designed).* The base mgmt-host project
     (`ops/compose/mgmt-host/docker-compose.yml`) declares the network, `kratos-console-hook`, with
     `internal: true` and an explicit name and no `ipam` (README "Rollout notes": an ipam change
     recreates a network on the next `up`). Adding a new network creates it on that `up` without
     touching `mgmt`; only `kratos`, whose service gains the network in `docker-compose.ory.yml`, is
     recreated. The console joins it as `external`, the way every other project joins `mgmt`, and only
     when `id_admin_console_recovery_hook` is on (default off), so a console deployed before the
     mgmt-host project has been brought up again never fails to start. The token is one secret-store
     entry, `ory_recovery_hook_token`, written into the mgmt-host environment as
     `ORY_RECOVERY_HOOK_TOKEN` and into the console's as `RECOVERY_HOOK_TOKEN`; Kratos reads its copy
     through the environment override of the hook's auth value, so the rendered `kratos.yaml` holds no
     secret. The `web_hook` is rendered only when `ory_kratos_passwordless` is on and the token is
     defined. A goatnet turns the hook on in this order: the token in the secret store, `ory-deploy.yml`
     (network, Kratos hook), then the console with `id_admin_console_recovery_hook: true`; until the
     last step Kratos's calls to the hook fail, since the console is not on the network yet, and the
     sweeper (item 3) ends the sessions instead.
3. **The sweeper.** Every minute the console lists the active sessions of every Kratos it is configured
   with, the tenant's and, where there is one, the operator's (`GET /admin/sessions?active=true`, paged by
   the token in the response's `Link` header), and applies the rule of item 4 to each session whose
   `authentication_methods` include the code recovery method (`code_recovery`). It reads no record of who
   was given a code, so a session is covered whenever its code was minted, whatever `RECOVERY_LIFESPAN`
   was then, and however far a later sign-in has moved the session's expiry. The list carries no identity;
   the console reads the identity only for the sessions a code opened. A Kratos that cannot be listed, or a
   session that cannot be ended, does not stop the rest: the pass logs a warning, `recovery session sweep
   incomplete`, with the number of each, and the next pass tries again. The sweeper is also the hook's
   backstop: a session a failed hook call left open ends at the sweeper's next pass. The first pass after
   a console gains the sweeper ends every code session already older than an hour, and those people sign
   in again.
4. **The rule, judged against the session.** A `code_recovery` session ends when either holds:
   a passwordless WebAuthn credential was added after the session was authenticated (the credential's
   `added_at`, which Kratos stores with it, later than the `completed_at` of the session's
   `code_recovery` authentication method, which Kratos records per method, `session/session.go:327`); or
   one hour has passed since that `completed_at`. Credentials older than
   the session never keep it open, so a person who still held a passkey before the code was minted, or a
   passkey an intruder added earlier, does not exempt the code's session from the hour. Each
   session is audited twice, by the hook and the sweeper alike: `recovery_session_ending` before Kratos is
   asked to end it, naming the identity, the session and the condition, so the record exists even when the
   console stops in between; then `recovery_session_ended` with the result. A session is ended even when its
   record cannot be written to the audit file, because a session left open is the greater harm: the event is
   then in the console's log and, until the console restarts, on its audit page, which says that no durable
   log is kept. A session Kratos no longer has counts as done.

What the sweeper reads is Kratos's own session and identity records; it keeps no state of its own.

## 5. Order of work

| Step | What | Status |
|---|---|---|
| 1a | The classification of §2 from what was read (`classifyRecoverySubject`, `internal/handlers/recovery_subject.go`; `Identity.HoldsCredential`) | built |
| 1b | Reading the facts (`readRecoverySubjectFacts`, `internal/handlers/recovery_facts.go`): the NetBird user's role, the address against `goatnet_rebuild_approvers`, active operator keys, earlier mints | built |
| 2a | `recovery_mint_requests`, `recovery_mint_approvals`, `recovery_mint_request_uses` and the decision check, in the store (`internal/onboardstore/recovery_requests.go`, inventory C49 to C51) | built |
| 2b | The three routes of §3, for an administrator's recovery link (`POST /users/{id}/recovery-link`, `GET /recovery-requests/{id}`, `POST /recovery-requests/{id}/approve`, `POST /recovery-requests/{id}/mint`; `internal/handlers/recovery_routes.go`), and their write classes | built |
| 2c | The create-then-mint paths (an administrator's create, an invite's accept, the welcome package) asking instead of minting for a new privileged identity | designed, not built |
| 3a | `GOATNET_REBUILD_APPROVERS` in the console's configuration (`config.ParseRebuildApprovers`) | built |
| 3b | The console's role renders it from `goatnet_rebuild_approvers`, each entry carrying `email` beside `handle` and `ssh_key`, and `RECOVERY_LIFESPAN` from `ory_recovery_lifespan` (`roles/id-admin-console/templates/id-admin-console.env.j2`); before it writes anything it refuses a list with no value, an entry without an email, an email that is not one plain address, and a handle holding a space, comma, quote, backslash, `=` or `$` (`tasks/require-rebuild-approvers.yml`) | built |
| 3c | Every mint sends `expires_in` = `RECOVERY_LIFESPAN` to Kratos (`kratos.Client.MintRecoveryLink`); without it Kratos v1.3.1 gives the code the code method's lifespan | built |
| 4 | The queue page (`GET /recovery-requests`, `recovery_requests.html`; "Recovery requests" in the console's menu) | built |
| 4a | The notice of every mint (§4a), to the current address | built; to the previous address for 30 days after a change: designed, not built |
| 4b1 | The console's hook route and the rule of §4b item 4 (`POST /internal/recovery/passkey-registered`, `RECOVERY_HOOK_TOKEN`, `internal/handlers/recovery_sessions.go`; inventory C52) | built |
| 4b2 | The Kratos `web_hook`, the two-member network `kratos-console-hook` and `ory_recovery_hook_token` in the `ory` and `id-admin-console` roles | designed, not built |
| 4b3 | The sweeper (`Server.SweepRecoverySessions`, every minute from `cmd/console`), at the sites that run the console (`id_admin_console_enabled`); a site without one has no sweeper | built. It covers sessions a recovery code opened, whoever minted the code. The `ory` role does not enable recovery links, so no session can start from one; a link method added later adds its method name (`link_recovery`) to `recoveryMethods` |
| 5 | The import's request for a released person (§4) | designed, not built |
