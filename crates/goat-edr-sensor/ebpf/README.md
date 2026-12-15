# goat-edr-sensor-ebpf

The kernel half of goat-edr-sensor, goat's SPIFFE-tagging sensor
([endpoint-detection.md](../../../docs/design/endpoint-detection.md), "The
SPIFFE-tagging component"). It is its own Cargo workspace, excluded from
`crates/`, because it builds with nightly Rust for the `bpfel-unknown-none`
target. Licence: MIT OR GPL-2.0-only; the object's `license` section says
`Dual MIT/GPL`, which the kernel needs for the GPL-only helpers.

| Program | Hook | Record |
|---|---|---|
| `exec` | tracepoint `sched/sched_process_exec` | `exec`, with the executed file |
| `exit` | tracepoint `sched/sched_process_exit` | `exit` |
| `file_open` | fentry `security_file_open`, only for inodes in `WATCHED_INODES` | `open`, with the access mode |
| `connect` | fexit `tcp_connect` | `connect`, both ends |
| `accept2`, `accept4` | fexit `inet_csk_accept`; user space loads the one for the kernel's prototype (2 parameters from 6.10, 4 before) | `accept`, both ends |

Every record carries the current cgroup id and, when `SPIFFE_BY_CGROUP` has
an entry for it, the SPIFFE ID, copied in the kernel when the hook runs. The
user half fills that map (pinned at `/sys/fs/bpf/goat/SPIFFE_BY_CGROUP`) and
`OFFSETS`: the kernel struct member offsets, read from the running kernel's
BTF, because Aya programs written in Rust get no CO-RE field relocations.

## Build

The kernel half builds with `nightly-2026-12-15` (LLVM 23) and its `rust-src`
component; the directory keeps `crates/`'s pinned stable toolchain for
`cargo fmt` and editors, so the build names the nightly. bpf-linker must link
the same LLVM major as that nightly (`rustc +nightly-2026-12-15 -vV` prints it):

```bash
# LLVM 23 with llvm-config, e.g. the LLVM-23.1.8-Linux-X64 release, in $LLVM
# static libzstd and zlib (libzstd-dev, zlib1g-dev) in $LIBS
LLVM_PREFIX=$LLVM LIBZSTD_PATH=$LIBS ZLIB_PATH=$LIBS \
  cargo install --locked bpf-linker --no-default-features --features llvm-23,llvm-link-static
rustup toolchain install nightly-2026-12-15 --component rust-src --profile minimal
cd crates/goat-edr-sensor/ebpf
cargo +nightly-2026-12-15 build --release
# the object: target/bpfel-unknown-none/release/goat-edr-sensor-ebpf
```

`crates/goat-edr-sensor/tests/live.sh` loads the object on the running kernel
as root and checks each record kind carries its cgroup's SPIFFE ID.
