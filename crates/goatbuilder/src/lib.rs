//! goatbuilder's library target: the text-in parts of its readers, each with
//! no dependence on the rest of the binary, so the cargo-fuzz crate beside it
//! (`fuzz/`) can link them (ADR 1314; docs/design/fuzzing-and-property-tests.md).
//! The binary uses each through the module that reads the file, which
//! re-exports it, so a caller names it as before.

pub mod ini_inventory;
pub mod intent;
pub mod pins_table;
pub mod provenance_claim;
pub mod release_pin;

/// The release signature verifier, with the Sigstore bundle and in-toto
/// statement readers under it. The binary's `update` module re-exports it from
/// here; the file stays where the update code is.
#[path = "update/signature.rs"]
pub mod signature;
