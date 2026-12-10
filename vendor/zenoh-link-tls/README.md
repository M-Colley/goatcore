# zenoh-link-tls 1.10.2, patched

Copy of the published crate `zenoh-link-tls` **1.10.2** (Eclipse Zenoh, `EPL-2.0 OR Apache-2.0`, Copyright ZettaScale Technology), taken from crates.io. Workspaces pick it up through:

```toml
[patch.crates-io]
zenoh-link-tls = { path = "<relative path>/vendor/zenoh-link-tls" }
```

The patch replaces only `zenoh-link-tls`. Every other zenoh crate stays on the published `=1.10.2`.

## Diff from upstream 1.10.2

| File | Change |
|---|---|
| `src/unicast.rs` | The TLS stream moves from an `UnsafeCell` to a `std::sync::Mutex` held for one `poll_read` / `poll_write` / `poll_flush` / `poll_shutdown` call and never across an `await`, the scheme `tokio::io::split` uses. `read`, `read_exact`, `write`, `write_all` and `close` go through it. `Drop` uses `Mutex::get_mut`. The `unsafe impl Send/Sync` is removed because every field is `Send + Sync` on its own. |
| `src/verifier.rs`, `src/utils.rs`, `src/lib.rs` | The client's server-certificate verifier (`src/verifier.rs`, new, exported) replaces the one from `zenoh_link_commons::tls`. It takes the chain and handshake signature algorithms and the advertised schemes from the process-default rustls `CryptoProvider`, so a process that installs a FIPS provider verifies in that module; upstream's verifier always uses `ring`. With no default installed it refuses, and the client config fails to build. The link code installs `ring` as the default before it builds a client, so a process that installs nothing verifies with `ring`, as upstream does. |
| `README.md` | This file. |
| removed | `Cargo.toml.orig`, `Cargo.lock`, `.cargo_vcs_info.json` (packaging metadata cargo does not read for a path dependency). `Cargo.toml` is the published one, unchanged. |

Upstream lets the link's read task and write task use one rustls connection at the same instant. With rustls 0.23.46 and later this breaks TLS links under load (finding F-614). The test is `ops/flashlight/tests/tls_link_concurrent_io.rs` in goatstuff.

## Copies

This repository keeps one copy, at `vendor/zenoh-link-tls`. An image whose build context is a service directory takes it as the named build context `vendor` (`--build-context vendor=vendor`, the `build_contexts` input of `.github/workflows/_image-build.yml`) and places it at the path its `[patch.crates-io]` entry names. `ops/ci/check-vendored-zenoh-link-tls.sh` fails on a second copy and on a `zenoh-link-tls` path dependency that points anywhere else.

## Removal

Delete the copy, the `[patch.crates-io]` entries that point at it and the `vendor` build contexts, when a zenoh release whose `zenoh-link-tls` no longer shares the stream between tasks, and whose server-certificate verifier takes its algorithms from the process-default provider, is adopted under the fleet zenoh pin.
