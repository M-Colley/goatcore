//! The parts of `goat update` that read what a download surface serves, before
//! anything is verified (src/cmd/update.rs), with no dependence on the rest of
//! the binary, so the cargo-fuzz crate beside goat-cli (`fuzz/`) can link them
//! through the library target (ADR 1314; docs/design/fuzzing-and-property-tests.md):
//! the version `version.json` advertises, the digest `SHA256SUMS` lists for an
//! asset, the certificate identity a release signature must carry, and how
//! cosign's error text is classified. `src/cmd/update.rs` imports them, so
//! callers name them as before.

// The workflow that signs a goat release (goat-release.yml calls it) and the
// release tag's prefix; together with the version they are the one
// certificate identity a release signature may carry.
pub const RELEASE_WORKFLOW: &str = ".github/workflows/_release-binary.yml";
pub const TAG_PREFIX: &str = "goat-cli-v";

/// The version `version.json` advertises: its `version` field, trimmed, when
/// it is a non-empty string.
pub fn advertised_version(vjson: &serde_json::Value) -> Option<&str> {
    vjson
        .get("version")
        .and_then(|s| s.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())
}

/// The digest SHA256SUMS lists for `asset`, lowercased.
pub fn listed_digest(sums: &str, asset: &str) -> Option<String> {
    sums.lines().find_map(|l| {
        let mut f = l.split_whitespace();
        let (d, n) = (f.next()?, f.next()?);
        (n.trim_start_matches('*') == asset).then(|| d.to_lowercase())
    })
}

/// cosign does not know the Sigstore bundle format or the pinned-root flag:
/// an old cosign (`unknown flag`), or cosign's own refusal to combine a
/// trusted root with a legacy bundle. Both are about cosign, not the release.
pub fn cosign_lacks_bundle_format(stderr: &str) -> bool {
    let low = stderr.to_ascii_lowercase();
    if CERT_TEXT.iter().any(|m| low.contains(m)) {
        return false;
    }
    low.lines().any(|l| {
        let l = strip_cosign_prefix(l.trim());
        l.starts_with("unknown flag: --new-bundle-format")
            || l.starts_with("unknown flag: --trusted-root")
            || l.starts_with("--trusted-root only supported with --new-bundle-format")
    })
}

/// The text of one cosign stderr line after its "Error: " or
/// "…error during command execution: " lead-in.
fn strip_cosign_prefix(l: &str) -> &str {
    let l = l
        .rsplit_once("error during command execution: ")
        .map_or(l, |(_, r)| r);
    l.strip_prefix("error: ").unwrap_or(l)
}

/// The one certificate identity a goat release signature may carry: the
/// release workflow, run for the release tag of `version`. A run from a branch
/// (`@refs/heads/…`), a pull request (`@refs/pull/…`), another workflow, or
/// another version's tag is a different identity and does not verify.
pub fn release_identity(signer: &str, version: &str) -> String {
    format!("https://github.com/{signer}/{RELEASE_WORKFLOW}@refs/tags/{TAG_PREFIX}{version}")
}

/// MAJOR.MINOR.PATCH, digits only (a release tag's semver), or None.
pub fn strict_semver(v: &str) -> Option<(u64, u64, u64)> {
    let mut it = v.split('.');
    let mut n = || -> Option<u64> {
        let p = it.next()?;
        (!p.is_empty() && p.len() <= 9 && p.bytes().all(|b| b.is_ascii_digit()))
            .then(|| p.parse().ok())?
    };
    let t = (n()?, n()?, n()?);
    it.next().is_none().then_some(t)
}

/// With a pinned root, cosign's failure was that root (not the signature):
/// the same veto on certificate text as [`trust_root_unavailable`], then any
/// line about the trusted root.
pub fn pinned_root_refused(stderr: &str) -> bool {
    let low = stderr.to_ascii_lowercase();
    if CERT_TEXT.iter().any(|m| low.contains(m)) {
        return false;
    }
    trust_root_unavailable(stderr)
        || ["trusted root", "trusted-root", "trustedroot"]
            .iter()
            .any(|m| low.contains(m))
}

/// Words that appear in cosign's errors that can quote certificate content.
const CERT_TEXT: &[&str] = &["identit", "subject", "certificate", "signature", "issuer"];

/// Where cosign reports a failure to load the Sigstore trust root: the start
/// of its own error text (after "Error: " or "…error during command
/// execution: "). These come from cosign's TUF client, before any
/// certificate is read.
const TRUST_ROOT_PREFIXES: &[&str] = &[
    "getting trusted root",
    "fetching trusted root",
    "loading trusted root",
    "unable to fetch trusted root",
    "initializing tuf",
    "error initializing tuf",
    "updating local metadata and targets",
    "error updating to tuf remote mirror",
];

/// cosign's failure was loading the Sigstore trust root (TUF), not the
/// signature itself. Decided only on cosign's own TUF error lines, never on
/// text that can carry certificate content: a certificate subject is chosen by
/// whoever got it issued (a repository named `evil/tuf`), so any mention of an
/// identity, certificate or signature means "the signature was refused".
pub fn trust_root_unavailable(stderr: &str) -> bool {
    let low = stderr.to_ascii_lowercase();
    if CERT_TEXT.iter().any(|m| low.contains(m)) {
        return false;
    }
    low.lines().any(|l| {
        let l = strip_cosign_prefix(l.trim());
        TRUST_ROOT_PREFIXES.iter().any(|p| l.starts_with(p)) || tuf_download_failed(l)
    })
}

/// cosign v3's TUF client: "failed to download 13.root.json" (and the same for
/// the other TUF metadata files), at the start of an error line.
fn tuf_download_failed(l: &str) -> bool {
    let Some(rest) = l.strip_prefix("failed to download ") else {
        return false;
    };
    let file = rest.split([' ', ',']).next().unwrap_or("");
    let file = file
        .trim_end_matches(':')
        .trim_matches(|c| c == '"' || c == '\'');
    let name = file.rsplit('/').next().unwrap_or(file);
    let name = name
        .trim_start_matches(|c: char| c.is_ascii_digit())
        .trim_start_matches('.');
    matches!(
        name,
        "root.json" | "timestamp.json" | "snapshot.json" | "targets.json" | "trusted_root.json"
    )
}

/// `<owner>/<repo>` in GitHub's own character set: nothing a regex or a
/// shell would read as more than a name.
pub fn valid_repo(s: &str) -> bool {
    let ok = |p: &str| {
        !p.is_empty()
            && p.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b))
    };
    matches!(s.split_once('/'), Some((o, r)) if ok(o) && ok(r) && !r.contains('/'))
}
