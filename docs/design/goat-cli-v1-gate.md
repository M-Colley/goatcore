# goat CLI 1.0 — what it promises and the tests that decide it

| Field | Value |
|---|---|
| Status | **Open.** Checked against `main` at 99e30412 and the release `goat-cli-v0.5.21` on 8 Dec 2026: of 33 rows, 2 are measured, 8 are built, 3 are built in part, 1 is designed, and 19 are not built or not measured |
| Design | [ADR 1313](../adr/1313-from-1-0-the-goat-cli-keeps-five-surfaces-and-removes-only-in-a-major-release.md) (the promise, Proposed) · [ADR 1019](../adr/1019-goat-cli-unified-operator-binary.md) · [goat-cli-e2e-testing.md](goat-cli-e2e-testing.md) · [goat-cli-error-codes.md](goat-cli-error-codes.md) · [goat-cli-mesh-download.md](goat-cli-mesh-download.md) · [release-roadmap.md](release-roadmap.md) (when 1.0 ships, relative to goatbuilder) |
| Audience | whoever decides that `goat`'s gate is closed, and anyone whose scripts, pipelines or runbooks depend on `goat` |

## What this is

`goat` 1.0 is the first release of the goat CLI that carries a promise: a
script, a pipeline or a profile directory that works with 1.0 keeps working
with every later 1.x release. Releases before 1.0 carry no such promise.

The gate is closed when every requirement in "The gate" has passed its test on
a 0.x release. Each requirement names one test, so that "ready for 1.0" is a
result a person can read. The gate has the structure of goatbuilder's
([goatbuilder-v1-gate.md](goatbuilder-v1-gate.md)), which closed on
`goatbuilder/v0.18.8`. Nothing is added to this gate, and nothing is removed
from it, except by a change to this file.

## What 1.0 promises

Five surfaces are what other people build on. From 1.0, each one changes only
by the rule beside it ([ADR 1313](../adr/1313-from-1-0-the-goat-cli-keeps-five-surfaces-and-removes-only-in-a-major-release.md)).

| Surface | Where it is defined | Rule from 1.0 |
|---|---|---|
| Commands, flags, positional arguments, `GOAT_*` environment variables and exit codes | the reference `goat docs --markdown` generates from the binary; `crates/goat-cli/src/exit_codes.rs` | None is removed, renamed or changed in meaning in 1.x. Exit codes 0 to 9, 20 to 24, 124 and 130 keep their meaning |
| Machine output: every `--json` document and NDJSON stream | a kept set recorded from the last release | Each document carries its version in `schema`. Fields are added, never removed or retyped, within one version. The output is the same under every `--lang` |
| Error codes `E_*` | `ops/errors/catalog.yaml`, `ops/errors/catalog.d/` | A code is never reused for a different fault. A retired code stays in the catalog, marked retired |
| The profile directory (`~/.goat`: `config.toml` and `contexts/<name>/`) | `crates/goat-cli/src/profile.rs` | A profile written by 1.0 loads on every 1.x and means the same thing. A new file or key is optional |
| The enrollment bundle and the federation package, as `goat` accepts them | `ops/enrollment/bundle`; [federation-package-spec.md](federation-package-spec.md) | Every version of a format 1.0 accepts is accepted by every 1.x |

**Deprecation.** The period is goatbuilder's
([ADR 1228](../adr/1228-goatbuilder-keeps-its-four-surfaces-and-removes-only-in-a-major-release.md)):
a command, flag, field or file that is to be removed keeps working, with a
warning that names its replacement, for at least two minor releases and at
least 90 days from the release that first warns, whichever is later, and is
removed only in the next major version.

**Updating.** An installed 1.x updates to every later 1.x release with a plain
`goat update`, from its own goatnet's download surface, and checks the
release's signature itself before it replaces the installed binary (rows B2
and B3).

**What 1.0 does not promise.** The text printed for a person, in any language.
The layout and keys of the terminal interface. Commands hidden from `--help`.
The sandbox's content. What a plugin on `PATH` does.

## The gate

