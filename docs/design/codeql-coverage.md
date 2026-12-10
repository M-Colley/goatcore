# CodeQL coverage

Built: `.github/workflows/codeql.yml` uses the same Go, Python,
JavaScript/TypeScript and Rust analysis categories for every main, scheduled
and manual run, and for every pull request that changes Rust. A pull request
that changes no Rust is analyzed for the other languages. Go traces builds of all tracked
modules on both branches. Python, JavaScript/TypeScript and Rust use source
extraction.

Rust is the largest language in the repository. GitHub's default setup
analyzed it on 3 and 4 November 2026, and its critical and high alerts were
reviewed then (`docs/security/code-scanning-2026-11-04.md`). The workflow that
replaced default setup listed three languages and left Rust out, so Rust had
no CodeQL result from 4 November until this workflow listed it again. An alert
dismissed in that review stays dismissed: GitHub matches an alert by its rule
and location, not by the configuration that reported it.

C and C++ are not analyzed. The only C file is
`ops/grant-crypto/sdk/capi/include/grant_crypto.h`, a header that cbindgen
generates from the Rust source. There is nothing to compile, so the C/C++
extractor has no input and its one run under default setup failed. That
failed run is the stale `c-cpp` entry on the code-scanning tool status page;
a repository administrator can delete that configuration there.

Selecting only changed languages on a pull request leaves configurations
present on main without matching results. GitHub then reports incomplete
coverage, even when the selected language analysis succeeds. The workflow
accepts that for one language. Built: on a pull request whose diff holds no
Rust input (no `.rs` file, Cargo manifest or lock file, toolchain file or
`.cargo/` entry anywhere, nothing under `crates/`, and neither the workflow nor
`.github/codeql/`), the `detect` job leaves Rust out of the matrix. Rust is
about 24 of the workflow's 28 minutes on such a pull request, and a change
with no Rust source cannot add a Rust alert. The pull request's CodeQL check
then names `/language:rust` as a configuration it did not find. Go, Python,
JavaScript/TypeScript and Actions keep their categories on every pull
request, so every pull request still carries a CodeQL result. Pushes to `main`
analyze Rust on every commit. Over the 40 pull requests in
`ops/ci/ci-minutes/baseline-2026-12-03-to-2026-12-06.md`, 26 changed no Rust
input and the change saves 21 runner-minutes per merged pull request on
average.

The two CodeQL rulesets on `main` (`codeql-gate-high` and
`codeql-gate-strict`) are in Evaluate mode. Before either is made Active,
Rule Insights shows whether a pull request with Rust left out would have been
held for the missing configuration; if so, Rust goes back into every
pull-request run in the same change that activates the ruleset.

The workflow has no path filter. It runs for every pull request and every
push to `main`, whatever files changed, so that every merged commit
carries a code-scanning result. A run that does not start leaves its commit
with no result, and a reader of the commit cannot tell that case from a
commit that was never analyzed. Go, Python and
JavaScript/TypeScript finish in about three minutes, most of it the Go builds.
Rust took 11 to 19 minutes under default setup and has a 50 minute limit; the
others have 30. `ops/ci/unfiltered-pr-workflows.txt` lists it with this reason.

