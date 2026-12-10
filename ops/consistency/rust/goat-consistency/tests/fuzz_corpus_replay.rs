//! Replays every committed fuzz input through the function its cargo-fuzz
//! target calls, on the stable toolchain, in every pull request (ADR 1314
//! decision 3). `fuzz/corpus/<target>/` holds the seed corpus;
//! `fuzz/regressions/<target>/` holds each input that once crashed a parser,
//! committed with its fix. A panic here is a regression.

use std::{fs, path::Path};

#[path = "../fuzz/targets.rs"]
mod targets;

fn inputs(dir: &Path) -> Vec<(String, Vec<u8>)> {
    let Ok(entries) = fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut out: Vec<_> = entries
        .map(|e| e.expect("read a fuzz input directory entry").path())
        .filter(|p| p.is_file() && p.file_name().is_some_and(|n| n != ".gitkeep"))
        .map(|p| {
            let bytes = fs::read(&p).unwrap_or_else(|e| panic!("read {}: {e}", p.display()));
            (p.display().to_string(), bytes)
        })
        .collect();
    out.sort();
    out
}

#[test]
fn every_committed_fuzz_input_replays_without_a_panic() {
    let fuzz = Path::new(env!("CARGO_MANIFEST_DIR")).join("fuzz");
    for (name, run) in targets::TARGETS {
        let corpus = inputs(&fuzz.join("corpus").join(name));
        assert!(!corpus.is_empty(), "fuzz/corpus/{name}/ holds no input");
        for (path, bytes) in corpus
            .iter()
            .chain(inputs(&fuzz.join("regressions").join(name)).iter())
        {
            let r = std::panic::catch_unwind(|| run(bytes));
            assert!(r.is_ok(), "{name}: {path} panicked");
        }
    }
}

#[test]
fn every_fuzz_target_binary_is_listed_in_targets() {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("fuzz/fuzz_targets");
    let mut bins: Vec<String> = fs::read_dir(&dir)
        .expect("read fuzz/fuzz_targets")
        .map(|e| e.expect("entry").path())
        .filter_map(|p| p.file_stem().map(|s| s.to_string_lossy().into_owned()))
        .collect();
    bins.sort();
    let mut listed: Vec<String> = targets::TARGETS
        .iter()
        .map(|(n, _)| (*n).to_string())
        .collect();
    listed.sort();
    assert_eq!(
        bins, listed,
        "fuzz/fuzz_targets/ and targets::TARGETS name different targets"
    );
}