Status words: **built** (the code is on `main`), **designed** (decided, not
implemented), **not built**, **measured** (a named run or record passed),
**not measured** (exists and has not been exercised by the named test).
Fallback proofs follow the rule of goatbuilder's gate: a fallback run is
recorded as a fallback and never changes a row to measured.

### A. The promise is written and tested

| # | Requirement | Status | Proven by |
|---|---|---|---|
| A1 | The compatibility and deprecation rules are a decision record | designed: ADR 1313 is Proposed | ADR 1313's status line reads Accepted, and "What 1.0 promises" cites it |
| A2 | The command surface is a test | not built. `goat` has 146 operator-facing leaf commands ([goat-cli-ui-parity.md](goat-cli-ui-parity.md)); no check compares them with the last release. The pattern exists for goatbuilder: `ops/goatbuilder/compat/compat.py`, run by `ops/ci/check-goatbuilder-compat.sh` | A check in `goat-cli-pr` that compares the build's commands, flags, positional arguments, accepted values and `GOAT_*` variables with those recorded from the last release's published binary, and fails on a removal or rename without a deprecation entry. Its self-tests hold a refused removal |
| A3 | Exit codes keep their meaning | built in part. Built: the table (`crates/goat-cli/src/exit_codes.rs`), and `ops/ci/check-error-catalog.py` holds each `E_*` code's exit code equal in the catalog and in [goat-cli-error-codes.md](goat-cli-error-codes.md). Not built: a comparison with the last release | The check of A2 also fails when an exit code of the last release is gone or names a different outcome |
| A4 | The machine documents are a test | not built. 130 `--json` flags in 36 files under `crates/goat-cli/src/`; no document carries a version; three goldens hold a `--json` document (`hello_sandbox_json`, `flow_json_no_profile`, the `doctor` off-mesh snapshot). | Every `--json` document carries `schema`. A kept set, at least one document for every command that has `--json` or a reason it has none, recorded from the last release; the check fails unless each is still produced as a superset with the same version. |
| A5 | Error codes are never reused | **measured**: `ops/ci/check-error-codes-kept.py` (workflow `error-catalog.yml`) reads the catalog at the newest `goat-cli-v<x.y.z>` tag and fails on an absent or retitled code; it passed against `goat-cli-v0.5.21` at `goatbuilder/v0.18.8` and on `main` after it (goatbuilder gate row A5, 8 Dec 2026). 35 `E_*` codes | The same check, on the 0.x release that closes this gate |
| A6 | Profile compatibility is a test | not built. A few goldens carry a `contexts/` directory (`crates/goat-cli/tests/cmd/*.in/`); none is kept per release | A kept profile directory written by each release from `goat-cli-v0.5.14` on, the first tag in this repository, loaded by the build on every pull request: `goat context ls`, `goat profile show` and `goat doctor --json` give the outcome that release gave |
| A7 | Accepted formats are a test | not built as a kept set. Built: the bundle verifier (`crates/goat-cli/src/bundle.rs`) and its golden for a bad bundle (`profile_init_bad_bundle`) | A kept enrollment bundle and federation package of every format version 1.0 accepts, each accepted by the build on every pull request |
| A8 | Machine output does not change with the language | built: ADR 1024's boundary between prose and contract ([goat-cli-i18n.md](goat-cli-i18n.md)); the goldens `doctor_no_profile` and `doctor_no_profile_uk` print the same code and exit code | The kept set of A4 is produced byte for byte under every shipped `--lang` |

### B. A release can be checked, and updates itself

