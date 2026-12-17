# Contributing

Thank you for working on goat. This page is the whole process; nothing else is required reading before your first pull request.

## The short version

1. Fork, or branch from `main` if you have write access. Branch names: `feat/<topic>`, `fix/<topic>`, `docs/<topic>`.
2. Make the change. Run the gates that apply (below). Add or update the design document in the same change when behaviour or topology changes.
3. Commit with a [Conventional Commits](https://www.conventionalcommits.org/) subject, a DCO sign-off (`-s`) and a verified signature (`-S`): `git commit -S -s -m "fix(zenoh): …"`. Set up commit signing once before your first commit; [Commits](#commits) says how. A pull request with an unsigned commit cannot merge.
4. Open a pull request against `main`. Fill the template, and scan its text first ([Before you open a pull request](#before-you-open-a-pull-request)). One approving review from a code owner merges it, by squash.

## Commits

- **Conventional Commits.** `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `ci`, with a scope in parentheses naming the component (`feat(goatbuilder): …`). The subject is ≤ 100 characters and says what changed, in the imperative.
- **DCO sign-off on every commit** (`git commit -s`). By signing off you certify the [Developer Certificate of Origin 1.1](https://developercertificate.org/): you wrote the change or have the right to submit it under this project's licence. There is no CLA. The policy is in [Policy](#policy). The `dco` check on every pull request refuses a commit without a `Signed-off-by:` line in its trailers that names the commit's author by name or address; `git rebase --signoff origin/main` adds it to every commit of a branch.
- **Every commit is signed and verified.** Set up [SSH or GPG commit signing](https://docs.github.com/en/authentication/managing-commit-signature-verification) once and register the key on your GitHub account as a *signing* key. The required check `verified-commits` refuses a pull request while any of its commits is unsigned or signed with an unregistered key; re-sign with `git rebase --exec 'git commit --amend --no-edit -S' origin/main` and `git push --force-with-lease`. When the check refuses a pull request it also comments on it, naming each unverified commit and GitHub's reason, and adds the label `needs-signed-commits`; the comment updates and the label goes when a push fixes it. Automation commits through the GitHub API, which signs them, never by pushing unsigned commits. The decision is [ADR 1226](docs/adr/1226-every-commit-in-a-pull-request-is-signed-and-verified.md).
- **Your mailbox stays out of the history unless you want it there.** Set `user.email` to your GitHub no-reply address; the sign-off line of `git commit -s` is built from it. [Your name and mailbox in public commit history](docs/process/commit-identity.md) gives the settings. Where the `commit-identity` check runs, the first pull request of yours that carries a personal mailbox is stopped once: rewrite the branch, or comment `/email-ok` to accept it for good ([ADR 1276](docs/adr/1276-a-personal-mailbox-in-a-pull-request-is-refused-once.md)).
- One logical change per pull request. Refactors and behaviour changes are separate pull requests.
- **New functionality comes with its tests.** A `feat` pull request adds tests of the new behaviour to the suite CI runs (`cargo test`, `go test`, `pytest`, Bats, or the component's own workflow), in the same pull request. `ops/ci/local-gates.sh` runs them locally; the [Gates](#gates) table says which gate covers which kind of change.
- **A fix shows its failure on `main`.** Before opening a `fix` pull request, reproduce the fault on a plain checkout of this repository's `main`, with a test or a command that fails there and passes with the change. A tree or host built from anything more than `main` (a local overlay, unmerged patches, another branch) can behave differently from `main`; a fault that does not appear on `main` is not fixed here, and describing it here misstates what `main` does.

## Gates

Run one command before every push:

```bash
ops/ci/local-gates.sh
```

It reads the change since `origin/main` (committed, staged, unstaged and untracked files), selects the CI gates that change will face with the workflows' own triggers, paths filters and `if:` conditions, runs them here, and prints a table with one row per gate. It exits non-zero when any gate fails, and the failed step's log path is printed under the table. A step that needs the runner (root, containers, the GitHub API) shows as `ci-only` with the reason and runs in CI alone.

| Flag | What it does |
|---|---|
| `--list` | prints each gate CI will run for this change, its steps and why it was selected; runs nothing |
| `--only <gate>` | runs one gate, by a name from `--list` (`rust-clippy`, `docs-guards.yml/docs`) or a workflow prefix (`ci.yml`) |
| `--fast` | skips the slow suites (cargo test, pytest, bats, go test, govulncheck) and lists each one skipped |
| `--base <ref>` | measures the change from the merge base with `<ref>` instead of `origin/main` |
| `--queue` | selects as the merge queue does: an entry that changes anything but documents runs all of `ci.yml` |
| `--keep` | keeps the run directory of plans and logs (kept anyway when a gate fails) |

Run `git fetch origin main` first, so the change is measured against the `main` CI will merge it into. The gates use the tools on your machine: a step that fails with a missing command or Python module names what to install, and the workflow it came from shows how CI installs it. Workflow steps are written for Linux; on macOS, `brew install bash gnu-sed grep coreutils findutils gnu-tar` and the script puts those GNU tools first for the steps it runs. `ops/ci/check-no-live-secret.sh` runs here and never in CI, because it compares the change with the live values loaded in your environment.

The gates that apply to most changes, by what they touch, for reading a red result:

| Change touches | Gates |
|---|---|
| anything | `identity-spillage` (`ops/ci/check-no-identity-spillage.sh`) · `live-secret` (`ops/ci/check-no-live-secret.sh`) — no keys, addresses or credential values in a committed file |
| Rust (`crates/`, `goat-relay*`) | `rust-fmt`, `rust-clippy` (`-D warnings`) and `rust-test` for each touched package, plus the crate's own workflow (`goat-cli-pr.yml`, `goatbuilder-pr.yml`, `error-catalog.yml`) |
| Go (`ops/*/go.mod`) | `go`: build, vet and test in each touched module; `ci.yml/go-vuln` |
| A `goat` or `goatbuilder` command or flag | regenerate the reference (`goat docs --markdown > docs/goat-cli-book/src/reference.md`, `goatbuilder docs --markdown > docs/reference/goatbuilder/command-reference.md`); `ops/ci/check-skills-current.py` in `ci.yml/ops-ci-guards` checks the skills in `.claude/skills/` against it |
| Ansible | `ci.yml/python-and-ansible` (template references, playbook parse) and `ansible-syntax-check.yml` |
| Shell | `bats-bash32` (the Bats suite under bash 3.2) · `ops/ci/check-bash-portability.sh` in `ci.yml/python-and-ansible` |
| Docs | `docs-guards.yml/docs`: ADR numbers and index, links (`ops/ci/check-doc-links.py`), `path:line` citations (`ops/ci/check-doc-code-citations.sh`), signer identities. `ops/ci/check-no-quoted-chat.py` in `ci.yml/ops-ci-guards`: a document states requirements and decisions in its own voice, with no quoted session messages or rulings credited to a person; words meant as a record are quoted, cleaned up, only in a blockquote after a line `Stated requirement:` |
| An ADR | add its row to `docs/adr/INDEX.md` in the same change; ADRs are never rewritten, they are superseded |
| A workflow (`.github/`) | `actionlint` and `workflow-lint.yml/zizmor` · `ops/ci/check-workflow-discipline.py` · pin every external action by its full commit SHA with the version in a trailing comment; declare top-level `permissions` (default `contents: read`); put a write scope on the job that needs it; under `pull_request_target` take no checkout `ref` from the event. The four rules, W1 to W4, are in [ci-discipline.md](docs/design/ci-discipline.md#rules-for-writing-a-workflow) |
| A dependency, a lock file or a `go.mod` | update a dependency that has a published advisory, or record the advisory id and a factual reason in the `osv-scanner.toml` beside that lock file, and keep the ignore list in `.github/workflows/rust-audit.yml` consistent. See [Dependency advisories](docs/design/openssf-scorecard.md#dependency-advisories) |
| A release workflow, or cutting a release | the release carries `SHA256SUMS`, its signature, and for `wg-cp0` and the grant-crypto SDK a signature per asset and a build provenance file. See [Release signatures and provenance](docs/design/openssf-scorecard.md#release-signatures-and-provenance) |

### Keep documents-only changes in their own pull request

A pull request that changes only documents as `ci.yml`'s `changes` job classes them: Markdown and images under `docs/`, except `docs/reference/`, `docs/operators/`, `docs/tutorials/`, `ops/federation/`, files under `tests/`, `testdata/`, `fixtures/`, `templates/` or `files/` directories, and the Markdown files tests read (`ops/ci/doc-test-inputs.txt`), which count as code, runs no build job (Rust, Go, Python tests, Bats) on the pull request or in the merge queue, so it merges in minutes. The same text in a pull request with code waits for the full build and is ejected with the code when the code fails. `ops/ci/local-gates.sh --list` shows which side of that line a change is on: a documents-only change lists no `python-and-ansible`, `python-tests`, `bats-bash32` or `rust` gate.

### How the merge queue works

A pull request added to the merge queue is built on top of `main` and every entry ahead of it, and `ci.yml` runs the jobs whose inputs that entry touches, as on the pull request; a push to `main` then runs `ci.yml` in full. A red queue build ejects that entry and rebuilds every entry behind it without it, so one red entry costs each pull request behind it a rebuild. Run `ops/ci/local-gates.sh --queue` before queuing a change that touches code the pull request's narrower selection did not build.

### A red pull request

- **Read the result job.** A check named `<workflow>-result` or `ci-result` only collects its workflow's jobs; its log lists their results. Open the job it names as `failure` in the same run (`rust-test`, `python-tests-shards`, `docs`) and read that job's failed step: that is the error.
- **Red twice in a row: stop pushing.** Run `ops/ci/local-gates.sh` on the exact head you pushed (`git status` clean, `git log -1` the commit CI reported on), fix every failure it reports, rerun it until it exits 0, and push once.
- **Polling, for people and automation alike.** CI on a pull request takes tens of minutes. Check results at most every 5 to 10 minutes, prefer one GraphQL query for every check of a pull request (`gh pr checks`, or `gh api graphql` on `statusCheckRollup`), and never run `gh run watch` or a polling loop on a shared account: its API budget is shared with everyone using that account.

A red gate names its workflow, job and step, and `ops/ci/local-gates.sh --only <gate>` runs that gate here.

Every pull request also gets a `codeql` run, whatever files it changes. It takes about three minutes and is not a required check ([codeql-coverage.md](docs/design/codeql-coverage.md)).

The workflow, dependency and release rows above are the practices that [OpenSSF Scorecard](https://github.com/ossf/scorecard) scores. [openssf-scorecard.md](docs/design/openssf-scorecard.md) has the result per check, what is built, and the command that runs Scorecard on your checkout. The decision is [ADR 1246](docs/adr/1246-workflows-pin-actions-and-start-read-only-releases-carry-signatures-and-provenance.md).

## Before you open a pull request

A pull request's title and body, an issue, and every comment are public the moment they are posted. The `leak-gate` check scans a pull request's title and body only after that, and GitHub keeps every earlier version of a text in its edit history. So scan the text first. A maintainer's clone has the command, installed with the pre-push leak scan and using the same private list of deployment names as the leak gate:

```bash
git public-text-scan < pr-body.md
```

It prints `hit on line N` for each line that names a deployment, never the name, and exits non-zero. Reword that line to say what the change does, using the example goatnet `zagros` where an example is needed. A clone without the command (anyone outside the maintainers) relies on the `leak-gate` check, which reports a hit by part and line.

### If identifying text reached a public page

1. **Rename in place.** Edit the title, body or comment so the name is gone, and scan the new text first.
2. **Check the rest of the branch.** Its commit messages and comments can carry the same name: `git log origin/main..HEAD --format=%B | git public-text-scan`. Reword a commit that carries it and push with `git push --force-with-lease`.
3. **See the leak gate pass.** For a title or body, the edit starts a new `leak-gate` run with the new text (the gate reads titles, bodies and branch names, not comments); re-running an older run scans the text that run had. `gh pr checks <number>` shows it pass at the current head.
4. **Delete the earlier revisions.** In the web UI only: on the body or comment, click **edited**, pick each revision that carries the name, and choose **Delete revision from history**. A title's earlier text stays in the timeline's "changed the title" entry, which only GitHub Support can remove; a maintainer asks them.
5. **Record it.** A maintainer records the page, the part and steps 1 to 4 in the maintainers' private register, without the name.

## Design documents

A change to a component's behaviour, data flow, topology or integration point updates that component's design document under `docs/design/` **in the same pull request**. Each design document states, per part, whether it is *built*, *designed* or *not built*, and the status words mean exactly that:

| Word | Means |
|---|---|
| built | the code exists and runs |
| measured | a command ran and produced the stated result |
| designed | decided, not implemented |
| not built | nothing exists |

A load-bearing decision — one a later contributor would need to know the reason for — is an ADR under `docs/adr/`, with a plain-language summary at the top.

## Review

Reviewers look for: the change does what its subject says and nothing else; the gates pass; the design document moved with the code; status words are honest; no identifier of a real deployment (an address, a hostname, a key, a person) entered the tree. Review comments are about the change, not the author.

## Changes written by agents

A change written with an AI agent has four roles ([ADR 1334](docs/adr/1334-a-change-made-with-agents-is-committed-by-the-responsible-person-opened-by-an-app-and-approved-by-a-human-code-owner.md)):

| Role | Who |
|---|---|
| Author | the person who directed the work, who opens the pull request (ADR 1334, Amendment 1); the organization's GitHub App may push the commits |
| Automated review | CodeQL code scanning |
| Automated review | CodeRabbit, on public repositories; an in-house reviewer on repositories that hold unpublished security fixes |
| Approver | a code owner (GitHub team `goat-owners`) other than the person who opened the pull request, since GitHub refuses that person's approval. On a path `CODEOWNERS` lists as sensitive (secrets, publishing, signing and the workflows that reach them), the approving owner is also not an author or committer of any of its commits |

Every commit's author and committer is the person who directed the work, under their GitHub noreply address, with their `Signed-off-by` line and their own signing key. The message may end with the line `(with automated tooling)`. No AI or bot name goes in the author, the committer, a `Co-authored-by` trailer or the message.

Only a code owner's approval counts. Before you ask for it, fix or answer every CodeQL and CodeRabbit finding in the pull request. An answer says why the finding does not apply or where it is handled.

## Outside contributions

A required check, `contributor-trust`, asks who wrote each pull request ([ADR 1221](docs/adr/1221-outside-contributions-need-a-known-author-or-a-recorded-security-review.md)):

| Author | Security review needed |
|---|---|
| Maintainer (organisation member or collaborator) | No |
| Known: registered in a goat community environment with a linked GitHub account, or with an earlier merged pull request in this repository or any public repository of this organisation, or a commit on this repository's default branch | Only if the change touches a path in [`.github/contributor-trust/sensitive-paths.txt`](.github/contributor-trust/sensitive-paths.txt) |
| Anyone else | Yes |

When a review is needed, an owner reads the change against this list and, if it holds, applies the `security-reviewed` label:

- the change does only what its title says;
- it adds no dependency, network call, binary, generated blob or obfuscated code that the description does not explain;
- every change to a workflow, build file or pin is read line by line;
- tests exercise the change;
- a change to authentication, access control or cryptography also gets a second, independent reviewer.

A new push removes the label. The approval that merges the pull request comes from a different owner than the one who applied it. If you are registered in a community environment, link your GitHub account there and your pull requests take the faster path.

### What you can expect from the maintainers

- **Once you are validated, the maintainers aim to reply within one working day.** This is an aim, not a guarantee. You are validated when you are registered in a goat community environment with a linked GitHub account, or have an earlier merged pull request in this repository or any public repository of this organisation, or a commit on this repository's default branch: the "Known" row in the table above. Validation takes work from both sides and has no fixed time. The reply is in words: who has it, and what happens next.
- **Your pull request is labeled `community`.** The same check that asks who wrote a pull request applies the label to every one from outside the maintainers. Maintainers work that list first: [open community pull requests](https://github.com/usareur-af/goatcore/pulls?q=is%3Apr+is%3Aopen+label%3Acommunity).
- **Maintainers carry the rebase.** `main` moves many times a day. A pull request does not have to be up to date with `main` to merge. When yours conflicts, a maintainer rebases it; leave "Allow edits from maintainers" on so they can push to your branch.
- **Your work is not replaced without a word.** If a maintainer's pull request carries the same change, it says so in yours before yours is closed, and credits your commits.

The decision is ADR 1231 (`docs/adr/`).

## Merging

Development happens in a private repository. This public repository is its mirror: every merge to the private `main` and every tag is pushed here unchanged, and this repository builds and publishes the images and releases. A deployment picks a change up by moving the commit it pins, in its own overlay repository.

Outside contributions still open as pull requests on this public repository, and are reviewed here as described in [Outside contributions](#outside-contributions). An accepted pull request is applied in the private repository with its authorship and `Signed-off-by` lines kept, and reaches this repository's `main` through the mirror. The maintainer then closes the public pull request with a link to the commit on `main`.

`main` changes many times a day. To build on goat, pin a whole-tree release, the tag `goatcore/vX.Y.Z`, or follow the branch `stable`, which always points at the newest one. `stable` takes no pull requests: every contribution goes to `main` ([the design](docs/design/community-and-stable-line.md)).

## Reporting a bug or proposing a feature

Open an issue with the template. For a vulnerability, **do not open an issue** — follow [SECURITY.md](SECURITY.md).

## Licence

Portions written by U.S. Federal government employees within the scope of their employment are not subject to copyright in the U.S.; in countries where copyright is recognized, they and all other contributions are licensed under the [Apache License 2.0](LICENSE). See [INTENT.md](INTENT.md). Contributions are accepted under the [Policy](#policy) below.

**NOTE: This CONTRIBUTING.md is for software contributions. You do not need to follow the Developer's Certificate of Origin (DCO) process for commenting on this repository's documentation, such as CONTRIBUTING.md, INTENT.md, etc. or for submitting issues.**

## Policy

### 1. Introduction

The project maintainer for this Project will only accept contributions using the Developer's Certificate of Origin 1.1 located at [developercertificate.org](https://developercertificate.org) ("DCO"). The DCO is a legally binding statement asserting that you are the creator of your contribution, or that you otherwise have the authority to distribute the contribution, and that you are intentionally making the contribution available under the license associated with the Project ("License").

### 2. Developer Certificate of Origin Process

Before submitting contributing code to this repository for the first time, you'll need to sign a Developer Certificate of Origin (DCO) (see below). To agree to the DCO, add a `Signed-off-by` line to every commit with `git commit -s`. At a high level, signing off tells us that you have the right to submit the work you're contributing and indicates that you consent to our treating the contribution in a way consistent with the license associated with this software (as described in [LICENSE](LICENSE) and [INTENT.md](INTENT.md)) and its documentation ("Project").

### 3. Important Points

Pseudonymous or anonymous contributions are permissible, but you must be reachable at the email address provided in the Signed-off-by line.

If your contribution is significant, you are also welcome to add your name and copyright date to the source file header.

U.S. Federal law prevents the government from accepting gratuitous services unless certain conditions are met. By submitting a pull request, you acknowledge that your services are offered without expectation of payment and that you expressly waive any future pay claims against the U.S. Federal government related to your contribution.

If you are a U.S. Federal government employee and use a `*.mil` or `*.gov` email address, we interpret your Signed-off-by to mean that the contribution was created in whole or in part by you and that your contribution is not subject to copyright protections.

### 4. DCO Text

The full text of the DCO is included below and is available online at [developercertificate.org](https://developercertificate.org):

```txt
Developer Certificate of Origin
Version 1.1

Copyright (C) 2004, 2006 The Linux Foundation and its contributors.
1 Letterman Drive
Suite D4700
San Francisco, CA, 94129

Everyone is permitted to copy and distribute verbatim copies of this
license document, but changing it is not allowed.

Developer's Certificate of Origin 1.1

By making a contribution to this project, I certify that:

(a) The contribution was created in whole or in part by me and I
    have the right to submit it under the open source license
    indicated in the file; or

(b) The contribution is based upon previous work that, to the best
    of my knowledge, is covered under an appropriate open source
    license and I have the right under that license to submit that
    work with modifications, whether created in whole or in part
    by me, under the same open source license (unless I am
    permitted to submit under a different license), as indicated
    in the file; or

(c) The contribution was provided directly to me by some other
    person who certified (a), (b) or (c) and I have not modified
    it.

(d) I understand and agree that this project and the contribution
    are public and that a record of the contribution (including all
    personal information I submit with it, including my sign-off) is
    maintained indefinitely and may be redistributed consistent with
    this project or the open source license(s) involved.
```
