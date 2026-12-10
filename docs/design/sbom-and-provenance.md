# SBOM and build provenance for every artifact

**Status:** partly built. Per-asset signatures, SLSA provenance and SBOMs are built for `goat` and
`goatbuilder` (`_release-binary.yml`) and for four more release workflows (`wg-cp0`, `goat-pod-api`,
the grant-crypto SDK, `snitch`), and are in no release yet.
Provenance and one SBOM per platform are built for the 19 images `_image-build.yml` builds and the 7
images built by their own workflow, from each image's next build on `main` or a tag. Every pin of a
built image names the commit it was built from, or carries `exempt` with a reason and an owner;
`check-pin-source-commits.py` enforces that in goatcore and, run from the assembled goatcore tree, in an
overlay (section 6). An hourly job reports each pin that a newer attested build on `main` has passed
(section 6). Nothing checks either attestation before use. Decision: [ADR 1318](../adr/1318-every-binary-and-image-carries-a-signed-sbom-and-provenance-checked-before-use.md),
which amends [ADR 1246](../adr/1246-workflows-pin-actions-and-start-read-only-releases-carry-signatures-and-provenance.md) decision 5.
Release 1.2.

Every program file and container image goatcore publishes will carry two signed attestations: SLSA
provenance (which workflow run built it, from which commit) and an SBOM (the components inside it), in
SPDX 2.3 JSON. Both are signed keyless by the workflow run that built the artifact and name the artifact
by its SHA-256. goatbuilder checks both before it installs an update, the goat-get deploy checks both
before it serves a release, and `goatbuilder deploy` checks both before a play runs an image.

## 1. Coverage

What each publishing workflow carries today, and the pull request that brings it to the target.

| Artifact | Workflow | `SHA256SUMS` signature | Per-asset signature and provenance | SBOM | Target in |
|---|---|---|---|---|---|
| `goat` binaries | `goat-release.yml` → `_release-binary.yml` | built | built, not yet in a release | built, not yet in a release | PR-B |
| `goatbuilder` binaries | `goatbuilder-release.yml` → `_release-binary.yml` | built | built, not yet in a release | built, not yet in a release | PR-B |
| `wg-cp0` | `wg-cp0-release.yml` | built | built | built, not yet in a release | PR-B2 |
| `goat-pod-api` | `goat-pod-api-release.yml` | built | built | built for both binaries, not yet in a release; `gatepost.html`, a page, carries provenance only | PR-B2 |
| grant-crypto SDK | `grant-crypto-sdk-release.yml` | built | built | built for the source tarball and the four C ABI tarballs, not yet in a release; the documentation tarball carries provenance only | PR-B2 |
| `snitch` binaries | `snitch.yml` | built, not yet in a release | built, not yet in a release | built, not yet in a release | PR-B3 |
| 19 images built through `_image-build.yml` by 17 caller workflows (`admit-audit`, `consistency-console`, `consistency-health`, `door-admit`, `e2e-canary`, `goat-fed-republisher`, `goat-id-console`, `goat-relay`, `goat-zenoh-portal`, `grant-keyd`, `netbird-mgmt-fips`, `oauth2-proxy-fips`, `onboard-runner`, `ory-fips` (2), `signal-federation-probe`, `spire-fips` (2), `traefik-fips`) | each `*-image.yml` caller | — | built, from the next build on `main` or a tag; BuildKit's in-index attestations off | built, one per platform | PR-C1 |
| 7 images built by their own workflow (`mgmt-host-bootstrap`, `netbird-mgmt`, `ory-consent`, `postgres-spock`, `signal-server`, `zenoh-pqc`, `zenoh-pqc-fips`) | the workflow of the same name | — | built, from the next build on `main` or a tag; BuildKit's in-index attestations off | built, one per platform | PR-C2 |

Images goatcore pins but does not build (upstream Traefik, Kratos, Hydra, SPIRE, oauth2-proxy and the
others in `ops/pins/fleet-pins.yaml` without an `image_workflow`) are outside this design; they stay
pinned by digest (ADR 0703). So are the two CI fixture images, `peering-fixture-<name>`
(`peering-fixtures.yml`) and `ansible-collections` (`ansible-collections.yml`): only this repository's
CI jobs pull them, by the digest in `ops/ci/peering-fixtures/pin.txt` and
`ops/ci/ansible-collections/pin.txt`, and no release ships them.