| # | Requirement | Status | Proven by |
|---|---|---|---|
| B1 | Every release is signed, from a tag on `main` pushed by an administrator | **measured**: `goat-cli-v0.5.21` carries five binaries, the book, `SHA256SUMS`, `SHA256SUMS.cosign-bundle` and `SHA256SUMS.sigstore.json` (read from the release, 8 Dec 2026). Built: `.github/workflows/_release-binary.yml` signs `SHA256SUMS` keyless in both bundle formats, verifies each against the workflow's identity at the tag, and refuses a tag that is not on `main` | The release job of the 0.x release that closes the gate |
| B2 | `goat update` checks the release signature itself, with no other tool installed | not built. Built: `goat update` requires `SHA256SUMS` to be signed by the release workflow at the tag of the version it installs, refuses a downgrade, bounds every download and replaces the binary atomically (`crates/goat-cli/src/cmd/update.rs`, tests in `crates/goat-cli/tests/update_provenance.rs`). The signature check runs `cosign` from `PATH`; without it the update refuses, or installs on the surface's own checksum with `--allow-unsigned`. goatbuilder's verifier is in process (`crates/goatbuilder/src/update/sigstore_bundle.rs`, with a compiled-in trusted root) | The verifier moves into the crate both binaries share (`crates/goat-selfupdate`). On a machine with no `cosign`, `goat update` verifies a real release's signature and refuses one with a changed byte |
| B3 | Every earlier release from the first that verifies in process updates to the candidate, and back | not built. `_release-binary.yml` has the job (`update-gate`, input `update_gate`); `goat-release.yml` does not turn it on | The update gate on in `goat-release.yml`, passing on linux-amd64, linux-arm64, darwin-arm64 and darwin-amd64 before a release is published |
| B4 | A surface that serves `goat` checks the release's signature before it serves it | not built. The serving role checks goatbuilder's release with `goatbuilder update verify-release` (`ops/ansible/roles/goat-get/tasks/goatbuilder.yml`); it mirrors `goat`'s assets without that check (`tasks/deploy.yml`) | The same check on `goat`'s release in the serving role, with a test on a stand-in release in the pattern of `crates/goatbuilder/tests/goat_get_verifies_release.rs` |
| B5 | Every release asset has an SBOM and build provenance, and `goat update` refuses an asset without them | not built. The release carries neither ([openssf-scorecard.md](openssf-scorecard.md)) | A release whose SBOM or provenance is missing, or names another repository, tag or workflow, is refused by `goat update` with a catalog code. Releases cut before the first that carries them stay installable |
| B6 | A release asset is reproduced by a second clean build | not built | A job in `_release-binary.yml` rebuilds each asset on a second clean runner and compares digests; a mismatch fails the release, and a deliberately non-deterministic test build fails it |

### C. It is proven by people, and on each platform

| # | Requirement | Status | Proven by |
|---|---|---|---|
| C1 | A person outside the team goes from nothing to a published and received sample using only the published documents | not measured. Built: `goat hello`, `goat init` and `goat tutor` with the sandbox ([goat-cli-onboarding-and-delight.md](goat-cli-onboarding-and-delight.md)); the book (`docs/goat-cli-book/`) | A cold-read drill with no stops: with the book and an enrollment bundle, the reader installs `goat` from a download surface, checks the release, runs `goat profile init`, `goat doctor`, publishes and subscribes on a topic, meets one refusal and fixes it from `goat explain`, and runs `goat update` |
| C2 | A person and an agent do the same work with the same commands | not measured | C1's drill is run once by a person and once by an agent session, from the same documents. Both records hold the same commands, and neither uses a tool or a file outside the release and the book |
| C3 | Every refusal the drill and the golden tests meet is in the error catalog with its fix | not built. Built: every catalog entry has at least one cause and one fix (`ops/ci/check-error-catalog.py`). 24 of the 61 golden cases under `crates/goat-cli/tests/cmd/` print a catalog code, and 24 of the 45 that end in a refusal exit with the generic code 1 | A test that runs every refusal case under `crates/goat-cli/tests/cmd/` and requires the code its catalog entry names, as `crates/goatbuilder/tests/refusals_coded.rs` does, with none pending; the logs of C1 and C2 carry no error without a code |
| C4 | Each supported platform is tested, and Windows is decided | built in part. Built: the release builds linux-amd64 and linux-arm64 against a glibc 2.31 floor, darwin-amd64, darwin-arm64 and windows-amd64, and runs `--version` on each native build. Tests run on Linux amd64 only (`goat-cli-pr`); Windows is compiled, not tested; the macOS binary is ad-hoc signed and not notarized | `cargo test -p goat-cli` and the golden tests pass on Linux amd64 and arm64 and on macOS arm64 at the closing release. Windows per the decision in group D |
| C5 | Every operator-facing command has a row in the CLI and web parity matrix | built: `ops/ci/check-cli-ui-parity.py`, in the workflow `goat-cli-ui-parity` on every pull request that touches the crate | The check, on the closing release |
| C6 | `goat` works with the services a supported goatbuilder release deploys | not built | On the VM harness, the closing release runs C1's commands against a goatnet stood up by the oldest supported goatbuilder 1.x release and by the newest |

