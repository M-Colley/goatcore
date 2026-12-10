# goatbuilder's promise to the last release

Four surfaces of goatbuilder are what other people build on: the
configuration, the commands and flags, the `-o json` and `-o yaml` documents,
and the error codes. This directory holds what the last release did on the
commands and flags and on the documents, and `compat.py` checks that a build
still does it. The rules are the ones in "What 1.0 promises" in the goatbuilder
1.0 gate (rows A3 and A4).
The configuration files of every release (row A2) are kept with the crate's
tests and checked by `cargo test -p goatbuilder --test config_compat`; see
[crates/goatbuilder/tests/compat/README.md](../../../crates/goatbuilder/tests/compat/README.md).
The error codes (row A5) are held to the last release by
`ops/ci/check-error-codes-kept.py`, which reads the catalog at the release tags
with `git show` and keeps no copy here.

```bash
cd crates && cargo build -p goatbuilder && cd ..
bash ops/ci/check-goatbuilder-compat.sh crates/target/debug/goatbuilder
```

The script runs the check's own tests and then the check. CI runs it in
`.github/workflows/goatbuilder-pr.yml` on every pull request that touches the
crate, the schema, the catalog or this directory.

## The last release

`baseline.yaml` names it: `goatbuilder/v0.18.6`, commit `2e3d5d36`, with the
SHA-256 of the released `goatbuilder-linux-amd64` binary the baseline was
recorded from and of the `SHA256SUMS` that listed it. That binary's SHA-256 must
also be its line in `crates/goatbuilder/tests/upgrade/releases.sha256`, the one
list of published release checksums, which the upgrade tests (gates E1 to E3)
own and compat only reads. The baseline is the newest release that list pins
(`test_compat.py`, `TheKeptBaseline`), so a release pinned there moves the
baseline in the same pull request. Nothing here is read from the network at check time: the
baseline is committed, so a check's result depends only on the tree and the
build, and, for row A1 from a 1.0 baseline, on the release tags in the checkout
and today's date.

| Row | Rule | Kept here | Recorded from |
|---|---|---|---|
| A3 | No command or flag of the last release is gone or renamed, unless `deprecations.yaml` names it. A flag that took a value still takes one; a value a flag or argument accepted (`[possible values: …]` in its `--help`) is still accepted, unless `deprecations.yaml` names it with `value:`; an optional positional argument does not become required; no positional argument is dropped | `surface.json` | `goatbuilder docs --markdown` of the released binary, which equals the release's `docs/reference/goatbuilder/command-reference.md`, and each command's `--help` for its possible values |
| A4 | Each kept document is still produced by the same invocation, with the same version (`schema`; a document that had none may gain one), the same exit code, and no field removed or retyped. A list that had entries must still have entries. Added fields pass | `documents/manifest.yaml`, `documents/<name>.<format>`, `documents/fixtures/` | the released binary, run on the fixtures kept beside the documents |
| A5 | Every code of the last goatbuilder and goat-cli release is still in `ops/errors/catalog.yaml` with the same title, unless its entry is marked `retired:` | nothing: `ops/ci/check-error-codes-kept.py` checks it | `ops/errors/catalog.yaml` at the release tags |

## When a release is published

The release's own pull request does not move the baseline: the check holds
the release to the one before it. After the tag is published, one pull request
moves the baseline to it:

```bash
v=0.6.0
curl -fsSLO https://github.com/USAREUR-AF/goatcore/releases/download/goatbuilder/v$v/goatbuilder-linux-amd64
curl -fsSLO https://github.com/USAREUR-AF/goatcore/releases/download/goatbuilder/v$v/SHA256SUMS
grep linux-amd64 SHA256SUMS | sha256sum -c && chmod +x goatbuilder-linux-amd64
python3 ops/goatbuilder/compat/compat.py refresh --tag goatbuilder/v$v --bin ./goatbuilder-linux-amd64 --sums SHA256SUMS
```

`refresh` refuses a binary whose SHA-256 is not the goatbuilder binary entry
of that `SHA256SUMS`, one that disagrees with the shared pin list for a
release already pinned there, and one whose `--version` is not the tag's: a
local build of main reports the same version as the last release, so the
version alone proves nothing. It runs the kept invocations in a temporary
worktree at the tag's commit, removed when it ends, so a checkout ahead of the
tag records what the release answers in its own tree. It never writes the pin list, and `check` refuses
a `baseline.yaml` whose binary that list does not pin (it names the file). It rewrites
`surface.json`, the documents and their exit codes, and
`baseline.yaml`. Review the diff: a document or code that changed between the two
releases is a change the release made, and its notes should say so.

