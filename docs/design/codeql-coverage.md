# CodeQL coverage

Built: `.github/workflows/codeql.yml` analyzes Go, Python,
JavaScript/TypeScript, GitHub Actions and Rust, each under its own category.
A pull request or a push to `main` analyzes a language when that language's
inputs changed; the scheduled and manual runs analyze every language (see
"A language is analyzed when its inputs change"). Go traces builds of all
tracked modules. Python, JavaScript/TypeScript, Actions and Rust use source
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

The two CodeQL rulesets on `main` (`codeql-gate-high` and
`codeql-gate-strict`) are in Evaluate mode. Before either is made Active,
Rule Insights shows whether a pull request with a language left out would
have been held for the missing configuration; if so, every language goes back
into every pull-request run in the same change that activates the ruleset.

The workflow has no path filter. It starts on every pull request and every
push to `main`, whatever files changed, and reports `codeql-result`, so a
commit's checks show that CodeQL ran and which languages it chose (the
`detect` job's log names, per language, the first input that selected it).
Rust has a 90 minute limit, for a private repository's 2-core runner; the others have 30. `ops/ci/unfiltered-pr-workflows.txt`
lists the workflow with this reason.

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

### A language is analyzed when its inputs change

Built. The rule: CodeQL scans a language only when that language's inputs
change, on pull requests and on push to `main`, and every change to a
language's files is still scanned.

A language's inputs are the files its extractor, its build or its queries
read. `ops/ci/codeql-language-inputs.py` lists them, and the `detect` job runs
it to choose the matrix:

| Language | Inputs |
|---|---|
| Go | `*.go`, `go.mod`, `go.sum`, `go.work`, the C and assembly a cgo package compiles (`*.c`, `*.h`, `*.s`), every HTML file (`*.html`, `*.htm`, `*.xhtml`, `*.xht`: the extractor stores them for `html/template`), every file a package embeds (named by a `//go:embed` line of a tracked `.go` file: the build reads it), `signal-server/proto/` (the job generates bindings from it), and the two local actions the job runs (`setup-go-main-cache`, `apt-failover`) |
| Python | `*.py`, `*.pyi`, scripts named without `.py` whose first line is a `python` shebang at either end of the diff (or cannot be read), and every YAML file |
| JavaScript/TypeScript | script and markup files (`*.js`, `*.mjs`, `*.cjs`, `*.ts`, `*.tsx`, `*.vue`, `*.html` and the rest the extractor reads), `package.json`, `tsconfig.json`, and every YAML file |
| Actions | `.github/workflows/`, `.github/actions/` |
| Rust | `*.rs`, Cargo manifests and lock files, toolchain files, `.cargo/` entries, everything under `crates/`, and the local action the job runs (`free-runner-disk`) |
| every language | `codeql.yml`, `.github/codeql/`, `ops/ci/codeql-language-inputs.py`, `ops/ci/check-codeql-database-coverage.py` |

The lists were set from the source archives of databases built by the CLI
version the workflow pins (2.27.6), not from file extensions alone. Python's
and JavaScript's extractors store every YAML file. JavaScript's
`js/empty-password-in-configuration-file` reads every YAML and JSON file in
the database, and both languages' serverless models read handler definitions
from YAML, so a YAML change can change their results. Test directories are
not inputs of Python and JavaScript/TypeScript, because
`.github/codeql/codeql-config.yml` leaves them out of the database. After each
analysis, `ops/ci/check-codeql-database-coverage.py` fails the run when the
database holds a file of the checkout that the language's list does not
match, so a file type an extractor starts reading cannot stay out of the list
unnoticed (see "A module missing from the database").

Which change is read:

- **Pull request:** the pull request's diff (its merge commit against the
  base).
- **Push to `main`:** the diff from the commit of the last successful
  `codeql.yml` push run on `main` to this commit. `detect` reads that run from
  the Actions API. A push run that failed, was cancelled, or was dropped while
  waiting (the `main` concurrency group keeps one waiting run and replaces it
  when a newer push arrives) leaves its changes in the next run's diff, so they
  are analyzed then. When no successful push run among the last 100 has a
  commit that is an ancestor of this one, every language is analyzed.
- **Schedule and manual runs:** every language, so query-pack updates reach
  every baseline each week.
- A diff that cannot be read, or an Actions API that does not answer, selects
  every language.
- Both diffs list a moved file by its old and new paths (`--no-renames`) and
  read the names NUL-separated (`-z`), so a name git would quote is matched
  as it is.

A language left out keeps its latest analysis on `main`: GitHub keeps the
newest analysis per category, so open alerts stay open and nothing about the
unchanged files changes. A pull request's CodeQL check names the categories
it did not run as configurations it did not find. A run that selects no
language skips `Analyze`, and `codeql-result` still reports.

**Measured** (16 December 2026). Wall minutes a job, the last 15 push runs
and 30 pull-request runs to that day: Rust 32.7, Go 3.8, Python 3.0,
JavaScript/TypeScript 1.5, Actions 1.0. Of the 300 first-parent commits on
`main` from 10 to 16 December (back from `4d421284a`), the share that touched
each language's inputs: Go 26, Python 164, JavaScript/TypeScript 145,
Actions 58, Rust 73; 77 touched none. A push run analyzed every language
before, about 42.0 minutes; with the rule, about 10.9 on average. A
pull-request run analyzed the four short languages every time, about 8.7
minutes, and Rust when Rust changed; with the rule the four take about 2.6.
A merged pull request has one push run and 1.67 pull-request runs, so the
saving is about 31 minutes on push and 10 on pull requests, about 41
runner-minutes per merged pull request.
These are estimates from the commit shares; the minutes after the change are
measured from runs once it has run on `main` for a day.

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
run also fails when the database holds a file of the checkout that is not one of
the language's inputs (`ops/ci/codeql-language-inputs.py`): files outside the
checkout, such as a toolchain's or a dependency's, are not checked. The
detect job runs both scripts' self-tests. Status: built. The check runs on every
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
