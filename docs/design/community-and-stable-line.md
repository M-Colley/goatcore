# The community and the stable line — where work lands, what to build on, and what to expect

| Field | Value |
|---|---|
| Status | **Built: the `stable` workflow, its check and its guard, the release page with the versions that go together, and the `community` label. Designed: the parts marked so in "Status of each part".** |
| Anchor ADR | [ADR 1231](../adr/1231-one-development-branch-and-a-stable-line-that-follows-releases.md) |
| Composes with | [ADR 1228](../adr/1228-goatbuilder-keeps-its-four-surfaces-and-removes-only-in-a-major-release.md) (compatibility and deprecation), [ADR 1221](../adr/1221-outside-contributions-need-a-known-author-or-a-recorded-security-review.md) (`contributor-trust`), [release-candidate-validation.md](release-candidate-validation.md) |
| Audience | anyone who builds on goat or contributes to it, and the maintainers |

## The approach in one paragraph

goat already ships by releases and tags. This design makes that pattern
consistent, so that `main` keeps moving fast and everyone knows which
version to build on and what will not change under them. The maintainers also aim
to answer validated outside contributors within one working day.

## Three names, three uses

| Name | What it is | Use it when |
|---|---|---|
| `main` | The one development branch. Every change lands here, many times a day | You are contributing. Open your pull request against `main` |
| `goatcore/vX.Y.Z` | A release of the whole repository: a signed tag at the commit of the goatbuilder release with the same version, cut after that commit has run in a standing environment | You want a fixed reference. Pin this tag |
| `stable` | A branch that always points at the newest `goatcore/v` tag. It takes no pull requests | You want the newest release by a name that does not change |

The component tags (`goatbuilder/vX.Y.Z`, `goat-cli-vX.Y.Z` and the others)
stay as they are: each publishes one component's binaries. The whole-tree
release is cut at a goatbuilder minor release, so the two share a commit and
a version.

## How the stable line moves

1. A goatbuilder minor release `X.Y.0` is tagged from `main` and published.
2. The maintainers run it in a standing environment.
3. A maintainer cuts the signed tag `goatcore/vX.Y.0` at the same commit.
4. `.github/workflows/stable.yml` runs `ops/release/stable.py check`. The
   check refuses the tag unless it names a commit on `main`, a tag
   `goatbuilder/vX.Y.0` names the same commit, and `stable` is an ancestor
   of it.
5. The workflow fast-forwards `stable` to that commit and publishes the
   release page.

Nothing else moves `stable`. `.github/workflows/stable-guard.yml` closes a
pull request opened against it and fails when a person pushes a commit that
is not a whole-tree release. A ruleset refuses deleting the branch and
moving it backwards.

A patch release moves the stable line only when a maintainer cuts
`goatcore/vX.Y.Z` for it, which they do when the patch carries a fix that
people on the stable line need.

## Which versions go together

The release page of each `goatcore/v` tag lists the newest release of each
component contained in that commit, written by
`ops/release/stable.py table`, and the versions of other projects the
release works with, kept in `ops/release/works-with.md`.

## What stays compatible

From goatbuilder 1.0, its configuration, commands and flags, machine-readable
documents and error codes change only by additions. A command, flag or field
that is to be removed keeps working, with a warning that names its
replacement, for at least two minor releases and at least 90 days, and is
removed only in the next major release ([ADR 1228](../adr/1228-goatbuilder-keeps-its-four-surfaces-and-removes-only-in-a-major-release.md)).
Before 1.0, a minor release may change an interface, and the release notes
say so. `docs/RELEASE-CONTENTS.md` lists each component and its status.

## What an outside contributor can expect

| What to expect | How it is kept |
|---|---|
| Once validated, a first reply within one working day, as an aim and not a guarantee | A contributor is validated when registered in a goat community environment with a linked GitHub account, or with an earlier merged pull request (the tier `known` of `contributor-trust`). Validation takes work from both sides and has no fixed time. The reply is in words: who has it, and what happens next |
| Outside pull requests are worked first | The `contributor-trust` check labels them `community`; maintainers work that list before their own |
| Maintainers carry the rebase | A pull request does not have to be up to date with `main` to merge. When it conflicts, a maintainer rebases it |
| Work is not replaced without a word | A maintainer's pull request that carries the same change says so in the contributor's pull request before that one is closed, and credits the commits |

A pull request from an author who is not yet known to the project also
needs a recorded security review before it merges
([CONTRIBUTING.md](../../CONTRIBUTING.md), "Outside contributions").

## Large programs

A program of many pull requests is built on a branch `integration/<name>`
and reaches `main` as a small number of reviewed changes. A program whose
releases are tagged from `main` every few days stays on `main`.

## Fixing a released version

