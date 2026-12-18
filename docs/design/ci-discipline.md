# CI discipline: workflow rules, and a guard that nothing runs is not a guard

| Field | Value |
|---|---|
| Status | The checks built, including the self-hosted pool check (S1 to S4), and run on every pull request by the `ops-ci-guards` job in `ci.yml`. The allowlisted guards are not built into CI; each section of the allowlist says what wiring it waits for. Rules W1 to W5 for writing a workflow are written here and no check enforces them. The `dco` sign-off check is built and is not a required check. The pin-move link check is built and advisory. |
| Related | [ci-results-follow-inputs.md](ci-results-follow-inputs.md) · [ci-redundant-rebuild-guard.md](ci-redundant-rebuild-guard.md) · [openssf-scorecard.md](openssf-scorecard.md) · [ADR 1246](../adr/1246-workflows-pin-actions-and-start-read-only-releases-carry-signatures-and-provenance.md) |

## Workflow rules

`ops/ci/check-workflow-discipline.py` reads every file in `.github/workflows/` and refuses any that breaks one of these rules:

| Rule | What it requires | Why |
|---|---|---|
| R1 | Every job that runs steps declares `timeout-minutes`. | A hung job otherwise holds a runner for six hours. |
| R2 | Every workflow triggered by `pull_request`, `pull_request_target` or `push` declares a `concurrency` group, on the workflow or on every job. | A push that has been superseded is cancelled instead of finished. |
| R3 | No schedule fires more than once an hour: the minute field of every cron is one literal minute. A workflow whose schedule must run more often is listed in `ops/ci/frequent-schedule-workflows.txt` with its reason; a listed file whose schedules are all hourly or rarer, or that no longer exists, fails. | A frequent schedule spends runner time without new inputs. A workflow that must follow its input within minutes, and ends in seconds when nothing changed, is the exception, and its line says why. |
| R4 | A pull-request workflow with no `paths` or `paths-ignore` filter is listed in `ops/ci/unfiltered-pr-workflows.txt` with its reason, and every listed file exists. | A workflow that runs on every pull request is a decision, so it is written down. The list shrinks; it does not rot. |
| R5 | Every export to the GitHub Actions cache (`cache-to: type=gha...` or a `--cache-to type=gha...` argument) carries `ignore-error=true`. A workflow not yet changed is listed in `ops/ci/gha-cache-export-exceptions.txt` with its reason; a listed file that complies, or that no longer exists, fails. | The cache service can lose a blob between listing and reading it. Buildx then fails the whole build on the export with `404 BlobNotFound`, though the image built. A cache is an optimisation, so losing it must not fail a build. Import already tolerates it: buildx logs a failed `cache-from` and builds without that cache. |