**The pin comes first, and its reviewer checks it against the release page.**
Adding a release to `crates/goatbuilder/tests/upgrade/releases.sha256` is a
deliberate step, made in the pull request that names the release in the
upgrade tests: every line there makes their `fetch.sh` download that release.
Until that line exists, `check` refuses the moved baseline. Its reviewer
compares the new lines with `SHA256SUMS` on the tag's release page (and may
verify `SHA256SUMS.cosign-bundle`); for a release not yet pinned, `refresh`
trusts the `SHA256SUMS` it is given. A follow-up has `refresh` fetch
`SHA256SUMS` from the tag's release URL itself.

**The list is read three ways and they must agree:** by the upgrade tests'
`fetch.sh` (`read -r want path`), by their `released.rs`
(`split_once("  ")`) and by compat. `test_compat.py` checks that every line has
exactly the shape `SHA256SUMS` writes (64 lowercase hex, two spaces,
`vX.Y.Z/goatbuilder-<os>-<arch>`, no path twice) and that the readings agree.

## Changing a surface on purpose

- **A command or flag to be removed or renamed.** Add an entry to
  `deprecations.yaml` naming the command (and flag), its replacement and the
  release that first warns. Until the baseline is 1.0 or later, the entry
  excuses the removal at once. From a 1.0 baseline it excuses it only after
  the deprecation period (ADR 1228, row A1). All of these must hold:
  - the build is a later major release, and its version is not yet tagged;
  - the release the entry names shipped a `deprecations.yaml` that names the
    item, so a binary of that release warned (read with
    `git show <tag>:ops/goatbuilder/compat/deprecations.yaml`). An entry that
    names an earlier release than the first that shipped it is refused;
  - two minor releases (x.y.0 with y > 0, of any major) were tagged after
    it and before the build's version;
  - 90 days have passed since it was tagged.
  The check reads the tags' dates from the checkout and today's date in UTC,
  and a refusal names the date it compared against and the date the period
  ends. The build's version is read from `crates/goatbuilder/Cargo.toml`, which
  main carries at the last release's version until a version pull request
  changes it, and the release tag goes on that pull request's merge. So a
  removal lands only in the pull request that sets the version to X.0.0: the
  check reads the base branch's version (the merge's first parent in CI, else
  the merge base with origin/main) and refuses a removal once the base already
  carries X.0.0, since anything merged after the version pull request ships in
  a later minor release.
  A release's shipped list names an item only from the first release that
  carries the warning (#798, after v0.7.0); every list shipped from 0.4.1 to
  0.7.0 is empty, so no entry can pass this condition with an earlier release.
- **An error code no longer printed, or whose fault is renamed.** Keep the
  entry in the catalog and mark it `retired: "<tag>: <why>"`, such as
  `retired: "goatbuilder/v0.6.0: standup reads the site from the plan"`
  (docs/design/error-interpretation.md). A different fault gets a new code.
  `ops/ci/check-error-codes-kept.py` checks it, not `compat.py`.
- **A kept exit code that changes** (before 1.0 only; exit codes are a
  promised surface). Edit that invocation's `exit` in
  `documents/manifest.yaml` in the same pull request and give the reason in
  `exit_changed:`. `release_exit` keeps what the release did, and `check`
  refuses an `exit` that differs from it without a reason. The next refresh
  records the release's own exit in both and drops the reason. `validate-not-yaml` keeps 0.9.0's exit 2 for this purpose.
  From a 1.0 baseline (`baseline.yaml` names `goatbuilder/v1.0.0` or later),
  `check` refuses `exit_changed:` on any kept invocation, with or without a
  changed `exit`: a kept exit code changes only in a major release (ADR 1228).
  It is accepted again only when the build's version in
  `crates/goatbuilder/Cargo.toml` is a later major than the baseline's; an
  unreadable version counts as the same major.
- **A kept document whose shape must change.** It cannot within one version:
  add the new field beside the old one, or publish a new document version.
- **A field a format carries only on some entries** (conditional fields). The
  A4 check merges the fields of every entry of a list, so a field that only some
  entries carry looks gone when no kept entry carries it any more. List it in
  `conditional.yaml`: the format (`schema:`), the list (`items: hits[]`), the
  field, `present_when:` (the entries that carry it) and the reason. The check
  then holds it per entry: it may be absent from an entry the condition does not
  name, and stays, with the release's type, on every entry it does. Today's one
  entry is the interpretation's `hits[].score`, carried by a lexical guess only;
  a refusal that gains its own code turns its guesses into one code hit with no
  score.

## Verbs that change state

`deploy`, `rollback`, `plan`, `standup` and `teardown` write into the fixture
they run on. Their invocations name the fixtures they need in `scratch:`; each
run copies those from `documents/fixtures/` into a fresh directory, `{scratch}`
in the arguments names it, and its path is written back as `{scratch}` in the
output, so the kept document names no machine's directory and the kept
fixtures are never changed.

## The run journal

`documents/fixtures/journal/` keeps two run journals
(`goatbuilder.federate.state/v1`) and the declaration they belong to:

- `v1/state.json`, a peering run to the end by this build;
- `later/state.json`, the same journal as a later goatbuilder might leave it:
  phases 3 and 14 and the last run hold the outcome `deferred`, which no
  build knows (`waiting` becomes known in 0.6.0), and `written_by` and
  phase 14's `session` are fields no build writes.

A4 keeps `federate status` of each. 0.6.0 reads both: it shows the later
journal's unknown outcomes as written (0.5.1 and 0.5.3 refused it as unreadable,
GB-182), so the second's kept document is now that reading.
The rule itself (shown as written, not passed on resume, unknown fields kept
on rewrite) is proven by `crates/goatbuilder/tests/journal_from_a_later_build.rs`,
which lands with the reader that passes it.

