# ADR 1308 — The release path reaches its forge through one interface, and GitHub is its first value

| Field | Value |
|---|---|
| Status | Proposed — designed, not built. The interface and its `github` value change no behaviour; which forge is the second value is not decided |
| Date | 2026-12-08 |
| Deciders | maintainer |
| Repo scope | goat core (goatbuilder `release`, `fastlane` and `doctor`) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1173](1173-release-candidate-tags-trigger-affected-flow-validation.md) (release-candidate tags), [ADR 1127](1127-fastlane-urgent-fleet-wide-delivery.md) (fastlane), [ADR 1198](1198-goatbuilder-config-driven-deploy-release-cli.md) (goatbuilder), [ADR 1204](1204-declared-secrets-posture-and-zero-saas-quickstart.md) (pluggable dependencies), [ADR 1226](1226-every-commit-in-a-pull-request-is-signed-and-verified.md) (verified commits), [ADR 1307](1307-any-cloud-provider-may-serve-any-service-adopted-one-at-a-time-after-goatbuilder-1-0.md) (one provider at a time), [`pluggable-dependencies.md`](../design/pluggable-dependencies.md) rows 19 and 20, the "Forge adapter" row of [`goatbuilder-v1-gate.md`](../design/goatbuilder-v1-gate.md) §D |

## TL;DR (for a layperson)

When goatbuilder releases a component, it opens a pull request for the new version, waits for the
automated checks, stops if one fails, merges it and checks that the person releasing is allowed to. Today every one
of those steps talks to GitHub directly, from many places in the code. This record puts them behind
one small interface with a fixed list of operations, and makes GitHub the first and only
implementation of it. Nothing changes for anyone using goat today. A team on another code-hosting
service (a "forge") can later be given its own implementation without touching the release logic.

## Context

The release path lands every version change as a pull request: the pull request is the record of the
change, and the checks on it are the gate before it merges (`pluggable-dependencies.md` row 19). It
also admits a release candidate only from a repository admin, a rule `.github/workflows/rc-validate.yml`
enforces on the forge's side when the tag is pushed (row 20). Both rows name a forge adapter as
designed, not built, and the gate doc places it after 1.0: "the release path works on one forge; the
adapter adds a value and breaks nothing".

GitHub is reached through the `gh` command at each place that needs it, on `main` at `f314e087`:

| Operation | Where it runs today |
|---|---|
| Find or open a pull request, wait on its checks, merge it | `ops/scripts/pr-land.sh` (`gh pr list`, `gh pr create`, `gh pr checks --watch`, `gh pr merge --squash --delete-branch`, with `--admin` as the fallback), called by `release.rs` (`land_cmd`) and `fastlane.rs` |
| Wait on a named workflow's run for a tag | `release.rs`, after the candidate tag is pushed: `gh run list --workflow`, `gh run watch`, `gh run view` for `rc-validate.yml` and the component's `image_workflow` |
| The caller and the caller's role | `release.rs` preflight: `gh api user`, then `gh api repos/<slug>/collaborators/<login>/permission` (GB-011 unless `admin`) |
| The nomination workflow is present | `release.rs` preflight: `gh api repos/<slug>/actions/workflows/rc-validate.yml` (GB-077) |
| A tag's image digest | `fastlane.rs`: `gh api --paginate /orgs/<org>/packages/container/<image>/versions` (`release` resolves digests with `crane` instead, row 11) |
| The tool is installed | `doctor.rs`: the `tool:gh` row; `fastlane.rs`: `gh --version` before it reads a digest |

The shell drivers `ops/scripts/rc.sh` and `ops/scripts/fastlane.sh` make the same calls; goatbuilder
replaces them one verb at a time (`goatbuilder.md`).

## Decision

### 1. One interface, six operations

goatbuilder reaches its forge only through a trait, `forge::Forge`, in `crates/goatbuilder/src/forge.rs`.
Its operations are the ones the release path uses, and no others:

| Operation | Returns |
|---|---|
| `caller()` | the login of the person the forge's credential belongs to |
| `role(repo, login)` | that login's role on the repository, as the forge names it; the release path admits only `admin` (GB-011) |
| `has_workflow(repo, name)` | whether the repository runs the named workflow |
| `land(worktree, branch, title, body, paths)` | the command that commits, pushes, finds or opens the pull request, waits on its checks, merges it and prints the merge commit; a failed check stops it and names the check. The verb starts the command through its own runner, so a dry run prints it whole |
| `wait_run(repo, workflow, tag)` | the conclusion of the named workflow's run for a tag, once it finishes; no run within the wait is an error (GB-012, as today) |
| `package_digest(namespace, image, tag)` | the digest the forge's registry holds for the tag, or that the tag is absent |

A verb that needs the forge takes it from `forge::select`, as a converging verb takes its converger from
`converger::select`. Tests drive the verbs through a recording forge.

### 2. `github` is the first value and the default

The value is chosen by `repo.forge` in `goatbuilder.yaml`. `github` is its only value, and a
configuration that declares no `repo.forge` gets `github`, so every existing checkout runs as it does
today (ADR 1307 decision 3). Any other value is refused before anything is changed, with a new code in
`ops/errors/catalog.yaml` that names the values goatbuilder knows.

The `github` value makes the calls listed above, with the same arguments, messages and codes. Its
`land` runs `ops/scripts/pr-land.sh` unchanged. `doctor`'s `tool:gh` row becomes the forge's tool row,
which for `github` checks `gh` in the same words, and `fastlane`'s check that the tool starts before it
reads a digest checks the forge's tool, which for `github` is `gh --version` with the same message.

