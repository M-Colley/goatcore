# GitHub access for advance security notices

**Status:** built locally. Deployment verification is separate.

[Decision record](../adr/1291-security-notice-repository-access-requires-an-explicit-admin-action.md) · [Issue 1680](https://github.com/USAREUR-AF/goatcore/issues/1680)

## Implementation plan

1. Retire the generic repository policy, automatic provisioning grants,
   self-service and machine grant routes, and `goat access repo`.
   Keep the public worked examples available through their source links.
2. Show the configured repository in **Private Repo Access** under **Access &
   authorities** on Awaiting Admin. **Add** opens the read invitation form
   for that repository and prefills the optional username from intake.
   The admin can correct or clear the saved username before approval.
   **Preview GitHub account** shows the profile and selects the invitation
   when the lookup succeeds. **Cancel** clears the selection. **Approve &
   provision with read invitation** saves the invitation with the approval.
   For an **Onboarded** or **Enrolled** record, the **Private Repository Access**
   section names the configured GitHub organization. Click the repository name
   to expand the controls on that record. The field prefills from the saved
   intake username or the historical GitHub login on an older record.
   Preview and **Grant read access**
   update the section in place. The section displays the last recorded result.
   It does not poll GitHub for invitation acceptance.
3. Bind the preview to the admin, person, saved username, account and repository for ten
   minutes. The console sends the approved invitation after a successful
   runner result. It locks and rechecks the proposal stage and GitHub account
   ID, then sends a `pull` grant for the configured private repository. It
   records the actor and outcome. GitHub invitation acceptance is separate.
Routine onboarding and preview perform no GitHub write. Both invitation paths
record the verified account and repository before contacting GitHub. The
invitation worker sends approved invitations after provisioning succeeds. A
failed mint holds the decision for a successful retry. Restoring an archived
record cancels queued delivery and preserves the account binding for cleanup.
A console admin with `IAM-ADMIN` or `PLATFORM-ADMIN` access can approve the
invitation within the existing onboarding approval rules or issue it from an
onboarded record. In a multi-site deployment the hub serves invitations for
records it owns. A spoke-owned record explains that restriction before
preview. Ordinary approval stays available at the owner site.

A GitHub failure leaves onboarding successful and shows
the result on the record for manual review and retry. The repository can change
only through deployment configuration. A queued approval for a different
repository fails for review. Before contacting GitHub, the worker consumes the
queued approval and records an unverified outcome. The outcome stays
unverified if GitHub's response or the final database write is uncertain. An admin must check GitHub for access or an
invitation and run a new preview and approval before attempting another grant.

## Workstation offboarding

**Status:** built. The console records the departure and starts the goatnet
cut. An administrator runs `offboard.sh --finish` under their own `gh` login
for GitHub cleanup in the organizations declared in the deployment overlay or
operator environment. In a multi-site deployment point the operator context at
the hub. The hub must have received the departure before it can prepare
GitHub cleanup. Preparation waits for invitation delivery to release the
proposal lock, closes the queue and returns the recorded repository and
numeric account bindings, including older bindings. Preparation and the finish
report carry the access cut's ceiling: a per-person operator key may do
neither for a person at the platform tier, by the proposal or by their
identity; a service key may. A per-person key is refused while the console
cannot read the record.
The workstation removes matching invitations and direct grants and reads back
every bound account.
Include each recorded repository's organization in the sweep configuration.
The workstation also sweeps the manifest account's organization and outside
collaborator access. The departure closes after the runner cut and a successful
finish report. **Verify → Planes** shows the GitHub readback reported by the
workstation, or unknown when the console has no evidence.

Before running the finish, verify the person's GitHub account and record the
current login as `identity.github` in the operator manifests. When a notice
invitation was approved, use the account ID recorded in the approval or grant
audit to verify the association. For a person without a GitHub account, set
`identity.github: "-"` on every selected manifest. The finish still checks for
pending organization invitations for their login email. The console's grant
credential is used only for the explicit notice-repository action.

See [the offboarding driver](offboarding-one-driver.md) for the account binding,
audit record, SSH-key sweep and finish behavior.

## Compatibility

The hub or single-site console stores intent, outcomes and the finish receipt
in its local `onboard_security_advance` table. Invitation delivery leaves the
replicated proposal row alone, so it cannot overwrite a spoke's departure
when replication resumes. Keep the table in the hub database backup. A
console image rollback can still read the proposal rows. A forward deployment
resumes pending approvals from the same hub database. Existing `repo_grants`
and `repo_overrides` stay private and are preserved. Manifests keep accepting optional `identity.github` for
workstation offboarding. New intake usernames are stored in
`identity.github_username_hint` and only prefill the optional notice account preview.

## Deployment

- Configure `id_admin_console_security_advance_repo` and
  `id_admin_console_security_advance_token` in the deployment overlay. The
  hub or single-site console reads `SECURITY_ADVANCE_REPO` and
  `GITHUB_SECURITY_ADVANCE_TOKEN`. Both values empty disables the action.
  The token needs repository Administration write on the one repository
  selected in GitHub. The invited person receives read access.
  See [GitHub's collaborator API](https://docs.github.com/en/rest/collaborators/collaborators#add-a-repository-collaborator).
  When using 1Password, resolve the token reference during deployment using the
  [credential handling process](../adr/1186-credentials-at-rest-are-references-only.md).
- Deploy the console image and role. Update the CLI and the checkout used by
  offboarding operators. Verify ordinary onboarding and an explicit grant on
  the enabled deployment. Use approved test accounts to verify that the
  workstation finish removes an accepted grant and cancels a pending invitation.
  Check the notice repository in GitHub and the finish outcome in Departures.
- Revoke the token previously supplied as `GITHUB_ONBOARD_TOKEN` after
  verifying the replacement. Remove that secret and the old repo-access policy
  from deployment configuration.

## Verification

The console tests use PostgreSQL and a mock GitHub transport. Covered paths
include zero GitHub calls on ordinary onboarding, explicit approval, account
confirmation, interrupted result recording, preserved history, and refusal to
deliver a queued invitation after departure. The partition scenario exercises
one hub invitation, a departure recorded at the spoke, and GitHub cleanup
preparation after convergence. It runs in cut-and-heal and replication-delay
modes. The workstation driver suite exercises finish
reporting, accepted access, pending invitations and the explicit no-account
declaration. Live rollout verification is separate.