Sixteen pinned images are built by goatstuff's image workflows: `audit-subscriber`, `crypto-posture`,
`fabric-crawler`, `fabric-health`, `flashlight`, `goat-topology`, `mesh-health`, `microscope`, `netvis`,
`node-net-health`, `ntp-health-pub`, `panoscope`, `peer-health`, `presence-health`, `stethoscope` and
`time-health`. Their pins name goatstuff as `image_repository` (section 5). Attesting them is a change to
goatstuff's workflows, outside this design. Until goatbuilder lists goatstuff as an attesting
repository, deploy checks their digest as it does today.

## 2. Release assets

A release asset's attestations are made in the job that writes `SHA256SUMS`, after the assets are
final and before the release job attaches anything. The pattern is `goat-pod-api-release.yml`'s
`checksums` job (ADR 1246 decision 5), with one step added.

For each asset `SHA256SUMS` names, that job:

1. signs the asset: `cosign sign-blob --new-bundle-format --bundle <asset>.sigstore.json` (built for three
   workflows and `_release-binary.yml`);
2. writes SLSA provenance for every asset at once: `actions/attest-build-provenance` with
   `subject-checksums: SHA256SUMS`, kept as `<component>.intoto.jsonl`;
3. collects the SBOM attestation of every binary into `<component>.spdx.intoto.jsonl`, one bundle per
   line. One call of `actions/attest` attests one SBOM, so a job per binary (`sbom`, one per build leg,
   before this job) reads the binary's SBOM (section 4) and attests it with `actions/attest`
   (`subject-path` the binary, `sbom-path` its SBOM), and refuses an SBOM that lists no package;
4. verifies each attestation against its asset:
   `gh attestation verify <asset> --bundle <file> --repo <repository> --signer-workflow <repository>/.github/workflows/<release workflow>`,
   and fails the job on any refusal.

The job gains `attestations: write` (it already holds `id-token: write`). A documentation archive
(`goatbuilder-docs.tar.gz`, `grant-crypto-sdk-docs-<version>.tar.gz`) and a page (`goat-pod-api`'s
`gatepost.html`) get the signature and provenance and no SBOM.