### 3. What every forge value must meet

A forge value carries these properties with it, as ADR 1307 decision 2 requires of a provider:

- **The pull request is the record, and a failed check stops the merge.** Every version change lands as
  a pull request. The value waits on the pull request's checks, and a check that failed stops it before
  the merge. As built for `github`, `pr-land.sh` stops on a failed check only: a check still pending when
  the wait ends, or a required check that never reported, does not stop it.
- **A merge past branch protection uses the caller's own rights.** When the forge refuses the plain
  merge (a required review, a branch behind its base, a required check not yet passed), the `github`
  value merges again with the caller's administrator rights (`gh pr merge --admin` in `pr-land.sh`). A
  caller without those rights cannot make that merge, and the land stops. Removing this fallback, and
  stopping on any check that has not passed, is proposed in
  [goatcore #2879](https://github.com/USAREUR-AF/goatcore/issues/2879).
- **The nomination rule holds on the forge's side.** A release-candidate tag is refused, and deleted,
  unless its pusher is a repository admin and its commit is on `main`, as `rc-validate.yml` enforces on
  GitHub. A forge that cannot run that check when the tag is pushed cannot be a value.
- **The tag builds the image.** Pushing `<component>/v<semver>-rc.<n>` starts the component's image build
  on the forge, as the `image_workflow` each component declares does on GitHub.
- **Commits are verified.** Every commit of a pull request is signed and verified before merge (ADR 1226).

### 4. A second value is added under ADR 1307's rules

Which forge is the second value is not decided. When it is chosen, it is added as one value in its own
pull request, with tests of its path at the CI tier, a test that the `github` path is unchanged, its
row in `pluggable-dependencies.md`, its credential named by `goatbuilder doctor`, and the forge-side
nomination check and image build of decision 3. A second value is the gate doc's "Forge adapter: Later",
outside the 1.0 gate.

### 5. What is not in scope

- `rc.sh` and `fastlane.sh` keep calling `gh` until goatbuilder replaces them.
- The tooling for this repository's own development (`closeout-check.sh`, `worktree-reap.sh`,
  `check-ci-actually-ran.sh`, `ci-run-volume.sh`) is not on any goatnet's release path and stays as it is.
- Registry login (`ansible-preflight.sh`, `gh auth token`) and digest resolution with `crane` belong to
  the registry (row 13), not the forge.
- `doctor`'s secrets row prints a `gh api repos/<owner>/goat-credentials/contents/refs/goat.refs` step
  for the person to run (`doctor.rs`, the 1Password references). It fetches secret references, not a
  release step, and goatbuilder does not run it; it belongs to the secrets store (ADR 1204).

## Alternatives considered

| Alternative | Why not |
|---|---|
| Add each new forge's commands at every call site | `release.rs` alone makes eight `gh` calls in three places, besides `pr-land.sh`; a second forge would add a branch at each, and a third another |
| Land changes with git alone, no forge | The pull request is the record and its checks are the gate (row 19); a push to `main` has neither |
| A general multi-forge library | It covers far more than the six operations goat uses, and adds a dependency whose behaviour the release path would then have to track |
| Port `rc.sh` and `fastlane.sh` to the interface too | Both are being replaced by goatbuilder; porting them doubles the work for drivers that are leaving |
| Wait until the second forge is chosen, then design for it | The interface is the same whatever the second value is, and putting the existing calls behind it can be checked now by the tests that already cover the release path |

## Consequences

**Positive.** The release logic names no forge; a second forge is one new value and its tests. The
release path's forge calls can be tested without a `gh` stub on `PATH`.

**Negative.** A forge whose model differs from GitHub's (no tag-triggered workflow, roles named
differently) needs a mapping in its value, and decision 3 can rule a forge out. The interface is one
more layer in `release.rs` and `fastlane.rs`. `rc.sh` and `fastlane.sh` stay GitHub-only until they are
retired.

## Assessor view (SCA-R)

The decision keeps change control the same on every forge. A change reaches `main` only by a pull
request, and a failed check stops its merge (CM-3, CM-5, SA-10). As built, when the forge refuses
the plain merge, the `github` value merges with the caller's own administrator rights, past the other
branch-protection requirements, including a required check still pending; removing that is proposed in
goatcore #2879.
A release candidate is admitted only from a repository admin, checked by the forge when the tag is pushed (AC-6, CM-5). Every commit is attributable
through a verified signature (AU-10, ADR 1226). These are stated as properties a forge value must meet,
so adding a forge cannot drop one silently. The residual risk is a forge whose own enforcement is weaker
than its configuration claims; the compensating control is that goatbuilder also checks the caller's
role and looks for a failed check itself before it tags or merges.

## Trigger conditions for revisit

- The second forge is chosen and cannot express one of the six operations, or cannot enforce a property
  of decision 3.
- The release path needs a forge operation not in the list.
- goatbuilder retires `rc.sh` and `fastlane.sh`, removing the last direct `gh` calls on the release path.
- ADR 1226 or `rc-validate.yml`'s nomination rule changes.
- [goatcore #2879](https://github.com/USAREUR-AF/goatcore/issues/2879) is decided: `pr-land.sh` stops merging
  with administrator rights, or stops on any check that has not passed. Decision 3 then states the
  stricter rule.
