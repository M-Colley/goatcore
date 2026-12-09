//! The function each fuzz target calls, shared with the stable replay test
//! (`tests/fuzz_corpus_replay.rs`), so a corpus or regression input is replayed
//! through exactly the code the fuzzer ran it through. A refusal is the
//! expected answer to malformed input; a panic, or an accepted input that
//! breaks a rule asserted here, is the defect.

use goatbuilder::release_pin::{
    is_digest, is_release_ref, is_release_signer, pin_repository_is_signers, signer_repository, Pin,
};

/// The release pin and signer checks (`src/release_pin.rs`). The input is the
/// pin text, then 0xFF, then a signer's text; with no 0xFF the pin text is
/// also checked as a signer. Asserts what release_file.rs relies on before it
/// fetches anything:
///  - `Pin::parse` accepts only what `is_release_ref` accepts, and refuses an
///    accepted reference only for a `.` or `..` repository segment;
///  - a parsed pin has an `<owner>/<repository>` with no `.` or `..` segment
///    and no `@`, a non-empty tag with no `@`, and a digest of 64 lowercase
///    hex, and writes back as the input it came from;
///  - a signer `is_release_signer` accepts names a repository, and that
///    repository passes the signer check in any case.
pub fn release_pin(data: &[u8]) {
    let (pin_bytes, signer_bytes) = match data.iter().position(|&b| b == 0xFF) {
        Some(i) => (&data[..i], &data[i + 1..]),
        None => (data, data),
    };
    let text = String::from_utf8_lossy(pin_bytes);
    let signer = String::from_utf8_lossy(signer_bytes);
    let accepted = is_release_ref(&text);
    match Pin::parse(&text) {
        Some(pin) => {
            assert!(accepted, "Pin::parse accepted what is_release_ref refuses");
            assert!(is_digest(&text), "an accepted pin is not pinned by digest");
            let segments: Vec<&str> = pin.repo.split('/').collect();
            assert_eq!(
                segments.len(),
                2,
                "the repository is not <owner>/<repository>"
            );
            assert!(
                segments
                    .iter()
                    .all(|s| !s.is_empty() && *s != "." && *s != ".." && !s.contains('@')),
                "the repository part {:?} could step out of a mirror directory",
                pin.repo
            );
            assert!(
                !pin.tag.is_empty() && !pin.tag.contains('@'),
                "the tag {:?} is empty or holds @",
                pin.tag
            );
            assert!(
                pin.digest.len() == 64
                    && pin
                        .digest
                        .bytes()
                        .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)),
                "the digest {:?} is not 64 lowercase hex",
                pin.digest
            );
            assert_eq!(
                pin.text(),
                text,
                "a parsed pin does not write back as its input"
            );
            assert_eq!(
                Pin::parse(&pin.text()).as_ref(),
                Some(&pin),
                "a written pin does not parse back"
            );
            let _ = pin_repository_is_signers(&pin.repo, &signer);
        }
        None => {
            if accepted {
                let repo = text.split('@').next().unwrap_or_default();
                assert!(
                    repo.split('/').any(|s| s == "." || s == ".."),
                    "Pin::parse refused an accepted reference with no . or .. segment"
                );
            }
        }
    }
    let named = signer_repository(&signer);
    if is_release_signer(&signer) {
        let repo = named.expect("an accepted signer names no repository");
        assert!(
            pin_repository_is_signers(&repo, &signer),
            "a signer's own repository is refused"
        );
        assert!(
            pin_repository_is_signers(&repo.to_ascii_uppercase(), &signer),
            "the signer check depends on case"
        );
    }
}

/// A target's entry point: the bytes libFuzzer generated.
pub type Target = fn(&[u8]);

/// Every target in `fuzz_targets/`, by binary name.
pub const TARGETS: &[(&str, Target)] = &[("release_pin", release_pin)];