Fixes land on `main` and are released by tag. A branch `release/X.Y` is
created from a tag only when a supported release needs a fix that cannot
wait for the next release; the fix merges to `main` first and is
cherry-picked to the branch.

## The changelog, one file per entry

goatbuilder's changelog, `crates/goatbuilder/CHANGELOG.md`, is built from
one file per entry, so a pull request that adds an entry edits no shared file
and two such pull requests never conflict. Until 19 Nov 2026 every such pull
request also committed the render of the entries into `CHANGELOG.md`'s
Unreleased section, and each merge then made every other open pull request
with an entry conflict there (nine at once). That section is now one fixed
line, never a render (built).

**Where entries live.** Each entry is a file
`crates/goatbuilder/changelog.d/<slug>.md`, its name in lower case letters,
digits and hyphens. The directory's `README.md` tells a contributor how to
write one and is not an entry.

**What an entry declares.** A header between two `---` lines, then the body:

- `heading`: one of the three headings every release uses, "For someone
  deploying", "For someone contributing" or "To be removed";
- `title`: the entry's one-line heading, for example "Fixed: a federate run
  killed in phase 11 resumes and brings the link up";
- either value may be wrapped in one matching pair of quotes, as YAML
  allows; the pair is removed before the value is checked or rendered
  (built), so a quoted title never renders with its quotes;
- the body, in Markdown, with no heading of level 1 to 3, ending with the
  pull request's number.

**The Unreleased section.** Between two marker lines under `## Unreleased`,
`CHANGELOG.md` holds one fixed line (`POINTER` in `ops/release/changelog.py`)
saying where the entries are and how to read them. Nothing reads a rendered
Unreleased section: the release folds from the entry files, the release body
is `.github/release-notes/`, and neither the book nor the compatibility
tooling reads the changelog. `ops/release/changelog.py show` prints the
entries as the next release will render them: each heading that has an
entry, as `###`, and under it each entry's title, as `####`, then its body,
in file-name order. A heading with no entry is left out. The `docs-guards`
run writes `show` into its summary. `write` puts the pointer line back.

