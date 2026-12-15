//! goat-edr-sensor: the user-space half of the SPIFFE-tagging component
//! (docs/design/endpoint-detection.md, The SPIFFE-tagging component).
//!
//! It keeps `SPIFFE_BY_CGROUP` in step with the cgroup v2 tree, resolves the
//! kernel offsets the kernel half reads, loads and attaches the kernel half,
//! and writes each ring buffer record as one JSON line for `goat-edr`'s
//! goat-sensor adapter. The kernel half is `ebpf/`, built apart on nightly
//! Rust (ebpf/README.md).

pub mod btf;
pub mod cgroups;
pub mod config;
pub mod metrics;
pub mod offsets;
pub mod record;
pub mod spiffe;
pub mod watched;
