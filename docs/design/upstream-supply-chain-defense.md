# Upstream and supply-chain defense: the controls and their status

| Field | Value |
|---|---|
| Status | **Built:** digest pins with a shrink-only check, actions pinned by commit, read-only workflow defaults, the 7-day Dependabot cooldown, NetBird management built from a pinned commit plus patches, base images by role, signed SBOMs and provenance for the images `_image-build.yml` and seven other image workflows publish from `main` or a tag (nothing checks them before use yet), reproducible `goat` and `goatbuilder` Linux builds, `_image-build.yml` publishing only from `main` and tags, `CODEOWNERS` with its check and the ruleset's code-owner review, the 7-day minimum age, the source-ref check, the advisory fast path and the signed bump report in `upstream.py bump`, `--locked` cargo and read-only verified Go builds in CI, the runbook for an upstream reported compromised, the workflow lock file for the first group of workflows. **Designed, not built:** the rest of section 2, each row saying which part |
| Decision | [ADR 1324](../adr/1324-supply-chain-compromise-is-met-in-layers-and-base-images-are-bought-with-an-exit.md) |
| Related | [`upstream-upgrade-process.md`](upstream-upgrade-process.md) (ADR 1262) · [`base-images.md`](base-images.md) (ADR 1220) · [`sbom-and-provenance.md`](sbom-and-provenance.md) (ADR 1318) · [`ci-discipline.md`](ci-discipline.md) (ADR 1246) · [`openssf-scorecard.md`](openssf-scorecard.md) |

## 1. What this is

goat defends against two kinds of supply-chain compromise. In the first, an upstream project goat uses
ships a malicious release. In the second, someone holding a stolen credential of a goat account with write
access pushes a workflow to a branch, and goat's own CI hands over its secrets and publishes under goat's
name. The controls are layered so that each assumes the one before it can fail: goat's own accounts and
CI, what enters the tree, what runs on a host, containment, and response.

Ordinary pull requests are reviewed and merged as before. Gates apply to secrets, releases, deploys and
the paths of section 3, and every approval gate has at least two people able to approve.

## 2. Controls and status

Numbers follow ADR 1324's decision list, which is the build order.

