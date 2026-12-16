# CI economy — each check once: affected-only on pull requests and in the merge queue, the full set on main

| Field | Value |
|---|---|
| Status | **Built** for changes 1 to 5. Measured on the 40 pull requests of `ops/ci/ci-minutes/baseline-2026-12-11-to-2026-12-12.md`, the newest baseline [ci-discipline.md](ci-discipline.md) names; after the changes, on the 19 of `ops/ci/ci-minutes/after-2026-12-16.md` ("After the changes") |
| Related | [ci-discipline.md](ci-discipline.md) (merge queue, required checks) · [ci-results-follow-inputs.md](ci-results-follow-inputs.md) · [ci-expected-workflows.md](ci-expected-workflows.md) |
| Audience | whoever writes or changes a CI workflow, and whoever weighs CI cost against what a check catches |

## The rule

| Where | What runs |
|---|---|
| Pull request | Only the checks whose inputs the change touches, job by job. A heavy suite (`partition-harness.yml`, `goatbuilder-pr.yml`, `vm-types.yml`, `deploy-e2e.yml`, `ansible-syntax-check.yml`) runs on a pull request when its own inputs change, as its `paths` filter already says. |
| Merge queue | Only the checks whose inputs the entry touches, as on a pull request, from the entry's own diff (the merge group's base to its head). |
| Push to `main` | `ci.yml`'s full set, once per push on the commit `main` moved to; one push carries every entry the queue merged together. Otherwise only what `main` alone can do: publish an image, a release or a page, save a cache that pull requests restore, analyze the default branch (the push rule in [ci-discipline.md](ci-discipline.md)). A run a record attests is a manual run on `main` (`workflow_dispatch`), started when the record needs one, not a run on every push. |

Heavy suites stay on pull requests rather than moving into the queue: a failure found in the queue ejects the entry and rebuilds every entry behind it, and a failure found on the pull request does not.

## Measured

