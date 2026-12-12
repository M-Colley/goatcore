# CI results follow inputs — fixed inputs, kept stages, and a pass that is not run twice

| Field | Value |
|---|---|
| Status | **Designed.** First instance: the two-sovereign end-to-end job (`.github/workflows/federation-e2e.yml`), in work. No workflow follows all three rules yet |
| Related | [ci-redundant-rebuild-guard.md](ci-redundant-rebuild-guard.md) (the same idea for image builds, by changed paths) · [ci-expected-workflows.md](ci-expected-workflows.md) (a pull request runs the workflows a pull request into main runs) · [deployment-e2e.md](deployment-e2e.md) · [goatbuilder.md](goatbuilder.md), contract clause C1 (a deploy applies a content-addressed ref) |
| Audience | whoever writes or changes a CI workflow, and whoever decides whether a check may be skipped |

## What this is

A check's result should depend only on its inputs. When that holds, three
things follow: the check gives the same answer every time it runs on the same
content, a failed run can continue from the stage that failed, and content
that has already passed does not need to run again.

This document states those three rules, what may never be reused, and the
test that shows a workflow follows them. `goatbuilder` already applies the
same idea to deployments: a deploy is tied to a content digest, and the same
digest is not converged twice.

## The three rules

### Rule 1. Inputs are fixed

Everything a job reads is either in the checkout or named by a digest.

- A job does not download packages, images or tools by a floating name while
  it runs. A package the test hosts need is installed when their image is
  built. A tool the job needs comes from a pinned action, a pinned image or a
  lock file.
- A base image is named by digest and pulled from a registry the project
  controls or mirrors.
- A compiler toolchain is named by its exact release, never by a channel.
  Every workflow's Rust toolchain is an exact version
  (`dtolnay/rust-toolchain@1.100.0`, or `toolchain: '1.100.0'`), and moving
  it is a change of its own. Built and checked: `ops/ci/check-rust-toolchain-pinned.sh`
  refuses `@stable`, `@beta`, `@nightly` and a `toolchain:` set to a channel,
  and runs in the coupled-fact-guards workflow on every workflow change.
- When a job cannot avoid a network source, that source is named in the
  workflow as an input, and the job reports a failure to reach it as
  `environment`, with a distinct exit, so it is never read as a failure of the
  change.

A job that follows this rule passes with outbound network access limited to
the registries its pinned inputs come from.

**The Ansible collections.** Built: the jobs that install
`ops/ansible/requirements.yml` (`ci.yml` python-and-ansible and python-tests-shards,
`deploy-e2e.yml` hermetic, `vm-types.yml`, `goatlite-vm-image.yml` build,
`postgres-encoding-migrate.yml`, and the four jobs of `ansible-syntax-check.yml`
that install collections)
run `ops/ci/ansible-collections.sh install`. While the collections' inputs
(`ops/ansible/requirements.yml`, `ops/ci/ansible-collections/Dockerfile`) are
those recorded in `ops/ci/ansible-collections/pin.txt`, it pulls the image
`ansible-collections.yml` published from main, by digest, checks its revision
label, and installs the tarballs it holds with `ansible-galaxy collection
install --offline`. When the inputs changed, no image is recorded, or the pull
fails three times, it installs from Ansible Galaxy through
`ops/ci/ansible-galaxy-install.sh`, which reports a Galaxy that does not answer
as `environment` (exit 69). A pull request that changes the inputs builds the
image and installs from it with Galaxy switched off. Built: `pin.txt` records
the image main published, so these jobs install without reaching Galaxy.

### Rule 2. Stages keep their results

A long job is split into stages, each a job of its own, that hand their
outputs forward as artifacts: build, then each scenario.

- A failure in one stage does not discard the stages before it.
- Running the failed jobs again repeats only the stage that failed.
- Scenarios that do not depend on one another run side by side.

### Rule 3. A recorded pass is reused when the inputs are identical

Each job declares its inputs. A key is computed from them. If a pass is
recorded for that key, the job reports success in seconds and links to the
run that earned it.

**The key covers:**

- the content of every path the job reads (for a workflow with a `paths:`
  trigger, at least those paths);
- the workflow file itself and every script it calls;
- the lock files and toolchain versions;
- the digest of every image the job uses.

