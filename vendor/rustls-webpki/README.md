# rustls-webpki 0.103.13, patched

Copy of the published crate `rustls-webpki` **0.103.13** (`ISC`, the rustls project), taken from crates.io (`rustls-webpki-0.103.13.crate`, SHA-256 `61c429a8649f110dddef65e2a5ad240f747e85f7758a6bccc7e5777bd33f756e`, upstream commit `2879b2ce7a476181ac3050f73fe0835f04728e86`, tag `v/0.103.13`). Crates on the FIPS hold pick it up through:

```toml
[patch.crates-io]
rustls-webpki = { path = "<relative path>/vendor/rustls-webpki" }
```

## Why a copy

0.103.13 is the newest rustls-webpki that builds against `aws-lc-rs` 1.17.1, the newest `aws-lc-rs` that compiles against `aws-lc-fips-sys` 0.13.11 (AWS-LC FIPS 3.1.0, CMVP certificates 5298 and 5314). Later releases need `aws-lc-rs` 1.18 or later, which needs a module no certificate names. The version of record is `ops/upstream/deps/aws-lc-fips.yaml` (`rustls_webpki_fips_hold`). rustls-webpki is outside the module boundary, so changing it leaves the certificate as it is. It sits beside the patched rustls at `vendor/rustls`; the two move together.

## Diff from upstream 0.103.13

One upstream commit, cherry-picked onto `v/0.103.13` without conflicts. Only its `src/` changes are here; the published crate carries no tests.

| Upstream commit | Released in | Advisory | Files |
|---|---|---|---|
| `bb7dcc8d508711a99100ca692914e4fb25cc3995` reject cert paths containing distrusted SPKIs ([rustls/webpki#546](https://github.com/rustls/webpki/pull/546)) | 0.103.16 | RUSTSEC-2026-0382 (CVE-2026-111943) | `src/verify_cert.rs`, `src/end_entity.rs`, `src/error.rs`, `src/data/distrusted/*.spki.der` (eight emSign intermediate public keys) |

The commit adds `Error::CertDistrusted` to an enum marked `#[non_exhaustive]`; rustls 0.23.43 maps webpki errors it does not name to `CertificateError::Other` (`src/webpki/mod.rs`, `pki_error`), so the vendored rustls needs no change for it.

Also changed: `README.md` is this file, and `Cargo.toml.orig`, `Cargo.lock`, `.cargo_vcs_info.json` and `.cargo-ok` are removed (packaging metadata cargo does not read for a path dependency). `Cargo.toml` is the published one, unchanged.

To reproduce: unpack the crate, `git diff --binary v/0.103.13 <branch with the commit> -- src` in a rustls/webpki clone, and apply that diff to the unpacked `src/`. The result matches this copy byte for byte.

## Who takes it

| Consumer | How |
|---|---|
| `ops/zenoh/pqc-image/fips-probe` | `[patch.crates-io]` in its `Cargo.toml`; `Cargo.lock` carries rustls-webpki with no `source` line |
| `ops/grant-crypto/keyd` (grant-keyd, every build: one lock) | `[patch.crates-io]` in its `Cargo.toml`; its image passes `vendor` as a named build context |
| The data router FIPS image (`ops/zenoh/pqc-image/Dockerfile.fips`) | the named build context `vendor` (`--build-context vendor=vendor`); the build adds the `[patch.crates-io]` entry to zenoh's workspace and fails unless the lock holds one rustls-webpki, at the hold, from this copy |

`upstream-pins.yml` (rule kind `vendored` in `aws-lc-fips.yaml`) fails a second copy, a copy at another version, a `[patch.crates-io]` entry for rustls-webpki that points elsewhere, and a listed lock file that takes rustls-webpki from crates.io.

## Removal

Delete the copy, the `[patch.crates-io]` entries and `vendor` build contexts that point at it, and its entries in `aws-lc-fips.yaml`, when the hold moves to a certified module that builds with `aws-lc-rs` 1.18 or later. A new hold before then is a new copy with this table redone, never an edited version line.
