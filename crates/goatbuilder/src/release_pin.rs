//! A release pin and a release signer, as text: `goatbuilder pins` checks
//! them (pins.rs, which re-exports these) and release_file.rs splits a pin
//! before it fetches anything. Fuzzed by `fuzz/` target `release_pin`.

use std::sync::LazyLock;

use regex::Regex;

// Compiled once: the fuzz target calls these on every input.
static DIGEST: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"@sha256:[0-9a-f]{64}$").unwrap());
static RELEASE_REF: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9._-]+@[A-Za-z0-9][A-Za-z0-9._+-]*(?:/[A-Za-z0-9][A-Za-z0-9._+-]*)*@sha256:[0-9a-f]{64}$").unwrap()
});
static RELEASE_SIGNER: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^https://github\.com/[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9._-]+/\.github/workflows/[A-Za-z0-9._-]+\.ya?ml$").unwrap()
});

/// An image reference pinned by digest: it ends `@sha256:<64 lowercase hex>`.
pub fn is_digest(reference: &str) -> bool {
    DIGEST.is_match(reference)
}

/// A release pin: `<owner>/<repository>@<tag>@sha256:<digest>`, the digest
/// being that of the release's checksums file, which lists every file's own.
pub fn is_release_ref(reference: &str) -> bool {
    RELEASE_REF.is_match(reference)
}

/// A release component's signer: the workflow that signs its releases, as
/// GitHub names it in a certificate's SAN, without the ref (the pin's tag).
pub fn is_release_signer(signer: &str) -> bool {
    RELEASE_SIGNER.is_match(signer)
}

/// The `<owner>/<repository>` a release signer names: the repository whose
/// workflow signs the release.
pub fn signer_repository(signer: &str) -> Option<String> {
    let rest = signer.strip_prefix("https://github.com/")?;
    let mut parts = rest.splitn(3, '/');
    let (owner, repo) = (parts.next()?, parts.next()?);
    (!owner.is_empty() && !repo.is_empty()).then(|| format!("{owner}/{repo}"))
}

/// A release pin's repository must be its signer's repository, without
/// regard to case (GitHub's names are not case-sensitive).
pub fn pin_repository_is_signers(pin_repo: &str, signer: &str) -> bool {
    signer_repository(signer).is_some_and(|r| r.eq_ignore_ascii_case(pin_repo))
}

/// A release pin, split.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Pin {
    pub repo: String,
    pub tag: String,
    /// The checksums file's SHA-256, lowercase hex.
    pub digest: String,
}

impl Pin {
    /// A pin `goatbuilder pins` accepts ([`is_release_ref`]), split.
    pub fn parse(reference: &str) -> Option<Pin> {
        if !is_release_ref(reference) {
            return None;
        }
        let (repo, rest) = reference.split_once('@')?;
        // A repository part of `.` or `..` would step out of a mirror directory.
        if repo.split('/').any(|seg| seg == "." || seg == "..") {
            return None;
        }
        let (tag, digest) = rest.rsplit_once("@sha256:")?;
        Some(Pin {
            repo: repo.into(),
            tag: tag.into(),
            digest: digest.into(),
        })
    }

    pub fn text(&self) -> String {
        format!("{}@{}@sha256:{}", self.repo, self.tag, self.digest)
    }
}