### D. Scope is decided

Each item is either in 1.0 or named as later. The answers are proposed unless
marked decided; an item moves only by a change to this table.

| Item | Status | Proposed | Reason |
|---|---|---|---|
| Windows | built: the release asset `goat-windows-amd64.exe`; `goat client` is not built for Windows; no test runs on Windows | In 1.0 as a published build outside the promise's tests; a tested Windows build is a 1.x addition | The promise needs a test on each platform it covers, and no Windows test job exists |
| macOS notarization | not built: the binary is ad-hoc signed | Later | It needs a paid developer account; the release signature (B1, B2) is what proves the binary |
| An operating-system keystore for the private key and the portal token | not built: the profile holds them as files readable by their owner only | Later, as an optional location | Files with owner-only mode are the 1.0 behavior (row F1); a keystore is an addition the profile rule allows |
| `-o json`, goatbuilder's spelling, beside `--json` | not built; `-o` is an output path in `goat blob` | Not adopted: `--json` is the kept spelling | A second spelling on 130 flags adds nothing a caller needs, and `-o` already has a meaning |
| The terminal interface (`--tui`, `goat top`) | built | In the binary, outside the promise | Its layout is for a person |
| Translations reviewed by a person | every non-English catalog is marked `review: machine` | Later | Prose is outside the promise, and each catalog states its review |
| Hidden commands | built | Outside the promise | They are not in `--help` or the reference |

### E. It works with no outside service

| # | Requirement | Status | Proven by |
|---|---|---|---|
| E1 | No command needs a host outside the goatnet | not measured. Built: `goat explain` reads a compiled-in catalog; `hello`, `init` and `tutor` run in the sandbox with no network; `goat update` fetches from the goatnet's own surface. `cosign`, which `goat update` runs, reads Sigstore's trust root from the internet unless `GOAT_SIGSTORE_TRUSTED_ROOT` names a local one | C1's drill and the golden tests pass on a machine whose only route is to the goatnet. B2's compiled-in trusted root removes the one outside fetch |
| E2 | `goat` opens no connection the person did not ask for, except the version check against its own goatnet | built: the check reads `version.json` from the active context's own download surface, is silent on any failure, and is turned off by `GOAT_NO_VERSION_CHECK` (`crates/goat-cli/src/version_check.rs`). Not measured | A test records every connection the golden suite opens and finds none beyond the stand-in surface |

### F. Security