**The record:**

- is written only after the job has passed in full, by that job;
- names the key, the run that passed, and the commit it ran on;
- can be read from any branch, because the same content reaches `main` on a
  different commit than the one it was tested on;
- cannot be written by a pull request from a fork, and is verified before it
  is trusted. A record is a claim that a check passed, so it is protected the
  way a release artifact is.

## What is never reused

| Check | Why |
|---|---|
| Every commit is signed and verified; the contributor check; the leak gate on the diff | They are statements about this pull request, not about content |
| Vulnerability scans | Their input includes the advisory list of the day. They run on a schedule and when dependencies change, and a new advisory opens an issue instead of failing unrelated pull requests |
| Anything that reads a clock, a live service or a goatnet | Its input is not in the key |
| A push to `main` and a release tag | The full run is repeated there without reuse, so a wrong input declaration is found within one merge |

## The risk, and the two guards

Rule 3 is only as correct as the declared inputs. A job that reads a file it
did not declare will reuse a pass it has not earned.

1. **Declare broadly.** The key covers directories, not hand-picked files,
   and always the workflow and its scripts. A wider key costs an extra run; a
   narrower one costs a false pass.
2. **One full run that never reuses.** The run on `main`, and a nightly run,
   execute every stage with no reuse. A pass that was reused and then fails
   there is a defect in the declaration, and is fixed by widening the key.

## How a workflow is shown to follow the rules

A workflow claims this document only when these four cases pass, and the
workflow's header comment says which run showed each.

| Case | Expected |
|---|---|
| Run with outbound network limited to the pinned registries | Passes (rule 1) |
| Fail one scenario on purpose, then run the failed jobs again | Only that scenario runs again (rule 2) |
| Run twice on identical inputs | The second run reports the recorded pass and links to the first (rule 3) |
| Change one declared input; change one path outside the declaration | The first runs in full; the second reuses the pass (rule 3) |

## First instance: the two-sovereign end-to-end job

Status: WIP — gate: the four cases above pass on `.github/workflows/federation-e2e.yml`.

The job takes about 50 minutes and runs four scenarios in one job. On one
day it failed twice for a reason outside the change: its hosts fetch a
package from a distribution mirror while the job runs, and its setup step
installs tools from the same mirror. The same content had passed an hour
earlier on another branch.

| Rule | Change to this job |
|---|---|
| 1 | The host image (`ops/federation-e2e/host/Dockerfile`) installs every package a scenario needs when it is built. The setup step's tools come from the same pinned image or a pinned action. No `apt-get` at run time |
| 2 | One build job produces the two binaries and the host image as artifacts. Each scenario is a job that takes them |
| 3 | The key (`ops/ci/federation-e2e-key.sh <tree> <stage>`) is the content of whole directories: the Rust workspace, the harness, the federation tree, every Ansible role and playbook, the scripts and the error catalog, plus every path in the workflow's `paths:` list, the workflow, the pinned toolchain and the host image's base digest. The `paths:` list alone is narrower than what the job reads: it names two of goatbuilder's source paths and four roles, while the binaries are built from the whole workspace and a peering play calls other roles, such as `rollback-ledger`. **Built:** the key, checked by cases 3 and 4. **Not built:** the record and its lookup, which wait for the store decision below. A pass is recorded per scenario |

## Second instance: the `go` job in `ci.yml`

Status: built. On a pull request, the `go` job runs only when the change
touches a Go module (a directory with a `go.mod`) or a path in
`ops/ci/go-job-inputs.txt`: files outside the modules that Go code reads, such
as the permission matrix and the federation test vectors. In the merge queue
it runs for every entry that changes more than documents, so a
wrong skip is caught before the change merges. A push to `main` of a commit
the queue built does not run it again (ci-discipline.md, "Merge queue").

`ops/ci/check-go-job-inputs.py` keeps the list complete. It resolves every
relative path in Go code (`"../"` strings and `filepath.Join("..", ...)`) and
fails when one names a file outside the modules that the list does not cover.
It runs in `ops-ci-guards`. Replayed over the last 60 merged pull requests,
the job would have run on 6 and been skipped on 54.

