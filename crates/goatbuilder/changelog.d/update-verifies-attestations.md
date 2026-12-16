---
heading: For someone deploying
title: Changed: goatbuilder update and update verify-release check a release's provenance and SBOM attestations from 0.18.10
---

From goatbuilder 0.18.10, the first release that publishes them, `goatbuilder update` fetches `goatbuilder.intoto.jsonl` and `goatbuilder.spdx.intoto.jsonl` from the surface beside `SHA256SUMS`. Before it downloads the binary, it verifies that binary's SLSA provenance and SPDX SBOM attestations at the digest the signed `SHA256SUMS` lists, for the same signer, release workflow and tag. The provenance must name the commit the signature over `SHA256SUMS` names. A missing or failing attestation is refused with GB-649, a provenance of another commit with GB-648, and nothing is installed (ADR 1318 decision 6). Releases before 0.18.10 install as before. A `get.<site>` surface serves both files once its goat-get role carries them. `goatbuilder update verify-release <DIR> --signer <repo> --version <v>` checks the same for each binary in `<DIR>`, accepts the two files in `<DIR>` though `SHA256SUMS` does not list them, and still verifies `SHA256SUMS` and its bundle alone.
