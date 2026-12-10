# ADR 1318 — Every binary and image goatcore publishes carries a signed SBOM and SLSA provenance, and goatbuilder checks both before use

| Field | Value |
|---|---|
| Status | Proposed — built in part. Per-asset signatures, provenance and SBOMs are built for `goat` and `goatbuilder` (`_release-binary.yml`) and for `wg-cp0`, `goat-pod-api`, the grant-crypto SDK and `snitch`, in no release yet; provenance and one SBOM per platform are built for the 19 images `_image-build.yml` builds, from each image's next build on `main` or a tag; nothing checks them before use |
| Date | 2026-12-08 |
| Deciders | maintainer |
| Repo scope | goat core (`.github/workflows/`, goatbuilder `update`, `update verify-release`, `deploy`; the goat-get serving deploy) |
| Amends | ADR 1246 (decision 5: adds the SBOM attestation, and extends signatures and provenance to `goat`, `goatbuilder` and every image goatcore builds) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 1246](1246-workflows-pin-actions-and-start-read-only-releases-carry-signatures-and-provenance.md) (release signatures and per-asset provenance, decision 5) · [ADR 0703](0703-pinned-digests-and-pin-regression-ci.md) (images pinned by digest) · ADR 1316 (reproducible builds, checked; proposed) · ADR 1317 (offline verification bundle; proposed) · [`../design/sbom-and-provenance.md`](../design/sbom-and-provenance.md) · [`../design/goatbuilder-v1-gate.md`](../design/goatbuilder-v1-gate.md) row E4 |

## TL;DR (for a layperson)

Every program file and container image goat publishes will come with two signed records: a list of the
components it was built from (a software bill of materials, SBOM) and a record of which build made it,
from which source commit (SLSA provenance). Both are signed by the same release workflow that signs the
release today, with no key to keep. goatbuilder refuses to install an update, the release server refuses
to serve a release, and a deploy refuses to run an image, when either record is missing, unsigned, signed
by anyone else, or describes a different file. An operator can then answer "which machines run a
component with this vulnerability" from the records, and know that what runs came from goat's own build.

## Context

ADR 1246 decision 5 gives each release asset a keyless Sigstore signature (`<asset>.sigstore.json`) and
one SLSA provenance file (`<component>.intoto.jsonl`). It is built for `wg-cp0-release.yml`,
`grant-crypto-sdk-release.yml` and `goat-pod-api-release.yml`. `_release-binary.yml`, which builds `goat`
and `goatbuilder`, signs `SHA256SUMS` only. No workflow produces an SBOM: `postgres-spock.yml` builds with
`--sbom=false`, and the other image builds leave BuildKit's default, an unsigned minimal provenance
manifest inside the image index that nothing reads.

goatbuilder already verifies GitHub artifact attestations (SLSA provenance v1, in-toto v1, DSSE, Sigstore
bundle v0.3) for components it installs as `release` files (`update/attestation.rs`,
`update/signature.rs`; `goatbuilder-build-targets.md` §3.9). `goatbuilder update`, `update verify-release`
and the goat-get serving deploy (gate row E4) check the keyless signature over `SHA256SUMS` and nothing
more. The images goatbuilder deploys are checked by digest only.

A released goatbuilder binary carries no record of the crates linked into it: an SBOM scanner run on
`goatbuilder-linux-amd64` v0.18.9 finds no packages. A scan of `crates/Cargo.lock` lists every crate of
the workspace, 217, not the ones one binary links.

## Decision

1. **What carries them.** Every file a goatcore release workflow publishes as an asset, and every image a
   goatcore workflow pushes to `ghcr.io`, carries a signed SLSA provenance v1 attestation and a signed
   SBOM attestation whose subject is that artifact's SHA-256 digest. For an image the subject is the
   multi-architecture index digest, the digest the pins name (ADR 0703). A documentation archive
   (`*-docs.tar.gz` or `*-docs-<version>.tar.gz`) and a page published beside a binary (an `.html`
   asset) carry provenance only. Outside this decision: images goatcore pins but does not
   build (upstream images), and the CI fixture images only this repository's own CI jobs pull
   (`peering-fixtures.yml`, `ansible-collections.yml`, pinned in `ops/ci/*/pin.txt`), which no release
   ships and no goatnet runs.
2. **SBOM format.** SPDX 2.3, JSON, predicate type `https://spdx.dev/Document/v2.3`. One format, so one
   predicate type is checked.