In `wg-cp0-release.yml`, `goat-pod-api-release.yml`, `grant-crypto-sdk-release.yml` and `snitch.yml` the `sbom` job
runs the composite action `.github/actions/attest-asset-sbom`, which installs `syft`, reads the SBOM,
refuses one without the packages its kind must list (a Go binary: its main module and the standard
library; a Rust library: at least one crate; a source archive: at least one crate from its
`Cargo.lock`), attests it and writes the bundle as one line. Signatures, provenance and SBOM
attestations go to the public transparency log and stay there, so these workflows make them only on a
tag or a `workflow_dispatch` run (the workflow's `SIGN` switch): a pull request that edits the workflow
builds every leg, writes `SHA256SUMS` and reads and checks each SBOM, and signs nothing.

`_release-binary.yml` is shared by `goat` and `goatbuilder` and called by `goat-release.yml` and
`goatbuilder-release.yml`. A certificate made in a called workflow names that workflow,
`_release-binary.yml`, as its signer (the subject alternative name, which `--signer-workflow` matches)
and the calling workflow as its Build Config URI. So the job runs `gh attestation verify` with
`--signer-workflow <repository>/.github/workflows/_release-binary.yml` and `--source-ref <tag>`, and
then requires the Build Config URI in its JSON output to be the calling workflow at the tag: the
identity gate row E4 check 6 holds the `SHA256SUMS` signature to, and the one goatbuilder's verifier
reads (`crates/goatbuilder/src/update/signature.rs`, extension 1.3.6.1.4.1.57264.1.18).

## 3. Images

An image's attestations are made by a job of its own, after the job that pushes its multi-architecture
index, and only when the push ran on `main` or a tag (`_image-build.yml`'s `attest` job, after `merge`,
and an `attest` job in each of the 7 workflows that build their own image). Every `attest` job runs the
composite action `.github/actions/attest-image` (steps 2 to 4 below, and the index check of step 1 again
by digest). A composite action's steps run in the calling job, so the certificate names the workflow
that holds the job: `_image-build.yml` for its 17 callers, and the workflow itself for the 7. Those are the refs a pin may name (ADR 1318
decision 4). `_image-build.yml` pushes nothing from any other ref: a `workflow_dispatch` on a branch builds
both platforms and stops (ADR 1324 decision 1). The 7 workflows that build their own image still push
from a branch dispatch; such an index is never attested, and no job of such a run holds `id-token: write`.

1. The job that pushes the index outputs its digest; that is the digest the pins name. A `merge` job
   reads the pushed index (`docker buildx imagetools inspect --format '{{json .Manifest}}'`) and refuses
   an index that holds anything but the `linux/amd64` and `linux/arm64` images; the single build job of
   `mgmt-host-bootstrap`, `signal-server` and `postgres-spock` outputs `docker/build-push-action`'s
   digest. `attest-image` reads the index again by that digest and makes the same refusal.
2. The `attest` job writes one SPDX 2.3 SBOM per platform from the pushed index by digest (section 4),
   and refuses an SBOM that reads another entry of the index or lists no package.
3. `actions/attest-build-provenance` once, and `actions/attest` with `sbom-path` once per platform, each
   with `subject-name: ghcr.io/<owner>/<image>`, `subject-digest: sha256:<index digest>` and
   `push-to-registry: true`. The attestations are stored in GitHub's attestation store and pushed to the
   registry as OCI referrers of the index.
4. `gh attestation verify oci://ghcr.io/<owner>/<image>@sha256:<digest>` for provenance and for
   `--predicate-type https://spdx.dev/Document/v2.3`, with `--signer-workflow <repository>/<the workflow
   that holds the attest job>` and `--source-ref <ref>`. The checks read the attestations this run attempt signed, found by the
   certificate's Run Invocation URI (`https://github.com/<repository>/actions/runs/<id>/attempts/<n>`),
   since the digest may already carry attestations from an earlier run that built the same index (ADR
   1316). Each must name the run's top-level workflow (the calling `*-image.yml`, or the self-building
   workflow) at that ref as Build Config URI, this repository as
   source repository and the built commit as source repository digest (section 5), and this run's two
   SBOM attestations must cover the two platform images, one each.