| # | Control | Where | Status |
|---|---|---|---|
| 1 | CI secrets and publish permissions behind environments restricted to `main` and tags; `_image-build.yml` pushes only from `main` and tags | GitHub settings; `.github/workflows/` | built: `_image-build.yml` pushes only from `main` and release tags (#3251). Designed, not built: the environments; the 7 workflows that build their own image still push from a branch dispatch |
| 2 | One approving review on the paths of section 3 (CODEOWNERS, `check-sensitive-workflows-owned.py`, the ruleset); every required check pinned to the GitHub Actions app | `CODEOWNERS`; ruleset on `main` | built: `CODEOWNERS`, `check-sensitive-workflows-owned.py` and its workflow (#3253); the `main-protection` ruleset (26675757) requires review from code owners, and its six required checks, `sensitive-workflows-owned` among them, are pinned to the GitHub Actions app |
| 3 | Least role per account, fine-grained expiring tokens, agent tokens without workflow or admin scope; organisation requires SHA pinning and a listed set of actions | GitHub organisation settings | designed, not built |
| 4 | Workflow lock files, one workflow group at a time | `.github/workflows/actions.lock`; `workflow-lint.yml` | built for group 1 of section 2.1. Designed, not built: groups 2 and 3; the organisation's "Require lockfile" policy over the onboarded workflows |
| 5 | Agents: no untrusted text in a session holding a write token or secret; sandbox with egress allowlist; a person's line for every new dependency name | agent configuration; PR template | designed, not built |
| 6 | 7-day minimum age for an upstream candidate; `source_ref` must be reachable from an upstream tag | `ops/upstream/upstream.py` | built: `bump` refuses a release under 7 days old and a `source_ref` outside the release, and writes the `adoption` record that `check` enforces in CI (#3249) |
| 7 | Fast path is a backport onto the soaked version; early adoption needs a recorded advisory override | `ops/upstream/deps/*.yaml`; ladder hotfix record | built: `bump --fast-path <advisory id>` records the advisory in the `adoption` record, and `check` refuses a release under 7 days old without one (#3249). The backport is the procedure of `upstream-upgrade-process.md` §3.1 |
| 8 | Locked builds: `cargo --locked`, `GOFLAGS=-mod=readonly` with `go mod verify`, npm install scripts off | `.github/workflows/`, Dockerfiles | built: `--locked` on every cargo command under `.github/`; `GOFLAGS=-mod=readonly` and `go mod verify` in `ci.yml`'s `go` job (#3252). Designed, not built: npm install scripts off, a check that refuses a cargo line without `--locked`, the Dockerfiles |
| 9 | Bump report signed by a person; NetBird and Ory candidate suites | `upstream.py bump`; `ops/upstream/candidate/` | built: `bump --src` writes `ops/upstream/reports/<name>-<version>.md` from an upstream checkout (commit range, moved `go.mod`, `go.sum` and `Cargo.lock` entries, changed build scripts and workflows, authors new to the project, every commit); a person signs it with `upstream.py sign-report`; `check` refuses a bump whose report is missing, edited or unsigned, and `upstream-pins.yml` verifies each signature against the repository variable `UPSTREAM_REPORT_SIGNERS`. built: the candidate rows `ops/upstream/candidate/netbird/migrate-and-peer.sh` (management migrates forward on a copy; old and new clients connect, relay forced and any path) and `ops/upstream/candidate/ory/migrate-and-sign-in.sh` (Kratos and Hydra migrate forward; sign-in end to end), beside the Zenoh row under ADR 1262. Designed, not built: the two-site Spock drills, goat-relay and goat signal-server against new clients, the other rows of [`upstream-upgrade-process.md` §4](upstream-upgrade-process.md#4-candidate-suites) |
| 10 | Every deployed image pinned by digest | `ops/ci/check-image-refs-pinned.py`, `ops/ci/floating-image-pins.allow` | built, except the role defaults still listed in the allow list |
| 11 | NetBird client from a pinned upstream tag plus an in-tree patch queue; the three server patches offered upstream | `ops/netbird/` | designed, not built. The two patches in `ops/netbird/client-patches/` are in the tree and applied by no build yet |
| 12 | Deploy refuses a goat image whose provenance was not signed by `_image-build.yml` at `refs/heads/main` or a release tag | goatbuilder `deploy` | designed, not built |
| 13 | Deploy only from the deployment's own registry, keeping the two previous digests | each deployment's overlay | designed, not built |
| 14 | Bought base images under mirror-and-FIPS terms; `cosign verify` of every role digest; a second-source build on an alternative role set; the functional-equivalence gate of section 4 | `ops/base-images/`; a scheduled workflow | built: roles and the overlay swap (ADR 1220). Designed, not built: signature check, second source |
| 15 | Egress allowlists on build and release jobs; default-deny outbound for management-plane containers; soak compares outbound connections | CI; Ansible roles | designed, not built |
| 16 | SBOM inventory query by digest from fleet pins and the deploy ledger | tooling | designed, not built (the SBOMs are built under ADR 1318) |
| 17 | Trivy blocks on a fixable critical in a deployed digest; Scorecard and maintainer-change notices | `.github/workflows/` | designed, not built (Trivy runs as advisory) |
| 18 | Runbook for an upstream reported compromised, drilled once on the dev rung: freeze, scope, contain before rotating, rotate in order, pin back, hunt, decide and record (ADR 1324 decision 18) | `docs/operations/` | built: [`upstream-compromise-runbook.md`](../operations/upstream-compromise-runbook.md). Designed, not built: the drill on the dev rung |
| 19 | Independently rebuilt artifacts | ADR 1316 | built for `goat` and `goatbuilder` on Linux |

### 2.1 Workflow lock file groups

`.github/workflows/actions.lock` is written by GitHub's `gh actions-lock` extension. For each onboarded
workflow it records every action that workflow uses, direct or transitive, with the commit, the tag that
commit came from, and the numeric ids of the action's repository and owner. GitHub's runner refuses a
locked commit that is not reachable from that tag in that repository, which a commit pin alone does not
refuse: a commit that exists only in a fork.

Workflows keep their `uses:` lines pinned by commit, as zizmor and `ops/ci/check-action-pins-reachable.py`
require, so the lock is written with `gh actions-lock --no-narrow <workflow>` and its entries are keyed by
commit. The `actions-lock` job of `workflow-lint.yml` runs `gh actions-lock --verify` (version and SHA-256
pinned in the job) on every workflow the lock lists, and fails when one uses an action the lock does not
record or an entry no longer verifies upstream. A change to a listed workflow's actions therefore
carries its lock entry; Dependabot regenerates the entry in its own pull request. The lock file is in
`CODEOWNERS`.

| Group | Workflows | Status |
|---|---|---|
| 1 | The workflows `CODEOWNERS` names that call no local action and no reusable workflow: `upstream-pins`, `_reproduce-binary`, `agent-references`, `ansible-collections`, `commit-identity`, `contributor-trust`, `dco`, `docs-translation-gate`, `leak-gate-push`, `leak-gate`, `rc-validate`, `scorecard`, `stable-guard`, `stable` | built |
| 2 | The other workflows `CODEOWNERS` names, `_image-build.yml` and `_release-binary.yml` among them. `gh actions-lock` refuses a workflow with a local `./` action; those references move to the `$/` form (`--migrate-local-actions`) with this group | designed, not built |
| 3 | Every other workflow | designed, not built |

The organisation's "Require lockfile" policy, targeted at the onboarded workflows, blocks a run of one
that is no longer in the lock. It is a setting of the organisation (control 3) and follows each group.

## 3. Paths a person reviews

A person reviews only a change that can reach a secret, publishing or signing. A change to one of these
paths needs one approving review from a member of `goat-owners` (four members) who is not its author:

- `CODEOWNERS` and `.github/dependabot.yml`
- `ops/upstream/`, the upstream intake tool, and `.github/workflows/upstream-pins.yml`, which checks it
- `ops/pins/fleet-pins.yaml` and `ops/pins/lite-pins.yaml`, which hold the third-party image digests
- the signing and deploy-verification code: `crates/goatbuilder/src/update/`,
  `crates/goatbuilder/src/provenance_claim.rs`, `.github/actions/attest-image/`
- every workflow that runs a job in an environment, reads a secret other than `GITHUB_TOKEN`, asks for
  `packages: write`, `id-token: write`, `contents: write` or `attestations: write`, runs on
  `pull_request_target` or `workflow_run`, creates or edits a release, attests, or signs; each is named in
  `CODEOWNERS`, and `ops/ci/check-sensitive-workflows-owned.py` fails when one is not
- the code a job of such a workflow runs while it holds a secret or a write scope: all of
  `.github/actions/`, the scripts of the `pull_request_target` checks, and each script such a job calls;
  the same check fails when one is not owned

Every other change under `.github/`, and agent configuration (`.claude/`, `AGENTS.md`, `CLAUDE.md`), is
reviewed by the automated reviewer, zizmor and actionlint. The list, the check and the ruleset settings are
described in [`ci-discipline.md`](ci-discipline.md).

### Measured approval load

Over the 30 days to 10 December 2026 (`git log --since=2026-11-10 -- <paths>` on `main`, 2,376 commits):

| List | Commits that touched it | Approvals a day |
|---|---|---|
| This section's list, with whole pin files owned | 191 | about 6.4 |
| The first, wider list: all of `.github/`, agent configuration, every lock file and Dockerfile | 631 | about 21 |

## 4. Sibling artifacts: the functional-equivalence gate

When the public tree and an overlay build the same image on different bases, they share one Dockerfile
and one source commit; only the base layer differs. CI compares that difference directly: an SBOM diff of
package names and versions between the two builds, and the component's candidate suite run on the overlay
build. Those two checks are the functional-equivalence gate (ADR 1324); it claims nothing beyond them.

## 5. What provenance proves

A verified attestation proves which workflow built an artifact, from which commit. For goat's own images
that is the control that matters (item 12): an image built anywhere but `main` or a release tag is
refused. For a third-party artifact it proves origin only: it stops a registry or tag swap, and it passes
a malicious release built by the project's own legitimate workflow.