Status: built. `go-vuln` runs on the same condition as `go`. It is a reusable
workflow, `.github/workflows/go-vuln.yml`, that `ci.yml` calls and that also
runs on `main` every day, so an advisory published against code that did not
change turns that daily run red instead of the next unrelated pull request. It
installs govulncheck v1.10.0, not `@latest`; `ops/ci/check_go_vuln_coverage.py`
refuses another install line, a tracked module with no matrix row, and a
`go-vuln.yml` with no schedule. Measured on 60 pull-request runs of `ci.yml`
before the change: 50 skipped `go` and still ran 850 `go-vuln` rows, 250
runner-minutes; after it, a run that skips `go` runs no `go-vuln` row.

## Third instance: the federation and peering jobs in `ci.yml`

Status: built. On a pull request, three jobs run only when the change touches
what they read. Each job's set is a file of bash case patterns that the
`changes` job reads: `ops/ci/federation-job-inputs.txt`,
`ops/ci/peering-job-inputs.txt` and `ops/ci/firewall-job-inputs.txt`, plus
`ops/ci/ansible-play-inputs.txt` for all three. In the merge
queue they run for every entry that changes more than documents, as `go` does.

| Job | Runs on a pull request that changes |
|---|---|
| `federation-standup-python` (three shards) | `ops/federation/`, `ops/goatbuilder/endstate/`, `ops/errors/`, the four scripts its tests call (`with-aws`, `sync-slot-anchors.py`, `create-founder-identity.sh`, `join-node-clock-check.py`), the roles `goat-zenoh*`, `goat-peering-*`, `goat-fed-*` and `rollback-ledger`, the `peering-*.yml` plays, `crates/goatbuilder/src/federate/`, `crates/goat-federation/` |
| `peering-forwarder` | the `goat-peering-*` and `rollback-ledger` roles, the `peering-*.yml` plays, `ops/ci/peering-fixtures*`, the peering and partner-file tests in `ops/ci/`, `ops/ci/fixtures/peering-forwarder*`, `ops/ci/docker-build-mirror-fallback.sh`, `ops/federation/validate-partners.py`, `crates/goatbuilder/src/federate/` |
| `peering-host-firewall` | `ops/ansible/roles/goat-host-firewall/`, `ops/ci/test-host-firewall-role.sh`, `ops/ci/peering-fixtures*`, `ops/ci/docker-build-mirror-fallback.sh` |

All three also run when the change touches `ci.yml` or the Ansible files every
play reads (`ansible.cfg`, `callback_plugins/`, `filter_plugins/`,
`group_vars/`, `inventory/`, `tasks/`, `templates/`, `vars/`, `files/`,
`requirements.txt` under `ops/ansible/`). Each job keeps its own list complete. Its first step after the checkout,
`ops/ci/job-reads.py start`, watches every directory holding a tracked file
with the kernel's inotify; its last step, `job-reads.py check`, fails when the
job opened a tracked file that no line of its lists matches, and prints the
lines to add. It sees an open by any process: pytest, ansible-playbook, a
shell script, `docker build` reading its context, and a container reading a
bind mount. A directory listing and a test for a file's existence are not
reads. If the kernel drops events (an inotify queue overflow; `start` raises
the queue to 1048576 events) the check fails rather than pass on a partial
record. It also fails on a line that matches no tracked file: three lines of
the federation set did (`ops/fabric/`, `ops/goatbuilder/goatbuilder.yaml`,
`ops/ansible/federation-*.yml`) and are gone. In the merge queue every one of
the three jobs runs, so a read a pull request adds without its line turns the
queue's run red with the line to add.
Replayed over 40 pull requests merged from 3 to 6 December 2026, the change
removes 64 runner-minutes per merged pull request on average from its
pull-request runs: 38 from `federation-standup-python`, 19 from
`peering-forwarder`, 7 from `peering-host-firewall`.

## Not decided here

- Where the records are kept. The store must be readable from every branch,
  writable only by the project's own workflow runs, and verifiable. A cache
  that is private to one branch does not meet the first requirement.
- Which other workflows follow next. The image builds already skip by
  changed paths ([ci-redundant-rebuild-guard.md](ci-redundant-rebuild-guard.md));
  the hermetic deployment job is the next longest.