`ci-minutes.py` (pull request #2608) over the sample of its newest baseline, `baseline-2026-12-11-to-2026-12-12.md`: 40 of the 93 pull requests merged from 11 December 2026 to 08:17Z on 12 December, when the list was read, one from the middle of each of 40 equal slices by merge time; the first sampled merged at 00:11Z on 11 December and the last at 08:17Z on 12 December. `ci-result` took `rust-build`, `rust-test` and `python-tests-shards` for all of them (#3135, #3139, #3288). Runner-minutes per merged pull request:

| Trigger | Median | Mean |
|---|---:|---:|
| `pull_request`, every head | 482 | 742 |
| `merge_group` | 237 | 206 |
| `push` to `main` | 48 | 126 |
| `schedule`, shared over the window's merged pull requests | 88 | 88 |
| Total | 1,007 | 1,162 |

Six of the forty change only documents. A pull request cost 141 to 4,853 minutes with its 88-minute share of the scheduled runs, and had 2.1 heads on average.

Mean minutes per pull request, largest workflows:

| Workflow | Pull request | Queue | Push |
|---|---:|---:|---:|
| `ci.yml` | 273 | 166 | 47 |
| `partition-harness.yml` | 139 | 0 | 45 |
| `deploy-e2e.yml` | 55 | 20 | 0 |
| `goatbuilder-pr.yml` | 62 | 13 | 0 |
| `codeql.yml` | 43 | 0 | 18 |
| `ansible-syntax-check.yml` | 61 | 0 | 0 |
| `vm-types.yml` | 47 | 0 | 0 |

## Changes

1. **`ci.yml` on pull requests, job by job.** Today the `changes` job sets `rust=full`, `bats` and the `code` condition from one question, whether any path is not a document. `rust=full` starts `rust`, `rust-build` and `rust-test`; `code` starts `python-tests-shards`. On a pull request each job gets its own input class: the `rust` class (`rust`, `rust-build`, `rust-test`) when `crates/`, a toolchain file, `docs/tutorials/` or `ops/tutorials/` changed; the `python-tests` class (`python-tests-shards`) when Python, a test file or a file those tests read changed; `bats-bash32` when a shell script, a Bats file or `ops/ci/` changed. `ci.yml` itself sets every class. In `merge_group` each job gets the same input class from the entry's own diff (change 5). On the sample this saves 89.1 minutes per pull request (the `rust` class 65.0, the `python-tests` class 14.1, `bats-bash32` 10.0).

   The `rust` class is built. Its input list is `ops/ci/rust-job-inputs.txt`, which `ops/ci/rust-inputs.py` derives from the code: both Cargo workspaces and their path dependencies, the Cargo and toolchain files, the scripts the jobs run, and every repository file a Rust source names, documents included. On a pull request the `changes` job starts the class when a changed file matches the list (`ops/ci/changed-paths.py`), whether or not the change is documents only; `ops-ci-guards` runs `rust-inputs.py --check` on every pull request, so a document that gains `schema: goatbuilder/v1` or a crate that names a new file fails its own pull request instead of leaving the class skipped. In the queue a documents-only entry also starts the class when one of its documents is on the list. Measured on 300 commits of `main` (9839a57370..9f4a60d87d), the class starts on 193 of them instead of 262. While the class held the single `rust` job, at 43.6 minutes a run, that was 16.7 minutes per merged pull request, not 65.0; with `rust-build` and `rust-test` alone, about 24 minutes a run (`rust-build` 5.0 to 8.1, `rust-test` 17.4), it is about 9. The `python-tests` class (`python-tests-shards`) and `bats-bash32` are built the same way. Their lists are `ops/ci/python-job-inputs.txt` and `ops/ci/bats-job-inputs.txt`, derived by `ops/ci/python-inputs.py` and `ops/ci/bats-inputs.py`, checked with `--check` in `ops-ci-guards` on every pull request, and matched by the `changes` job's `python` and `bats` outputs. A list that cannot be read or matched starts its job. They skip little, because the tests read most of the tree: on the same 300 commits `python-tests-shards` starts on 253 instead of 262 and `bats-bash32` on 246 instead of 262. That is about 1.8 and 1.2 runner-minutes per merged pull request (27.2 and 10.6 minutes a run, 2.16 runs a pull request), less the two `--check` steps, about 36 CPU-seconds together on one core.
2. **Inside `rust-build` and `rust-test`, the affected crates.** `ci-result` takes `rust-build`, which builds both workspaces once and archives their tests with `cargo nextest archive`, and `rust-test`, which runs the archive in three shards ([ci-discipline.md](ci-discipline.md), "The rust job in shards"). On a pull request and in the merge queue `rust-build` archives the tests of the changed crates of `crates/` and the crates that depend on them or read their files (`-p`), not `--workspace`; a change to `crates/Cargo.toml`, `Cargo.lock`, a toolchain file, `ci.yml` or any other Rust input outside a crate's directory archives the workspace, and so does a push to `main`. `rust`, which still runs in full beside them outside `ci-result` and is designed down to its cache mode on `main`, is not changed here. Measured on merge-queue run 48280361153, when the single `rust` job built and ran every test: it took 22.7 minutes, 16.4 of them running the tests of `crates/`, and 14.5 of those were `goatbuilder`'s. `goatbuilder` depends on `goat-errors`, `goat-federation`, `goat-fun` and `goat-selfupdate`, so a change to any of them still runs its tests; only `goat-cli` and `panoscope-core` changes skip them. On the sample this saves 1.6 minutes per pull request beyond change 1, counting `rust-test`'s minutes only (what `-p` saves in `rust-build`'s compile is not measured).

   Built. The `changes` job's `tools` output is what `ops/ci/rust-affected-crates.py` prints for the change's files: `--workspace`, `none` (only the relay workspace changed, so `rust-test` runs no tools tests), or `-p` for each package. It reads `ops/ci/rust-crate-closure.txt`, one line per package directory with the members to test when a file under it changes: the package, every member that depends on it by a path dependency, and every member whose code names a file in it, directly or through a script it runs. `ops/ci/rust-inputs.py` derives that file with `rust-job-inputs.txt`, and `ops-ci-guards` runs `--check` on both. The doctests and the build stay `--workspace`. When `goatbuilder-pr.yml` runs its tests on the pull request, `rust-test` leaves them out only for the packages in the archive (`goatbuilder-pr-tests.py --filter --packages`).
