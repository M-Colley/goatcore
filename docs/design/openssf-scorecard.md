# OpenSSF Scorecard: the result per check, the plan to 9, and what each check asks of a change

| Field | Value |
|---|---|
| Status | **Built: the practices in the rows marked built below, and a Scorecard run in CI (`.github/workflows/scorecard.yml`, weekly and on a push to `main` that changes a workflow) that publishes the score and the README badge. Measured: the result of 10 December 2026. Designed, not built: the reviewer App and the required-approval ruleset (sections below). Not built: the rows marked so.** |
| Anchor ADR | [ADR 1246](../adr/1246-workflows-pin-actions-and-start-read-only-releases-carry-signatures-and-provenance.md) |
| Related | [ci-discipline.md](ci-discipline.md) (the rules for writing a workflow) · [ADR 1334](../adr/1334-a-change-made-with-agents-is-committed-by-the-responsible-person-opened-by-an-app-and-approved-by-a-human-code-owner.md) (an automated review is not an approval; a human code owner approves) · [codeql-coverage.md](codeql-coverage.md) · [ADR 0707](../adr/0707-rust-toolchain-pinning.md) (advisories that stay open are listed with a reason) · [`CONTRIBUTING.md`](../../CONTRIBUTING.md) · [openssf-badge-answers.md](../security/openssf-badge-answers.md) · issues labelled [`scorecard`](https://github.com/USAREUR-AF/goatcore/issues?q=label%3Ascorecard) |
| Audience | anyone who adds a workflow, a dependency or a release, and the maintainers |

[OpenSSF Scorecard](https://github.com/ossf/scorecard) reads a public repository and scores 18 checks from 0 to 10. This page records the result for this repository per check, the work that raises it to 9, what is built for each check, and the rule a contributor follows so that a change keeps the result.

## How the aggregate is computed

Scorecard v5.7.0 weights each check by its risk level (`pkg/scorecard/scorecard_result.go`): Critical 10, High 7.5, Medium 5, Low 2.5. The aggregate is the weighted mean. Here the weights sum to 105, so one point on a High check moves the aggregate by 0.071, on a Medium check by 0.048, on a Low check by 0.024.

| Risk | Checks |
|---|---|
| Critical (10) | Dangerous-Workflow |
| High (7.5) | Binary-Artifacts, Branch-Protection, Code-Review, Dependency-Update-Tool, Maintained, Signed-Releases, Token-Permissions, Vulnerabilities |
| Medium (5) | Fuzzing, Packaging, Pinned-Dependencies, SAST, Security-Policy |
| Low (2.5) | CI-Tests, CII-Best-Practices, Contributors, License |

## Result per check

Measured on 10 December 2026 at `main` commit `74738efde`, aggregate **6.6**. The Plan column names the issue or pull request that raises a check; the projected score assumes it is done.

| Check | Score | Why | Plan | Projected |
|---|---|---|---|---|
| Maintained | 0 | Scorecard scores 0 for a repository younger than 90 days. goatcore was created on 2026-11-03 and is 90 days old on **2027-02-01**. | none needed; re-check [#3308](https://github.com/USAREUR-AF/goatcore/issues/3308) | 10 from 2027-02-01 |
| Code-Review | 0 | 0 of 30 changesets approved: every pull request is opened and merged by one account, and the automated review is posted as a comment, not a review. | [#3305](https://github.com/USAREUR-AF/goatcore/issues/3305) (maintainer) | 10 |
| Vulnerabilities | 0 | 20 OSV advisories in Cargo lock files; the score is 10 minus their number. | [#3302](https://github.com/USAREUR-AF/goatcore/issues/3302) | 10 |
| CII-Best-Practices | 0 | Not registered for the badge. | [#3307](https://github.com/USAREUR-AF/goatcore/issues/3307) (maintainer), [#3301](https://github.com/USAREUR-AF/goatcore/pull/3301) | 5 (passing) |
| Branch-Protection | 4 | No required approval and no last-push approval, so tier 2 is incomplete (section below). | [#3306](https://github.com/USAREUR-AF/goatcore/issues/3306) (maintainer) | 8 |
| Contributors | 6 | Recent contributors belong to 2 organizations; 3 score 10. | none | 6 |
| Pinned-Dependencies | 7 | `pip` and `npm` installs not pinned by hash. Every Dockerfile `FROM` line is pinned by digest; test and proof compose files keep 38 floating image references on the shrink-only list `ops/ci/floating-image-pins.allow`. | [#3303](https://github.com/USAREUR-AF/goatcore/issues/3303), [#3299](https://github.com/USAREUR-AF/goatcore/pull/3299) | 10 |
| SAST | 7 | CodeQL runs on every pull request, and all 30 pull requests behind the newest 30 commits carried a completed CodeQL code-scanning result. Scorecard counted 6: it reads only the first 30 check suites of a head commit (`checkSuites(first: 30)` in its GitHub client), a pull request here runs 27 to 54 workflows, and the code-scanning suite is created last. | none. Scorecard's SAST check scores 10 when a workflow names `hadolint/hadolint-action` in a `uses:` step. This repository's list of allowed actions does not include that action, so `hadolint.yml` runs the hadolint image, pinned by digest, in a plain step, which the check does not count. | 7 |
| Signed-Releases | 8 | All 5 latest releases are signed; only the newest (`goatbuilder/v0.18.10`) carries provenance. The score is the mean over the 5. | none needed: each new goatbuilder release carries provenance | 10 after 4 more releases |
| Token-Permissions | 9 | Some write scopes are wider than Scorecard accepts. | [#3304](https://github.com/USAREUR-AF/goatcore/issues/3304), [#3298](https://github.com/USAREUR-AF/goatcore/pull/3298) | 10 |
| Binary-Artifacts, CI-Tests, Dangerous-Workflow, Dependency-Update-Tool, Fuzzing, License, Packaging, Security-Policy | 10 | Built. | | 10 |

## Projection to 9

| Combination | Aggregate |
|---|---|
| Today | 6.6 |
| Vulnerabilities, Pinned-Dependencies, Token-Permissions and Signed-Releases at 10, badge passing; before 2027-02-01 | 7.79 |
| The same, from 2027-02-01 (Maintained 10) | 8.50 |
| The same, plus Code-Review 10 and Branch-Protection 8; before 2027-02-01 | 8.79 |
| The same, plus Code-Review 10 and Branch-Protection 8; from 2027-02-01 | **9.50** |
| From 2027-02-01 with only Vulnerabilities 10, Code-Review 10 and Branch-Protection 8 | 9.02 |

The aggregate reaches 9 only from 2027-02-01, and only with Code-Review points. Without approving reviews the ceiling is 8.50.

| Needs the maintainer | Issue |
|---|---|
| Create and install the `goat-reviewer` GitHub App (an organization change) | [#3305](https://github.com/USAREUR-AF/goatcore/issues/3305) |
| The required-approval ruleset, evaluate mode first (an organization admin) | [#3306](https://github.com/USAREUR-AF/goatcore/issues/3306) |
| Submit the badge answers under the maintainer's account | [#3307](https://github.com/USAREUR-AF/goatcore/issues/3307) |
| Re-run Scorecard on 2027-02-01 and update this page | [#3308](https://github.com/USAREUR-AF/goatcore/issues/3308) |

## Result on 15 November 2026

Before the first round of changes: aggregate 4.0; after it, 5.5 (Scorecard v5.4.0, `main` at `194681c4`). Dangerous-Workflow went from 0 to 10 (#895), Vulnerabilities from 0 to 3 (#907, #908, #909, #925), Pinned-Dependencies from 1 to 6 (#915).

## Run Scorecard yourself

Install [`scorecard`](https://github.com/ossf/scorecard#installation) and the [GitHub CLI](https://cli.github.com/), then run it against the published repository:

```bash
GITHUB_AUTH_TOKEN=$(gh auth token) scorecard --repo=github.com/USAREUR-AF/goatcore --show-details
```

Add `--checks=<Name>` for one check, for example `--checks=Token-Permissions`. `--show-details` names each file and line that a check counted.

To test a change before it merges, run the checks that read only the working tree against your checkout:

```bash
scorecard --local=. --checks=Dangerous-Workflow,Pinned-Dependencies,Token-Permissions,Vulnerabilities --show-details
```

The other checks read GitHub's record of the repository (releases, rulesets, pull requests, commits) and report on `main` only.

## What each check asks of a change

| You are | Do this | Check that reads it |
|---|---|---|
| Adding or editing a workflow | Follow rules W1 to W4 in [ci-discipline.md](ci-discipline.md#rules-for-writing-a-workflow). | Pinned-Dependencies, Token-Permissions, Dangerous-Workflow |
| Adding a dependency, or a lock file | Follow [Dependency advisories](#dependency-advisories). A new manifest directory (a new Go module, npm package, Python requirements file or Cargo workspace) gets its line in `.github/dependabot.yml` in the same change. | Vulnerabilities, Dependency-Update-Tool |
| Cutting a release | Follow [Release signatures and provenance](#release-signatures-and-provenance). | Signed-Releases |
| Opening any pull request | Expect a `codeql` run of about three minutes. It is not a required check. [codeql-coverage.md](codeql-coverage.md) has the detail. | SAST |
| Adding or editing a Dockerfile | Name it `Dockerfile`, `Dockerfile.<name>` or `<name>.Dockerfile`, and keep it free of hadolint findings of severity error. `hadolint.yml` lints every file so named and refuses an error. `ops/ci/check-dockerfiles-linted.sh`, in `ci.yml`, refuses a file whose first instruction is `FROM` under any other name. | none: Scorecard does not count `hadolint.yml` (SAST row above) |

## Dependency advisories

A lock file or `go.mod` that enters `main` carries no published advisory, or carries a recorded reason for each one. Scorecard's Vulnerabilities check reads every lock file through [OSV](https://osv.dev/) and takes one point off for each advisory it finds.

When a dependency you add or update has a published advisory:

1. **Update it** to a version that fixes the advisory. For Rust, `cargo update -p <crate> --precise <version>` in the directory of that `Cargo.lock`. For Go, `go get <module>@<version> && go mod tidy` in the module.
2. **If no fixed version exists, or the advisory does not apply to how the code uses the dependency, record an ignore** in the file `osv-scanner.toml` in the same directory as the lock file. One entry per advisory holds the public advisory id and one factual sentence that says why it does not apply:

   ```toml
   [[IgnoredVulns]]
   id = "RUSTSEC-2025-0134"
   reason = "Unmaintained-crate notice for rustls-pemfile: the advisory reports no vulnerability and names no fixed version."
   ```

   An advisory whose fix exists but was published less than seven days ago (the cooldown in `.github/dependabot.yml`) gets an entry with `ignoreUntil` set to the day the cooldown ends, so the advisory counts again from that day if the update has not landed.

3. **Keep `.github/workflows/rust-audit.yml` consistent.** That workflow runs `cargo audit` on each Rust lock file in its matrix and fails on a vulnerability it is not told to ignore. An advisory that `cargo audit` fails on needs an `--ignore <id>` in the matrix row for that lock file, with the reason in the comment above it, as well as the `osv-scanner.toml` entry. An unmaintained-crate notice does not fail `cargo audit` and needs only the `osv-scanner.toml` entry.

Scorecard and `osv-scanner` read the `osv-scanner.toml` in each lock file's own directory. An entry in the file at the repository root covers the root `Cargo.lock` only. A new `Cargo.lock` therefore gets its own `osv-scanner.toml` when it carries an advisory that stays.

| File | Covers |
|---|---|
| `osv-scanner.toml` | `Cargo.lock` (the relay workspace) |
| `crates/osv-scanner.toml` | `crates/Cargo.lock` |
| `crates/goat-cli/fuzz/osv-scanner.toml` | `crates/goat-cli/fuzz/Cargo.lock` |
| `crates/goatbuilder/fuzz/osv-scanner.toml` | `crates/goatbuilder/fuzz/Cargo.lock` |
| `ops/consistency/rust/osv-scanner.toml` | `ops/consistency/rust/Cargo.lock` |
| `ops/consistency/rust/goat-consistency/fuzz/osv-scanner.toml` | `ops/consistency/rust/goat-consistency/fuzz/Cargo.lock` |
| `ops/federation/republisher/osv-scanner.toml` | `ops/federation/republisher/Cargo.lock` |
| `ops/grant-crypto/keyd/osv-scanner.toml` | `ops/grant-crypto/keyd/Cargo.lock` |
| `ops/grant-crypto/sdk/osv-scanner.toml` | `ops/grant-crypto/sdk/Cargo.lock` |
| `ops/provenance/osv-scanner.toml` | `ops/provenance/Cargo.lock` |
| `ops/zenoh-ingress-gateway/osv-scanner.toml` | `ops/zenoh-ingress-gateway/Cargo.lock` |
| `ops/zenoh/pqc-image/fips-probe/osv-scanner.toml` | `ops/zenoh/pqc-image/fips-probe/Cargo.lock` |
| `ops/zenoh/prov-bench/osv-scanner.toml` | `ops/zenoh/prov-bench/Cargo.lock` |

Check the result before you push:

```bash
scorecard --local=. --checks=Vulnerabilities --show-details
```

The gates that already run on a pull request are unchanged: `rust-audit.yml` (`cargo audit`, Rust), the `go-vuln` job in `ci.yml`, which calls `go-vuln.yml` (`govulncheck`, every tracked Go module, coverage checked by `ops/ci/check_go_vuln_coverage.py`) and `cargo-deny.yml` (licenses and sources).

## Release signatures and provenance

A release workflow that signs per asset attaches these files to the release page, beside the assets:

| File | What it is | Verify with |
|---|---|---|
| `SHA256SUMS` | the SHA-256 of every asset | `sha256sum -c --ignore-missing SHA256SUMS` |
| `SHA256SUMS.cosign-bundle` | a keyless cosign signature over `SHA256SUMS` | `cosign verify-blob --bundle` |
| `<asset>.sigstore.json` | a keyless cosign signature over that one asset, in the Sigstore bundle format | `cosign verify-blob --new-bundle-format --bundle` (cosign 2.4 or later) |
| `<component>.intoto.jsonl` | SLSA build provenance: every asset by digest, and the workflow run that built it | `gh attestation verify --bundle … --signer-workflow` |

Each release page prints the full commands for its own assets. The text comes from the component's file in `.github/release-notes/`.

| Component | Workflow | `SHA256SUMS` and its signature | Per-asset signature and provenance |
|---|---|---|---|
| `wg-cp0` | `wg-cp0-release.yml` | built | built; the next `wg-cp0/v<semver>` release is the first to carry them |
| `goat-pod-api` | `goat-pod-api-release.yml` | built | built; no `goat-pod-api/v<semver>` release has been cut yet |
| grant-crypto SDK | `grant-crypto-sdk-release.yml` | built | built; the next release is the first to carry them |
| `goat` | `goat-release.yml`, through `_release-binary.yml` | built | not yet |
| `goatbuilder` | `goatbuilder-release.yml`, through `_release-binary.yml` | built | built; `goatbuilder/v0.18.10` is the first release to carry them |

When you cut a release of a component in the "built" rows, list the assets and confirm the new files are there:

```bash
gh release view <tag> -R USAREUR-AF/goatcore --json assets --jq '.assets[].name'
```

The list holds one `.sigstore.json` per binary or archive and one `.intoto.jsonl`. Then run the two verification commands from the release page on one asset.

A new release workflow follows `wg-cp0-release.yml`: the job that writes `SHA256SUMS` also signs each asset, writes the provenance with `actions/attest-build-provenance`, verifies both, and holds `id-token: write` and `attestations: write` on that job only.

## Not built

- A check that refuses a workflow that breaks rule W1, W2, W3 or W4. The rules are read by a reviewer and by Scorecard.
- A check that refuses a lock file with an advisory that has no `osv-scanner.toml` entry. `rust-audit.yml` and the `go-vuln` job refuse vulnerabilities; neither reads `osv-scanner.toml`.
- Per-asset signatures and provenance on the `goat` CLI releases (`goat-cli-v0.5.21` carries `SHA256SUMS` and its signatures only). `goatbuilder/v0.18.10` carries them.
- Registration for the OpenSSF Best Practices badge ([#3307](https://github.com/USAREUR-AF/goatcore/issues/3307)).

## Branch-Protection: the proposed settings

Designed, not built ([#3306](https://github.com/USAREUR-AF/goatcore/issues/3306)). Scorecard scores branch protection in tiers (`checks/evaluation/branch_protection.go`), and a tier earns points only when every tier below it is complete. Within a tier, points are proportional to the weights met.

| Tier (points) | Setting Scorecard reads | Weight | `main-protection` (ruleset 26675757) |
|---|---|---|---|
| 1 (3) | block force push; block deletion | 1 each | met |
| 2 (+3) | at least 1 required approving review | 2 | not met (0) |
| 2 | pull request required; up to date or a merge queue | 1 each | met |
| 2 | approval of the most recent push | 1 | not met |
| 3 (+2) | at least 1 required status check | 1 | met, not counted until tier 2 is complete |
| 4 (+1) | 2 or more required approvals | 1 | not met |
| 4 | code-owner review | 1 | met (set after `CODEOWNERS` merged in #3253), not counted until tier 2 is complete |
| 5 (+1) | dismiss stale reviews; rules apply to administrators (no bypass actor on any rule) | 1 each | met |

Today: 3 + 3 x 2/5 = 4.2, reported as 4. Code-owner review, now on, adds nothing while tier 2 is incomplete. One required approval and last-push approval complete tiers 2 and 3 and half of tier 4: 8.5, reported as 8. Two required approvals on every change would complete tier 4 and, with tier 5 already met, give 10 and need two independent reviewers per pull request, so 8 is the target.

With these settings every merge needs an approval from someone other than the last pusher. That approval comes from a human code owner ([ADR 1334](../adr/1334-a-change-made-with-agents-is-committed-by-the-responsible-person-opened-by-an-app-and-approved-by-a-human-code-owner.md)); the reviewer App's review does not count as one.

Step 1, an evaluate-mode ruleset that blocks nothing and records under Rule insights whether each merge would have passed. Body (`scorecard-approval-probe.json`):

```json
{"name":"scorecard-approval-probe (evaluate)","target":"branch","enforcement":"evaluate",
 "conditions":{"ref_name":{"include":["~DEFAULT_BRANCH"],"exclude":[]}},"bypass_actors":[],
 "rules":[{"type":"pull_request","parameters":{"required_approving_review_count":1,"dismiss_stale_reviews_on_push":true,
   "require_code_owner_review":false,"require_last_push_approval":true,"required_review_thread_resolution":false,
   "allowed_merge_methods":["squash"]}}]}
```

```bash
gh api -X POST repos/USAREUR-AF/goatcore/rulesets --input scorecard-approval-probe.json
gh api 'repos/USAREUR-AF/goatcore/rulesets/rule-suites?ref=main&time_period=day' --jq '.[] | "\(.pushed_at) \(.result) \(.evaluation_result)"'
gh api -X DELETE repos/USAREUR-AF/goatcore/rulesets/<id printed by the POST>     # rollback, and the last step once step 2 is done
```

Step 2, the two settings in `main-protection`. The command reads the live ruleset and changes only these two fields, so it keeps every other setting, code-owner review included. A ruleset `PUT` replaces the whole rules array, which is why it is built from the live read.

```bash
gh api repos/USAREUR-AF/goatcore/rulesets/26675757 | jq '{name,target,enforcement,conditions,bypass_actors,rules:[.rules[]|{type}+(if .parameters then {parameters} else {} end)]} | (.rules[]|select(.type=="pull_request").parameters) |= (.required_approving_review_count=1 | .require_last_push_approval=true)' | gh api -X PUT repos/USAREUR-AF/goatcore/rulesets/26675757 --input -
```

Rollback: the same command with `required_approving_review_count=0 | .require_last_push_approval=false`. Check:

```bash
gh api repos/USAREUR-AF/goatcore/rulesets/26675757 --jq '.rules[]|select(.type=="pull_request").parameters|{required_approving_review_count,require_last_push_approval,require_code_owner_review,dismiss_stale_reviews_on_push}'
```

No bypass actor is added: Scorecard reads any bypass actor as "rules do not apply to administrators" and drops tier 5.

## Code-Review: the automated reviewer and the human approval

Designed, not built ([#3305](https://github.com/USAREUR-AF/goatcore/issues/3305)). The reviewer App's review is an automated review, not an approval. The approval comes from a human code owner ([ADR 1334](../adr/1334-a-change-made-with-agents-is-committed-by-the-responsible-person-opened-by-an-app-and-approved-by-a-human-code-owner.md)).

Scorecard v5.7.0 (`probes/codeApproved/impl.go`) counts a changeset as reviewed when its pull request has a review in state `APPROVED` by a login other than the pull request's author; the score is the reviewed share of the changesets behind the newest ~30 commits. The probe does not test whether the approving login is a bot. Scorecard's check documentation says reviews by bots, AI-powered ones included, are not code review. An App's approval would raise the number while the check's text says it should not, so the App does not approve. Code-Review points come from the approving reviews of human code owners. The probe compares the approver with the pull request's author only. When the agent App opens a pull request and the person who directed the work approves it, Scorecard counts the changeset as reviewed, but it is a self-approval, not an independent review. This page reports Code-Review as Scorecard computes it, and does not present that score as independent review; an independent review is an approval by an owner who is neither an author nor a committer of the pull request's commits, which ADR 1334 requires, from a second member of the platform team, on the sensitive paths only.

| Item | Design |
|---|---|
| Identity | GitHub App `goat-reviewer` (login `goat-reviewer[bot]`), owned by the organization, installed on goatcore only. An App rather than a machine-user account: a machine user would present as a second person. |
| Permissions | Pull requests read and write; Contents read; Checks read; Commit statuses read and write; Metadata read. No administration, workflows, secrets or contents write: it cannot push, merge or change rules. |
| Key | One private key in the organization's password vault, loaded only by the reviewer's run; an installation token per review, one hour, goatcore only. |
| Writer | `ops/ci/review-verdict.py`, run with the App's token; its writer is the token's own login, added to `.github/review-verdict/reviewers.txt`. |

| Verdict | Review event | `review-verdict` status (built) |
|---|---|---|
| PASS | `COMMENT`, pinned to the reviewed head (`commit_id`) (designed; the script submits `APPROVE` today, built) | `success` |
| FIX | `REQUEST_CHANGES` | `failure` |
| Pending (code clean, checks running) | `COMMENT` | none |

The review body is the review: the findings per file, the head and the rules checked. The script reports PASS only when the pull request's head is the head named (built, exit 3), every check run and status on it is green (built, exit 4), the writer is on the allowlist and is neither the pull request's author nor a commit author on it (built, exit 5), and the body names the head and at least one file of the pull request (designed, exit 6). `dismiss_stale_reviews_on_push` is on in `main-protection`, so a push after a human approval dismisses it. Dependabot pull requests are reviewed the same way, and a human code owner approves them: Scorecard skips an approved bot-authored changeset and counts an unapproved one.

The App separates the reviewer's identity on GitHub from the authoring identity and keeps its key out of authoring sessions. It is not a second person, which is why its review is never the approval.
