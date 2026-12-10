# ADR 1313 — From 1.0, the goat CLI's commands, machine output, error codes, profile directory and accepted formats change only by additions, and a deprecated one is removed only in a major release

| Field | Value |
|---|---|
| Status | Proposed |
| Date | 2026-12-08 |
| Repo scope | goat core (`goat-cli`) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1228](1228-goatbuilder-keeps-its-four-surfaces-and-removes-only-in-a-major-release.md) (the same promise for goatbuilder), [ADR 1019](1019-goat-cli-unified-operator-binary.md) (the binary), [ADR 1024](1024-goat-cli-internationalization.md) (prose is translated, the machine surface is not), [ADR 1199](1199-one-error-catalog-interpreted-by-both-clis.md) (one error catalog) |

## TL;DR (for a layperson)

People call `goat` from their own scripts, read its `--json` output in
programs, look up its error codes in runbooks, and keep a profile directory
that it wrote months ago. This record says that from version 1.0 none of that
breaks within the 1.x releases: things are added, never taken away or changed
in meaning. Something that has to go keeps working, with a warning that names
its replacement, and is removed only in version 2.0. A check on every change
compares the tool with its last release, so a break is caught before it
merges.

## Context

`goat` is the binary every participant of a goatnet installs. At
`goat-cli-v0.5.21` it has 146 operator-facing leaf commands
([goat-cli-ui-parity.md](../design/goat-cli-ui-parity.md)), 130 `--json`
flags across 36 source files, 35 `E_*` error codes and a documented exit-code
table (`crates/goat-cli/src/exit_codes.rs`). Its users' scripts, pipelines and
runbooks live outside this repository, where a change to `goat` cannot update
them.

Two of the five surfaces below are already held by a check. Error codes are:
`ops/ci/check-error-codes-kept.py` compares the catalog with the newest
`goat-cli-v<x.y.z>` tag. The split between translated prose and the
locale-invariant machine surface is: ADR 1024 and its catalog gate. The other
three are held by habit. No check compares the command tree, the `--json`
documents or the profile directory with the last release, and no `--json`
document carries a version.

ADR 1228 excludes the `goat` client from goatbuilder's promise. This record
gives `goat` its own.

## Decision

### The five surfaces and their rules

| Surface | Defined in | Rule from 1.0 |
|---|---|---|
| Commands, flags, positional arguments, the values a flag accepts, `GOAT_*` environment variables and exit codes | The command reference generated from the binary (`goat docs --markdown`); `crates/goat-cli/src/exit_codes.rs` | None is removed, renamed or changed in meaning in 1.x. A flag that takes a value keeps taking one. An optional argument does not become required. Exit codes 0 to 9, 20 to 24, 124 and 130 keep their meaning |
| Machine output: every `--json` document and every NDJSON stream (`--narrate-json`, `sub --json`) | A kept set recorded from the last release | Each document carries its version in a `schema` field. Within one version, fields are added and never removed or retyped. A change that would remove or retype a field is a new version, and a new version waits for the next major release. Machine output is the same under every `--lang` |
| Error codes `E_*` | `ops/errors/catalog.yaml` and `ops/errors/catalog.d/` | A code is never reused for a different fault and its title does not change. A code no longer printed stays in the catalog with `retired: goat-cli-vX.Y.Z` |
| The profile directory: `config.toml`, and under `contexts/<name>/` the files `profile.toml`, `mtls.cert.pem`, `mtls.key.pem`, `xwing.seed`, `ca-roots.pem`, `portal.token`, `bundle.cbor` | `crates/goat-cli/src/profile.rs` | A profile directory written by 1.0 loads on every 1.x and means the same thing. A new file or key is optional, and its absence gives the 1.0 behavior. A 1.x release does not rewrite a file into a form 1.0 cannot read |
| Formats `goat` accepts from others: the enrollment bundle and the federation package | `ops/enrollment/bundle`; [federation-package-spec.md](../design/federation-package-spec.md) | Every version of a format that 1.0 accepts is accepted by every 1.x |

### Spelling of machine output

`--json` is the kept flag. goatbuilder's spelling, `-o json`, is not added:
`-o` already names an output path in `goat blob`, and a second spelling on
130 flags gives a caller nothing.

### Deprecation

The period is ADR 1228's. A command, flag, field or file that is to be removed
keeps working, with a warning on stderr that names its replacement, for at
least two minor releases and at least 90 days from the release that first
warns, whichever is later, and is removed only in the next major version. The
warning is prose: it never appears in `--json` output.

### What is not promised

The text printed for a person, in any language. The layout and key bindings of
the terminal interface (`--tui`, `goat top`). Commands hidden from `--help`.
The content of the sandbox and the tutor. What a plugin (`goat-<name>` on
`PATH`) does; a built-in command added in a later release takes precedence
over a plugin of the same name. The goatnet's own services: `goat` 1.x works
with the service versions a supported goatbuilder 1.x release deploys, and
that is tested (gate row C6), not promised beyond it.

### The checks

Each rule has one check, run on every pull request that touches the crate and
recorded against the last release, as goatbuilder's are
(`ops/goatbuilder/compat/`). The rows of the goat CLI 1.0 gate
([goat-cli-v1-gate.md](../design/goat-cli-v1-gate.md), group A) name them.
This record is row A1.

### When it takes effect

The rules bind from the `goat-cli-v1.0.0` tag. The checks run before it, on
the 0.x releases, so the surface that is frozen has already been compared
release to release. Removals and renames wanted before the freeze happen in
0.x and are listed in the release notes.

## Alternatives considered

**Extend ADR 1228 to cover `goat`.** ADRs are not rewritten, and the two tools
differ: `goat` has no configuration file of the kind `goatbuilder.yaml` is, and
has a profile directory and accepted formats that goatbuilder does not.

**Promise only the `--json` documents and error codes.** Scripts call commands
and flags and branch on exit codes; a promise that leaves those out protects
the output of a command that may no longer exist.

**Version each command separately.** A per-command version is a second thing
for every caller to track. One binary version and a `schema` field per
document carry the same information.

## Consequences

**Positive.** A participant's scripts, a partner's pipeline and a runbook that
names `E_OFF_MESH` keep working across 1.x. A removal is visible two minors
ahead.

**Negative.** A name chosen badly before 1.0 stays until 2.0. Every `--json`
document needs a `schema` field and a kept sample before the freeze, which is
work on 130 flags. The command tree is large, so the review before the freeze
is long.

## Assessor view (SCA-R)

Configuration management (CM-3, CM-4): a change to a released interface is
detected by an automated comparison with the last release before it merges,
and a removal follows a recorded deprecation period. System and services
acquisition (SA-10): the interface a participant depends on is under
developer configuration management with a test per rule. No waiver is needed.
Residual risk: a behavior change that keeps names and types passes the
comparison; the golden tests (`crates/goat-cli/tests/cmd/`) are the
compensating control.

## Trigger conditions for revisit

- A security fix cannot be made without removing or changing the meaning of a
  kept item. The fix ships, the break is named in the advisory, and this
  record is superseded with the exception stated.
- A surface listed under "What is not promised" gains callers that depend on
  it (for example, programs driving the terminal interface).
- goatbuilder's period in ADR 1228 changes.
