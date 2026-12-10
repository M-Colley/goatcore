# ADR 1286 — An administrator's credential change is refused by every caller at a site that does not own the identity

| Field | Value |
|---|---|
| Status | Accepted — built: the store's recovery-code and recovery-token triggers in `ops/postgres/spock/hub-authority/kratos.sql`; the id console's owner gate; `operator-onboard.yml`'s and `goat admin`'s owner checks; `ops/ci/check-kratos-admin-callers.py` |
| Date | 2026-12-03 |
| Repo scope | goat core |
| Amends | [ADR 1205](1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md) D6 (where a credential change by an administrator is refused) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1205](1205-the-highest-echelon-site-overrides-and-can-sever-every-other-site.md) D5, D6; [ADR 1285](1285-a-sites-name-for-the-hub-is-kept-in-a-table-only-the-installer-writes.md); [`island-mode-write-inventory.md`](../design/island-mode-write-inventory.md) §11 |

## TL;DR (for a layperson)

Each person's account belongs to one site of a goatnet. Only that site's
administrators may hand the person a way back into their account or change
how they sign in. Every tool an administrator uses for this checks which site
owns the account first and refuses at any other site, and the identity
database itself refuses a recovery code or link made at the wrong site. The
person can still change their own password at any site.

## Context

ADR 1205 D6 makes an edit of a person's credentials an owner-site act,
refused elsewhere naming the owner. Kratos v1.3.1 saves an administrator's
credential change and the person's own password change through the same
call, which writes the same rows; a login that rehashes a password and a used
lookup secret rewrite the same rows too. The database cannot tell an
administrator's credential change from the person's own, and the person's own
change stays allowed at every site.

What the database can tell apart: Kratos records a recovery code or token as
issued by an administrator (`code_type` and `token_type` 1) or by the person
(2), and a credential type removed from an identity.

## Decision

- **The store refuses what it can tell apart.** At a site that does not own
  the identity, an administrator's recovery code or recovery token is
  refused, naming the owner, and so is removing a credential type (ADR 1205
  D6, as before). The person's own recovery and password change are allowed.
- **Every caller of the Kratos admin API refuses an administrator's
  credential change at a non-owner.** Those changes are a credential `PUT`,
  an OIDC unlink, a second-factor reset, a recovery link or code for an
  identity that already exists, and a create followed by a link. Each caller
  reads the owner from the identity's `metadata_admin.owner_site` (none
  recorded = the hub):
  - the id console's `adminTargetGate` refuses `mint_recovery_link` and
    `reset_2fa` with 409 `not_owner`, and its welcome package mints no link
    for an identity another site owns;
  - `operator-onboard.yml` stops before the recovery-link mint at a
    non-owner (`kratos_owner_refusal`);
  - `goat admin` onboard mints no recovery link for an identity that already
    exists and records an owner site, at every site, the owner included, and
    names the owner: it does not know which site it is talking to. The
    operator mints the link from the owner site's id console. A single-site
    goatnet records no owner site and is unchanged;
  - a create followed by a link is at the owner, because the store stamps
    the creating site (D5).
- **No caller is missed.** `ops/ci/check-kratos-admin-callers.py` lists every
  file that calls the Kratos admin API's identity, credential or recovery
  endpoints and fails on one without an entry in
  `ops/ci/kratos-admin-callers.yaml` naming how it keeps to the owner.
- The Kratos admin API is reached only on the node's loopback.

## Alternatives considered

- **Refuse a credential rewrite in the store unless a settings flow is
  open.** A flow open for the person would let an administrator's change
  through in the same window.
- **Refuse every credential rewrite at a non-owner.** It also refuses the
  person's own password change there, which D6 keeps at every site.

## Consequences

**Positive.** An administrator at a non-owner site cannot hand out a way
into another site's account through any tool in this repository, and a new
tool that calls the admin API fails CI until it says how it keeps to the
owner.

**Negative.** A caller outside this repository with the admin API's address
on the node is held only by the store's checks. A site with a hub named must
give `operator-onboard.yml` each site's own name (`site` in its
`goatnet_ory_site_kratos_admin_host_map` entry).

## Assessor view (SCA-R)

Access enforcement (AC-3) and separation of duties (AC-5): recovery and
credential changes for a person are made only by the owning site's
administrators. Configuration change control (CM-3): a new caller of the
admin API is held at review by a CI check. No waiver depends on this.

## Trigger conditions for revisit

- Kratos records who made a credential change, so the store can tell an
  administrator's from the person's own.
- The Kratos admin API is reachable from beyond the node.
