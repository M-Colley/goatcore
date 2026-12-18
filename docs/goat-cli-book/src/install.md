# Install & verify

goat is a single self-contained binary — no runtime, no dependencies. It's served mesh-internally from `get.<your-goatnet>` (you're already on the mesh if you can read this), and the version here always matches the binary that surface serves.

## Quick install

These commands download `goat` without checking it. On a first install, use [Verify the signature, then install](#verify-the-signature-then-install) instead.

**macOS / Linux**

```bash
OS=$(uname -s | tr '[:upper:]' '[:lower:]')              # darwin | linux
ARCH=$(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/')  # amd64 | arm64
curl -fsSL "https://get.<your-goatnet>/goat-${OS}-${ARCH}" -o ~/.local/bin/goat
chmod +x ~/.local/bin/goat
goat --version
```

Make sure `~/.local/bin` is on your `PATH`.

**Windows (PowerShell)**

```powershell
iwr "https://get.<your-goatnet>/goat-windows-amd64.exe" -OutFile "$env:USERPROFILE\goat.exe"
iwr "https://get.<your-goatnet>/SHA256SUMS" -OutFile "$env:USERPROFILE\SHA256SUMS"
Select-String goat-windows-amd64.exe "$env:USERPROFILE\SHA256SUMS"
(Get-FileHash "$env:USERPROFILE\goat.exe" -Algorithm SHA256).Hash
```

The last two lines must show the same digest, in either letter case. Then run `& "$env:USERPROFILE\goat.exe" --version`.

> Every subcommand works on Windows except `goat client` (the local tunnel daemon), which is Linux/macOS-only.

## Verify the signature, then install

A checksum from the download host shows that the download is complete. It does not show that the binary is the one the project released. The release signs its `SHA256SUMS` with [cosign](https://github.com/sigstore/cosign/releases), a single binary, and the host serves the signature as `SHA256SUMS.cosign-bundle`. This block checks the signature, checks the binary against the signed list, and installs only if both pass:

```bash
BASE="https://get.<your-goatnet>"
OS=$(uname -s | tr '[:upper:]' '[:lower:]')              # darwin | linux
ARCH=$(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/')  # amd64 | arm64
(cd "$(mktemp -d)" \
  && curl -fsSLO "$BASE/goat-${OS}-${ARCH}" \
  && curl -fsSLO "$BASE/SHA256SUMS" && curl -fsSLO "$BASE/SHA256SUMS.cosign-bundle" \
  && cosign verify-blob --bundle SHA256SUMS.cosign-bundle \
       --certificate-identity-regexp '^https://github\.com/USAREUR-AF/goatcore/\.github/workflows/_release-binary\.yml@refs/tags/goat-cli-v' \
       --certificate-oidc-issuer https://token.actions.githubusercontent.com SHA256SUMS \
  && if [ "$OS" = darwin ]; then shasum -a 256 -c --ignore-missing SHA256SUMS; else sha256sum -c --ignore-missing SHA256SUMS; fi \
  && mkdir -p ~/.local/bin && install -m 0755 "goat-${OS}-${ARCH}" ~/.local/bin/goat \
  && ~/.local/bin/goat --version)
```

On Windows, download `SHA256SUMS.cosign-bundle` into your profile directory (`%USERPROFILE%`; in PowerShell `$env:USERPROFILE`) beside `goat.exe` and `SHA256SUMS` from above, then run this there (one line, the same in Command Prompt and PowerShell) before you run `goat.exe`. When it prints `Verified OK`, the `SHA256SUMS` in that directory is the signed list: compare the digest of `goat.exe` with that file, as above, not with a new download.

```text
cosign verify-blob --bundle SHA256SUMS.cosign-bundle --certificate-identity-regexp "^https://github\.com/USAREUR-AF/goatcore/\.github/workflows/_release-binary\.yml@refs/tags/goat-cli-v" --certificate-oidc-issuer https://token.actions.githubusercontent.com SHA256SUMS
```

## Platforms

| OS | Architectures |
|---|---|
| Linux | `amd64`, `arm64` |
| macOS | `amd64` (Intel), `arm64` (Apple Silicon) |
| Windows | `amd64` |

## Updating

Re-run the install one-liner — it always fetches the version this site is serving. To confirm what you have, `goat --version`.