Each build sets `provenance: false` and `sbom: false` on `docker/build-push-action` (and the matching
`--provenance=false --sbom=false` on `docker buildx build`), so the index holds only the platform images.
Without this, BuildKit writes an unsigned attestation manifest into the index (the `unknown/unknown`
entry in `door-admit`'s pinned index) and the index digest depends on it.

The `attest` job holds `contents: read`, `packages: write`, `id-token: write` and
`attestations: write`; the `build` and `merge` jobs keep `contents: read` and `packages: write`. A called
workflow's jobs get no more than its caller grants, so each of the 17 callers grants all four.

`postgres-spock.yml` attests only an index this run built: its source build or its layered image. A
push whose image inputs are the published image's retags the pinned index and builds nothing; that
index carries the attestations of the run that built it, and this run's `attest` job does not run.

## 4. How each SBOM is made

A built artifact's SBOM is read from the artifact, never from a lockfile: `crates/Cargo.lock` is shared
by every member of the `crates/` workspace, so a lockfile SBOM lists crates a given binary does not
link. A source archive is not built: what its user resolves is the lockfiles it ships, so its SBOM is
read from those.

| Artifact kind | Source of the SBOM | Tool |
|---|---|---|
| Rust binary or library (`goat`, `goatbuilder`, the grant-crypto SDK's C ABI library) | the binary's resolved crate graph without proc-macro crates, which `cargo auditable` records in the binary's `.dep-v0` section at build time | `cargo auditable` in the build step; `syft scan file:<binary> -o spdx-json` |
| Archive of a Rust library (`grant-crypto-capi-<os>-<arch>.tar.gz`) | the shared library's `.dep-v0` section. The static library in the same archive has none, since it is never linked, but both come from one compilation of one crate, so the list is the same | `syft scan file:<archive> -o spdx-json`, which reads inside the archive |
| Source archive (`grant-crypto-sdk-<version>-src.tar.gz`) | the lockfiles the archive ships: the SDK's `Cargo.lock`, the Go binding's `go.mod`, the TypeScript binding's `package-lock.json` | `syft scan file:<archive> -o spdx-json` |
| Go binary (`wg-cp0`, `goat-pod-api`) or a Go program in an image | the module list Go embeds in every binary (`go version -m`) | `syft scan file:<binary> -o spdx-json` |
| Container image | each platform image, read through the pushed index by digest: OS packages, Go modules, Rust crates with `.dep-v0`. The SBOM's root package names the index digest as its version and the platform image's digest as its SHA-256 checksum, which says which entry it describes | `syft scan registry:<image>@sha256:<index digest> --platform linux/<arch>`, one SBOM per platform |

`syft` is installed in each job at a pinned version, verified against its release's `checksums.txt`.
`cargo auditable` is installed with `cargo install --locked --version =<pinned>` and wraps the existing
build command: `cargo auditable zigbuild` where the build uses `cargo zigbuild` (`_release-binary.yml` on
Linux), `cargo auditable build` elsewhere.

What `cargo auditable` records differs from `cargo tree -p <package> -e normal` in two ways (section 8).
It leaves out the proc-macro crates and the crates only they use (`syn`, `quote`, `serde_derive`, …):
they run in the compiler and are not linked. It adds crates that `cargo tree -p <package>` does not
reach (`aws-lc-rs`, `flate2`, …), because it reads the feature resolution `cargo metadata` gives for the
whole workspace. The list is therefore a superset of what is linked, which is the direction an advisory
scan needs.

## 5. Checks before use

| Where | What it requires | Status |
|---|---|---|
| `goatbuilder update`, `goatbuilder update verify-release` | for each asset it installs or verifies: a provenance attestation and an SBOM attestation, signed under the same identity checks as the `SHA256SUMS` signature (gate row E4 checks 1–6), whose subject is the asset's SHA-256 | designed (PR-D) |
| goat-get serving deploy (gate row E4) | the same, by running `goatbuilder update verify-release` (`ops/ansible/roles/goat-get/tasks/goatbuilder.yml`) | designed (PR-D) |
| `goatbuilder deploy`, `preflight`, `verify` | for every pin that names an `image_workflow`: both attestations for every index digest the deployment runs (the pin's `fleet` value and each goatnet's deviation value alike), signed under the image identity below, before any host is touched | designed (PR-D) |

The verifier is the attestation reader goatbuilder already uses for `release` components
(`crates/goatbuilder/src/update/attestation.rs`, `update/signature.rs`; `goatbuilder-build-targets.md`
§3.9). The caller names the kind it reads (`attestation::Kind`): provenance is SLSA provenance v1,
the SBOM is an SPDX 2.3 document (`https://spdx.dev/Document/v2.3`, `spdxVersion` `SPDX-2.3`), and a
statement of the other kind is refused, so a provenance never stands in for an SBOM or the reverse
(built; the offline bundle's provenance and SBOM rows read this way). PR-D requires both kinds where
this section says so (designed). Attestations are
read from GitHub's attestation API by digest, or from the release's `<component>.intoto.jsonl` and
`<component>.spdx.intoto.jsonl` files. Each refusal has its own error code in
`ops/errors/catalog.d/`, naming the artifact, its digest and which attestation failed.

Verification without network access to GitHub reads the same attestations from ADR 1317's offline
bundle.

**Which identity.** Every certificate names GitHub Actions as issuer and a repository in
`RELEASE_SIGNERS` as source repository. A release asset's attestations must also name the release tag
as source ref and the release workflow at that tag as Build Config URI, as gate row E4 check 6 requires
of the `SHA256SUMS` signature. An image builds on `main` or on a component tag and signs as
`<image_workflow>` or `_image-build.yml`, so its attestations are held to its pin instead:

| Certificate field | Required value for an image |
|---|---|
| Build Config URI (1.3.6.1.4.1.57264.1.18) | `https://github.com/<image_repository>/<image_workflow>@<ref>`, with both fields from the pin and `<ref>` `refs/heads/main` or `refs/tags/…` |
| Signer, the subject alternative name | `<image_workflow>` or `.github/workflows/_image-build.yml` in `<image_repository>`, at the same `<ref>` |
| Source repository URI (1.3.6.1.4.1.57264.1.12) | `https://github.com/<image_repository>` |
| Source repository digest (1.3.6.1.4.1.57264.1.13) | the pin's `source_commit` |
| Subject | the pinned index digest |

`image_repository` is a pin field, default `USAREUR-AF/goatcore`; a pin of an image another repository
builds names that repository. `source_commit` is a commit of `image_repository`.

**What decides that attestations are required.** Never whether an attestation file is present: a
missing file is a refusal, never a reason to verify the old way.

- A release: its version, read from the source ref of its `SHA256SUMS` certificate
  (`refs/tags/goatbuilder/v<version>`, already verified by check 6). PR-D compiles into goatbuilder the
  first version that carries attestations; a release at or above it is refused without them, and a
  release below it is verified as it is today, so every installed 1.x still updates.
- An image: the pin's `image_workflow` and `image_repository`, in the pins file of the goatcore commit
  the deployment runs, and the attesting repositories compiled into goatbuilder (first
  `USAREUR-AF/goatcore`). Every pin that names an `image_workflow` in an attesting repository is checked;
  there is no cut-off by build date. PR-D's verifier ships only
  after every such pin on `main` names an attested image (PR-C3 re-pins three; `netbird-mgmt` is attested when the ADR 1303 upgrade pins its 0.85 build)
  and no row in goatcore or an overlay carries `exempt`, and the CI check (section 6) refuses
  `image_workflow: null` on a pin whose image a goatcore workflow pushes.

## 6. The CI check

`ops/ci/check-release-attestations.py` (designed) reads every workflow under `.github/workflows/` and
refuses one that publishes a release asset (`gh release upload`, `softprops/action-gh-release`) or pushes
a `ghcr.io` image without a provenance step and an SBOM step for that artifact, and an image build that
leaves BuildKit's attestations on. It also refuses a row of `ops/pins/fleet-pins.yaml` with
`image_workflow: null` whose image a goatcore workflow pushes. `peering-fixtures.yml` and `ansible-collections.yml` are named in the
check as outside ADR 1318 (section 1).

**`source_commit` on every pin of a built image.** `ops/ci/check-pin-source-commits.py` refuses a pin
that names an `image_workflow` and pins an image (`fleet` not null) without a full 40-hex
`source_commit`. A `source_commit` is 40 hex characters; for a pin whose `image_repository` is this
repository the commit must exist here and hold the pin's `image_workflow` file; a pin whose image tag is
`sha-<short>` names a `source_commit` that starts with `<short>`; `image_repository` is
`<owner>/<name>`; and the check refuses an `image_workflow` that is a file of this repository on a pin
whose `image_repository` names another, and a role's `image-needs.yml` entry on an image built in another
repository, whose history this one does not have.

Of the 38 pins that name an `image_workflow` on `main` (counted at `8a85f15e`):

| Pins | `source_commit` | How it is set |
|---|---|---|
| 6 (`ory-kratos`, `ory-hydra`, `zenoh-router`, `portal`, `id-admin-console`, `onboard-runner`) | present | already set |
| 3 (`spire`, `spire-agent`, `oauth2-proxy-surface-upstream-mtls`) | present | set by the change that pinned each image |
| 3 (`consistency-aggregator`, `grant-keyd`, `e2e-canary`) | not needed | `fleet: null`, no image pinned |
| 6 goatcore-built (`admit-audit`, `goat-fed-republisher`, `kratos-selfservice-ui`, `mgmt-host-bootstrap`, `postgres-spock`, `signal-server`) | filled | from the build record: the Actions run that BuildKit's provenance in the pinned index names, and that run's head commit |
| 16 goatstuff-built (section 1) | filled, with `image_repository: USAREUR-AF/goatstuff` | the same, a goatstuff commit |
| 3 (`consistency-health`, `consistency-console`, `goat-relay`) | re-pinned | built from commits this repository does not have, so rebuilt on `main` at `76b6b0f` by `_image-build.yml` (attested) and re-pinned with that commit |
| 1 (`netbird-mgmt`) | filled, recorded, not attested | its index has no provenance; the run that pushed it (46203189534, `netbird-mgmt.yml` on `main` at `ab6bb05`) names its commit. Its attested build on `main` is NetBird 0.85.0, which ADR 1306 moves with no fleet pin, so the pin stays on 0.71.4 until the ADR 1303 upgrade pins the attested 0.85 build |

The re-pin change fills the 22 and adds `image_repository` to the 16; PR-C3 re-pins the 3, fills
`netbird-mgmt`, and turns the rule on: all 35 pinned rows carry a `source_commit`. `netbird-mgmt` is the
one pinned image with no attestations; PR-D's verifier ships after the ADR 1303 upgrade pins an attested
build (section 5).

**`exempt`.** A row that cannot yet name an attested build carries `exempt` in place of
`source_commit`:

```yaml
exempt:
  reason: <why the row has no attested build yet>
  owner: <the track that resolves it>
```

The check refuses an `exempt` that lacks either key or has any other, and an `exempt` on a row that needs
none: one that names its `source_commit` or pins no image, unless it is an overlay row that
`--upstream-pins` requires to carry `exempt` (below). A role's
`image-needs.yml` entry on an exempt row is refused, since there is no commit to check it against.
`exempt` lifts only this check; PR-D's verifier still refuses the row's image at deploy time, so every
exemption is resolved before the verifier ships (section 5).

**An overlay's pins.** An overlay runs the same check on its own `ops/pins/fleet-pins.yaml` and history,
from the assembled goatcore tree:

```
ops/ci/check-pin-source-commits.py --root <overlay checkout> --repository <owner>/<name> \
  --upstream-pins <goatcore tree>/ops/pins/fleet-pins.yaml
```

`--repository` decides which rows are built here, so their `source_commit` and `image_workflow` are
checked in the overlay's history. With `--upstream-pins` the check also refuses a row whose
`image_workflow` is null while goatcore's row of the same component names one, unless the row carries
`exempt`: an overlay cannot drop an image that goatcore attests to an unattested one without saying who
fixes it. The overlay's own workflow runs this once its goatcore ref includes PR-C3b.

**Deviation values.** A goatnet's deviation value that pins an image of a row with an `image_workflow`
carries its own `source_commit` beside its `value` (ADR 1318 decision 7), and the check holds it to the
row's rules. Designed: the check reads deviations in its own follow-up change after PR-C3b.

**A newer build that is not pinned.** `ops/ci/check-built-vs-pinned.py` runs every hour from
`.github/workflows/built-vs-pinned.yml` (built). For each row whose image this repository builds and
that pins an image, it takes the image workflow's successful runs on `main`, newest first; reads the
image's `sha-<short>` tag for each run from the registry; and takes the first index digest that this
repository holds an attestation for as the newest attested build. The pin is current only when its digest
is that build's digest. Its `source_commit` is the pin's own claim about which commit it was built from, so
it never makes a pin current: it describes the difference and dates it. When `source_commit` is an ancestor
of the build's commit, the commits between that touch the workflow's `on.push.paths` are what the pin
lacks. The row is flagged when the build has gone unpinned for 24 hours, or 2 hours when one of those
commits marks a security property (a Conventional Commit scope `sec` or `security`, or ADR 1302 or ADR
1305 named in its message). The age runs from the oldest listed run on `main` that carries the first
such commit, or from the build's run when there is none.

| State | Where it shows |
|---|---|
| pinned digest is the newest attested build's | job summary |
| pinned digest differs, inside its 24 h or 2 h window | job summary, with what `source_commit` says: commits between, a rebuild with no path change, a commit ahead of the build or off `main`'s line to it, or none named |
| pinned digest differs, past its window | job summary and the tracking issue, with pinned and newest digest and commit, and the commits between |
| `source_commit` names the newest build's commit but the digest is another image | flagged at once: job summary and the tracking issue |
| no attested build among the listed runs | job summary |

The job keeps one issue, found by its title: opened (or reopened) and rewritten while any row is flagged,
closed when none is. It runs on no pull request and fails only when it cannot read the pins file, the
API or the registry. A run makes one API call per image workflow and one per attestation lookup, plus at
most three for the issue; registry reads use the job's token and do not count against the API limit.
Its tests are `tests/test_built_vs_pinned.py`.

## 7. Order of work

| PR | Change | Files | Status |
|---|---|---|---|
| PR-A | this design and ADR 1318 | `docs/design/sbom-and-provenance.md`, `docs/adr/1318-…`, `docs/adr/INDEX.md` | written |
| PR-B | per-asset signature, provenance and SBOM in `_release-binary.yml`, with `cargo auditable` in its builds | `_release-binary.yml`, `goat-release.yml`, `goatbuilder-release.yml`, `.github/release-notes/goat.md`, `.github/release-notes/goatbuilder.md` | built |
| PR-B2 | the SBOM step in the three release workflows that have provenance, through the composite action `attest-asset-sbom`; `cargo auditable` in the grant-crypto SDK's Rust build; signing and attesting only on a tag or `workflow_dispatch` | `.github/actions/attest-asset-sbom/action.yml`, `wg-cp0-release.yml`, `goat-pod-api-release.yml`, `grant-crypto-sdk-release.yml` | built |
| PR-B3 | the same for `snitch`'s six release binaries: per-binary signature, provenance and SBOM, made only on a tag or `workflow_dispatch`; SHA256SUMS and each `.sha256` name the release asset | `snitch.yml`, `docs/design/snitch.md` | built |
| Re-pin | `source_commit` on the 22 pins with a build record; `image_repository` on the 16 goatstuff-built pins, and its rules in the check (section 6) | `ops/pins/fleet-pins.yaml`, `ops/ci/check-pin-source-commits.py`, `tests/test_pin_source_commits.py` | built |
| PR-C1 | image attestations by digest in `_image-build.yml`'s `attest` job; BuildKit attestations off | `_image-build.yml`, its 17 callers' permissions | built |
| PR-C2 | the same in the 7 workflows that build their own image, through the composite action `attest-image`, which `_image-build.yml` uses too | `.github/actions/attest-image/action.yml`, `_image-build.yml`, `mgmt-host-bootstrap`, `netbird-mgmt`, `ory-consent`, `postgres-spock`, `signal-server`, `zenoh-pqc`, `zenoh-pqc-fips` workflows | built |
| PR-C3 | the 3 pins built from commits this repository does not have, rebuilt on `main` and re-pinned, `netbird-mgmt` filled from its build run (section 6); the `source_commit` rule in `check-pin-source-commits.py` | `ops/pins/fleet-pins.yaml`, `ops/ansible/roles/goat-relay/defaults/main.yml`, `ops/ci/check-pin-source-commits.py`, `.github/workflows/ansible-syntax-check.yml` | built |
| PR-C3b | `exempt` and the overlay run (`--root`, `--repository`, `--upstream-pins`) in `check-pin-source-commits.py`; ADR 1318 decisions 6 and 7 cover deviation values and `exempt` | `ops/ci/check-pin-source-commits.py`, `tests/test_pin_source_commits.py`, `docs/adr/1318-…`, this design | built |
| Built vs pinned | the hourly comparison of each pin with its image's newest attested build on `main`, and its one tracking issue (section 6) | `ops/ci/check-built-vs-pinned.py`, `.github/workflows/built-vs-pinned.yml`, `tests/test_built_vs_pinned.py` | built |
| Deviations | the check holds each deviation value's `source_commit` to its row's rules (section 6) | `ops/ci/check-pin-source-commits.py`, `tests/test_pin_source_commits.py` | designed |
| PR-D | the verifier accepts the SBOM predicate; `update`, `verify-release`, E4 and `deploy` require both | `crates/goatbuilder/src/update/attestation.rs`, `update/signature.rs`, the deploy preflight, `ops/errors/catalog.d/` | designed |
| PR-E | the CI check of section 6 | `ops/ci/check-release-attestations.py`, `.github/workflows/docs-guards.yml` or its own workflow | designed |

Shared files, agreed between the three raise-the-bar items that change release tooling: this item owns
`_release-binary.yml` and `goatbuilder-release.yml` until PR-B merges; reproducible builds (ADR 1316) add
their rebuild-and-compare job, and the offline verification bundle (ADR 1317) its bundle step, on top of
it. The offline bundle owns `crates/goatbuilder/src/update/**`; PR-D's change there is limited to
`attestation.rs` and `signature.rs` and is announced before it is pushed.

## 8. Measured

Measured on a lab host (relay jobs `hop-admin-sbom-probe-1`, `-probe-3` and `-auditable-2`; syft 1.57.2, cargo-auditable 0.7.8, Rust 1.100.0, `main` at `fdaf7f80`):

| What | Result |
|---|---|
| `syft` on the released `goatbuilder-linux-amd64` v0.18.9 | no packages: the binary carries no dependency record |
| `syft` on `crates/Cargo.lock` | 218 entries (217 locked packages): the whole workspace |
| `syft` on `door-admit@sha256:3b8b4fef…` (index), linux/amd64 and linux/arm64 | 6 packages each in 2.5 s: three Wolfi packages, the Go standard library `go1.26.11`, the `door-admit` module |
| the same SBOMs' root package | `versionInfo` the index digest; its SHA-256 checksum the digest of that platform's image in the index |
| `docker buildx imagetools inspect <image>@<index digest> --format '{{json .Manifest}}'` | `.digest` equals the pinned index digest; `.manifests[]` lists each platform image with its digest |
| `actions/attest-sbom` v4.1.0 | deprecated; a wrapper of `actions/attest` v4.1.0, which is used instead and writes an SPDX 2.3 SBOM as predicate type `https://spdx.dev/Document/v2.3`; takes `subject-path`, `subject-digest`, `subject-name`, `subject-checksums`, `sbom-path`, `push-to-registry`; the SBOM is SPDX or CycloneDX JSON, at most 16 MB |
| `cargo auditable zigbuild --release --locked -p goatbuilder`, linux/amd64, glibc 2.31 | builds in 53 s; `.dep-v0` section 3,526 bytes; binary 25,626,072 bytes; `syft` lists 197 crates. The zig linker needs a higher open-file limit than the lab host's default (about 1,500 objects at link) |
| the same, `cargo auditable build` without zig | the same 197 crates and the same section size |
| `goatbuilder`'s 197 crates against `cargo tree -p goatbuilder -e normal` (211) | 183 in both; 28 in `cargo tree` only, all proc-macro crates or crates only they use; 14 in the SBOM only, which `cargo tree -p goatbuilder` does not reach |
| `cargo-sbom` 0.10.0 (reads `cargo metadata`) on `goatbuilder` | 301 packages: every crate in `cargo tree`, plus 90 that are dev-dependencies or other targets' (`android_system_properties`, …) |
| SBOM sizes | `door-admit` SPDX 2.3: 905 kB per platform; `goatbuilder` (from `.dep-v0`) SPDX 2.3: 406 kB; `crates/Cargo.lock` SPDX 2.3: 460 kB |

Measured for PR-B2 (relay job `hop-admin-sbom-b2-probe-1`, `main` at `1be0cabd`; Go 1.26.11, the same `syft`, `cargo auditable` and Rust):

| What | Result |
|---|---|
| `syft` on `wg-cp0`, `go build -trimpath -ldflags="-s -w"`, CGO off, for linux/amd64, darwin/arm64 and windows/amd64 | 5 Go modules on each: its 3 dependency modules, the main module and the standard library |
| the same for `goat-pod-api` | 2 on each: the main module and the standard library; it has no dependency module |
| `cargo auditable build --release --locked -p grant-crypto-capi`, linux/amd64 | the shared library carries `.dep-v0`, and `syft` lists 81 crates (`cargo tree -p grant-crypto-capi -e normal`: 75); the static library carries none, and `syft` lists 0 |
| `syft scan file:` on the C ABI tarball (both libraries, header, `INSTALL.txt`) | the same 81 crates, read from the shared library inside it |
| `syft scan file:` on the source tarball as the workflow builds it (`git archive`, re-rooted to `grant-crypto/`) | 121 crates from `sdk/Cargo.lock`, 1 Go module from `sdk/bindings/go/go.mod`, 2 npm packages from `sdk/bindings/ts/package-lock.json` |

Measured for built-vs-pinned (`check-built-vs-pinned.py` without `--issue`, digest comparison, `main` at `e4809ab2`):

| What | Result |
|---|---|
| rows read | 22 rows whose image goatcore builds: 3 pin no image, 2 pinned to the newest attested build (`goat-relay`, `oauth2-proxy-surface-upstream-mtls`), 1 with no attested build among its listed runs (`mgmt-host-bootstrap`), 2 inside their window (`ory-kratos`, `ory-hydra`), 14 past it, 11 of those carrying a security-marked commit |
| cost of one run | 35 API calls (the image workflows' runs and the attestation lookups) and 57 registry reads |
