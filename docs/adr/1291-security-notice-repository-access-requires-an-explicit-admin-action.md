# ADR 1291 — Security-notice repository access requires an explicit admin action

| Field | Value |
|---|---|
| Status | Accepted (2026-12-16), decided by the maintainer. Implementation built; deployment verification separate |
| Date | 2026-12-02 |
| Repo scope | goat core |
| Supersedes | — |
| Superseded by | — |
| Amends | ADR-1187, ADR-1272 (§7) |
| Related | ADR-1031, ADR-1182; [issue 1680](https://github.com/USAREUR-AF/goatcore/issues/1680) |

## TL;DR (for a layperson)

Public source repositories need no invitation. An administrator may explicitly
add an onboarded person to one private repository for advance security notices
and patches. The portal shows the person and GitHub profile together before
confirmation. Joining a goatnet by itself never grants repository access.

## Context

The former integration automatically granted arbitrary policy-selected GitHub
repositories at provisioning and when someone later supplied a username. The
repositories needed for ordinary participation are public, but advance security
notices need a private distribution channel. Access to that channel is an
administrator's deliberate decision, available both in the onboarding workflow
and later on an existing person's record.

## Decision

- Remove the general policy matcher, arbitrary repository overrides, automatic
  grant hooks, username-request emails, self-service grant page and generic
  `goat access repo` commands.
- Permit one separately configured private advance-notice repository, with
  explicit admin-only read grants. Runtime configuration selects its target;
  requests cannot select another repository or elevate the permission. No
  deployment target or credential is compiled into the product.
- Enable the optional integration only when both the repository and restricted
  credential are configured. Neither has a default deployment value. Disabled
  deployments need no GitHub credential and emit no missing-token warning.
- Offer the action at admin approval and keep it available for retroactive
  additions. An optional intake username prefills the preview. An admin can
  correct or clear the saved username during review. A read-only preview
  identifies the person, destination and GitHub account. A successful preview
  from the Add flow selects the invitation. Cancel clears the selection.
  Approval saves the selected invitation. The console sends the invitation
  only after successful provisioning.
- Resolve the personal GitHub profile and recheck its numeric account id before
  writing. A name match is not proof of ownership: the admin verifies the
  association with the person. Historical usernames never authorize a grant.
- Preserve existing permissions when the account already has access. An
  invitation is recorded as pending, not confirmed membership. Errors remain
  visible without undoing identity or mesh onboarding.
- Append outcomes to existing grant history, keeping old records and overrides
  intact. Audit the selected person, approving admin, GitHub account id,
  repository, read permission and result. History stays outside general proposal
  JSON; the dedicated admin page presents its relevant result.
- Provision the grant credential on the hub or single-site console only.
- Follow ADR 1272 §6 for revocation. An administrator runs
  `offboard.sh --finish` under their own GitHub login to cancel outstanding
  invitations, remove access in the declared organizations, and verify removal.
  The sweep includes the notice repository. Its outcome is recorded on the
  departure. Record a verified GitHub login in the operator manifest before
  the finish, or explicitly declare `identity.github: "-"` for a person with
  no account. The intake hint has no authority for revocation.

## Alternatives considered

**Automatic grants to just the notice repository.** Rejected: ordinary onboarding
or recording a username must not authorize private security information.

**Restore arbitrary per-person repository overrides.** Rejected: this recreates
the original grant path and requires a broader credential.

**Manual invitations entirely outside the portal.** The portal reduces mistakes
by putting the person, account and destination in the same confirmation, with
recorded attribution. Identity ownership still requires verification.

**Delete historical metadata.** Rejected: removing automatic grants does not
require invalidating existing manifests or destroying earlier records.

## Consequences

Deployments that use the optional action need a credential restricted to one
repository. GitHub requires Administration write permission for collaborator
invitations even though the invited person receives only read access. The old
broad onboarding token should be replaced and revoked. An `IAM-ADMIN` or
`PLATFORM-ADMIN` session authorizes the invitation under the existing approval
rules. The console sends it using the organization owner's configured grant
token. A deployment that uses 1Password stores the token there and resolves its
reference during deployment ([ADR 1186](1186-credentials-at-rest-are-references-only.md)).

A remote GitHub write and a local database commit are not atomic. If recording
fails after a write, the portal tells the admin to inspect GitHub and the audit
log before retrying. No background retry claims success or widens the target.

## Assessor view (SCA-R)

This replaces a broad implicit grant with a deliberately selected, least-privilege
recipient grant. The deployment credential is restricted to the single private
distribution repository; the browser chooses neither its target nor its role.
Admin authorization, CSRF, account-id checks, lifecycle-state checks and audit
attribution are covered by regression tests. The [threat model](../security/threat-model.md#front-door-sign-in-and-admin-consoles)
records the grant credential boundary. Live verification is a separate rollout step.

## Trigger conditions for revisit

Revisit for self-service GitHub account linking, inherited-access automation,
additional distribution repositories, or a change to advance-notice eligibility.
Each needs an explicit scope decision; none enables generic grants implicitly.