3. **An SBOM describes the artifact, not the source tree.** It is generated from the built bytes: a Rust
   binary is built with `cargo auditable`, which records the binary's resolved crate graph, without
   the proc-macro crates that run only at compile time, in the binary's `.dep-v0` section, and the SBOM
   is read from the binary; a Go binary's SBOM is read from its embedded
   build information; an image's SBOM is read from the pushed image by digest, every platform of the
   index; an archive holding a Rust library is read through to the library's `.dep-v0` section. A
   lockfile is never the source of a built artifact's SBOM. A source archive is not built: its SBOM is
   read from the lockfiles it ships, which are what its user resolves.
4. **Signer.** The attestations are signed keyless by the workflow run that built the artifact, through
   GitHub's attestation actions, in the Sigstore bundle format. Every certificate names GitHub Actions
   as issuer (`https://token.actions.githubusercontent.com`) and a repository in `RELEASE_SIGNERS` as
   source repository. Beyond that, the identity depends on the artifact:
   - **A release asset:** the same identity as the release's `SHA256SUMS` signature (gate row E4,
     check 6): the release tag as source ref and the release workflow at that tag as Build Config URI.
   - **An image:** the Build Config URI is the workflow the image's pin names in `image_workflow`
     (`ops/pins/fleet-pins.yaml`), in the repository the pin names in `image_repository` (default
     `USAREUR-AF/goatcore`), at `refs/heads/main` or a tag, the refs image workflows publish from; the
     signer (the certificate's subject alternative name) is that workflow or `_image-build.yml` at the
     same ref; the source repository URI (Fulcio extension 1.3.6.1.4.1.57264.1.12) is the pin's
     `image_repository`; and the source repository digest (extension 1.3.6.1.4.1.57264.1.13) is the
     pin's `source_commit`. A pull-request run publishes no image, so no other ref is accepted.

   The attestations add checks; they never add a signer, and goatbuilder's own build provenance is
   never a signer (gate: "its own build provenance is never a signer"). A signer added to
   `RELEASE_SIGNERS` later signs the attestations too.
5. **Where they are published.** A release attaches them beside its assets: one `<component>.intoto.jsonl`
   (ADR 1246 decision 5) and one `<component>.spdx.intoto.jsonl` holding the SBOM attestation of every
   asset. An image's attestations are pushed to the registry beside the image (OCI referrers) and are in
   GitHub's attestation store, found by digest. The image digest does not change: BuildKit's in-index
   attestations are turned off (`provenance: false`, `sbom: false`), so the index holds only the platform
   images, and a second build compares equal (ADR 1316).
6. **Checked before use.**
   - `goatbuilder update` and `goatbuilder update verify-release` (and so the goat-get serving deploy,
     which runs it, gate row E4) require, for each asset they install or serve, a provenance attestation
     and an SBOM attestation that verify under decision 4 and name the asset's SHA-256. What decides
     that a release must carry them is its version, read from the source ref of its `SHA256SUMS`
     certificate (`refs/tags/goatbuilder/v<version>`, which check 6 already verifies): a release at or
     above the first version that carries them, a constant compiled into goatbuilder, is refused
     without them. A release below that version is verified as before, so every installed 1.x still
     updates. Whether attestation files are present never lowers the check: a missing file is a
     refusal, never a reason to verify as an older release.
   - `goatbuilder deploy`, `preflight` and `verify` require both attestations for every image whose pin
     names an `image_workflow` and whose `image_repository` is one whose image workflows attest, by the
     pinned digest, before any host is touched. That is every digest the deployment runs: the pin's
     `fleet` value and each goatnet's deviation value alike. What decides it is those pin fields, in the pins file
     of the goatcore commit the deployment runs, and the list of attesting repositories compiled into
     goatbuilder, and nothing else: there is no first-attested-build cut-off for images. The list
     starts as `USAREUR-AF/goatcore`; a repository joins it in the goatbuilder release after its image
     workflows attest under this decision (goatstuff, which builds images goatcore pins, makes that
     change in its own repository). The verifier ships in a goatbuilder release
     only after every such pin on `main` names an attested image (PR-C rebuilds them), and the CI
     check of decision 7 refuses `image_workflow: null` on a pin whose image a goatcore workflow
     pushes, so the field cannot be dropped to skip the check.
   - A missing, unsigned or mismatched attestation is a refusal with its own error code, naming the
     artifact, the digest and which attestation failed.
7. **A release workflow cannot publish without them.** The job that writes `SHA256SUMS` generates both
   attestations and verifies each against its asset with `gh attestation verify --signer-workflow`
   before the release is published. For an image, a job after the one that pushes the index, run only
   on `main` or a tag, generates and verifies them. A CI check refuses a
   workflow that publishes a release asset or a `ghcr.io` image under this decision without the
   attestation steps. Every pin that names an `image_workflow` and pins an image (`fleet` is not null)
   carries `source_commit`, the full 40-hex commit of its `image_repository` that the pinned index was
   built from. The check refuses such a pin without one, and a pin whose `image_workflow` is a file of
   this repository but whose `image_repository` names another, so neither field can be set to skip
   decision 6. A pin that lacks `source_commit` is filled from its image's build record (the Actions
   run that BuildKit's provenance in the index names, and that run's head commit) in a re-pin change
   before the check turns on. An image with no build record this repository can read is rebuilt and
   re-pinned, not filled. A deviation value that pins an image of such a row carries its own
   `source_commit` beside its `value`, under the same rule.
   A row may carry `exempt` with exactly a `reason` and an `owner` (the track that resolves it) in
   place of `source_commit`. The check refuses an `exempt` without both, and an `exempt` on a row that
   needs none. An overlay runs the same check on its own pins file against its own history, naming its
   repository and goatcore's pins file, and there the check also refuses a row whose `image_workflow` is
   null while goatcore's row of that component names one, unless the row carries `exempt`. `exempt`
   lifts only this pull-request check: decision 6 still refuses the row's image at deploy time until it
   is attested, so every exemption is resolved before the verifier ships.