| # | Requirement | Status | Proven by |
|---|---|---|---|
| F1 | The profile's secrets are readable by their owner only and are never printed | built in part. Built: `profile.toml` is written with mode 0600 (`crates/goat-cli/src/cmd/context.rs`), and a hybrid seed readable by group or other is refused (`crates/goat-cli/src/cmd/sealed.rs`). Not built: the same refusal for `mtls.key.pem` and `portal.token`; a test that no command prints either | Every secret file is created 0600 in a 0700 directory and refused, with a catalog code, when group or other can read it. A test runs every golden case with a known key and token and finds neither in stdout, stderr or `~/.goat/error-reports/` |
| F2 | `goat` trusts no certificate authority it was not given | built: no root is compiled in; `goat profile init` refuses a bundle signed by an authority absent from `goat ca ls` (`E_BUNDLE_INVALID`, golden `profile_init_bad_bundle`) | The golden test, on the closing release |
| F3 | The parsers of untrusted input are fuzzed | not built: `crates/goat-cli` has no property test and no fuzz target | Fuzz targets with a kept corpus for the enrollment bundle (`bundle.rs`), the hand-written `profile.toml` reader (`profile.rs`), `SHA256SUMS` and `version.json` (`cmd/update.rs`), the federation package (`crates/goat-federation`) and the protobuf decode of `goat sub --decode`; a nightly job; each crash becomes a regression test |
| F4 | The CLI and its download surface have rows in the threat model | not built: the threat model is ADR 1312, in review (#2934) | Rows for the profile directory, the update path and the download surface, each linked to its control and its test |
| F5 | The closing release has no open advisory of high or critical severity, and its dependencies pass the scans | built: the workflows `cargo-deny.yml` and `rust-audit.yml`; the process in `SECURITY.md`. Evaluated at the closing release | No open advisory of high or critical severity names `goat-cli` or a crate it links; both scans pass at the tag |

### G. Size and speed

| # | Requirement | Status | Proven by |
|---|---|---|---|
| G1 | Each release asset is within a stated size | not built. Measured sizes of `goat-cli-v0.5.21`: 41.7 MB (darwin-arm64), 42.4 MB (linux-arm64), 45.4 MB (darwin-amd64), 47.9 MB (linux-amd64), 53.2 MB (windows-amd64) | The release job fails when an asset exceeds 64 MB; the budget changes only by a pull request that says why |
| G2 | The commands that need no network answer at once | not measured | On the release's linux-amd64 binary, `goat --version`, `goat explain E_OFF_MESH` and `goat completion bash` each finish within 200 ms, and `goat doctor` with no route fails within `--timeout`; the release job records the times |

### H. Languages, documents and the terminal

| # | Requirement | Status | Proven by |
|---|---|---|---|
| H1 | Every message exists in every shipped language | built: `ops/scripts/translate-ftl.py --check` in `goat-cli-pr` fails when an English message has no translation in one of the 29 languages ([goat-cli-i18n.md](goat-cli-i18n.md)) | The check, on the closing release |
| H2 | The published documents describe the released binary | built: the release job generates the command reference from the tagged binary and publishes the book as `goat-docs.tar.gz` ([goat-cli-hosted-docs.md](goat-cli-hosted-docs.md)); `goat-cli-v0.5.21` carries it | The closing release's book holds the reference generated from its own binary |
| H3 | The terminal interface never appears unasked | built: it is opt-in and refused off a terminal (goldens `inspect_tui_non_tty_refused`, `sub_tui_non_tty_refused`) ([goat-cli-tui.md](goat-cli-tui.md)) | The goldens, on the closing release |

### I. The closing release

| # | Requirement | Status | Proven by |
|---|---|---|---|
| I1 | The 0.x release that closes the gate passes A2 to A8 and B1 to B6 on its own tag | not measured | One record that names the tag, its commit and the run of each check |

## Order of work

The requirements depend on one another in this order. No dates are set here.
[release-roadmap.md](release-roadmap.md) places each step beside goatbuilder's
releases.

1. **The surface is reviewed and cleaned.** Removals and renames wanted before
   the freeze, and the `schema` field (A4), in 0.x releases. The
   decisions of group D.
2. **The promise's tests.** A1 to A4, A6 and A7, recorded against the release
   that follows step 1. F1 and C3 beside them, because both change what
   commands print.
3. **Releases that can be checked.** B2, then B3 and B4, which need a release
   that verifies in process. B5 and B6 arrive with the same change to
   `_release-binary.yml` that gives them to goatbuilder. F3 and F4 beside.
4. **People and platforms.** C4 and C6, then C1 and C2 on a build of `main`,
   and their final round on the closing release. E1, E2, G1 and G2 in the same
   runs.
5. **The gate closes on a 0.x release** (I1). Nothing is frozen there. The
   `goat-cli-v1.0.0` tag follows the settling and revalidation that
   [release-roadmap.md](release-roadmap.md) sets for both tools.

## How the gate is kept

- Each row's status is changed in the pull request that makes its test pass, and the row then links to the test.
- A requirement is added or dropped only by a pull request that changes this file and says why.
- The release notes of each 0.x release name the rows it closed.
