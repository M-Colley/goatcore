# ADR 1334 — A change made with agents is committed by the responsible person, opened by an App, and approved by a human code owner

| Field | Value |
|---|---|
| Status | Proposed — built: the USAREUR-AF agent App, not yet used by agents; CodeRabbit on the organization's public repositories, set to comment only. Not built: the agent App for the repositories that hold unpublished security fixes, the CI check on commit authorship, and the required approval check of decision 4, which is written but not yet required |
| Date | 2026-12-12 |
| Repo scope | Multi: every repository of the organization that takes changes written by agents |
| Amends | [ADR 1015](1015-code-review-discipline.md) (the review tiers: a change made with agents has four roles), [ADR 1221](1221-outside-contributions-need-a-known-author-or-a-recorded-security-review.md) (its ruleset requires no approving review; a change made with agents requires one from a human code owner), [ADR 1324](1324-supply-chain-compromise-is-met-in-layers-and-base-images-are-bought-with-an-exit.md) (decision 2: a person reviews every change made with agents, not only the listed paths; on the listed paths the approver is an owner other than the person who directed the work) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1226](1226-every-commit-in-a-pull-request-is-signed-and-verified.md) (every commit in a pull request is signed and verified; a signing key is a person's credential), [ADR 1246](1246-workflows-pin-actions-and-start-read-only-releases-carry-signatures-and-provenance.md) (workflow permissions and release signatures), [`CONTRIBUTING.md`](../../CONTRIBUTING.md#changes-written-by-agents) ("Changes written by agents") |

## TL;DR (for a layperson)

AI agents help goat's maintainers write changes. Every commit names the person who directed the work and answers for it, never an agent or a bot. That person signs the commit with their own key, and the commit may end with the note "(with automated tooling)". A GitHub App, a separate automated account, pushes the commits and opens the pull request. Two automated reviewers then read the change: CodeQL looks for security flaws, and CodeRabbit, an AI review service, reads it the way a colleague would. Finally a member of the platform team approves it, and only that approval lets it merge. Because the App, not a person, opened the pull request, the person who directed the work can also be the owner who approves it. A change to code that guards secrets, publishing or signing needs approval from a platform team member other than that person. Code that holds unpublished security fixes is never shown to an outside review service; an in-house reviewer on the organization's own machines reads it instead.

## Context

GitHub does not let the author of a pull request approve it, and a ruleset that requires approval of the last push does not let the last pusher approve it. When an agent pushes and opens a pull request under a maintainer's account, that maintainer cannot approve their own directed work, and every change needs a second person.

A commit records an author, a committer and a message. These are the project's history and its contributor list. Each names the person accountable for the change. An agent or a bot named there carries no accountability.

GitHub marks a commit Verified when its signature checks against a key registered on a GitHub account and the commit's committer email is a verified address of that account. GitHub signs a commit it creates for a GitHub App only when the request carries no custom author, no custom committer and no custom signature. A commit that an App creates through the API with a person as author is therefore not signed by GitHub, is reported unsigned, and is refused under [ADR 1226](1226-every-commit-in-a-pull-request-is-signed-and-verified.md).

CodeQL code scanning already runs on this repository. An AI review service adds a reader that comments on design and correctness, not only on known flaw patterns. Neither is a person.

Some repositories hold security fixes that are not yet published. Their content must not leave the organization before disclosure.

## Decision

1. **Every commit is authored by the responsible person.** The author and the committer of each commit are the person who directed the work, under their GitHub noreply address. That person gives the `Signed-off-by` line (the DCO). The commit is signed with that person's own signing key, held in their password manager's SSH agent, so GitHub verifies it under [ADR 1226](1226-every-commit-in-a-pull-request-is-signed-and-verified.md). The message may end with the single line `(with automated tooling)`. No AI or bot name appears in the author, the committer, a `Co-authored-by` trailer or the message text. A CI check refuses a pull request whose commits break this rule; Dependabot and GitHub Actions stay allowed.
2. **A GitHub App pushes and opens the pull request.** The App is owned by the organization. Its permissions are contents, pull requests, actions and issues write, and checks, statuses and metadata read. It has no workflows and no administration permission, so an agent never writes `.github/workflows/` ([ADR 1324](1324-supply-chain-compromise-is-met-in-layers-and-base-images-are-bought-with-an-exit.md) decision 3); a person carries a workflow change. Its private key is held in the organization's password manager and is never stored on a host. Agents use short-lived installation tokens minted from that key. Actions write lets agents re-run failed jobs and dispatch the documented build and test workflows. It cannot publish a release alone. A dispatched release workflow builds and signs without publishing. A dispatched image workflow pushes nothing from a branch; from `main` it pushes the image of code already merged, as the merge itself does. A release publishes only from a release tag, and the tag rulesets let only repository administrators and the owners team create, move or delete a tag. The App is the pull request's author and its last pusher, and it is never a commit author, so it never appears among the contributors. A human owner, including the person who directed the work, can therefore approve the pull request.
3. **Four roles act on every change made with agents.**

   | Role | Who | What it does |
   |---|---|---|
   | Author | the responsible person, with the agent; the App pushes and opens the pull request | writes and signs the commits, answers findings |
   | Automated review | CodeQL code scanning | reports security flaws in the change |
   | Automated review | CodeRabbit | reviews the change and comments on it |
   | Approver | a member of the platform team (GitHub team `goat-platform`); the person who directed the work may approve, except on the sensitive paths of decision 4 | approves the pull request |

   Only a platform team member's approval counts as approval of a pull request the App opened. Other owners may review it, but their approval does not count. An automated reviewer comments or requests changes; it never approves. Every CodeQL and CodeRabbit finding is fixed or answered in the pull request before the human reviews it.
4. **The platform team approves, and a second member approves a change to the sensitive paths.** The sensitive paths are those [ADR 1324](1324-supply-chain-compromise-is-met-in-layers-and-base-images-are-bought-with-an-exit.md) decision 2 lists: `CODEOWNERS`; `.github/dependabot.yml`; the upstream intake tool; the pin files that hold third-party image digests; the signing and deploy-verification code; every workflow that reads a secret, publishes, signs, attests or runs in an environment; and the scripts such a workflow runs while it holds a secret or a write scope. `CODEOWNERS` names each of them. On a pull request the App opened, the approval comes from a member of `goat-platform`. When the pull request changes a sensitive path, the approving member is not an author or committer of any of its commits. A required check enforces both: on a pull request the App opened, it passes only when an approval at the pull request's head comes from a `goat-platform` member, read through the API with a token that holds `read:org`, and, when a sensitive path changed, from a member who is not an author or committer of its commits. Built: `CODEOWNERS` and the `main-protection` ruleset's "require review from code owners" require a code owner's approval on the sensitive paths. Designed, not built: the required check. It is written in its own pull request and becomes built when the `main-protection` ruleset requires it.
5. **CodeRabbit runs on public repositories only.** A repository that holds unpublished security fixes uses an in-house automated review instead. It runs on the organization's own hosts. It also checks that the change still applies cleanly together with every pending fix. The content of such a repository never goes to a third-party service before disclosure.
6. **Release builds that publish keep their gates.** In this repository a release publishes only from a release tag, which only repository administrators and the owners team can create. In repositories that publish security releases, publishing also needs approval from a second member of the owners team who did not start the build.

## Alternatives considered

- **The App creates the commits through the API with the person as author.** GitHub does not sign such a commit, so it is unsigned and refused under ADR 1226. The person would have to compute a detached signature over the exact commit object and pass it to the API; that is the same key and the same approval as signing locally, with more steps.
- **The App authors the commits.** GitHub signs and verifies them, but the App then appears among the contributors and names no person accountable for each commit.
- **Agents push and open pull requests under the maintainer's account.** The maintainer cannot approve the pull request, so every change needs a second person, and the push credential is a person's long-lived one.
- **A machine-user account pushes and opens pull requests.** It presents on GitHub as a second person and needs a long-lived password or token. An App is plainly automated, has scoped permissions, and issues tokens that expire within the hour.
- **Any owner's approval counts.** The platform team is the group that answers for changes made with agents; an approval from outside it does not carry that responsibility.
- **A different owner approves every change.** Every change would wait for a second person, while the changes that can do harm without being noticed are those that reach a secret, publishing or signing. The second owner is required there.
- **An automated reviewer's approval counts as the approval.** It raises an approval count without a person accountable for the merge.
- **CodeRabbit on every repository.** An outside reviewer reading code that holds an unpublished fix is a disclosure.

## Consequences

**Positive.** The history and the contributor list name only people, and each commit names the person who answers for it. Each commit is verified against that person's key. Every change is read by two automated reviewers and merges only on a platform team member's approval. The person who directed the work can approve it, because the App opened the pull request; a change to the sensitive paths needs a second platform team member. A leaked installation token expires within the hour, cannot sign a commit as a person, and cannot change repository settings or workflows.

**Negative.** Human signing has a cost. Every commit an agent prepares needs the responsible person's signing key. With 1Password's SSH agent, that means one approval prompt for each signing session. Two things keep it workable: the person sets 1Password to approve the key for the session, so one prompt covers every signature until the session ends, and agents batch their commits, so a change is signed in one session rather than one prompt per commit. Every change waits for a platform team member, and a change to the sensitive paths waits for a member other than the person who directed it. Until the required check is required, both rules rest on the platform team, not on GitHub. The check needs a token that can read team membership, held as a repository secret. Authors must work through the automated findings before asking for review. A workflow change an agent prepares waits for a person to push it. The App's private key can mint write tokens for every repository it is installed on; it lives only in the password manager. The in-house reviewer for repositories holding unpublished fixes is a service the organization builds and runs.

## Assessor view (SCA-R)

Every commit carries named personal accountability: its author, committer, DCO sign-off and verified signature all identify the person responsible for the change (NIST SP 800-53 AU-10). Every change is read by two independent automated reviews, CodeQL and CodeRabbit (SA-11), and merges only on the approval of a member of the platform team (CM-3, CM-5). The person who directed a change may be that approver, so separation of duties is not claimed for every change. It is claimed on the sensitive paths only: there a platform team member other than the person who directed the work approves (AC-5). Code-owner review enforces an owner's approval on those paths today; the required check that enforces the platform team and the second member is designed. Pushing and opening the pull request is done by a distinct, non-person identity with least privilege and no administration or workflows permission (AC-6), whose key is held in the organization's password manager and whose tokens expire within the hour (SC-12). Keeping unpublished fixes away from third-party services limits who sees a vulnerability before its fix is published. The residual risks are a compromised App key, a person approving their own ordinary change after a weak reading, and a self-approval on a sensitive path before the required check is built; the compensating controls are the key's custody, token expiry, the automated reviews, the code-owner requirement, and the platform team's review.

## Trigger conditions for revisit

- GitHub signs and verifies an App-created commit that names a person as author.
- GitHub lets a pull request's author approve it, or changes who counts as its last pusher.
- CodeRabbit changes how it handles or retains repository content.
- An automated reviewer's approval becomes acceptable to the platform team as a merge approval.
- The platform team has too few members to approve changes made with agents at the rate agents open them.