## Alternatives considered

- **CycloneDX in place of SPDX.** CycloneDX 1.7 is as complete for this use and the attestation actions
  accept it. SPDX is chosen because it is an ISO standard (ISO/IEC 5962:2021), and one format keeps the
  verifier to one predicate type.
- **An SBOM from the lockfile.** Fast and needs no build change, but `crates/Cargo.lock` covers `goat`,
  `goatbuilder` and every other workspace member, so the SBOM would list crates a binary does not
  contain. A reader asking "does this binary contain crate X" gets a wrong answer. `cargo-sbom`, which
  narrows the lockfile to one package, still listed 301 packages for `goatbuilder`, 90 of them
  dev-dependencies or other targets' crates; the binary's own record lists 197.
- **BuildKit's own attestations (`--sbom=true --provenance=mode=max`).** They are written into the image
  index, so the index digest changes with every attestation and the pins would name a digest that
  includes unsigned metadata; they are not signed by a certificate goatbuilder already checks.
- **Signing with a held key (`cosign sign --key`).** It adds a key to protect and rotate, and a second
  signer kind to the verifier. The keyless identity is already the release's trust root.

## Consequences

**Positive.** Each artifact can be traced to its source commit and workflow run, and its components can
be matched against an advisory without the source tree. The verifier code goatbuilder already has for
`release` components extends to its own updates and to images. The SBOM of a binary lists every crate
linked into it, so a scan that finds no affected crate means the binary does not contain it.

**Negative.** Each release and image build runs an SBOM scan and two attestation steps (seconds each)
and needs `id-token: write` and `attestations: write`. `cargo auditable` adds a 3.5 kB section to
`goatbuilder` (197 crates), and the first release with it changes those binaries' digests. A
deploy reads attestations from GitHub's attestation store or the registry, so a disconnected deploy
needs them carried in (ADR 1317's bundle).

## Assessor view (SCA-R)

This implements NIST SP 800-53 SR-4 (provenance), SR-11 (component authenticity), CM-8 (component
inventory, per artifact) and SI-7 (software integrity, checked before execution), and SP 800-218 PS.2,
PS.3.1 and PS.3.2. Signatures are keyless Sigstore certificates bound to the release workflow's identity,
logged in Rekor, and checked offline against the trust root goatbuilder compiles in. Residual risk: a
compromised release workflow run signs what it builds; ADR 1316's second build and its digest compare is
the compensating control.

## Trigger conditions for revisit

- GitHub's attestation actions stop writing Sigstore bundles that goatbuilder's verifier accepts.
- A consumer of goat requires CycloneDX.
- `RELEASE_SIGNERS` gains a signer that is not a keyless workflow identity.
