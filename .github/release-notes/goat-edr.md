`goat-edr`, the endpoint event adapter that runs on every Linux host of a goatnet (docs/design/endpoint-detection.md). It reads Falco's, auditd's and osquery's output files, writes goat events (goat.edr.event/v1) for goat-logship, and writes a node-exporter metrics textfile.

**Assets.** `goat-edr-<os>-<arch>` for `linux` and `darwin`, each on `amd64` and `arm64`; a `.sha256` for each; `SHA256SUMS` over all of them; `SHA256SUMS.cosign-bundle`, a keyless cosign signature over `SHA256SUMS` made by this repository's release workflow; `<file>.sigstore.json` for each binary; `goat-edr.intoto.jsonl`, the SLSA build provenance of every binary; `goat-edr.spdx.intoto.jsonl`, each binary's SPDX 2.3 SBOM attestation. Hosts run the `linux` builds; the `darwin` builds are for reading a host's files on a workstation.

**Verify, then pin.** A goatnet pins a release by its version and by the digest of each `goat-edr-linux-<arch>` it runs. Take those digests from a `SHA256SUMS` whose signature verifies:

```bash
base=https://github.com/USAREUR-AF/goatcore/releases/download/<tag>
curl -fL --remote-name-all "$base/SHA256SUMS" "$base/SHA256SUMS.cosign-bundle"
cosign verify-blob --bundle SHA256SUMS.cosign-bundle \
  --certificate-identity-regexp '^https://github\.com/USAREUR-AF/goatcore/\.github/workflows/_release-binary\.yml@refs/tags/goat-edr/v' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com SHA256SUMS
grep -E ' goat-edr-linux-(amd64|arm64)$' SHA256SUMS
```