**The check.** `ops/release/changelog.py check` fails when an entry is
malformed, when the text between the markers is anything but the pointer
line (a committed render or a hand edit; the reason says to keep the entry
and take the base branch's `CHANGELOG.md`), or
when there is text between `## Unreleased` and the first marker or between
the last marker and the newest release. It also fails when an entry's whole
rendered block (its title line, a blank line and its body; a title alone can
repeat between releases, and a title is matched quoted or unquoted, as older
sections wrote it quoted) is inside a released section. When that section at
its release does not hold the block, the entry landed there after the
release, and the check says to restore the section and keep the entry; when
it does, the entry was released and its file was left behind, and the check
says to remove the file. These reasons come before the pointer-line one. It runs in the
`docs-guards` workflow, with the whole history checked out, after its own
self-test (`--self-test`), which proves each refusal and the release step on
a copy and on a git history of its own.

**A release.** The version pull request runs `ops/release/changelog.py
release <version> <date>`. It writes `## <version> — <date>` above the
newest release, with all three headings, and "Nothing." under a heading with
no entry; it removes the entry files and leaves the pointer line. The
release's opening summary, and any grouping such as "Not in <version>", are
then added by hand in the same pull request. A released section is never
rendered again, and is never edited after its release: the check holds it to
its text at the tag `goatbuilder/v<version>`, or, before the tag exists, at
the release commit as it was committed (the oldest `chore(release):
goatbuilder <version>` commit on the first-parent history that does not touch
the baseline file below, so a release-notes change with the same subject is
never taken for it), never to a re-render. A release-notes change, the one route for editing a released
section, adds or updates that section's line in
`ops/release/changelog-released-baseline.txt` (`<version> sha256:<hash of
the section>`) in the same change. A line for a section that is as released
is refused as stale, so the list only shrinks; it starts with 0.5.3 and
0.6.0, both edited after their release. A version whose release cannot be
read (no tag and no release commit, or cut off in a shallow clone) is skipped
with a note, never passed silently.

The phase catalog's tables are rendered differently: one source, a generated
region between marker lines, a check that the region equals the render, and
`--write` to rewrite it (`ops/ci/check-phase-catalog.py`).

**A pull request cut before a release.** Built
(`ops/ci/check-changelog-base-current.py`, tests
`ops/ci/test_check_changelog_base_current.py`, in `docs-guards`). A pull
request that only adds or changes entry files merges correctly at any base. A
release made after the branch was cut did not know its file, which stays and
goes into the next release, and nothing of the entry is in `CHANGELOG.md` to
mix into the release. A test proves this on a git history of its own: an
entry-only branch cut before a release, merged after it with `git merge-tree`,
passes this check, and the merged tree alone passes `changelog.py check`, the
two steps a merge queue's changelog guard runs. A pull request that changes
`CHANGELOG.md` itself (a release, or release notes) is refused while the
base's `CHANGELOG.md` has a `## X.Y.Z` section its own lacks: it is rebased
first. A section folded on `main`, never tagged and replaced by another version
(`1.0.0-rc.1`, released as 0.10.0) is listed in
`ops/release/changelog-withdrawn.txt` and is not looked for; built. Before the pointer line, a branch cut before a release carried its
rendered entry into the old Unreleased section, and a three-way merge put
those lines inside the release, as two pull requests did after 0.7.0; that
is why the check exists. The check reads the merge
GitHub made (its first parent is the base, its second the pull request's
head) with the whole history checked out. Without a merge base it fails and
says why. It cannot see a release that lands after its run; a merge made
then is refused on `main` by `changelog.py check`, which names an entry
already in a released section.

## The ADR index, one row per ADR file

`docs/adr/INDEX.md` lists every ADR. A new ADR's row is rendered from the ADR
file itself, so a pull request that adds an ADR edits no shared file.

**What an ADR declares.** Everything its row needs is already in the ADR, in
the header that `docs/adr/TEMPLATE.md` gives it:

- the number, from the file name `NNNN-<slug>.md`, one file per number;
- the title, from the first line, `# ADR NNNN — <title>`;
- the status, the `| Status | ... |` row of the header table, verbatim;
- the notes, the ADR numbers named in its `| Amends | ... |` and
  `| Supersedes | ... |` rows, written `Amends 1225; supersedes 1100`, or `—`.

A Status written another way, as a `**Status:**` line or in YAML front
matter, is refused with the reason, never read by guessing.

**Where the rows go.** The rows of ADR 1234 and below stay as they are, kept
by hand. Every ADR above 1234 is listed in one table, under the heading "ADRs
above 1234, rendered from their own files", between two marker lines. Its
columns are #, Title, Status and Notes. It is its own table because a marker
line inside a Markdown table would end the table.

**The check.** `ops/release/adr_index.py check` fails when an ADR above 1234
cannot be read, when the table differs from its render, or when a row for an
ADR above 1234 is written by hand anywhere else in the file. `write`
rewrites the table. Both run in `docs-guards`, after the script's own
self-test. The existing ADR checks stay: number uniqueness, every ADR has a
row, and an INDEX status that agrees with its ADR. A rendered row has the
same shape as a hand-kept one, so each reads both.

**Why the rows of 1234 and below are not rendered.** Rendered from their
files today, about 200 of the 359 rows would change: 62 titles differ from
the files' first lines; 203 status cells differ from the files' Status
(formatting, dates, and amendment notes kept only in INDEX), and 107 files
write their Status in another form; the fourth column holds scope, notes or
a paragraph of decision text. Thirteen rows disagree with their ADR on the
status itself, and which side is right is each owner's decision
(`ops/ci/check-adr-index-status-agrees.sh`). Moving those rows into the
render is per-owner work, one ADR at a time, after which the frozen
boundary can move down.

**What still edits a hand-kept row.** When a new ADR supersedes one of
1234 or below, the old ADR's `Superseded by` and Status change in its own
file, and its hand-kept row's Status changes to match, as before; the
status check holds the two to each other. An amendment changes nothing in
the old row: the new ADR's row says what it amends.

## Status of each part

| Part | Status |
|---|---|
| `stable` workflow and `ops/release/stable.py`, with tests in `tests/test_stable_line.py` | built |
| Release page with the versions that go together | built |
| The branch `stable` | created by the first `goatcore/v` tag cut at a goatbuilder release |
| Guard: a pull request against `stable` is closed, and a push by a person is checked (`.github/workflows/stable-guard.yml`) | built |
| Ruleset `stable-follows-releases`: `stable` cannot be deleted or moved backwards | built |
| `community` label applied by `contributor-trust` | built |
| First reply to a validated contributor within one working day | an aim, kept by the maintainers |
| Release notes with the headings "for someone deploying", "for someone contributing", "to be removed" | designed |
| The example environments move to each new `goatcore/v` tag by a pull request the release opens | designed |
| goatbuilder's changelog built from one file per entry (`crates/goatbuilder/changelog.d/`, `ops/release/changelog.py`), checked in `docs-guards` | built, self-test only |
| goatbuilder's Unreleased section one fixed pointer line, never a render; `changelog.py show` prints it; entry-only pull requests merge at any base | built, self-test and a git-history test |
| The ADR index's rows for ADRs above 1234, rendered from each ADR's header (`ops/release/adr_index.py`), checked in `docs-guards` | built, self-test only |
| The ADR index's rows for ADR 1234 and below rendered too, reconciled by each ADR's owner | designed |
| The error-code reference rendered from one file per entry | designed |
| A column in `docs/RELEASE-CONTENTS.md` saying whether each component's interface is kept between releases | designed |
