# ADR 1316 — Every release artifact is rebuilt in a clean environment and must match before it is signed

| Field | Value |
|---|---|
| Status | Accepted (2026-12-09), in the first pull request it names: built for `goat` and `goatbuilder` on Linux. `_release-binary.yml` rebuilds each Linux binary in `_reproduce-binary.yml`, and attests its SBOM and signs `SHA256SUMS` only when every rebuild matches. Every other artifact comes under the check in its own pull request, in the order [`reproducible-builds-checked.md`](../design/reproducible-builds-checked.md) §5 gives. The release roadmap proposed in goatcore #2936 (`docs/design/release-roadmap.md`, not yet on `main`) places this in goatbuilder 1.2, row 1.2-c |
| Date | 2026-12-09 |
| Repo scope | goat core: `.github/workflows/_release-binary.yml`, a new `.github/workflows/_reproduce-binary.yml`, a new `ops/ci/reproduce/`, the Go and SDK release workflows, `_image-build.yml`; crates `goat-cli`, `goat-errors`, `goatbuilder`; design [`reproducible-builds-checked.md`](../design/reproducible-builds-checked.md) |
| Supersedes | — |
| Superseded by | — |
| Related | [ADR 0702](0702-build-from-source-mgmt-plane.md) (build from source, signed), [ADR 0706](0706-custom-netbird-image-build-ci.md) (per-arch image builds), [ADR 0707](0707-rust-toolchain-pinning.md) (toolchain pinning), [ADR 0703](0703-pinned-digests-and-pin-regression-ci.md) (pinned digests), [ADR 1252](1252-goatbuilder-trusts-a-declared-list-of-release-signers-and-a-signer-change-overlaps.md) (release signers), [ADR 1318](1318-every-binary-and-image-carries-a-signed-sbom-and-provenance-checked-before-use.md) (signed SBOM and provenance for every artifact) |

## TL;DR (for a layperson)

When goatcore publishes a program, anyone should be able to take the same source code and get exactly the same file, bit for bit. That is how an outsider can tell the published program came from the published code and nothing was slipped in on the way. goatcore says its builds work this way, but nothing checks it, and a measurement shows they do not: two builds of the same release come out different. Under this decision every release is built twice, on two separate machines that share nothing, and the release stops unless the two results are identical. If we did not do this, a tampered or accidental difference in a release would go unnoticed.

## Context

[ADR 0702](0702-build-from-source-mgmt-plane.md), [ADR 0706](0706-custom-netbird-image-build-ci.md) and [ADR 0707](0707-rust-toolchain-pinning.md) each state that goatcore's builds are reproducible. One workflow checks it: the `reproducible` job in `postgres-spock.yml` builds the Postgres image twice and compares its layers. No release binary is rebuilt or compared. `_release-binary.yml` publishes `goat` and `goatbuilder` for five platforms with a cosign-signed `SHA256SUMS` and, under [ADR 1318](1318-every-binary-and-image-carries-a-signed-sbom-and-provenance-checked-before-use.md), per-asset provenance and SBOMs; these show who built the bytes and from what, not that the tagged source builds to them.

A clean build of `goatbuilder/v0.18.9` for linux-amd64 does not reproduce the published binary, and two clean builds of the tag do not reliably reproduce each other (probes, [`reproducible-builds-checked.md`](../design/reproducible-builds-checked.md) §2). Every dependency compiles to identical bytes; the differences come from four inputs: the build directories, compiled into panic and debug strings; `rust-embed` writing each embedded file's checkout time into the binary; `i18n-embed-fl` 0.9, in goatcore's crates and in the `age` 0.11 dependency, emitting the arguments of an `fl!` call in the iteration order of a randomly seeded hash map; and, for `goat`, cargo hashing the absolute path of four path packages that sit outside the `crates/` workspace root into their symbol names, so `goat`'s bytes follow the checkout directory even with every path remapped (goatcore #2981).

## Decision

1. **Every release artifact is built twice.** The release build, and a rebuild in a second job on a fresh runner that checks the tagged commit out at the same documented checkout path, `/tmp/goatcore`, uses a different `CARGO_HOME` (or module cache) and restores no cache. Both use the release's pinned toolchain. The checkout path is fixed, like the toolchain, because `goat` depends on it (goatcore #2981); an outside rebuild uses the same path. When #2981 is fixed, the rebuild varies the checkout path as well.
2. **The digests must be identical.** The job that writes and signs `SHA256SUMS` needs every rebuild. A mismatch fails the release before anything is signed or published. There is no override input; a release whose artifact does not reproduce is fixed and tagged again.
3. **Build inputs that vary are removed at the source.**
   - Build paths: the checkout path is fixed (decision 1); `--remap-path-prefix` for `CARGO_HOME` and the checkout in `RUSTFLAGS`, and `-ffile-prefix-map` with the same pairs for C and C++; Go builds use `-trimpath`. One script, `ops/ci/reproduce/env.sh`, sets these for the release build and the rebuild alike.
   - Time: no artifact embeds the time it was built or checked out. `rust-embed` is used with its `deterministic-timestamps` feature in every crate that depends on it; anything that must stamp a time uses `SOURCE_DATE_EPOCH`, set to the tagged commit's time.
   - Order: no code generator or macro may emit output in hash-map order. `i18n-embed-fl` is at 0.10 or later in every released binary's build, which sorts `fl!` arguments by name before emitting them, with `i18n-embed` 0.16; for `goat-cli` that includes `age` 0.13; the design document's §3 gives the source lines and the measurement.