3. **`goatbuilder`'s tests once per pull request.** `goatbuilder-pr.yml` runs `cargo test -p goatbuilder` on its binaries and on the `--test` targets its `check + clippy + test` job names (41 at the merge base) on every pull request its `paths` filter matches (`crates/goatbuilder/`, `crates/Cargo.toml` and more); `ci.yml`'s `rust-test` runs them again from the `--workspace` archive. On a pull request `rust-test` skips, by a `cargo nextest` filter, the targets `goatbuilder-pr.yml` runs (the list is read from that workflow, so the two cannot drift); the queue keeps the whole workspace. On the sample this saves up to 12.6 minutes per pull request of `rust-test` (the upper bound: the per-target split of the 14.5 minutes is not measured).

   Built. `ci.yml`'s `changes` job sets `goatbuilder_pr=true` on a pull request where `rust-test` runs and `goatbuilder-pr.yml`'s `host` job runs in full (its `changes` PATHS match and `ops/ci/goatbuilder-pr-scope.sh` answers `full`); `rust-test`'s tools workspace then runs `cargo nextest` with `-E 'not (...)'` over the tests that job runs. `ops/ci/goatbuilder-pr-tests.py` reads them from the workflow into `ops/ci/goatbuilder-pr-tests.txt`: goatbuilder's library, binaries and 41 test targets, and `goat-fun`, `goat-selfupdate`, `goat-federation`, `goat-pull` and `goat-pull-agent` whole; `ops-ci-guards` runs `--check`, so the list follows the workflow. On pull-request run 49035251337, those tests were 35 to 45 per cent of each shard's summed test time; applied to that run's tools-workspace times (426, 461 and 227 seconds), about 7.5 runner-minutes per such pull request (estimated, not measured).
4. **Push to `main`.** The push jobs that only test a commit the queue already tested stop: `contract-gates.yml`'s gates (3.8 minutes per pull request). `ci.yml` runs its full set on a push (change 5). What stays besides: `codeql.yml`'s (18), which analyzes the default branch. `partition-harness.yml` has no push run: the delay runs `island-g3-record` reads are attested from a manual run on `main`, whose deciding paths are the workflow's `pull_request` filter and `ops/ci/island-g3-record.py`. That saves its push run, 45 minutes per pull request on this sample and 22.2 over the 497 commits to `main` from 8 to 12 December 2026 (60 push runs at 184.2 minutes each). A change that breaks the harness only on `main` shows at the weekly run `weekly-path-filtered.yml` already dispatches (Mondays 05:37Z; about 0.2 minutes per merged pull request at that rate) or at the next manual run for the record, whichever comes first, not at merge.

   Built for `contract-gates.yml`'s gates: on a push to `main` of a commit the merge queue built green they skip, read from its merge-group run's `contract-gates-result` (`ops/ci/queue-built-green.py`). A tag push still runs every contract gate.

5. **The merge queue by inputs; the full set on push to `main`.** In `merge_group`, `ci.yml`'s `changes` job decides each job's input class as on a pull request, from the entry's own diff; `rust-test` keeps every test there, since `goatbuilder-pr.yml`'s `host` job is skipped in the queue. A push to `main` runs `ci.yml`'s full set (`no-identifiers`, `ops-ci-guards` and `go-vuln` among it) on the commit `main` moved to, once for every entry the queue merged together, so a job the queue skipped for an entry runs on `main` at that push; a red push run opens or updates one issue that names the team that owns CI (`@USAREUR-AF/goat-platform`), and a green one closes it (`ci.yml`'s `report` job). `rust` runs on a push only when the Rust cache's key changed (the `changes` job's `rust_cache`). The rule is the maintainer's; [ci-discipline.md](ci-discipline.md), "Merge queue", states it for the workflows.

   Built.

## Projection

On the sample, runner-minutes per merged pull request:

