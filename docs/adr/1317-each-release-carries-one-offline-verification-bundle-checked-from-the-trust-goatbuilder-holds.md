# ADR 1317 — Each release carries one offline verification bundle, checked from the trust goatbuilder already holds

| Field | Value |
|---|---|
| Status | Proposed — built in part. Built: `goatbuilder update verify-release <DIR> --version <version> --bundle <BUNDLE>` reads layout 1 and checks both `SHA256SUMS` signature files, each present binary's own signature and SLSA provenance (`signature::verify_attestation`, #1339), every file's digest and the commit, for goat and goatbuilder releases. Not built: the SBOM predicate in the attestation check (goatcore #107's SPDX predicate; the SBOM row refuses until it lands), and the bundle's assembly in `_release-binary.yml` (decision 5), so no release carries a bundle yet |
| Date | 2026-12-08 |
| Deciders | maintainer |
| Repo scope | goat core (`goatbuilder update verify-release`, `.github/workflows/_release-binary.yml`) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1246](1246-workflows-pin-actions-and-start-read-only-releases-carry-signatures-and-provenance.md) decision 5 (releases carry signatures and provenance), [ADR 1252](1252-goatbuilder-trusts-a-declared-list-of-release-signers-and-a-signer-change-overlaps.md) (declared release signers and the overlap rule), [ADR 1226](1226-every-commit-in-a-pull-request-is-signed-and-verified.md) (verified commits), [ADR 1228](1228-goatbuilder-keeps-its-four-surfaces-and-removes-only-in-a-major-release.md) (goatbuilder's surfaces), [goatcore #107](https://github.com/USAREUR-AF/goatcore/issues/107) (SBOM and provenance for every artifact), design [`goatbuilder-distribution.md`](../design/goatbuilder-distribution.md) §"The offline verification bundle" |

## TL;DR (for a layperson)

A goat or goatbuilder release is a set of files plus signatures that say which
build job made them, from which source. Today goatbuilder can check a
goatbuilder release's checksums and their signature with no network, but not
its build records, its software bill of materials or its source commit, and
not a goat release at all. This record says each release also carries one extra file, the offline verification
bundle, holding every signature and record needed to check the release: the
checksums, the build records, the software bill of materials, and the source
commit. An operator on a machine with no network runs one command,
`goatbuilder update verify-release --bundle`, and learns whether every file
of the release is what the project's release job built from that commit. The
only thing trusted is what the operator's installed goatbuilder already
trusts; nothing the bundle carries can change that.

## Context

`goatbuilder update verify-release <DIR>` (`crates/goatbuilder/src/update.rs`)
checks a downloaded goatbuilder release with no network. It verifies the
keyless signature over `SHA256SUMS` from `SHA256SUMS.cosign-bundle` against
the Sigstore trusted root embedded in the binary
(`crates/goatbuilder/src/update/sigstore-trusted-root.json`, plus
`--trusted-root` or `GOATBUILDER_UPDATE_TRUSTED_ROOT`): the Fulcio chain,
Rekor's signed entry timestamp, the certificate's SCT and the signer's
identity at the release's tag. It then checks every other file in the
directory against `SHA256SUMS`. The deploy that serves goatbuilder on
`get.<site>` runs it before it serves a release (row E4 of
[`goatbuilder-v1-gate.md`](../design/goatbuilder-v1-gate.md)). It takes the
signer as a required `--signer` and knows only goatbuilder's tag
(`goatbuilder/v<version>`) and workflow (`goatbuilder-release.yml`).

goatbuilder also verifies a GitHub artifact attestation with no network
(#1339). `signature::verify_attestation`
(`crates/goatbuilder/src/update/signature.rs`) checks the DSSE envelope under
the same embedded root and the signer's identity at the tag;
`crates/goatbuilder/src/update/attestation.rs` checks that the statement is
SLSA provenance v1, that one subject is the file's name and sha256, and that
it names the workflow the certificate's Build Config URI names. It refuses
every other predicate, so it reads no SBOM. Its caller today is
`crates/goatbuilder/src/release_file.rs`, which verifies a pinned release
component's file by its `<file>.attestations.json` when the pin says
`bundle: attestation`. `verify-release` does not call it.

The goat and goatbuilder releases are built by one reusable workflow,
`.github/workflows/_release-binary.yml`, called by `goat-release.yml` (tags
`goat-cli-v<version>`) and `goatbuilder-release.yml` (tags
`goatbuilder/v<version>`). Each release publishes its binaries, a `.sha256`
per binary, `SHA256SUMS`, `SHA256SUMS.cosign-bundle` and
`SHA256SUMS.sigstore.json`. ADR 1246 decision 5 requires provenance per asset
and is not built for these two releases. goatcore #107 adds SBOMs and
provenance to every artifact. The release roadmap proposed in goatcore #2936
(`docs/design/release-roadmap.md`, not yet on `main`) places that in
goatbuilder 1.2 and this bundle in 1.3, row 1.3-b.

Three facts about the source, read from `goatbuilder/v0.18.9` on 8 December
2026, shape how a commit can be checked:

- The release tag is an annotated tag signed with a maintainer's SSH key.
- The commit it points to, `64bc7ed2f2`, was made by the merge queue and is
  signed with GitHub's PGP key (`B5690EEEBB952194`).
- The Fulcio certificate that signed `SHA256SUMS` carries the source
  repository digest (extension `1.3.6.1.4.1.57264.1.13`) `64bc7ed2f2f9b76a062669d0f7dc0ec36c5f2fe8`
  and the source ref `refs/tags/goatbuilder/v0.18.9`
  (`1.3.6.1.4.1.57264.1.14`).

The tag and commit signatures are made with keys goatbuilder does not hold.
The certificate is checked under the root goatbuilder already holds.

## Decision

1. **The root of trust is the verifying goatbuilder binary, and nothing
   else.** Its embedded Sigstore trusted root and its declared release signers
   (`RELEASE_SIGNERS`, ADR 1252) decide every check. `--trusted-root` and
   `GOATBUILDER_UPDATE_TRUSTED_ROOT` add Sigstore keys beside the embedded
   ones, as they do today, so an islanded site takes a Sigstore key rotation
   without a new binary. A trusted root, key, signer list or certificate
   authority carried inside a bundle is never trusted: the verifier refuses a
   bundle that holds a member its layout version does not name. The binary itself was checked
   when it was installed, by `goatbuilder update` or by the verified reinstall
   line on `get.<site>`.

2. **Each release carries one bundle.** The goat and goatbuilder releases
   (`_release-binary.yml`) publish `<binary>-offline-bundle.tar`
   (`goatbuilder-offline-bundle.tar`, `goat-offline-bundle.tar`): an
   uncompressed tar holding a `layout` file naming its layout version
   (decision 6), and, under the names the release publishes them,
   `SHA256SUMS`, its signatures `SHA256SUMS.cosign-bundle` and
   `SHA256SUMS.sigstore.json`, each asset's own signature, provenance
   attestation and SBOM attestation (ADR 1246 decision 5, goatcore #107), and the release's source as
   two git objects, the tag (`git cat-file tag <tag>`) and the commit it
   points to (`git cat-file commit <sha>`). It does not carry the binaries,
   which the operator already holds, and it is not listed in `SHA256SUMS`,
   which it contains. Every file the release publishes that `SHA256SUMS`
   does not list, other than the bundle itself and each binary's `.sha256`,
   is a member of the bundle. The bundle is not signed as a whole: every member is
   signed itself or is checked against signed content.

3. **A disconnected verification checks four things, and refuses on any
   failure.** All four run against the root of decision 1, open no network
   connection, and use the time Rekor's signed entry timestamp records, not
   the machine's clock.

   | Check | Passes when |
   |---|---|
   | Signature | `SHA256SUMS` verifies for a declared release signer at the release's tag, as `goatbuilder update` checks it today (ADR 1252's certificate fields), from each of its two signature files, `SHA256SUMS.cosign-bundle` and `SHA256SUMS.sigstore.json`; and each binary's own signature verifies over that binary's bytes for the same signer, workflow and tag. A binary not in the directory has its own signature, provenance and SBOM attestation skipped, each named in a report row beside the binary's own |
   | Digests | every file in the operator's directory is listed in `SHA256SUMS` at the digest computed from its bytes, or is an `<asset>.sha256` naming the digest `SHA256SUMS` lists for `<asset>`, as built, except `SHA256SUMS` itself, the bundle named by `--bundle`, and a file the bundle also carries, which must be byte-identical to the bundle's copy; since decision 2 puts every unlisted published file in the bundle, a full download of the release verifies as it is. A file `SHA256SUMS` lists that the directory lacks is reported, not refused, since an operator may carry only the binaries they run |
   | Provenance and SBOM | for every binary in the directory, one SLSA provenance v1 attestation and one SBOM attestation verify under the same root, for the same signer, workflow and tag, and each names that binary's name and sha256 as its subject. The check is `signature::verify_attestation`, as built for provenance; what is new is calling it from `verify-release` and accepting the SBOM predicate goatcore #107 chooses, which `attestation.rs` refuses today |
   | Commit | the commit object hashes to the source repository digest in the certificate the Signature row verified, and every provenance attestation names the same commit; the tag object names that commit and the release's tag |

   The commit check proves which source commit the release workflow built,
   under the one root. The tag's SSH signature and the commit's PGP
   signature are carried, so an operator can check them with keys they hold,
   and are not checked by goatbuilder: their keys are a maintainer's and
   GitHub's, outside the root, and ADR 1226 checks every commit's signature
   before it merges.

4. **The verb is the existing one, with a flag.** `goatbuilder update
   verify-release <DIR> --version <version> --bundle <BUNDLE>` runs the four
   checks. The flag is `--bundle`, not `--offline`: goatbuilder's global
   `--offline` already means an islanded site (do not fetch the trunk; judge
   the checkout against the cached one), every subcommand accepts it with
   that meaning, and a subcommand cannot reuse its name for a flag that
   takes a value. Under `--bundle` the signers are the declared ones, with
   `--signer` an addition, as in `goatbuilder update` (ADR 1252), and the
   release is goat's or goatbuilder's by its tag's prefix (`goat-cli-v` or
   `goatbuilder/v`). goatbuilder declares goat's release workflow
   (`goat-release.yml`, named `goat-release`, calling `_release-binary.yml`)
   beside its own, and the overlap rule of ADR 1252 applies to both. Without
   `--bundle` the verb behaves as it does today. Each refusal names its
   check and carries a catalog code.

5. **The release workflow builds the bundle and checks it before
   publishing.** The job in `_release-binary.yml` that signs `SHA256SUMS`
   assembles the bundle after the provenance and SBOM attestations exist,
   runs `update verify-release --bundle` against it and the built binaries,
   and the release is published only when that passes. The goatbuilder that
   runs it is built from the release's own commit in the same run: for a
   goatbuilder release, the Linux amd64 binary just built; for a goat
   release, which builds no goatbuilder, one built from that commit by an
   added job. A bundle that only an older goatbuilder could verify is never
   published. A release cut before the first that carries a bundle has none,
   and `verify-release` without `--bundle` still checks it.

6. **The layout changes only by a new version, with an overlap.** The
   bundle's `layout` file names its layout version, starting at `1`. A
   goatbuilder reads the layout versions it knows and refuses any other,
   naming the version and saying a later goatbuilder reads it; within a
   version, it refuses a member that version does not name. A new member or
   a changed member is a new layout version, released in the order of ADR
   1252's overlap rule: a release's goatbuilder first reads the old version
   and the new one while that release's bundle stays in the old version;
   only a later release publishes the new version. A goatbuilder one
   release behind therefore always verifies the newest bundle, which a site
   with no network needs, since it cannot fetch a newer goatbuilder before
   it has verified one.

Other release workflows (`goat-pod-api-release.yml`, `wg-cp0-release.yml`,
`grant-crypto-sdk-release.yml`) and container images adopt the same bundle
layout and checks one at a time after these two; each names its declared
workflow the way decision 4 names goat's.

## Alternatives considered

| Alternative | Why not |
|---|---|
| A top-level `goatbuilder verify-release` verb | It would run the same verifier as `update verify-release`, and ADR 1228 makes every verb a surface kept until a major release; one verb with a flag adds one surface, not two |
| Carry a trusted root or signer list in the bundle | Whoever can change the bundle could then choose the root it is checked against |
| Verify the tag and commit signatures against keys compiled into goatbuilder | That adds two roots: maintainers' SSH keys and GitHub's PGP key, both of which change outside the release process; the certificate already names the commit under the existing root |
| Sign the bundle as a whole | The signature would cover content that is already signed member by member, and a whole-bundle signature lets an unread member ride along unchecked; refusing unknown members does not |
| Carry the binaries in the bundle | The operator already holds them to verify them, and copying four binaries into a second file of each release doubles what is carried to a disconnected site |
| Fetch provenance from GitHub's attestation API at verification time | A disconnected machine cannot reach it |

## Consequences

**Positive.** One file and one command let a machine with no network check a
release end to end: what built it, from which commit, and what it contains.
The trust is the same one `goatbuilder update` uses, so there is one list of
signers to review. goat releases become checkable by goatbuilder.

**Negative.** The bundle cannot be built until goatcore #107's attestations
exist for these releases, so this record's work follows goatbuilder 1.2. The
commit check proves the commit the release workflow built, not who wrote it;
authorship stays with ADR 1226's check at merge. Every new release workflow
needs a declared entry before its bundles verify.

## Assessor view (SCA-R)

This extends software integrity and provenance (NIST SP 800-53 SI-7, SR-4,
SR-11) to a site with no network. Every check is made in process against a
trust list in source control, changed only by a reviewed release (CM-3,
CM-5). The bundle adds no new key and no new signer. Evidence is the bundle on
each release page, the workflow log of the check in decision 5, and a
`verify-release --bundle` report from the site. The residual risk is a
compromised release workflow of a declared signer, which can produce a
bundle that verifies; the compensating controls are ADR 1252's identity
check, Rekor's public log of every signature, the commit named in the
certificate, and ADR 1226's signed commits on `main`.

## Trigger conditions for revisit

- goatcore #107 chooses an SBOM or provenance form that cannot be verified
  under the Sigstore trusted root (for example, one not signed through
  Fulcio).
- Commits or tags are signed through Sigstore (gitsign), which would put
  their signatures under the root of decision 1.
- A release workflow is signed by something other than a GitHub Actions
  workflow.
- Fulcio stops writing the source repository digest extension
  (`1.3.6.1.4.1.57264.1.13`).
