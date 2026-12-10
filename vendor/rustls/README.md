# rustls 0.23.43, patched

Copy of the published crate `rustls` **0.23.43** (`Apache-2.0 OR ISC OR MIT`, the rustls project), taken from crates.io (`rustls-0.23.43.crate`, SHA-256 `0283386ce02abc0151e1761d08802dfe86c173b0b494af5cbc086574e453da06`, upstream commit `fcf61cdbba30913cfd5b40aefa83989c6233812d`, tag `v/0.23.43`). Crates on the FIPS hold pick it up through:

```toml
[patch.crates-io]
rustls = { path = "<relative path>/vendor/rustls" }
```

## Why a copy

0.23.43 is the newest rustls that builds against `aws-lc-rs` 1.17.1, the newest `aws-lc-rs` that compiles against `aws-lc-fips-sys` 0.13.11 (AWS-LC FIPS 3.1.0, CMVP certificates 5298 and 5314). Later releases need `aws-lc-rs` 1.18 or later, which needs a module no certificate names. The version of record is `ops/upstream/deps/aws-lc-fips.yaml` (`rustls_fips_hold`). rustls is outside the module boundary, so changing it leaves the certificate as it is. It sits beside the patched rustls-webpki at `vendor/rustls-webpki`; the two move together.

## Diff from upstream 0.23.43

Two upstream commits, cherry-picked onto `v/0.23.43` without conflicts. Only their `src/` changes are here; the published crate carries no `tests/`.

| Upstream commit | Released in | Advisory | Files |
|---|---|---|---|
| `f9d4ee92b20da535ef5982ffcaf6f62385f79641` Handshake "alignment" check covers previously-received messages | 0.23.45 | RUSTSEC-2026-0285 (GHSA-2mjx-qc3c-rqvc) | `src/conn.rs`, `src/msgs/deframer/handshake.rs` |
| `f04804fa13341a9b1dc02b5d1dd8a746f2c4b7fb` Delay saving KX hint until handshake confirmation | 0.23.46 | RUSTSEC-2026-0349 | `src/client/tls13.rs` |

Also changed: `README.md` is this file, and `Cargo.toml.orig`, `Cargo.lock`, `.cargo_vcs_info.json` and `.cargo-ok` are removed (packaging metadata cargo does not read for a path dependency). `Cargo.toml` is the published one, unchanged.

To reproduce: unpack the crate, `git diff v/0.23.43 <branch with the two commits> -- rustls/src` in a rustls clone, and apply that diff to the unpacked `src/`. The result matches this copy byte for byte.

## Who takes it

| Consumer | How |
|---|---|
| `ops/zenoh/pqc-image/fips-probe` | `[patch.crates-io]` in its `Cargo.toml`; `Cargo.lock` carries rustls with no `source` line |
| `ops/grant-crypto/keyd` (grant-keyd, every build: one lock) | `[patch.crates-io]` in its `Cargo.toml`; its image passes `vendor` as a named build context |
| The data router FIPS image (`ops/zenoh/pqc-image/Dockerfile.fips`) | the named build context `vendor` (`--build-context vendor=vendor`); the build adds the `[patch.crates-io]` entry to zenoh's workspace and fails unless the lock holds one rustls, at the hold, from this copy |

`upstream-pins.yml` (rule kind `vendored` in `aws-lc-fips.yaml`) fails a second copy, a copy at another version, a `[patch.crates-io]` entry for rustls that points elsewhere, and a listed lock file that takes rustls from crates.io.

## Removal

Delete the copy, the `[patch.crates-io]` entries and `vendor` build contexts that point at it, and its entries in `aws-lc-fips.yaml`, when the hold moves to a certified module that builds with `aws-lc-rs` 1.18 or later. A new hold before then is a new copy with this table redone, never an edited version line.