The workflow reports one check, `codeql-result` (**built**, not yet required). It
runs after `detect` and every `Analyze` job, whatever they did, and fails when any
of them failed or was cancelled; a job skipped by its `if:` counts as passed, as in
`ci.yml`'s `ci-result`. The workflow also runs on `merge_group`, where nothing is
analyzed (`detect` and `Analyze` are skipped: code scanning protects pull
requests, and the pull request's own run carried the analysis) and
`codeql-result` passes, so a ruleset that requires the check does not hold the
queue. Required is **designed**: once `codeql-result` has run green on `main`
and on three pull requests, a repository administrator adds it as a required
status check, for pull requests and the merge queue, to ruleset 26675757. Until
then a failed or cancelled analysis does not stop a merge. Before this check,
nothing CodeQL ran reported as one check: of the last 200 pull-request runs of
`codeql.yml` (to 10 Dec 2026), 189 succeeded and 7 were cancelled, and no
ruleset read any of them.

Built: `.github/codeql/codeql-config.yml` leaves test directories out of the
analysis (`tests/`, and any `tests/`, `__tests__/` or `testdata/` below the
root). Before it, test code produced 91 of the repository's alerts, and none
of the security alerts among them led to a fix: 25 were dismissed as used in
tests and 2 as false positives. Only directories named for tests are
excluded. Files called `test_*.py` outside them stay in, because some are live
checks: the four security alerts fixed in `ops/smoketest/apptests/` came from
those. Go is built under the tracer, so the setting does not change Go.

### A module missing from the database

A run fails when the database is missing code it was configured to analyze.
The Go step builds every tracked module under the tracer and then fails,
naming each module that did not build, because that module would be absent
from the database and the analysis would pass with nothing read for it.
After `analyze`, `ops/ci/check-codeql-database-coverage.py` reads each
language's database: the run fails when the language has no database, when its
source archive holds no file (the extractor read nothing), and, for Go, when a
tracked module has no `.go` file in the archive (a file counts for the deepest
module holding it, so a nested module does not stand in for its parent). The
detect job runs the script's self-test. Status: built. The check runs on every
pull request and every push to main; whether it blocks a merge follows from
CodeQL's place in the result job and the code-scanning rulesets, which the
repository administrator sets.

The seed-retry fixture intentionally renders SQL and shell with HTML escaping
disabled. It produces no browser content. Its Jinja XSS alert is a false
positive; enabling HTML escaping would alter SQL literals and shell quoting.

## Merge protection

Hosted PR analysis is **built**. It runs when a PR opens and when contributors
push to it. Pushes to `main` and scheduled runs refresh the baseline.
Contributors review hosted findings on the PR and push any fixes through the
usual workflow.

### Evaluate the thresholds

GitHub has two CodeQL rulesets in Evaluate mode on `main`. The
[high-and-errors policy](../../.github/rulesets/codeql-gate-high.json)
evaluates CodeQL errors and high and critical security alerts. The existing
[all-severity evaluation](https://github.com/USAREUR-AF/goatcore/rules/28678785)
provides a comparison. The restored Actions and Rust analysis
([#1160](https://github.com/USAREUR-AF/goatcore/pull/1160) and
[#1248](https://github.com/USAREUR-AF/goatcore/pull/1248)) ran successfully
alongside Go, Python and JavaScript/TypeScript in a
[measured baseline run on main](https://github.com/USAREUR-AF/goatcore/actions/runs/47316151558).
A Go module that fails to build fails the run (see "A module missing from the database").

The separate [managed Code Quality policy](../../.github/rulesets/hosted-code-quality.json)
was designed to evaluate errors in rule-based Code Quality results. It is
**not built**, and is not to be imported: [ci-discipline.md](ci-discipline.md#github-code-quality-runs-codeql-a-second-time)
designs turning Code Quality off, because it runs CodeQL a second time on every
pull request (about 27,600 runner-minutes a week, measured), and `codeql.yml`'s
rulesets above keep the security gate. The paragraph below applies only if
Code Quality stays on. Before starting its evaluation, a repository administrator
confirms the service is producing results on PRs. In repository Settings,
under Rulesets, import the JSON with enforcement set to Evaluate if the
named ruleset is absent. If it already exists, review the existing settings
and update that ruleset.

In Rule Insights, compare the number of distinct PRs each CodeQL threshold
would have blocked. Review what triggered those results, including findings
that needed a fix and unavailable analysis. Collect results for managed Code
Quality independently. Keep the existing default-branch backlog as a
separate cleanup effort.

### Activate and verify

Active finding enforcement is **not built**. After owner review of the
evaluation, a repository administrator changes the
[existing high-and-errors CodeQL ruleset](https://github.com/USAREUR-AF/goatcore/rules/28678786)
to Active in GitHub Settings. Review managed Code Quality for activation
using its own evaluation results. The checked-in files describe the
evaluation settings. GitHub Settings control live enforcement.

For a scanner outage, grant one designated maintainer the **For pull
requests only** bypass on the scanning ruleset during activation. Use it
after normal owner approval and record the outage reason in the PR. Keep
the required PR, signature, contributor and leak protections in their
existing rulesets.

Check the effective rules for `main` through
`gh api 'repos/{owner}/{repo}/rules/branches/main'`. Verify through the
repository's normal merge queue that a PR with a qualifying finding is
blocked and a corrective push clears the block. Verify that pending,
unavailable or failed required analysis prevents merging and that a clean
PR can proceed while unrelated backlog findings remain open. Record the PR head and
results in [#1689](https://github.com/USAREUR-AF/goatcore/issues/1689).
Handle security evidence under [SECURITY.md](../../SECURITY.md).

GitHub's [code-scanning merge protection](https://docs.github.com/en/code-security/concepts/code-scanning/merge-protection)
applies to findings located in the PR diff and excludes merge queue groups.
Verify the block on the PR before it enters the queue. The
[Code Quality thresholds](https://docs.github.com/en/code-security/how-tos/maintain-quality-code/set-pr-thresholds)
cover rule-based findings.