| Change | Saves | Total |
|---|---:|---:|
| `baseline-2026-12-11-to-2026-12-12.md` | | 1,162 |
| 1. `ci.yml` jobs by their own inputs | 89.1 | 1,073 |
| 2. `-p` on the affected crates | 1.6 | 1,071 |
| 3. `goatbuilder`'s tests once | up to 12.6 | 1,059 |
| 4. Push jobs that only test, and `partition-harness.yml`'s push run | 53.5 | 1,005 |

That is 157 fewer minutes per merged pull request, 14%, most of it change 1: the `rust` class's three jobs run on every pull request that changes code, and on 65 of their 101 pull-request minutes the change touched no Rust input. The rest of the minutes are `ci.yml`'s full set, which runs on `main` once per push (change 5), and the heavy suites on pull requests whose inputs they read, both kept on purpose.

## After the changes

The pull requests merged after the last change cost fewer runner-minutes at the median than the baseline: 638 against 919, and 360 for those opened after it. Three pull requests opened days before the changes carry most of the mean.

`ops/ci/ci-minutes/after-2026-12-16.md` is `ci-minutes.py --pr` over the 19 pull requests merged after #3766 (CodeQL by its inputs, merged 15:14Z on 16 December) up to 20:07Z that day. Named with `--pr`, they carry no share of the scheduled runs, so the baseline is compared here without its 88 minutes.

| Sample | Pull requests | Median | Mean |
|---|---:|---:|---:|
| `baseline-2026-12-11-to-2026-12-12.md`, without the scheduled share | 40 | 919 | 1,074 |
| `after-2026-12-16.md` | 19 | 638 | 1,738 |
| The same, less #3435, #3026 and #3665 | 16 | 557 | 678 |
| The same, only those opened after #3766 merged | 10 | 360 | 386 |

#3435 (opened 11 December), #3026 (9 December) and #3665 (15 December) count every head they had, most of them pushed before the changes: 11,212, 5,291 and 4,978 `pull_request` minutes. The ten opened after #3766 are the pull requests that opened and merged within five hours, so they are the low end.

| Trigger, median / mean | Baseline | After, all 19 | After, the ten opened after #3766 |
|---|---:|---:|---:|
| `pull_request`, every head | 482 / 742 | 288 / 1,532 | 152 / 184 |
| `merge_group` | 237 / 206 | 62 / 74 | 100 / 111 |
| `push` to `main` | 48 / 126 | 155 / 132 | 94 / 91 |

Six of the 19 (#3435, #3754, #3665, #3696, #3026, #3498) were merged by an administrator outside the queue and have no `merge_group` minutes; the 13 the queue merged had a median of 101 and a mean of 108. `push` rose because a push to `main` runs `ci.yml`'s full set (change 5).

### sccache on `rust-build`: measured, not adopted

`rust-build` ran five times with sccache on the GitHub Actions cache and five times without, on the same commits: runs 49869720503 (cold) and 49871688882, 49872971360, 49874242087 and 49875367952 (warm). Cold, both took about 305 s. Warm, sccache saved 59 s on average of about 297 s (9 to 106 s). It is not adopted.

### Larger runner on `rust-build`: not tried

A larger runner is a paid runner in the organization; whether to try one is the maintainer's decision.

### The Actions cache is at its 10 GiB cap

`gh cache list` at 19:15Z on 16 December: 9.6 of 10 GiB in use. Pull-request refs held 6.69 GiB (`buildkit-blob` 3.06 GiB in 84 entries, `codeql-dependencies` 1.51 GiB in 3, `target-goat-cli-pr-host` 1.08 GiB) and `main` 2.76 GiB. The least recently read entry had last been read at 18:33Z, so GitHub had already evicted every entry left unread for 42 minutes; `main`'s `bash-3.2.57` entry was evicted and rebuilt at 19:02Z. Designed, not built: the buildx layer cache and CodeQL's dependency cache are saved only on `main`, so pull requests restore `main`'s entries and stop writing their own.

## Order

`ci.yml` and `ansible-syntax-check.yml` are also changed by open pull request #2569, and `ci.yml` by #3311; changes 1 to 3 follow them. Each change is measured with `ci-minutes.py` on 40 pull requests merged after it, sampled as this baseline is, and compared with it.
