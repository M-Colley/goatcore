---
name: ci
description: "Run, before every push to goatcore, exactly the CI gates the change will face, with ops/ci/local-gates.sh, and handle a red pull request or merge-queue entry. Use BEFORE every git push to a goatcore branch, before opening or queuing a pull request, whenever a check is red, whenever a pull request has failed twice, whenever asked what CI will run for a change, and before polling CI. Covers --list, --only, --fast and --queue, keeping documents-only changes in their own pull request, reading a result job, the merge queue, and the polling budget for a shared account."
allowed-tools: Bash, Read, Grep, Glob, Edit
audience: both
---

# CI gates before every push

Canon: [`CONTRIBUTING.md`](../../../CONTRIBUTING.md#gates) ("Gates") and
[`docs/design/ci-discipline.md`](../../../docs/design/ci-discipline.md) ("Local gates",
"Merge queue"). The command is [`ops/ci/local-gates.sh`](../../../ops/ci/local-gates.sh);
`--help` is authoritative for its flags.

## 1. Before every push

```bash
git fetch origin main
ops/ci/local-gates.sh --list     # what CI will run for this change, and why
ops/ci/local-gates.sh            # run it; exit 0 means every gate that runs here passed
```

`local-gates.sh` reads the change since the merge base with `origin/main` (committed,
staged, unstaged and untracked) and selects gates the way CI does: each workflow's
trigger and paths filter, each job's `if:`, and the jobs that decide the others
(`ci.yml`'s `changes`) run as written. Do not choose gates by hand, and do not push
while it exits non-zero.

- While iterating, `--fast` skips cargo test, pytest, bats, go test and govulncheck and
  lists each skipped one. Run it without `--fast` before the push.
- `--only <gate>` reruns one gate: a name from `--list` (`rust-clippy`,
  `docs-guards.yml/docs`, `ci.yml/ops-ci-guards`) or a workflow prefix (`ci.yml`).
- A row marked `ci-only` needs the runner (root, containers, the GitHub API); it runs in
  CI alone. Say so in the pull request instead of claiming it passed.
- A step that fails for a missing command or Python module is a missing tool, not a
  passing gate. Install it the way the step's workflow does, or report the gate as not
  run.

## 2. Documents-only changes go in their own pull request

A change of only documents as `ci.yml`'s `changes` job classes them: Markdown and images under `docs/`, except `docs/reference/`, `docs/operators/`, `docs/tutorials/`, `ops/federation/`, files under `tests/`, `testdata/`, `fixtures/`, `templates/` or `files/` directories, and the Markdown files tests read (`ops/ci/doc-test-inputs.txt`), which count as code, runs no build job on the pull request or in the merge queue and merges in minutes. `--list` settles it: a documents-only change lists no `python-and-ansible`, `python-tests`, `bats-bash32` or `rust` gate. Mixed with code it waits for the full build
and is ejected with the code. Split them: one pull request for the documents, one for the
code and the design-document rows that must move with it (AGENTS.md rule 4).

## 3. A red pull request

1. **Read the failed job, not the result job.** `ci-result` and `<workflow>-result` only
   collect their workflow's jobs. Their log prints each job's result; open the job marked
   `failure` in the same run and read its failed step.
2. **Reproduce it here:** `ops/ci/local-gates.sh --only <that gate>`.
3. **Red twice in a row: stop pushing.** Check out the exact head CI reported on, run
   `ops/ci/local-gates.sh` in full, fix every failure it lists together, rerun until it
   exits 0, and push once. A third red push of the same kind is never the next step.

## 4. The merge queue

A queued pull request is built on top of `main` and every entry ahead of it, and `ci.yml`
runs the jobs whose inputs the entry touches; a push to `main` runs it in full. A red
queue build ejects that entry and rebuilds every entry behind it, so a red entry costs everyone queued after it. Before
queuing a code change, `ops/ci/local-gates.sh --queue --list` shows what the queue will
run; run the gates it adds. Queue only on a head whose checks are all green, and enqueue
at that head (`enqueuePullRequest` with `expectedHeadOid` in GraphQL).

## 5. Polling budget

The GitHub account you run as is usually shared, and its API budget with it.

- Check a pull request's checks at most every 5 to 10 minutes.
- Prefer one GraphQL query for all checks (`statusCheckRollup` on the head commit) over
  one REST call per check run.
- Never run `gh run watch`, or a loop of `gh pr checks`, on a shared account.

## 6. Report

In the pull request body: the `local-gates.sh` command you ran, its summary table (or the
gates that failed and why), every `ci-only` row that matters to the change, and any gate
you could not run here with the reason.