4. **The check is shown to fail.** A planted case builds twice with one varying input deliberately left in (`CARGO_HOME` not remapped) and passes only if the comparison reports a mismatch. It runs on every change to the rebuild, the release workflow or `ops/ci/reproduce/`, and an artifact comes under the gate only with its planted case passing.
5. **A mismatch leaves evidence.** `ops/ci/reproduce/compare.sh` writes each binary's per-section digest table and the differing strings to the job summary and uploads both binaries.
6. **Artifacts come under the check one at a time**, in the order of the design document's §5: Linux `goat` and `goatbuilder` first, then the Go release workflows, the SDK, the docs tarball, macOS and Windows after a probe, and images through `_image-build.yml` with the settings the postgres-spock job already uses.
7. **The rebuild keeps the release build's `CARGO_HOME` path**, in place of decision 1's different `CARGO_HOME`. With `--target` set, cargo compiles build scripts and proc macros without the `RUSTFLAGS` path remapping, so the path reaches the binary; with two paths every pair differed, with one every pair matched (design document §2, probe 14). The checkout path and the `CARGO_HOME` path are both fixed and documented; an outside rebuild uses the same two.
8. **Nothing is attested before the rebuild matches.** The SBOM attestation job needs every rebuild, as the job that signs `SHA256SUMS` does (decision 2), so a binary that does not reproduce gets no attestation either.

## Alternatives considered

**Compare against a rebuild only when someone asks.** A manual or nightly rebuild finds a mismatch after the release is signed and in use. Gating the signature costs one extra build job per artifact per release and stops a bad release before anyone installs it.

**Rebuild at the runner's own paths instead of remapping.** Running the rebuild in `/home/runner/work/goatcore/goatcore` with `/home/runner/.cargo` would make paths match without changing the build, but it ties reproducibility to GitHub's runner layout and to one `CARGO_HOME`. Remapping makes the bytes independent of the cargo home, so the rebuild can vary it; only the checkout path stays fixed, and only until #2981.

**Vary the checkout path now, by making the build independent of it.** Cargo refuses a workspace member outside the root, so the four path packages (`vendor/zenoh-link-tls`, `ops/grant-crypto/sdk/core`, `ops/grant-crypto/keyd`, `ops/provenance/goat-provenance`) would have to move under `crates/`, out of the workspaces they belong to, or `crates/` would have to merge with the repository-root `goat-relay` workspace. A symlink under `crates/` makes the hash stable, but Windows checkouts do not reliably create symlinks and the release builds Windows. Each is a change of its own, tracked in goatcore #2981; the fixed path makes the check sound without waiting for it.

**Rewrite the 25 multi-argument `fl!` calls to pass a prebuilt map.** This removes the ordering the same way and was measured on goatbuilder's one call, but the map form loses `fl!`'s compile-time check that the arguments match the Fluent message. Upgrading `i18n-embed-fl` keeps the check. The map form stays the fallback if a later `i18n-embed` release cannot be taken.

**Set `SOURCE_DATE_EPOCH` instead of the `rust-embed` feature.** It works only where the variable is set; a developer's or outsider's build without it embeds checkout times again. The feature makes the crate's output fixed wherever it is built.

## Consequences

**Positive.** The claim in ADRs 0702, 0706 and 0707 becomes something a release proves each time. An outsider with the tag, the pinned toolchain and the documented checkout path can rebuild a published binary and compare digests, which a release's offline verification bundle can cite. A difference introduced between source and published file, by accident or tampering on a build runner, stops the release.

**Negative.** Each release runs one more build per checked artifact (the `goatbuilder` linux-amd64 build took 53 s in the probes, with the toolchain already installed). A dependency upgrade that brings a new source of variation fails the next release until it is fixed. The rebuild trusts the same pinned toolchain and runner image as the release build; it does not detect a compromised compiler.

## Assessor view (SCA-R)

The decision supports NIST SP 800-53 SR-11 (component authenticity), SR-4 (provenance), SA-10 (developer configuration management) and SI-7 (software integrity): the published digest is shown to follow from the tagged, signed source before the release signature is made. It complements the SBOM and provenance of [ADR 1318](1318-every-binary-and-image-carries-a-signed-sbom-and-provenance-checked-before-use.md), which record what built an artifact; this check shows the result is determined by the source. Residual risk: both builds use the same pinned toolchain and the same GitHub runner image, so a compromised toolchain produces matching outputs; the compensating controls are toolchain pinning ([ADR 0707](0707-rust-toolchain-pinning.md)) and an outsider rebuild on their own hardware. No waiver is needed.

## Trigger conditions for revisit

- A release artifact cannot be made to reproduce without removing a feature (for example, macOS signing that embeds a time), so the artifact needs a narrower comparison than whole-file digests.
- GitHub-hosted runners stop being usable for the rebuild (cost, capacity or isolation), so the rebuild moves to another builder.
- A second independent toolchain or builder becomes available, so the rebuild can also vary the compiler (diverse double-compiling).