The run-record verbs (`runs`, `show`, `runs diff`) read the run records under
the project's state directory. `documents/fixtures/runs/` holds a checkout whose
`goatbuilder.yaml` declares that directory inside the fixture, and two records
the published 0.6.0 wrote there: a `deploy` and a `rollback` of the basic
fixture, each stopped by its first refusal, with the scratch directory they ran
in written as `/tmp/goatbuilder-compat`. A4 keeps `runs`, `show` of the second
and `runs diff` of the two.

## A goatlite already handed over

`documents/fixtures/grown/` holds a checkout with no `goatlite.yaml` whose
`ops/goatbuilder/goatbuilder.yaml` starts with the header `grow` writes. A4
keeps `grow --dry-run` on it: the answer that the goatlite is already handed
over, exit 0, with nothing changed. A dry run on a goatlite that is not yet
handed over runs the checkout's own `ops/scripts/goatlite-render.py`, which
a kept fixture would have to copy, so that run is not kept.

## A document that depends on the machine

`doctor`'s rows are the tools, credentials and network of the machine that runs
it, and its exit code says how that machine fared, so its document differs from
machine to machine. Its invocation carries `machine_dependent:` with that
reason. For such a document the exit code is not compared, and in each list
only the fields every entry of the release's document carried are held
(`shape_common` in `compat.py`): a row that passes on one machine and fails on
another, and so lacks or carries `fix`, is no break. Its envelope (`schema`,
`verb`, `ok`, `exit`, `checks`), its version, and a list that had entries
keeping entries are held as for any kept document. The document refresh records
is the release binary's `doctor` on the machine that ran the refresh; record it
with a scratch `HOME` and a system `PATH` (`env -i HOME=<scratch> PATH=/usr/local/bin:/usr/bin:/bin`),
so it names no person's paths.

## What is not checked here

- The text of tables printed for a person, and the shell scripts beside the
  binary: neither is promised.
- The meaning of a flag beyond whether it takes a value and which values it
  accepts, and exit codes beyond the kept invocations. A flag whose values are
  checked in code rather than declared to clap lists none in `--help`, so its
  values are not compared. A `ValueEnum` whose variants gain their own doc
  comments makes clap print its values as a bulleted list instead of
  `[possible values: …]`. The parser does not read that list, so such a change
  fails loudly ("lists none now"), and the parser is extended in that change.
- The verbs listed under `not_kept:` in `documents/manifest.yaml`, each with
  its reason (a script or Markdown instead of a document, or a verb that reads
  a deployment or git history no fixture holds
  yet). Every other verb has at least one kept document, and a test refuses a
  verb that has neither; the list only shrinks.
- `federate` past its first refusal and its journal: a peering needs the
  federation test world, which the compat check does not build.
- `explain <code> -o json` prints the catalog entry without a `schema` field,
  so that document carries no version yet. A document kept with no version
  may gain one (it is an added field); a document kept with a version must
  keep exactly that version.