Among the workflows listed under R4: `leak-gate` and `contributor-trust` are required checks on `main` and must report on every pull request. `ci`, `agent-references` and `slot-wal-cap` scan whatever a change touches. `codeql` starts on every pull request and every push to `main` and always reports `codeql-result`; inside, it analyzes a language only when that language's inputs changed: on a pull request, those its diff touches; on a push to `main`, those changed since the last successful push run, so every change to a language's files is still analyzed ([codeql-coverage.md](codeql-coverage.md#a-language-is-analyzed-when-its-inputs-change)). Rust takes about 33 minutes and the others between one and four. `dco` reads every commit a pull request adds, and a commit can touch any path. `acl-assertions` always reports and decides inside its jobs whether to build. `stable-guard` is filtered by branch instead of by path.

## Path-filtered workflows run weekly on main

A workflow with a `paths` filter runs only when a change touches those paths, so an upstream change (a package withdrawn from a mirror, an image tag removed) leaves it broken until an unrelated pull request touches them. `weekly-path-filtered.yml` starts every path-filtered workflow on `main` each Monday through `workflow_dispatch` (`ops/ci/weekly-path-filtered.py`), opens one issue per red workflow and closes it when the workflow is green again. A path-filtered workflow therefore declares `workflow_dispatch`; one that reads pull-request context and cannot run on `main` is listed with its reason in `ops/ci/weekly-path-filtered-exceptions.txt` (`tests/test_weekly_path_filtered.py` enforces this).


## VM jobs read a dated Ubuntu

**Status:** built. The machines `vm-types.yml` boots read Ubuntu at one pinned point in time, never the live archive: the dated cloud-image build and, on amd64, `snapshot.ubuntu.com` at the time `ops/e2e/vm/ubuntu-snapshot` names (ops/e2e/vm/README.md). A live mirror can serve an index that names a package its pool no longer holds, which fails a guest's apt with a 404; a snapshot's indexes and pool always agree. A pull request moves the pin. The first job after it moves fills the snapshot service's cache and its apt is slower; later jobs read it warm. arm64 machines keep `ports.ubuntu.com`, as the snapshot service serves no ports archive; their prepared image is cached under the digest of the dated cloud-image build and the hash of `prepare-image.sh`, so its packages change when one of those does, or when the cache has evicted the image and it is prepared again from the live ports archive.

## One result per workflow family

A path-filtered workflow does not start when a change misses its paths, so it reports nothing, and a required check that never reports blocks the queue. Each workflow family below therefore takes no top-level `paths` filter and reports one result job on every pull request (and, where the family runs in the queue, on the queue's commit). A `changes` job runs `ops/ci/changed-paths.py` with the list that was the `paths` filter (GitHub's syntax: `*`, `**`, `!` to exclude, the last match wins) and gates every job on its `run` output; `push`, `schedule` and `workflow_dispatch` run everything. The result job runs `if: always()` and fails when any job it needs failed or was cancelled; a skipped job counts as passed. `weekly-path-filtered.py` counts a workflow whose changes job runs `changed-paths.py` as path-filtered, so its weekly run on `main` stays.

| Result job | Workflow | Runs on | Status |
|---|---|---|---|
| `cargo-deny-result` | `cargo-deny.yml` | pull_request, merge_group | built; not a required check yet |
| `goat-cli-pr-result` | `goat-cli-pr.yml` | pull_request, merge_group | built; not a required check yet |
| `federation-e2e-result` | `federation-e2e.yml` | pull_request, merge_group | built; not a required check yet |
| `deploy-e2e-result` | `deploy-e2e.yml` | pull_request, merge_group | built; not a required check yet |
| `goatbuilder-pr-result` | `goatbuilder-pr.yml` | pull_request, merge_group | built; not a required check yet. In the queue, `host` stays skipped (it diffs against `github.base_ref`, which a merge group does not set); `macos` and `linux-arm64` run when the group touches goatbuilder's inputs |
| `codeql-result` | `codeql.yml` | | its own change (ci-rest item A); see [codeql-coverage.md](codeql-coverage.md) |
| image builds | the 26 `*-image.yml` workflows | | designed, not built: one result job per workflow, or one caller workflow for the family, is an open maintainer decision |

Each result job becomes a required check in `main-protection` (26675757) only after it has reported green on `main` for a day; an organization owner changes the ruleset; a pull request does not.

## A push to main runs post-merge effects, not tests again

A push to `main` lands a change that its pull request, and the merge queue for the workflows that run there, already tested. A workflow's `push` trigger exists for what only `main` can do: publish an image, a release or a page, save a cache that pull requests restore, or analyze the default branch (`codeql.yml`). A run a record attests is a manual run on `main` (`workflow_dispatch`), not a push run: `partition-harness.yml` attests the island G3 record that way. A workflow whose jobs only test has no `push` trigger and is started on `main` each week by `weekly-path-filtered.yml`. Built for `postgres-encoding-migrate.yml` (about 28 minutes a run), `goat-id-console-integration.yml` (whose `push` had no branch filter and ran on every branch) and `partition-harness.yml` (184 minutes a run). `ci.yml` runs its tests on a push to `main` too: the merge queue runs only the jobs each entry's inputs need, so the full set runs on `main` once per push ("Merge queue", below).

## Merge queue

`main` takes pull requests through GitHub's merge queue. A pull request is queued with `gh pr merge <N> --squash --auto` (or the "Merge when ready" button). The queue builds one commit per queued pull request: `main`, plus the entries ahead of it, plus this pull request. The required checks run on that commit, and the queue merges the entries whose checks pass. A pull request is tested against the `main` it lands on. Nobody merges `main` into a pull request only to keep it current. A push to a queued pull request takes it out of the queue.

Every required check and required workflow must report on the queue's commit, or the queue waits until its timeout. Each one carries the `merge_group` trigger:

| Check | Workflow | What it does in the merge group |
|---|---|---|
| `leak-gate` | `leak-gate.yml` | Scans that entry's own diff, commit messages, authors, committers and person trailers (merge group base to head) with the scanner from `main`, as the public mirror judges each commit it publishes. The queue's commit is fetched as data and never checked out. |
| `contributor-trust` | `contributor-trust.yml` | Reads the pull request number from the queue's branch name (`gh-readonly-queue/main/pr-<N>-<sha>`) and decides again for that pull request, with the check from `main`. A `security-reviewed` label removed while the pull request is queued still stops it. |
| `commit-identity` | `commit-identity.yml` | Sets its status on the merge group's head commit. |
| `review-verdict` | `review-verdict.yml` | Posts success on the merge group's head commit: the queue admits a pull request only when its required statuses passed on its head. Not a required check yet; see "Cross-review verdict". |
| `no-merge-commits` | `no-merge-commits.yml` | Passes: the pull request's own commits were checked before it was queued. On a pull request it fails when any commit has two or more parents, and names each one: a branch is brought up to date by rebasing onto `main`, never by merging `main` into it. |
| `dco` | `dco.yml` | Passes: a push to a queued pull request takes it out of the queue, so its commits were decided on the pull request. Not a required check. |
| every commit is signed and verified | `verified-commits.yml` (organization `.github`) | Passes: GitHub creates and signs the queue's commits. |
| `island-g3-record` | `island-g3-record.yml` | Checks that the island write-class G3 record is true of the files at its `measured_at`, the commit on `origin/main` its delay-run attestations ran at: an entry that changes a path that decided an attested run leaves the check green and merges like any other, and an edited record fails it. Whether the record covers the files being deployed is decided at deploy time, by the readers of `docs/design/island-mode-multi-writer.md` §9.2 (GB-475). Built. It reads no pull request context. |
| `contract-gates-result` | `contract-gates.yml` | Its `changes` job diffs the entry from the merge group's base to its head and runs the five contract gates ([contract-compatibility-gates.md](contract-compatibility-gates.md)) when the entry touches their inputs; `contract-gates-result` fails when any of them failed or was cancelled, and passes when they were skipped. |
| CI | `ci.yml` | Runs the jobs whose inputs the entry touches, as on a pull request. An entry of documents only (Markdown anywhere, or an image under `docs/`, outside the paths build jobs read: `docs/reference/`, `docs/operators/`, `docs/tutorials/`, test fixtures, and the Markdown files tests read, listed in `ops/ci/doc-test-inputs.txt`) runs no build job. `rust-build`, `rust-test`, `python-tests-shards`, `bats-bash32`, `go`, `go-vuln`, `goat-zenoh-portal-test`, `federation-standup-python`, `peering-forwarder` and `peering-host-firewall` run only when the change touches their inputs (for the Rust jobs, `python-tests-shards` and `bats-bash32`, `ops/ci/rust-job-inputs.txt`, `python-job-inputs.txt` and `bats-job-inputs.txt`, documents they read included) ([ci-results-follow-inputs.md](ci-results-follow-inputs.md)). One job is never run in the queue: `rpi-dracut-tang`, the Pi 26.04 Tang initramfs check (`ops/ci/test-rpi-dracut-tang-linux.sh`). Its time is mostly a kernel's download from the Ubuntu archive inside an `ubuntu:26.04` container, 70 s to over 10 minutes across 86 queue runs on 2026-12-09, and it tests only the Pi steps' files. It runs on a pull request that changes `ops/rpi-base-image/`, its test scripts or `ci.yml`, where `ci-result` carries it before the pull request can be queued, and on `main` every night (`rpi-dracut-tang-nightly.yml`), which opens an issue for the code owners when it is red and closes it when it is green. A break that only the queue's combination of entries would show is found by that nightly run, not in the queue. `ops/ci/check-doc-test-inputs.py`, in `ops-ci-guards`, keeps that list complete: it fails when a test names a `docs/**/*.md` file, outside comments and docstrings, or when a document holds a ```` ```yaml ```` block with the line `schema: goatbuilder/v1` that `crates/goatbuilder/tests/doc_configs.rs` validates, and the `changes` job's `is_doc` classes that file as a document. The `changes` job decides from the entry's own diff, from the merge group's base to its head. The `ci-result` job is one check that fails when any `ci.yml` job failed or was cancelled. Its `rust-build` job runs the goatnet tutorials' rehearsals (`ops/tutorials/check.sh`) with the goatbuilder it built, so `ci-result` carries them on every pull request and queue entry that touches the Rust jobs' inputs (`docs/tutorials/` among them) and on every push to `main`. Its `goat-zenoh-portal-test` job calls `goat-zenoh-portal-test.yml`, the portal backend's tests against Postgres, on every pull request and queue entry that changes `ops/goat-zenoh-portal/` or that workflow, and on every push to `main`. |

A workflow that keys `concurrency` on `github.event.pull_request.number` adds `github.event.merge_group.head_ref` as the fallback, so the queue's runs do not share one group and cancel each other. `ci.yml` keys on `github.ref`, which is the queue's branch, and needs no change. The `merge_group` trigger takes no `paths` filter, so a path-filtered workflow that becomes required reports in the merge group only through a job that always runs, like `ci.yml`'s `changes` job.

A push to `main` runs `ci.yml`'s full set on the commit `main` moved to: the `changes` job sets every job's input class, as `workflow_dispatch` does. A push carries every entry the queue merged together (up to ten), so the full set runs once for all of them. A job the queue skipped for an entry, because the entry did not touch its inputs, runs here; a break it finds is on `main` already and is fixed there. `ci.yml`'s `report` job, on that push, reads the results of the jobs `ci-result` needs. When one failed it opens one issue titled "CI's full set is red on main" that names the team that owns CI (`@USAREUR-AF/goat-platform`), the failed jobs, the commit and the run, or comments on the one already open; a green push closes it, and a run cancelled by hand reports nothing. The mention notifies no one, because GitHub sends a team mention's notifications only when an organization member posts it and the issue is posted by `github-actions[bot]`; whoever watches the repository's issues sees it. `rpi-dracut-tang`, which the queue never runs, runs on every push too. `rust` runs on a push only to save the Rust cache pull requests restore, since a cache saved in the queue is visible to that queue branch alone: it builds both workspaces and compiles their tests without running them when a Cargo manifest, a lock file, a toolchain file or `ci.yml` changed (the `changes` job's `rust_cache` output), and `actions-cache.yml` rebuilds that cache each night when it is gone. `contract-gates.yml` keeps its own rule on a push to `main`: its gates skip when its merge-group run passed `contract-gates-result` (`WORKFLOW=contract-gates.yml JOB=contract-gates-result ops/ci/queue-built-green.py`); a tag push runs every gate.

The queue is a rule in the `main-protection` ruleset (26675757): squash merge, up to fifteen entries built at once and ten merged together, at least one, a wait of one minute for more entries, a timeout of 60 minutes for a check to report, and every entry's own commit must pass (`ALLGREEN`). That ruleset requires six status checks, each pinned to the GitHub Actions app: `leak-gate`, `contributor-trust`, `island-g3-record`, `ci-result`, `contract-gates-result` and `sensitive-workflows-owned`. A queue entry whose checks fail any of them is taken out of the queue, not merged. Two organization rulesets add to them on `main`: `commit-identity-status` (28289133) requires the `commit-identity` check, and `signed-and-verified-commits` (26892560) requires the workflow `verified-commits.yml` and signed commits. `gh api repos/USAREUR-AF/goatcore/rules/branches/main` lists every rule in force on `main`.

`ci.yml` has no job that watches a merge-group run to cancel it at the first failed need. Such a job holds a runner for the whole run, and measured over 404 merge-group runs from 2026-12-10 15:16Z to 2026-12-12 17:00Z, no job `ci-result` needs failed while it watched: it cancelled no run and cost 17.0 runner-minutes a run, 16.1 per merged pull request over the last 24 hours of that window. A failed need is reported when `ci-result` runs, after the slowest need.

## Local gates

`ops/ci/local-gates.sh` runs on a workstation, before a push, the CI gates a change will face. It makes no selection of its own: `ops/ci/local-gates-plan.py` reads the workflows, so the selection follows them as they change. CONTRIBUTING.md, "Gates", is the procedure; the `ci` skill in `.claude/skills/ci/` is the same procedure for an agent.

The change is every file that differs between the merge base with `origin/main` (or `--base <ref>`) and the working tree, plus untracked files. The planner then:

1. starts each workflow under `.github/workflows/` that has a `pull_request` or `pull_request_target` trigger for `main` (its `branches` filter) (`merge_group` with `--queue`) and whose `paths` or `paths-ignore` filter, in GitHub's glob syntax, selects a changed file;
2. runs, as written, each job whose outputs another job reads (among them `ci.yml`'s and `contract-gates.yml`'s `changes` and `goatbuilder-pr.yml`'s `scope`) and each step whose outputs a later step's `if:` reads, with a `git` in front of the real one that answers as the pull request's merge commit would: `HEAD^1` is the merge base, `HEAD^2` and a diff ending at `HEAD` are the working tree. A deciding step that needs the runner (root, containers, the network) is not run, its outputs stay unknown and the conditions that read them hold; a deciding step is stopped after two minutes;
3. evaluates every job's and step's `if:` with those outputs; a condition it cannot read (a matrix value it does not expand, an output of a step that did not run here) is taken as true, and `--list` says so;
4. plans each selected job's `run:` steps as written, in a bash of version 4 or later with `-eo pipefail`, the default shell of Actions, with Homebrew's GNU sed, grep, coreutils, findutils and tar first on `PATH` on macOS, and each step stopped at three times its `timeout-minutes` (else its job's, else 30): a workstation starts processes far slower than a runner, and a guard that runs `grep` once per file over `ops/` takes minutes there. A step that installs tools, and the install lines inside a step, are left out, and so are the actions that set up the runner, move files between jobs or publish. `golangci/golangci-lint-action` and `EmbarkStudios/cargo-deny-action` run as `golangci-lint run` and `cargo deny` with the step's own arguments; any other action is a `ci-only` row. A step that needs root, containers, the runner's kernel, the network or the GitHub API, or a `${{ }}` value only the runner has, is listed as `ci-only` and not run.

Ten jobs have a local form, because the CI job runs a whole workspace or builds its tools first: `ci.yml`'s `rust`, `rust-build` and `rust-test` become `rust-fmt`, `rust-clippy` (`-D warnings`) and `rust-test` for each touched package, the tests through `cargo nextest` (and doc tests through `cargo test --doc`) when `cargo-nextest` is installed, as CI runs them, and `cargo test` otherwise; `python-tests-shards` becomes pytest over the touched directories; `bats-bash32` runs `bats tests/` under macOS's `/bin/bash` 3.2.57 or the build of `ops/ci/build-bash32.sh`; `go` builds, vets and tests each touched module; `no-identifiers` becomes `identity-spillage` on the changed files; `workflow-lint.yml`'s `actionlint` runs the installed `actionlint`; and `agent-references.yml`, which takes its range from the pull request event, scans the lines the change adds, committed or not (through a snapshot commit of the working tree that no ref points at), and the change's commit messages and commit identities, from the merge base. A step that reads a variable a `ci-only` step would have set through `GITHUB_ENV` is `ci-only` too. `live-secret` (`ops/ci/check-no-live-secret.sh`) runs on every change and only here. A result job (`ci-result`, `contract-gates-result`) is not a gate and is not planned.

`--only <gate>` exits 2 and runs nothing when the name selects no gate, with `--list` too. The message says which case it is: no gate has that name, or the gate is known but this change does not select it. A step that several gates share runs once; with `--only` it runs under the gate asked for.

| Part | Status |
|---|---|
| Selection by trigger, paths filter, decider jobs and `if:`; `--list`, `--only`, `--fast`, `--base`, `--queue`; summary table and non-zero exit on a failure | built |
| Tests: a documents-only change selects `docs-guards.yml/docs` and no Rust, Python-test, Bats, Go or workflow-lint gate; a change in `crates/goat-errors` selects fmt, clippy and test of `goat-errors`; a workflow change selects `actionlint` and `zizmor`; `--only` with a name that selects nothing exits 2 and says why, and runs a step its gate shares with another (`tests/test_local_gates.py`) | built |
| A `changes` job that runs `ops/ci/changed-paths.py` with a `PATHS` list | designed: such a job is a deciding job and runs as written; the script is not on `main` |
| Expanding a matrix with `include` or `exclude`, or of more than 24 entries | not built: its steps that read the matrix are `ci-only` |
| A reusable workflow called as a job (`ci.yml`'s `goat-zenoh-portal-test`) | not built: listed as `ci-only` |

## Actions cache

GitHub keeps at most 10 GB of Actions cache per repository. Past that, it evicts the least recently used entries, and it evicts any entry not read for seven days. A cache saved on a pull request's ref (`refs/pull/<N>/merge`) or a merge-queue branch (`gh-readonly-queue/main/...`) can be read only from that ref. A cache saved on `main` can be read by every pull request and every queue entry. So a cache saved anywhere but `main` is read at most by the later runs of one pull request, and it pushes `main`'s caches out of the budget.

| Part | Status |
|---|---|
| `ci.yml` `rust` saves it on `main` (`Swatinem/rust-cache` with `save-if: github.ref == 'refs/heads/main'`); `rust-build` restores it on pull requests and queue entries (`shared-key: rust`, the same key) and saves none. The copy is about 1.07 GB. | built |
| `ci.yml` `bats-bash32`: `actions/cache/restore`, then `actions/cache/save` on `main` only. | built |
| `quality-rust.yml` `crap` and `mutants-scope`, nightly and by `workflow_dispatch`: the tool binaries. `crap` restores `rust-code-analysis-cli` and `cargo-llvm-cov` with `actions/cache/restore` and saves them on `main` only; `mutants-scope` restores and saves `cargo-mutants` with `actions/cache`, from the ref the run is on (`main` for the nightly). | built |
| `goatbuilder-pr.yml` `macos` and `linux-arm64`: restore on pull requests; save from the nightly run on `main`. | in the pull request that moves the macOS suite to `crates/` changes and nightly |
| `actions-cache.yml` `rust`, nightly and by `workflow_dispatch`: the job id, toolchain and workspaces of `ci.yml`'s `rust` job, so the same cache key. It restores `main`'s cache, which keeps it from aging out, and rebuilds and saves it when it is gone. | built |
| `actions-cache.yml` `budget`: `ops/ci/check-actions-cache-budget.py` fails when the repository's usage reaches 8 GB or `main` holds no `v0-rust-rust-` cache, and prints the listed entries by ref. A red nightly run is the warning. | built |
| Go: `.github/actions/setup-go-main-cache`, used by every `setup-go` step that caches except those in the next row. It runs `actions/setup-go` with its own cache off, because `setup-go` has no restore-only mode, and keys the Go module and build caches on the OS, the architecture, the Go release and a hash of the blob ids of every `go.mod` and `go.sum` in the repository. So every job on every ref asks for one entry per Go release (the action accepts and ignores `cache-dependency-path`, which two callers still pass), about 0.6 GB compressed for all 19 modules (measured locally: 355 MB of downloads, 168 MB of build cache for the 17 that compile without generated code). Every job restores only, falling back to the newest entry `main` saved for the same Go release after a `go.mod` or `go.sum` changed. The one saver is `actions-cache.yml`'s `go` job (`save: 'true'`), for Go 1.26.12 and `stable`: on `main` it restores the exact key only, runs `go mod download` and compiles the packages and tests of every module, and saves when the key was missing. It runs nightly, by `workflow_dispatch`, and on a push to `main` that changes a `go.mod` or `go.sum`; the nightly restore keeps the entry from aging out. `ops/ci/check-go-cache-savers.py`, run by `tests/test_check_go_cache_savers.py`, works out each caller's runner OS, architecture and Go release (matrix legs, a step `if:` on a matrix value, `go-version-file`) and fails when no saver covers one and its `UNCACHED` table does not name it. One job is uncached on purpose: `admit-audit-image.yml` `fips-probe`, Go 1.27.4 (the image's toolchain), 99 runs in the 30 days to 2026-12-12, where a cache saves about 20 s of build. `netbird-mgmt-fips-image.yml` `probe` calls the action on its amd64 leg only. | built |
| `snitch.yml` and `relay-probe.yml`: `actions/setup-go` with its own cache, which saves on a pull request when its key is missing. | not built |
| `deploy-e2e` cargo cache, one, in its `build` job, and the `vm-types` build jobs' cargo caches: restored everywhere; a run on `main` saves each (the jobs that run scenarios take the build job's binaries and keep no cargo cache). `acl-assertions` cargo cache: restored everywhere; a push to `main` that changes the job's inputs saves it. `goatbuilder-pr.yml` `host` job's released-binary cache: restored only; `goatbuilder-cache.yml` fetches the binaries on `main` when their pin files change and saves them under the same key. | built |
| `federation-e2e` and `vm-types` cargo caches, the `goat-cli-pr` `host` cargo cache, and the Code Quality scan's `codeql-dependencies`: saved on pull requests. | not built |

**Measured** on 9 December 2026 (Actions cache API and job logs):

- Usage was 10.4 GB in 76 active entries at 14:00 UTC and 9.7 GB at 15:10 UTC. In the 15:10 list, `setup-go` entries on pull-request refs held 3.7 GB, `deploy-e2e` cargo caches 1.0 GB, `acl-assertions` 0.5 GB, and the Code Quality scan's `codeql-dependencies` 0.5 GB per pull request. At 15:10 `main` held no Rust cache: its two copies of 14:40 had been evicted.
- On merge-queue run 48292436473, `rust` logged `No cache found` and built cold. Afterwards the queue branch held its own 1.07 GB copy, which no other ref can read. `bats-bash32` missed and saved on the queue branch.
- On pull-request run 48307597178, while `main` held its copy, `rust` logged a full match on `v0-rust-rust-Linux-x64-e198e085-ceee65fc`, and every `go-vuln` job hit its `setup-go` key.

## The rust job in shards

Built and tested in one runner, as `ci.yml`'s `rust` job once did, both Rust workspaces took 19 to 30 minutes on a pull request (median about 25, eight successful runs on 2026-12-10), and nearly all of it was the tools workspace's tests: in run 48482591868 its build took 1 min 10 s, compiling its tests 2 min 23 s, and running them about 25 minutes.

Built and required through `ci-result`: two jobs, on the condition `needs.changes.outputs.rust == 'full'`:

- `rust-build` restores the cache `rust` saves on `main` (`Swatinem/rust-cache` with `shared-key: rust`, saving nothing), builds both workspaces, runs their doctests (`cargo test --doc`, which cargo-nextest does not run), the i18n floor check and the tutorials' rehearsals, and archives each workspace's test binaries with `cargo nextest archive`. cargo-nextest comes from its GitHub release, checked against the SHA-256 the workflow pins (`ops/ci/install-cargo-nextest.sh`).
- `rust-test`, three shards, each downloads the two archives and runs one hash partition of each workspace's tests (`--partition hash:<n>/3`, so a test stays on the same shard from run to run), compiling nothing. Each archive is unpacked into its own workspace, so its `target/` is where `rust-build` compiled it: a test names a binary by the path compiled into it (`target/debug/goatbuilder`), and unpacked anywhere else 243 of shard 1's 1,411 tests failed (run 48488441262). Each shard also makes `target/tmp`, the `CARGO_TARGET_TMPDIR` some tests write in, which cargo makes when it builds and the archive does not hold. The relay workspace skips the source-IP steering test, as `goat-relay.yml` does. On a pull request where `goatbuilder-pr.yml`'s `host` job runs its tests in full (its `changes` job matches and `ops/ci/goatbuilder-pr-scope.sh` answers `full`), the tools workspace leaves out the tests that job runs: goatbuilder's library, binaries and 41 named test targets, and five whole packages, read from that workflow into `ops/ci/goatbuilder-pr-tests.txt`, which `ops-ci-guards` checks is current (`ops/ci/goatbuilder-pr-tests.py --check`). The merge queue and pushes run every goatbuilder test in the archive, so a goatbuilder test that fails on a pull request still fails its queue entry while `goatbuilder-pr-result` is not a required check. On a pull request and in the queue the tools archive holds only the packages the change reaches (the `changes` job's `tools` output; [ci-economy.md](ci-economy.md), change 2); a push to `main` archives the whole workspace.

cargo-nextest runs each test in its own process. Run locally from the archive on main at 3f3e7cd17, the tools workspace's first shard passed every test (1,411 run, 1,411 passed).

`ci-result` takes `rust-build` and `rust-test` in place of `rust` (built), after the shards ran green in 37 to 39 merge groups on 2026-12-10; a failing shard fails the matrix job, so `ci-result` fails with it. `rust` runs only on a push to `main` that changes the cache's key, in its cache mode: it builds both workspaces and compiles their tests without running them, so the cache it saves holds what `rust-build` restores (built). On a pull request and in the merge queue it no longer runs beside the shards; that saved 63.2 runner-minutes per merged pull request (43.9 on pull requests, 19.3 in the queue), measured over every `ci.yml` run from 2026-12-11 17:00Z to 2026-12-12 17:00Z. The required checks themselves do not change: the ruleset names `ci-result`.

## Adding a required gate

A new required gate is proven by a tagless clone and a `workflow_dispatch` run before its pull request merges. A check the ruleset requires holds every queue entry, so a gate that passes only in its author's checkout stops the whole queue.

- **Tagless clone.** Run the gate's command in a fresh clone that has no tags (`git clone --no-tags https://github.com/USAREUR-AF/goatcore.git`, then check out the pull request's head). `actions/checkout` fetches no tags by default, so a gate that reads a release tag, for example to compare against the last release, must fetch that tag itself; the tagless clone shows whether it does.
- **`workflow_dispatch` run.** The gate's workflow carries a `workflow_dispatch` trigger. Run it on the pull request's branch with `gh workflow run <workflow>.yml --ref <branch>`, and link the passing run in the pull request. GitHub dispatches only a workflow whose file is already on the default branch, so a new required gate is a job in a workflow already on `main`, as `contract-gates-result` is in `contract-gates.yml`.

- **In CI.** `.github/workflows/tagless-clone.yml` runs goatbuilder's whole test suite, its gate tests included, in a depth-1 checkout with no tags: nightly on `main`, by `workflow_dispatch`, and on a pull request that changes `crates/goatbuilder/tests/` or the workflow. It first checks that the clone is shallow and holds no tag. A gate test that needs a release tag skips there with a notice (`crates/goatbuilder/tests/pins_compat.rs` prints `pins_compat: skipped`, and the workflow checks for it), and runs with the tags in its own `contract-gates.yml` job, which sets an environment variable that makes a missing tag a failure. The `ops/ci` guards already run in a tagless shallow checkout: `ops-ci-guards` in `ci.yml` uses `actions/checkout`'s default.

The gate becomes required when it is added to the `main-protection` ruleset, after its pull request merges.

## GitHub Code Quality runs CodeQL a second time

`codeql.yml` is the CodeQL analysis configured in this repository ([codeql-coverage.md](codeql-coverage.md)). GitHub's default code-scanning setup is off (`gh api repos/USAREUR-AF/goatcore/code-scanning/default-setup` reports `not-configured`). GitHub Code Quality is on. It is configured in the repository settings, not in a file here, and runs as the dynamic workflow `CodeQL - Code Quality` (`dynamic/github-code-quality/codeql`). That workflow runs CodeQL again on every pull request's head, for Go, Java/Kotlin, JavaScript/TypeScript and Python. `gh api repos/USAREUR-AF/goatcore/code-quality/setup` reports `configured`, with a weekly schedule.

**Measured** (9 December 2026, Actions API): from 2 to 8 December, `CodeQL - Code Quality` ran 3,405 times and `codeql.yml` 3,778 times. A sample of 40 completed Code Quality runs from 8 December averaged 8.1 job-minutes, in four jobs (`Analyze (go)`, `Analyze (python)`, `Analyze (java-kotlin)`, `Analyze (javascript-typescript)`). That is about 27,600 runner-minutes a week (estimate: run count times sampled mean). Its CodeQL dependency cache is saved under a pull request's head ref (`codeql-dependencies-1-Linux-go`, 528 MB, on `refs/pull/<N>/head`), which only that pull request can read.

**Designed, not built.** Code Quality is turned off, and `codeql.yml` remains the only CodeQL run. Its security results keep their gates (the CodeQL rulesets in [codeql-coverage.md](codeql-coverage.md#merge-protection)); the managed Code Quality policy designed there (`.github/rulesets/hosted-code-quality.json`) evaluates Code Quality's own results, so it is not imported, and codeql-coverage.md says so. The change is a repository setting, made by an owner of the repository. The code-quality setup endpoint mirrors the code-scanning default-setup endpoint, so the change is expected to be:

```bash
gh api -X PATCH repos/USAREUR-AF/goatcore/code-quality/setup -f state=not-configured
```

The same switch is under Settings, Code security, Code quality. After the change, `gh api repos/USAREUR-AF/goatcore/code-quality/setup` reports `not-configured`, and `CodeQL - Code Quality` stops appearing on pull requests.

## A failing check shows as failing

A check whose failure is turned into a pass says nothing, and reads as a clean result. Built for two that did:

| Check | Before | Now |
|---|---|---|
| `trivy-advisory.yml` | `continue-on-error` on the job: a scan that errored or a report that could not be read showed green | Findings stay advisory (`ops/scripts/trivy-scan.py` exits 0 and reports them; an unpullable curated image is a warning). A scan or report error exits 1 and fails the job |
| `enrollment.yml`, golangci-lint with the strict config | `continue-on-error` on the step: it printed 34 findings and failed on every run, shown green | On a pull request it reports only findings in the changed lines (`only-new-issues`) and fails on them, so the debt cannot grow; the 34 are paid down in their own changes |

## One build job per end-to-end workflow

An end-to-end workflow builds each binary it tests once, in a build job, and hands it to the jobs that run it as an artifact (`actions/upload-artifact`, `actions/download-artifact`, kept one day). A job that runs a scenario installs no Rust toolchain, restores no cargo cache and runs no `cargo build`. An artifact keeps no file mode, so each consumer marks the binaries executable. The build job's cargo cache is restored everywhere and saved from main only, as in "Actions cache" above. The build is release where a binary leaves the runner or the checkout (a debug goatbuilder reads its message catalogs from the checkout path it was built in), debug where every job that runs it checks out to that same path.

| Workflow | Build job | Status |
|---|---|---|
| `federation-e2e.yml` | builds goat, goatbuilder and the host image once ([ci-results-follow-inputs.md](ci-results-follow-inputs.md), rule 2) | built |
| `vm-types.yml` | `build` (amd64): goat and goatbuilder in release, for every amd64 VM type and fed-peering; `build-arm64`: goatbuilder in release on `ubuntu-24.04-arm`, for the arm64 types | built |
| `deploy-e2e.yml` | `build`: goatbuilder and goat in debug, for the hermetic and release-file jobs and the goat suite | built |
| `partition-harness.yml` | none: each job's `ops/postgres/spock/ci-image.sh ensure` pulls the published postgres-spock image while its inputs are unchanged and builds only when they changed | not a per-job build |

The arm64 VM types run on GitHub's arm64 runner (`ubuntu-24.04-arm`), so the VM's architecture is the runner's: `ops/e2e/vm/vm.sh` runs it under KVM where the runner has a usable `/dev/kvm`, and emulated where it has none, as on that runner today (no `/dev/kvm`, `ops/e2e/vm/README.md`); each run record's `accel` says which.

## Rules for writing a workflow

A new workflow, and every line you add to an existing one, follows these five rules ([ADR 1246](../adr/1246-workflows-pin-actions-and-start-read-only-releases-carry-signatures-and-provenance.md); W5 is ADR 1324 decision 8). OpenSSF Scorecard reads each of them; [openssf-scorecard.md](openssf-scorecard.md) has the result per check.

| Rule | What it requires | Why |
|---|---|---|
| W1 | Every external action is referenced by its full 40-character commit SHA, with the version in a trailing comment: `uses: actions/checkout@<40-character SHA> # v4.2.2`. The commit is reachable from a tag of that action or from its default branch: a commit only on another branch, or only in a fork, is not. A local action or reusable workflow (`uses: ./...`) needs no pin. | A tag or a branch can be moved to different code after review. A commit SHA cannot. |
| W2 | Every workflow declares `permissions` at the top level. The default is `contents: read`. | A workflow with no declaration receives the repository's default token, which can hold write scopes that no job uses. |
| W3 | A write scope (`contents: write`, `packages: write`, `id-token: write`, `attestations: write`, `pull-requests: write`, `security-events: write`) is declared on the one job that needs it, and never at the top level. | A step in another job of the same workflow then cannot use that scope. |
| W4 | Under `pull_request_target`, a checkout step takes no `ref` from an event expression (`github.event.pull_request.*`). Check out with no `ref`, which gives the base branch, and never build or run the pull request's code. | A `pull_request_target` run holds the base repository's token and secrets. A `ref` from the event can point that run at code its author controls. |
| W5 | Every `cargo build`, `test`, `clippy`, `check`, `run`, `doc` and `bench` passes `--locked`. Go builds run with `GOFLAGS=-mod=readonly`, and `go mod verify` follows the build. | A build then uses exactly the dependency versions the committed lock file names. Without `--locked`, cargo resolves a newer published version when the lock file and a manifest disagree, which is how a malicious release that is minutes old enters a build. |

How to follow each rule:

- **W1.** Find the commit a version tag points at with `gh api repos/<owner>/<action>/commits/<tag> --jq .sha`, and write the tag in the comment. Dependabot moves the SHA and the comment together when the action publishes a new version. An action that versions itself by branch rather than tag can rebuild those branches and leave a pinned commit on no branch. Pin such an action to a commit of its default branch, with the version as an input (`dtolnay/rust-toolchain@<master SHA> # master` with `toolchain: 1.100.0`).
- **W2 and W3.** A top-level `permissions` block sets every scope it does not name to `none`. A job that needs more declares its own `permissions` with every scope it uses, `contents: read` included. A job that pulls from the package registry, for example through `.github/actions/apt-failover`, declares `packages: read`. A job that calls a reusable workflow grants every scope the called workflow asks for; `ops/ci/check-reusable-workflow-permissions.py` refuses a caller that grants less.
- **W5.** A lock file that disagrees with its manifest fails the build with `--locked`; regenerate it with `cargo update -p <crate>` and commit it. `cargo nextest run --archive-file` builds nothing and takes no `--locked`. A Dockerfile that builds an upstream source tree with goat's patches (the Zenoh images) is outside W5, because the patches change that tree's manifests.
- **W4.** `leak-gate.yml` checks out with no `ref` and keeps that trusted base-branch scanner throughout the run. It passes `github.event.pull_request.base.sha` through `env:` as a comparison input and fetches missing commits without checking them out. `agent-references.yml` also checks out with no `ref` and keeps that tree; it fetches the pull request's base branch by name and reads the commits and lines the head adds to the branch's current tip. `contributor-trust.yml` checks out `github.base_ref`, the base branch by name. `commit-identity.yml` and `dco.yml` check out `main` by name, sparse, only the check's own directory, and read the pull request from the API. The pull request's head is fetched as data for the scan and is never executed. These checkouts keep no credentials (`persist-credentials: false`), and the repository can be private, so each later fetch reads the job's read-only token for that one command: `GH_TOKEN: ${{ github.token }}` in the step's `env:` and `git -c credential.helper= -c credential.helper='!gh auth git-credential' fetch ...`. The token is never written to the git config. A step whose script reads blobs from a blobless checkout (`filter: blob:none`) sets the same two helpers through `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_<n>` and `GIT_CONFIG_VALUE_<n>` in its `env:`, so that git fetches each blob it reads on demand.

Status of the rules on `main`:

| Rule | Status |
|---|---|
| W1 | Built in every external action reference, and `.github/dependabot.yml` keeps the pins current through its `github-actions` entry. See [`.github/ACTION-PINS.md`](../../.github/ACTION-PINS.md). |
| W2, W3 | Built in every workflow. Write scopes stay on the jobs that need them. |
| W5 | Built in every cargo command under `.github/` and in the `go` job of `ci.yml`. No check refuses a new cargo line without `--locked`. npm installs still run install scripts: designed, not built. |
| W4 | Built in the five `pull_request_target` workflows that check out code: `leak-gate.yml`, `agent-references.yml`, `contributor-trust.yml`, `commit-identity.yml` and `dco.yml`. `stable-guard.yml` runs no checkout under `pull_request_target`. |

`.github/workflows/workflow-lint.yml` runs on every pull request that changes `.github/`, and on main:

| Job | What it refuses | Status |
|---|---|---|
| `actionlint` | a workflow syntax or expression error, and a shellcheck warning or error in a `run:` step (style and info notes are not gated) | built |
| `zizmor` | a finding of medium severity or above: an unpinned action (W1), a workflow with no `permissions` (W2) or a write scope it does not use (W3), template injection, a `pull_request_target` or `issue_comment` trigger (W4), a cache restored into a job whose output is published | built |
| `pin-reachability` | an action pinned to a commit that is on no tag and not in its repository's default branch (`ops/ci/check-action-pins-reachable.py`). It settles a commit with `git ls-remote`, then a blobless fetch of the default branch and the tags, and calls the compare API only when git cannot reach the repository; a cache file keyed action@SHA answers a known commit without a call. Nothing is exempt | built |

`.github/workflows/zizmor-nightly.yml` runs zizmor with its online audits every night on the default branch of every public repository of the organization (`ops/ci/zizmor-sweep.py`), so a pin that goes bad with no change in its repository (upstream rebuilds a branch and leaves the pinned commit on none, or moves a tag) is found the next morning, and a new repository is covered with no change anywhere. The sweep lists the repositories with one API call, fetches each one's `.github` and action files over git, and runs zizmor from each repository's root, so its own config applies. Only the online audits' findings (`impostor-commit`, `ref-version-mismatch`, `ref-confusion`, `known-vulnerable-actions`, `stale-action-refs`, `archived-uses`) count; the other findings are listed in the job summary for each repository's own pull-request lint. A failing repository opens one issue in goatcore, "zizmor's online audits fail on main: <owner/repo>", or a comment on it while it is open; a clean night closes it; there is never a second one. Built; measured over the 40 public repositories on 2026-12-10: 39 clean, octo-pod with 15 online findings, 42 to 72 REST calls a run.

`.github/workflows/action-pins-report.yml` reports, every Monday, every action pinned by commit across the organization's public repositories (forks included, archived ones left out), grouped by action, with each commit's reachability and any version comment pinned to different commits (`ops/ci/action-pins-report.py`; job summary and artifact). One API call lists the repositories; the rest is git. It is a report: each repository's `pin-reachability` job is the gate. Built.

An accepted zizmor finding carries its reason where it is accepted. A rule accepted for the whole repository is disabled in `.github/zizmor.yml` with the reason beside it: `artipacked` (no step uploads the checkout or `.git`) and `secrets-inherit` (every caller passes secrets to the in-repository `_image-build.yml`). A single accepted finding is marked on its line with `# zizmor: ignore[<rule>] <reason>`, as on each `pull_request_target` trigger in the table below. A job whose output is published (a release asset, a released library) restores no build cache.

`.github/workflows/dependency-review.yml` fails a pull request that adds a dependency with a high or critical advisory. It runs when a manifest, a lock file or a workflow changes. Built.

`.github/dependabot.yml` proposes updates weekly for actions, base images, every Cargo workspace with a `Cargo.lock`, every Go module, every npm `package.json` and every Python `requirements*.txt` or `pyproject.toml`, each after a seven-day cooldown. Zenoh's crates and its Python and TypeScript clients, and `aws-lc-fips-sys`, are left to `ops/upstream/upstream.py`. The three workspaces that build with aws-lc-rs `fips` (`ops/grant-crypto/keyd`, `ops/grant-crypto/sdk`, `ops/zenoh/pqc-image/fips-probe`) have a cargo entry of their own that also leaves `aws-lc-rs`, `rustls` and `rustls-webpki` to `upstream.py bump aws-lc-fips`: the pin of record (`ops/upstream/deps/aws-lc-fips.yaml`) moves them as one set, and a grouped bump of `aws-lc-rs` alone resolves an `aws-lc-fips-sys` no certificate names. Built.

Before you push a workflow change, run the same tools on your checkout, and Scorecard:

```bash
SHELLCHECK_OPTS=--severity=warning actionlint .github/workflows/*.yml
zizmor --min-severity medium .
scorecard --local=. --checks=Pinned-Dependencies,Token-Permissions,Dangerous-Workflow --show-details
```

## Code owners on sensitive paths

A person reviews only a change that can reach a secret, publishing or signing (ADR 1324 decision 2).
`CODEOWNERS` gives the `goat-owners` team (four members) these paths and no others:

- `CODEOWNERS` and `.github/dependabot.yml`;
- `ops/upstream/`, the upstream intake tool and its manifests, and `.github/workflows/upstream-pins.yml`,
  which checks them;
- `ops/pins/fleet-pins.yaml` and `ops/pins/lite-pins.yaml`, which hold the third-party image digests;
- the signing and deploy-verification code: `crates/goatbuilder/src/update/`,
  `crates/goatbuilder/src/provenance_claim.rs`, `.github/actions/attest-image/`;
- each workflow that runs a job in an environment, reads a secret other than `GITHUB_TOKEN`, asks for
  `packages: write`, `id-token: write`, `contents: write` or `attestations: write`, runs on
  `pull_request_target` or `workflow_run`, creates or edits a release, attests, or signs: 46 files today,
  each named on its own line;
- the code a job holding a secret or a write scope runs: all of `.github/actions/`, the scripts of the
  `pull_request_target` checks (`.github/leak-gate/`, `.github/dco/`, `.github/contributor-trust/`), and
  each script such a job calls, named one by one;
- `ops/ci/check-sensitive-workflows-owned.py`, the check below.

`CODEOWNERS` matches paths, not contents. `check-sensitive-workflows-owned.py`, run by the
`sensitive-workflows-owned` job of `upstream-pins.yml` on every pull request and merge group, fails when a workflow that
does one of the things above has no line of its own in `CODEOWNERS`; when a job of such a workflow that
holds a secret, a write scope or an environment (every job, under `pull_request_target`, `workflow_run` or
a workflow-level write scope) runs a local action or a script that `CODEOWNERS` does not own; and when a
line names a workflow that no longer exists. A workflow that starts to publish therefore fails until it is listed, and the listing
needs an owner's review. Every other change under `.github/` is reviewed by the automated reviewer,
zizmor and actionlint (`workflow-lint.yml`), not by a person.

With the `main` ruleset's "require review from code owners" on and its approval count left at 0, a pull
request that changes an owned path needs one approving review from a member of `goat-owners` who is not
its author; any other pull request merges as before. Measured over the 30 days to 10 December 2026, 191 of
the 2,376 commits merged to `main` touched an owned path, about 6.4 approvals a day.

The same check refuses a job of every workflow with a write scope, owned or not (and any job under
`pull_request_target`, `workflow_run` or `workflow_call`), that checks out without
`persist-credentials: false`: the job's
token would otherwise sit in `.git/config` for every later step to read. A step that pushes is given the
token for that one command (`git -c credential.helper='!gh auth git-credential' push`, with `GH_TOKEN`
on the step), as `stable.yml` and `rc-validate.yml` do; `peter-evans/create-pull-request` takes its own.

Status: built. `CODEOWNERS`, the check and its workflow, and both ruleset settings: the `main-protection`
ruleset (26675757) requires review from code owners, and requires `sensitive-workflows-owned` as a check
pinned to the GitHub Actions app.

## Which workflows may run on `pull_request_target`

Since 2 December 2026, GitHub blocks `pull_request_target` workflows in public repositories unless a GitHub Actions event policy allows them. An organization Actions policy allows the event in every repository of this organization, for these workflow files alone:

| Workflow file | What it reads from the pull request |
|---|---|
| `agent-references.yml` | the changed files, commit messages and commit author and committer, fetched as git objects. Built: `ops/ci/check-no-ai-commit-credit.sh` refuses a commit that names or credits an AI or bot (ADR 1334) |
| `commit-identity.yml` | commit metadata and comments, from the API |
| `contributor-trust.yml` | the author and the changed paths, from the API |
| `credential-scan.yml` | the added commits, fetched as git objects and read by gitleaks |
| `dco.yml` | each added commit's author and message, from the API. Designed: an owner adds it to the policy; until then GitHub does not run it |
| `leak-gate.yml` | the added lines, the commit messages, the commits' authors, committers and person trailers (sign-off, co-author and the like) that `main`'s history does not already show, the title, the body and the branch name |
| `stable-guard.yml` | nothing: it closes a pull request opened against `stable` |
| `verified-commits.yml` | each commit's signature verification, from the API |

`credential-scan.yml` and `verified-commits.yml` live in the organization's `.github` repository and run through an organization ruleset. goatcore keeps its own repository policy as well.

The reason is rule W4: each of these files runs its checks from the base branch or from goatcore `main` and reads the pull request only as data. None checks out, builds or runs the pull request's code while it holds a secret or a token that can write. A pull request that adds a `pull_request_target` workflow under another name gets no run from it until an owner adds the file to the policy. An owner adds it only after reading the workflow and the scripts it runs against W4.

**Built:** the policy, in the organization's Actions settings.

## DCO sign-off on every commit

**Built:** `dco.yml` runs `.github/dco/check.py` from `main` under `pull_request_target` and `merge_group`. For every commit a pull request adds, it reads the author and the message from the API (`compare/<tip of the base branch>...<head>`, so a commit the base branch already has is not read again) and requires a `Signed-off-by:` trailer whose name or address is the commit author's. The trailer must sit in the message's trailer block, the last paragraph as `git interpret-trailers --parse` reads it; a sign-off quoted in the body does not count. Merge commits are read like any other. The job fails on a commit without one, names it, and says how to add the sign-off (`git rebase --signoff origin/main`). It exits 2, never 0, when it cannot read the whole commit list, finds no merge base, or counts more than 250 commits.

| Rule | What it does | Why |
|---|---|---|
| Runs from `main` | The checkout takes `ref: main`, sparse, `.github/dco` only, and the pull request's code is never checked out or run. | A pull request cannot edit its own gate (W4). |
| Looks forward only | A commit whose committer time is before `.github/dco/effective-from.txt` is not read. | Pull requests already open are judged on what is pushed to them afterwards, as `commit-identity` does. |
| One exemption | A commit whose GitHub author is `dependabot[bot]`, in a pull request `dependabot[bot]` opened. The same automation list as `contributor-trust`. | Dependabot cannot sign off. The same identity in anyone else's pull request is read like any other commit. |
| Not a commit | Comments on documentation and issues are not commits, so the check never sees them. | CONTRIBUTING.md exempts them from the DCO. |

**Measured:** `tests/test_dco.py` covers the trailer rule, the exemption and its scope, the effective-from time, and the failure paths (a short commit list and an API error never pass).

**Not built:** `dco` as a required check. That is a change to the `main-protection` ruleset, made by an owner.

## Leak-gate on edits to older pull requests

**Built:** `leak-gate.yml` runs the scanner from its trusted base-branch
checkout, including when a title or body edit triggers the workflow. The
recorded base and head remain the inputs to the diff and commit-message scan.
Moving the working tree to an older recorded base would replace the scanner
with a version that may not support the current workflow's arguments, such
as `--messages` and `--text-env`.

**Measured:** `tests/test_leak_gate_workflow.py` runs the workflow's shell
steps against synthetic local repositories with an older scanner at the
recorded base, a newer trusted scanner, and a PR that replaces the scanner.
A closing reference passes, matches in added lines, messages, title, body
and branch name fail without printing the matched value, and a missing
needle list fails closed. Missing commits are fetched, the trusted checkout
stays in place, and the PR's scanner never runs. These local results do not
establish a passing hosted recheck of an existing PR after merge.

## Rust formatting of the tools workspace

The `rust-build` job in `ci.yml` runs `cargo fmt --check` in `crates/` (the `goat` and `goatbuilder` workspace) before it builds, with the toolchain every workflow pins ([ADR 0707](../adr/0707-rust-toolchain-pinning.md)) and rustfmt's default settings: there is no `rustfmt.toml`. Built. To fix a red step, run `cargo fmt` in `crates/` with that toolchain and commit the result.

## Every ops/ci script is run by something

`ops/ci/check-ci-scripts-wired.py` refuses an `ops/ci/check-*`, `ops/ci/test-*` or `ops/ci/test_*` program that nothing invokes. Built. An invocation is one of:

- a step's `run:` script, or a `with:` value handed to a reusable workflow (job level) or to a local composite action (step level), in `.github/workflows/*.yml`; another action's `with:` (a path to upload, a file to lint) runs nothing;
- the `run:` steps of a local composite action a workflow `uses:`;
- a suite under `tests/` (run by `ci.yml` through `bats tests/` and pytest);
- a `Makefile` target that one of these runs with `make <target>`;
- a program under `ops/` that is itself invoked, followed transitively, so a wired script that calls a sibling wires the sibling.

Only code counts. Comments, Python docstrings, Markdown and text files, data files (under `tests/` too: a YAML or JSON fixture is not a test program), and workflow keys other than `run:` and `with:` (a `paths:` filter, a step name) are dropped before names are searched, so a gate that is only mentioned is reported as unwired. `--report` prints each script with the caller that first invokes it; `--self-test` proves each kind of invocation and each kind of mere mention on fixtures.

`ops/ci/ci-scripts-wired-allowlist.txt` lists the files that cannot run in this repository's CI today, grouped by reason, one line of reason per file where its section does not say enough:

- **Needs a live host or a NetBird API token**, or is deployed by a role and runs on a host.
- **Runs against a goatnet's environment repository.** Its group_vars, doors, Terraform roots, overlay pins or assembled tree are never in this repository, so on this tree the check refuses or passes over nothing.
- **Has its subject in another repository.**
- **Is an entry point for a check a workflow already runs** under another name.
- **Fails on `main` on a real defect.** Each is wired once the defect is fixed; the line names the defect.

The list is shrink-only. Wiring a listed file makes its line stale, and the check refuses until the line is removed. A new script that nothing runs fails on its own pull request.

## Only the public repository publishes

**Status:** built. Pull requests, their CI and the merge queue run in a private copy of this repository. The public `USAREUR-AF/goatcore` receives every merge to `main` and every tag, and only it publishes: image pushes to ghcr.io, GitHub releases and their assets, cosign signatures, attestations and SBOM uploads. Clients verify release signatures and attestations against this public repository's workflow identities, so anything signed in the copy would be refused.

The public repository sets the Actions variable `GOAT_PUBLISH` to `true`. The private copy leaves it unset. Every publishing step carries `vars.GOAT_PUBLISH == 'true'`, joined with `&&` to the conditions it already has. The gate goes in the step's `if:`, in its job's `if:`, or in a workflow or job `env` value that the step's condition reads (`SIGN` in the release workflows). A `docker/build-push-action` step keeps building and takes the gate in its `push:` value, or in `push=` inside its `outputs:`. In the copy, builds and tests run unchanged and nothing is published.

`ops/ci/check-publish-gated.py` refuses an ungated publishing step in `.github/workflows/`. It runs in the `ops-ci-guards` job of `ci.yml`. A publishing step is one that:

- pushes with `docker/build-push-action`;
- uses `softprops/action-gh-release`, `actions/attest`, `actions/attest-build-provenance`, `actions/attest-sbom`, `actions/deploy-pages` or `./.github/actions/attest-image`;
- uses `./.github/actions/attest-asset-sbom` without `attest: false`;
- runs `gh release create|upload|edit|delete`, `cosign sign|sign-blob|attest|attest-blob|copy`, `docker push`, `docker buildx imagetools create`, or `oras|crane|skopeo push|copy|tag`.

`--self-test` checks the verdict on 21 planted workflows, gated and ungated.

## python-tests in shards

**Status:** built, required through `ci-result`. `ci.yml` job `python-tests-shards` runs the repository's pytest suite in three jobs, `python-tests (shard 1 of 3)` to `(shard 3 of 3)`, and `ci-result` needs it: a failing shard fails the matrix job and with it `ci-result`, in a merge group as on a pull request. Measured over 24 hours of merge-queue runs on 10 Dec 2026: the slowest shard finished at p50 12.6 / p90 16.6 minutes, the single job they replace at p50 24.9 / p90 30.7. On three runs (pull requests 48997622820 and 48996912531, merge group 48996011989) the shards and the single job passed, skipped and ran the same tests (4,332 / 32 / 925 subtests; 4,359 / 32 / 931; 4,360 / 32 / 931), with the same deps, CA mint and far-end steps and the same 30 pytest arguments; the single job is removed. That saved up to 68.5 runner-minutes per merged pull request (43.4 on pull requests, 18.7 in the queue, 6.4 on pushes), measured over every `ci.yml` run from 2026-12-11 17:00Z to 2026-12-12 17:00Z.

Each shard collects the whole suite (`pytest --collect-only`, about 4 s) and runs only its own test files: `ops/ci/pytest-shard.py` deals whole files, largest first by test count, to the shard holding the fewest tests so far, so a file's fixtures run once and every collected file is in exactly one shard (`tests/test_pytest_shard.py`). Each shard runs its files with `pytest -n auto --timeout=300 --timeout-method=signal` (pytest-timeout 2.4.0): a test that runs past five minutes fails as an ordinary pytest failure, with its traceback through the frame it hung in, and the shard goes on. The signal method raises in the xdist worker's main thread, so a test stuck in C code that never returns to Python is not interrupted; for that, the pytest step is bounded at 26 minutes, under the job's 30 (shard 3's step has run to 17 minutes on main), and writes its output to a file that the next step prints (`if: always()`), so the shard keeps its log. A job that reaches its own bound keeps none. No test sets its own `SIGALRM` or interval timer, which the signal method would replace. The CA mint step runs in shard 1 and the two far-end files, which must not share a host with other tests, in shard 2, each once.

Measured before (`python-tests`, ten successful CI runs on 10 Dec 2026): the job took 17.6 to 26.9 minutes, of which the pytest step 16.6 to 25.8 and dependencies about a minute.

Measured side by side on one commit (CI run 48487845865, all four jobs started together): `python-tests` took 22m39s (pytest 19m26s); the shards took 8m27s, 10m09s and 15m33s (pytest 5m21s, 7m13s and 12m41s), so the python result arrives 7m06s sooner, and runner time rises from 22.7 to 34.2 minutes because each shard installs the dependencies (about 2m40s each). The shards ran exactly the single job's tests: 1267 + 1271 + 1264 = 3802 passed, 13 + 6 + 13 = 32 skipped and 291 + 160 + 207 = 658 subtests passed, against 3802, 32 and 658. Dealing files by test count leaves shard 3 at 2.4 times shard 1's pytest time; splitting by measured file time is for the change that makes the shards required.

## A security fix names its pin move

A security-property fix reaches a goatnet only when `ops/pins/fleet-pins.yaml` moves to the image built from it. `.github/workflows/pin-move-link.yml` runs `ops/ci/check-pin-move-link.py` on every pull request (opened, edited, new commits) and warns when a pull request builds a security-property fix and does not name the pull request that moves the pin. Built, advisory: the warning is an annotation and a job-summary line, and the check never fails a pull request.

| Question | How the check decides |
|---|---|
| Is it a security-property fix? | The title's Conventional Commit scope is `sec` or `security` (`fix(sec): …`, `fix(sec-tls): …`), or the title or body names ADR 1302 or ADR 1305. These are the patterns the hourly built-vs-pinned check reads from commits on `main` ([sbom-and-provenance.md](sbom-and-provenance.md), section 6); `tests/test_pin_move_link.py` holds the two to the same patterns |
| Does it build a pinned image? | It changes the image workflow of a component in `fleet-pins.yaml`, or a path in that workflow's `on.push.paths` filter, read with `image_workflow()` from `ops/release/graduate.py`. A workflow whose filter cannot be read counts only when the workflow file itself changes, and is named in the job summary. A component whose image workflow is in another repository is not counted |
| Does it name its pin move? | A body line that starts `Pin move: #<n>` or `Pin move: https://github.com/<owner>/<repo>/pull/<n>`, case ignored |
| Is it the pin move? | It changes `ops/pins/fleet-pins.yaml`; it needs no line |

It reads the title, the body and the changed paths from the event and from git, and makes no API call. Its tests are `tests/test_pin_move_link.py`. Designed: the check fails the pull request instead of warning, once it has run long enough to show how often it warns.

## Mutation and CRAP reports

**Status:** built, report-only. Each language's mutation score and per-function CRAP run nightly and on demand (`workflow_dispatch`), never on a pull request. No workflow below is a need of `ci-result` or a required check, so none can fail a pull request. A run judges the tree against the baseline committed beside its scripts; a score below the baseline, or a listed function whose CRAP rose, fails that nightly run. For Go and Python the failed run is the report; a red Rust run also opens an issue (below). A pull request that raises a baseline (after tests that kill more mutants) commits the new numbers in `baseline.json`. No check holds the committed baseline to improving: a pull request that edits `baseline.json` or a scope definition is held to it by review only (`CODEOWNERS`), and each language's ratchet script, which compares the baseline with the base branch's and refuses a looser one, is a local tool the author or reviewer runs; no workflow calls it, nor the modes that judge only a change's lines (Go: `quality.py crap --base`; Python: `measure.py changed`, `mutate.py changed` and `crap.py check --base`; Rust: `mutants.py diff` and `check --diff` against `diff_floor`). `mutants.py record` sets `diff_floor` to the lowest scope score at or over the current floor: a scope first measured under the floor keeps its own score as its floor and does not lower the floor every change's lines are held to (built). `mutants.py` removes its temporary directory, which holds cargo-mutants' copies of `crates/`, however a run ends: a normal exit, an error, `SIGINT` or `SIGTERM` (a cancelled job); on a signal it stops cargo-mutants first and exits 128 plus the signal number (built).

**A Rust scope is scored only when all its shards finished.** Built. `mutants.py scope` writes `finished.json`, the scope and the shard, when its run reaches its end, and `mutants.py check --scope` prints `NOT SCORED: <scope>: <why>` and fails when a shard of the split has none: a shard that failed or ran into its 300-minute limit can leave outcomes of only the mutants it got to. A recorded scope in which no mutant was caught or missed is not scored either. `mutants.py record` refuses both, so neither becomes a baseline. `mutants-scope-score` runs after a failed or cancelled shard, so one shard that did not finish costs the score of its own scope and no other.

**A nightly Rust run mutates only the scopes that are due.** Built. `mutants.py due` picks a scope that was never scored, whose files changed since its last score, whose definition in `baseline.json` changed (its files and filters, its package's `test_args`, the versions of Rust and `cargo-mutants`), or whose last score is 7 days old, so each scope is mutated at least once a week; a run on demand mutates every scope. `mutants.py score` judges a scope that was not due by its last score against today's floor and prints the date of that score, so a scope under its floor stays red while nothing in it changes. A due scope that did not finish is `NOT SCORED`, which is red, and stays due the next night. The last scores (`last-scores.json`) are an artifact of the newest run on `main`; when there is none, every scope is due. At most 15 shards run at once, so the run leaves runners for pull requests.

**A Rust function at 80% line coverage or more is printed and not red.** Built. `crap.py check` judges every function: one that `baseline.json` lists against its recorded CRAP, and one that it does not list against the threshold of 30. The baseline lists every function over 30 when it was measured, so an unlisted one over 30 is new, changed, renamed (the function, its type or its file) or has lost tests. Of both kinds, a function over its limit and under 80% coverage is a `FAIL` line and fails the nightly run; at 80% or more it is a `COVERED` line with the same numbers, in the job's log and in its `crap-check.txt`, and is not in the issue. So a rise in complexity alone, in a function whose tests keep it at 80%, turns nothing red. `crap.py check --base REF`, for a local check of one branch, judges an unlisted function only when its own lines changed against `REF`; the nightly run does not use it.

**A red nightly Rust run opens one issue.** Built. The `report` job of `quality-rust.yml` opens the issue "Nightly Rust quality run is red on main", comments on it while the nightly run stays red, and closes it on the first green one. The text lists each function with a `FAIL` line and its numbers, each scope under its score or not scored, and the run, and names the owning team, `goat-platform`; it assigns and mentions no person. It runs on the schedule only. As in "Merge queue" above, a team mention by `github-actions[bot]` notifies no one: whoever watches the repository's issues sees it.

**A program that a test starts with a cleared environment is counted.** Built. `.envs(coverage::profile())`, from `crates/goatbuilder/tests/common/coverage.rs`, follows each `env_clear()` in the tests of `goatbuilder` and `goat-cli` and hands `LLVM_PROFILE_FILE` on. Without it the lines the program ran read as not covered, and it writes `default_*.profraw` into its working directory.

| Language | Workflow | Schedule | Baseline | Scripts |
|---|---|---|---|---|
| Go | `quality-go.yml`: `mutation-full` (four shards) and `crap-full` | nightly 03:47 UTC | `ops/quality/go/baseline.json` (scopes in `scopes.tsv`) | `ops/quality/go/` (`mutate.sh`, gremlins; `crap.sh`, gocyclo and coverage; `quality.py` scoring, tested by `test_quality.py` in `crap-full`) |
| Python | `quality-python.yml`: `crap-full` (every test under coverage), `mutation` (every scope, sharded) and `mutation-check` | nightly 03:17 UTC | `ops/quality/python/baseline.json` (scopes in `quality.toml`) | `ops/quality/python/` (`measure.py`, `crap.py`, radon and coverage; `mutate.py`, cosmic-ray; their tests in `crap-full`) |
| Rust | `quality-rust.yml`: `crap` (workspace coverage, every function), `mutants-scope` (the scopes that are due, sharded), `mutants-scope-score` (every scope) and `report` (the issue) | nightly 02:37 UTC | `ops/quality/rust/baseline.json` (scopes and tool versions) | `ops/quality/rust/` (`mutants.py`, cargo-mutants; `crap.py`, rust-code-analysis and cargo-llvm-cov, self-test in `plan`) |

## Ephemeral self-hosted runners

The slowest jobs can run on a self-hosted runner pool instead of GitHub-hosted runners. The pool gives each job a fresh machine that is created for that job, takes it with a single-use runner registration, and is deleted when the job ends. Nothing is left on a machine between jobs, and a runner holds no credential beyond that registration.

| Part | Where |
|---|---|
| Opt in | A job sets `runs-on` to the one canonical expression in `ops/ci/check-self-hosted-jobs.py`. Today: `python-tests-shards` in `ci.yml` only ("python-tests in shards"), so with the variable set a merge group sends its three shards to the pool. `rust`, `go` and `python-and-ansible` measured slower on the pool and stay GitHub-hosted |
| Which machine | The pool, labels `self-hosted` and the value of the repository variable `GOAT_CI_POOL`, for push, merge group, manual and scheduled runs. Every pull request runs on `ubuntu-24.04`, from a fork or from a branch in this repository: pull requests start about twice as many `ci.yml` runs as merge groups and pushes together (941 against 518 on 10 Dec 2026), more than a small pool serves without making jobs wait. Fork pull requests also wait for a maintainer's approval (repository setting: approval for all outside contributors) |
| Kill switch | Delete the repository variable `GOAT_CI_POOL` (or set it empty): every opted-in job goes back to `ubuntu-24.04` on its next run. No workflow edit |
| Runner group | An organization runner group that admits this repository only |
| Who provides machines | The pool's operator, outside this repository. This repository holds no address, account or credential of it |
| Light jobs | A path-filter job (`changes`, `scope`), a family's result job and a guard that finishes in under two minutes and needs nothing the hosted image preinstalls beyond Python, Node, `pipx` and a C compiler set `runs-on: ${{ github.repository == 'USAREUR-AF/goatcore-private' && fromJSON(vars.GOAT_RUNNER_SMALL || '"ubuntu-24.04"') || 'ubuntu-24.04' }}`, the second form in `ops/ci/check-self-hosted-jobs.py`. In goatcore-private they run on the runners the repository variable `GOAT_RUNNER_SMALL` names (a JSON label list) for every event, pull requests included, and on `ubuntu-24.04` when it is unset. The expression enforces the repository: in public goatcore, a fork or any other repository it gives `ubuntu-24.04` whatever variable is set there or on the organization, so a fork's pull request never reaches these runners; the checker refuses the form without that condition. The labels the variable holds must name single-use machines (each takes one job and is then destroyed) in a runner group that admits only goatcore-private: these runners take pull requests and run the result jobs behind required checks, so a long-lived runner would let one pull request's job leave files or processes behind for a later required job. Rules S2 to S4 apply to these jobs too, so a job that holds a secret or a write permission, or a `pull_request_target` gate (leak-gate, contributor-trust, commit-identity, dco, agent-references), stays on `ubuntu-24.04`. Kill switch: delete `GOAT_RUNNER_SMALL` |

Measured on 11 Dec 2026, one pool machine (an 8 vCPU spot VM) per job: the `python-tests` pytest step took 788 s against a GitHub-hosted median of about 1540 s, and the job waited about 2 minutes for its machine to start. The merge queue runs many groups at once: over 24 hours, 523 merge-group runs of `ci.yml`, a median of 5 in flight and a peak of 32, with more than 6 in flight for 43% of minutes (an upper bound on pool demand: it counts runs that skip the Python tests). Each opted-in job takes one pool machine per merge group, so a merge group sends three jobs to the pool, and the pool needs about three machines for each merge group running at once. A pool smaller than the merge queue's concurrency leaves jobs waiting for a machine; the pool's size is the operator's.

`ops/ci/check-self-hosted-jobs.py` refuses, for any job whose `runs-on` mentions `self-hosted` or `GOAT_CI_POOL`:

| Rule | What it requires | Why |
|---|---|---|
| S1 | `runs-on` is exactly the canonical expression. | Any other form could send a pull request, a fork's among them, to the pool. |
| S2 | The workflow is triggered only by `push`, `pull_request`, `merge_group`, `workflow_dispatch` or `schedule`. | `pull_request_target`, `workflow_run`, `workflow_call` and comment triggers can run a fork's code with this repository's privileges. |
| S3 | The job and its workflow reference no secret but `secrets.GITHUB_TOKEN`. | A pool machine runs code from any branch a maintainer pushed; it is given nothing it could leak. |
| S4 | Neither the workflow nor the job grants a write permission. | The job's token stays read-only on the pool. |

To move another job: give it the canonical `runs-on`, keep S2 to S4, and check the job needs nothing a fresh Ubuntu 24.04 machine with Docker, build tools and rustup lacks. A pool job that uses `actions/setup-python` first makes `/opt/hostedtoolcache` its tool cache (`AGENT_TOOLSDIRECTORY`): the Python builds setup-python installs find their `libpython` by that path, and installed anywhere else, a subprocess started without `LD_LIBRARY_PATH` loads the system's `libpython` and loses the job's packages, or does not start. Built: the step "tool cache at the path setup-python's builds are made for" in `python-tests-shards`.

## Runner minutes per merged pull request

`ops/ci/ci-minutes/ci-minutes.py` adds up the job durations GitHub Actions spent on a sample of pull requests merged in a date window, per trigger (`pull_request` on every head the pull request had, `merge_group` and `push` on the commit that landed, and the window's scheduled runs shared across its merged pull requests), per workflow and per job. The sample is one pull request from the middle of each of k equal slices of the window by merge time, so it spans the whole window. It reads job durations from the commits' check runs, so a pull request costs a handful of API calls, and it caches every answer, so a second run with the same arguments makes none. Built. The measured baselines are in the same directory, one file per window:

| File | Window | Median minutes per merged pull request | Mean |
|---|---|---|---|
| `baseline-2026-11-23-to-2026-12-06.md` | two weeks; the merge queue started on 2 December, so its first half has no `merge_group` runs | 486 | 606 |
| `baseline-2026-12-03-to-2026-12-06.md` | merge queue on every merge | 620 | 858 |
| `baseline-2026-12-11-to-2026-12-12.md` | `ci-result` takes `rust-build`, `rust-test` and `python-tests-shards` (#3135, #3139, #3288); the 93 pull requests merged from 11 December to 08:17Z on 12 December, when the list was read | 1,007 | 1,162 |
| `after-2026-12-16.md` | the 19 pull requests merged after the last ci-economy change (#3766, 15:14Z on 16 December) up to 20:07Z, named with `--pr`, so no share of the scheduled runs ([ci-economy.md](ci-economy.md), "After the changes") | 638 | 1,738 |

A change meant to save minutes is measured against the newest file with the same command over a later window.

## Private-repository runners

The workflows run unchanged in a private copy of this repository. Its standard GitHub-hosted runner has 2 vCPU, 7 GB of memory and a root filesystem with far less free space than a public repository's 4-vCPU runner. Built:

- `.github/actions/free-runner-disk` runs before the largest builds: `rust` and `rust-build` in `ci.yml`, `check + clippy + test` in `goatbuilder-pr.yml`, and `Analyze (rust)` in `codeql.yml`. When `/` has less than 40 GiB free on a GitHub-hosted runner, it removes .NET, the Android SDK, GHC and, outside `codeql.yml`, the CodeQL bundle, and prunes docker images. On a public runner, which has more free space than that, and on a self-hosted runner it removes nothing. A full disk also ends a link with a bus error (signal 7), since the linker writes its output through a memory map; the jobs set no limit on parallel compile jobs or codegen units.
- The time limits cover the 2-core runner: `python-tests` shards 45 minutes (the test step 40), `check + clippy + test` 50, `Analyze (rust)` 90.
- A fetch after a checkout with `persist-credentials: false` reads the job's token for that one command (rule W4's guidance above), since a private repository refuses an anonymous fetch.
- `docs-guards` checks documented signer identities against the repository the releases are signed in: the owner's repository named by the Actions variable `MIRROR_TARGET_NAME` where it is set, else this repository.

## Where they run

The `ops-ci-guards` job in `ci.yml` runs on every pull request and on every push to `main`. It runs both checks with their `--self-test`, then each guard that judges the tree from a plain checkout. The step runs every guard even after one fails and names each failure.

## Cross-review verdict

A cross-review leaves its verdict on the head it reviewed as the commit status `review-verdict`: `success` for PASS, `failure` for FIX. Because a commit status belongs to one commit, a push after the review makes a new head with no verdict, and the pull request needs a new review before it can merge.

The review step is a manual run of `.github/workflows/review-verdict.yml` on `main`:

```
gh workflow run review-verdict.yml --ref main -f pr=<n> -f verdict=PASS -f head=<full sha>
```

Its `verdict` job runs only when the run's ref is `refs/heads/main`, so a dispatch with `--ref <branch>` cannot run a branch's copy of the workflow, the script or the allowlist. It runs `ops/ci/review-verdict.py write`, which reads the pull request, its commits, and every check run and commit status on the named head, and posts with the workflow's token. The writer is the run's actor (`github.actor`), not a name typed into the run. The writer must be on `.github/review-verdict/reviewers.txt` as `main` holds it. The writer must not be the pull request's author or the author of any commit on it; a commit whose author has no GitHub login, or a pull request with more commits than the API lists (250), is refused for the same reason. The status description records the writer: `PASS by <login>`.

It refuses and posts nothing:
- exit 3: the named head is not the pull request's head, or the pull request is closed;
- exit 4: a PASS while any check run on the head is not completed with success, neutral or skipped, or any other commit status's newest state is not success (a FIX is posted whatever the checks say);
- exit 5: the writer is not on the allowlist, or wrote what is under review.

The allowlist ships empty: until the maintainer names the reviewers in it, every verdict is refused. Its `merge-group` job posts success on the merge queue's commit, as `commit-identity` does. Built: the script, its tests (`tests/test_review_verdict.py`), the allowlist file and the workflow. Measured: the script's head and check decisions read against live pull requests, with `--dry-run`. The workflow's own posting runs once the file is on `main`, since GitHub dispatches only a workflow already on the default branch; not yet measured.

A person whose token may write commit statuses can run the script directly; the writer is then the token's own login, under the same rules. A token that lacks that permission gets HTTP 403 from the statuses API; that is why the workflow, with its own `statuses: write`, is the review step.

Requiring the status is a ruleset change, made by an organization admin: add `review-verdict` to the `main-protection` ruleset's required status checks, with GitHub Actions as its only allowed source, so that a status a person posts with their own token does not satisfy it. Designed, not built.

## Jobs that run in one repository only

**Status:** built. Development happens in a private copy of this repository; the public `USAREUR-AF/goatcore` receives every merge to `main` and every tag from the mirror bot, and only it sets the Actions variable `GOAT_PUBLISH` to `true`. Both run the same workflows, so a job with an effect beyond its own run is gated to one of them.

| Runs where | Condition | Jobs |
|---|---|---|
| private (development) | `vars.GOAT_PUBLISH != 'true'` | `ci.yml` `report`, `ceremonies.yml` `report`, `rpi-dracut-tang-nightly.yml` `report`, `zizmor-nightly.yml`, `weekly-path-filtered.yml`, `action-pins-report.yml`, the record check in `island-g3-record.yml` (it reads the private repository's harness runs, which the public token cannot) |
| public | `vars.GOAT_PUBLISH == 'true'` | `built-vs-pinned.yml` (reads the attestations of the images the public repository publishes), `scorecard.yml` (scorecard.dev accepts results from a public repository only), `perf-relay.yml` `record` and its push, schedule and dispatch measurements |

Issues about red runs open where development happens. Tags reach the public repository from the mirror bot, so each release workflow's nominator accepts the actor named by the Actions variable `MIRROR_BOT_LOGIN` (set on the public repository only) as well as a repository admin; the admin check for those tags is made where they are created, by the private repository's release-tags ruleset. The check that the tagged commit is on `main` runs for every tag. Reads of release assets and of the `perf-results` history go to the public repository, `<owner>/<MIRROR_TARGET_NAME>`, since releases and that branch exist only there. `MIRROR_TARGET_NAME` is set in the private repository only; where it is unset the reads go to the repository the workflow runs in. The weekly `perf-results` row comes from `perf-relay.yml`'s own schedule on the public repository, since the weekly path-filtered run is private only.

## Not built

- Wiring the allowlisted guards. Each needs the fix or the environment its section names.
- Running `check-warrant-narrowing.py` on each pull request's own diff.
- A check for rules W1 to W4. A reviewer and Scorecard read them.
- A check that compares the `pull_request_target` policy with the workflows that use the trigger.
