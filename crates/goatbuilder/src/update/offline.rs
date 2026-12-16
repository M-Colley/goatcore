//! `update verify-release <DIR> --version <v> --bundle <BUNDLE>`: a goat or
//! goatbuilder release checked from its offline verification bundle, with no
//! network (ADR 1317, docs/design/goatbuilder-distribution.md §"The offline
//! verification bundle").
//!
//! The root of trust is this binary: the embedded Sigstore trusted root (plus
//! `--trusted-root` or GOATBUILDER_UPDATE_TRUSTED_ROOT) and the declared
//! release signers (RELEASE_SIGNERS, ADR 1252), with `--signer` an addition.
//! Nothing the bundle carries is trusted: a member its layout version does not
//! name is refused. Four checks, each refusing on any failure:
//!
//! - signature: `SHA256SUMS` verifies from both `SHA256SUMS.cosign-bundle` and
//!   `SHA256SUMS.sigstore.json` for a declared signer's release workflow at the
//!   release's tag; each asset in `<DIR>` verifies from its `<asset>.sigstore.json`
//!   for the same signer.
//! - digests: every file in `<DIR>` is listed in `SHA256SUMS` at its digest, is
//!   an `<asset>.sha256` naming that digest, or is byte-identical to the
//!   bundle's member of its name; the bundle itself is skipped. A listed asset
//!   `<DIR>` lacks is reported, not refused.
//! - provenance and SBOM: each asset in `<DIR>` has an SLSA provenance v1
//!   attestation (`<component>.intoto.jsonl`) and, the docs archive excepted, an
//!   SBOM attestation (`<component>.spdx.intoto.jsonl`), each verified by
//!   [`signature::verify_attestation`] for the same signer at the tag.
//! - commit: `git/commit` hashes to the source repository digest the signing
//!   certificates carry (1.3.6.1.4.1.57264.1.13), every provenance names that
//!   commit, and `git/tag` names it and the release's tag.
//!
//! The tag's and commit's own signatures are carried for an operator to check
//! with keys they hold; their keys are outside this root, so they are not
//! checked here.

use std::collections::BTreeMap;
use std::path::Path;

use anyhow::Result;

use super::signature::attestation::Kind;
use super::signature::{self, Attested, Format, Refusal, TrustRoot};
use super::{
    first_verified, listed, ok, signers_for, Release, Signer, RELEASES, SIGNATURE_REFUSED,
};
use crate::{Check, Report, EXIT_REFUSED};

/// The bundle cannot be read, or holds what its layout version does not name.
pub const BUNDLE_REFUSED: &str = "GB-647";
/// The source commit does not match what the signatures name.
pub const COMMIT_REFUSED: &str = "GB-648";
/// An asset's own signature, provenance or SBOM attestation is missing or
/// does not verify.
pub const ATTESTATION_REFUSED: &str = "GB-649";
/// A file in `<DIR>` that is not what `SHA256SUMS` or the bundle says.
const FILE_REFUSED: &str = "GB-074";

/// The layout versions this binary reads (ADR 1317 decision 6). A new member
/// or a changed one is a new version, read here one release before any
/// release publishes it.
const LAYOUTS: &[&str] = &["1"];
/// The largest bundle read. A release's bundle holds signatures, attestations
/// and SBOMs, never binaries.
const BUNDLE_MAX: u64 = 256 << 20;

/// What to verify.
pub struct Bundled<'a> {
    pub dir: &'a Path,
    pub bundle: &'a Path,
    /// The release's version; its tag is `<prefix><version>`.
    pub version: &'a str,
    /// A signer trusted beside the declared ones (`--signer`).
    pub signer: Option<&'a str>,
    pub trusted_root: Option<&'a Path>,
}

fn coded(code: &str, check: &str, why: String) -> anyhow::Error {
    goat_errors::coded(code, format!("refused: {why} (check: {check})")).into()
}

pub fn verify(o: &Bundled) -> Result<Report> {
    let root = TrustRoot::resolve_with(o.trusted_root).map_err(|e| {
        coded(
            SIGNATURE_REFUSED,
            "trusted-root",
            format!("cannot read the trusted root: {e}"),
        )
    })?;
    verify_with(o, &root)
}

fn verify_with(o: &Bundled, root: &TrustRoot) -> Result<Report> {
    let shown = o.bundle.display();
    let size = std::fs::metadata(o.bundle)
        .map_err(|e| {
            coded(
                BUNDLE_REFUSED,
                "bundle",
                format!("{shown} cannot be read ({e})"),
            )
        })?
        .len();
    if size > BUNDLE_MAX {
        return Err(coded(
            BUNDLE_REFUSED,
            "bundle",
            format!("{shown} is {size} bytes, more than the {BUNDLE_MAX} a bundle may be"),
        ));
    }
    let bytes = std::fs::read(o.bundle).map_err(|e| {
        coded(
            BUNDLE_REFUSED,
            "bundle",
            format!("{shown} cannot be read ({e})"),
        )
    })?;
    let members = read_tar(&bytes).map_err(|why| {
        coded(
            BUNDLE_REFUSED,
            "bundle",
            format!("{shown} is not a bundle this reads: {why}"),
        )
    })?;
    let text = |name: &str| -> Result<&[u8]> {
        members
            .get(name)
            .map(Vec::as_slice)
            .ok_or_else(|| coded(BUNDLE_REFUSED, "bundle", format!("{shown} has no {name}")))
    };

    let layout = String::from_utf8_lossy(text("layout")?).trim().to_string();
    if !LAYOUTS.contains(&layout.as_str()) {
        return Err(coded(
            BUNDLE_REFUSED,
            "layout",
            format!("{shown} is layout version {}, and this goatbuilder reads {}: a later goatbuilder reads it", said(&layout), LAYOUTS.join(", ")),
        ));
    }

    let tag_obj = GitTag::parse(text("git/tag")?).map_err(|why| {
        coded(
            COMMIT_REFUSED,
            "commit",
            format!("git/tag is not a git tag object: {why}"),
        )
    })?;
    let release = RELEASES
        .iter()
        .find(|r| tag_obj.tag == format!("{}{}", r.tag_prefix, o.version))
        .ok_or_else(|| {
            let want = RELEASES
                .iter()
                .map(|r| format!("{}{}", r.tag_prefix, o.version))
                .collect::<Vec<_>>()
                .join(" or ");
            coded(
                COMMIT_REFUSED,
                "commit",
                format!("git/tag names the tag {}, not {want}", said(&tag_obj.tag)),
            )
        })?;
    let tag = tag_obj.tag.clone();

    let sums = text("SHA256SUMS")?.to_vec();
    let sums_text = String::from_utf8_lossy(&sums).to_string();
    let assets: Vec<String> = sums_text
        .lines()
        .filter_map(|l| l.split_whitespace().nth(1))
        .map(|n| n.trim_start_matches('*').to_string())
        .collect();
    let provenance_name = format!("{}.intoto.jsonl", release.component);
    let sbom_name = format!("{}.spdx.intoto.jsonl", release.component);
    for name in members.keys() {
        let named = [
            "layout",
            "SHA256SUMS",
            "SHA256SUMS.cosign-bundle",
            "SHA256SUMS.sigstore.json",
            "git/tag",
            "git/commit",
        ]
        .contains(&name.as_str())
            || *name == provenance_name
            || *name == sbom_name
            || name
                .strip_suffix(".sigstore.json")
                .is_some_and(|a| assets.iter().any(|x| x == a));
        if !named {
            return Err(coded(
                BUNDLE_REFUSED,
                "layout",
                format!(
                    "{shown} holds {}, which layout version {layout} does not name",
                    said(name)
                ),
            ));
        }
    }

    // Signature: SHA256SUMS from both its signature files, for one signer.
    let signers = signers_for(release, o.signer);
    let mut rows: Vec<Check> = vec![ok(
        "layout",
        format!(
            "layout version {layout}, {} members, each named by it",
            members.len()
        ),
    )];
    let mut digests = Vec::new();
    let mut signer: Option<Signer> = None;
    for (file, format) in [
        ("SHA256SUMS.cosign-bundle", Format::Cosign),
        ("SHA256SUMS.sigstore.json", Format::Sigstore),
    ] {
        let bundle = String::from_utf8_lossy(text(file)?).to_string();
        let candidates: Vec<Signer> = signer
            .clone()
            .map(|s| vec![s])
            .unwrap_or_else(|| signers.clone());
        let got = first_verified(&candidates, |s| {
            let expect = signature::Expect {
                signer: &s.repo,
                version: o.version,
                workflow: &s.workflow,
                signing_workflow: &s.signing_workflow,
                workflow_name: &s.workflow_name,
            };
            signature::verify_tagged(&sums, &bundle, format, &expect, release.tag_prefix, root)
                .map(|t| (s.clone(), t))
                .map_err(|r| r.to_string())
        });
        let (s, t) = got.map_err(|refused| {
            let reasons = refused.iter().map(|(repo, why)| format!("{repo}: {why}")).collect::<Vec<_>>().join("; ");
            coded(SIGNATURE_REFUSED, "signature", format!("SHA256SUMS does not verify for the {} release workflow of a trusted signer at {tag}, from {file}: {reasons}", release.release_workflow))
        })?;
        rows.push(ok(
            &format!("signature {file}"),
            format!(
                "SHA256SUMS signed by {} (Rekor entry {})",
                t.verified.identity, t.verified.log_index
            ),
        ));
        digests.push((file, t.source_digest));
        signer = Some(s);
    }
    let signer = signer.expect("both signature files verified");

    // Commit: the certificates' source digest is the commit object's id, and
    // the tag names it.
    let commit = match &digests[..] {
        [(_, Some(a)), (_, Some(b))] if a == b => a.clone(),
        [(fa, a), (fb, b)] => {
            return Err(coded(
                COMMIT_REFUSED,
                "commit",
                format!("the certificates name the source commits {} ({fa}) and {} ({fb}); the commit check needs both, the same", a.as_deref().unwrap_or("none"), b.as_deref().unwrap_or("none")),
            ))
        }
        _ => unreachable!("two signature files"),
    };
    let commit_object = text("git/commit")?.to_vec();

    // Digests: every file in <DIR>.
    let mut names: Vec<String> = std::fs::read_dir(o.dir)
        .map_err(|e| {
            coded(
                FILE_REFUSED,
                "listed",
                format!("{} cannot be listed: {e}", o.dir.display()),
            )
        })?
        .filter_map(|e| e.ok())
        .filter(|e| !same_file(&e.path(), o.bundle))
        .map(|e| e.file_name().to_string_lossy().to_string())
        .collect();
    names.sort();
    let mut file_rows = Vec::new();
    let mut present: BTreeMap<String, Vec<u8>> = BTreeMap::new();
    for name in &names {
        let path = o.dir.join(name);
        if !std::fs::symlink_metadata(&path)
            .map(|m| m.is_file())
            .unwrap_or(false)
        {
            return Err(coded(
                FILE_REFUSED,
                "listed",
                format!("{} in the release is not a plain file", said(name)),
            ));
        }
        let bytes = std::fs::read(&path).map_err(|e| {
            coded(
                FILE_REFUSED,
                "listed",
                format!("{} cannot be read ({e})", said(name)),
            )
        })?;
        let detail = if let Some(copy) = members.get(name.as_str()) {
            if *copy != bytes {
                return Err(coded(
                    FILE_REFUSED,
                    "listed",
                    format!("{} differs from the bundle's {name}", said(name)),
                ));
            }
            "byte-identical to the bundle's copy".to_string()
        } else if let Some(want) = listed(&sums_text, name) {
            let got = goat_selfupdate::sha256_hex(&bytes);
            if got != want {
                return Err(coded(
                    FILE_REFUSED,
                    "listed",
                    format!("{name} is sha256 {got}, and SHA256SUMS lists {want}"),
                ));
            }
            present.insert(name.clone(), bytes);
            format!("sha256 {want}, as SHA256SUMS lists it")
        } else if let Some(want) = name
            .strip_suffix(".sha256")
            .and_then(|a| listed(&sums_text, a))
        {
            let says = goat_selfupdate::parse_checksum(&String::from_utf8_lossy(&bytes));
            if says.as_deref() != Some(want.as_str()) {
                return Err(coded(
                    FILE_REFUSED,
                    "listed",
                    format!(
                        "{name} names {}, and SHA256SUMS lists {want} for {}",
                        says.unwrap_or_else(|| "no digest".into()),
                        name.trim_end_matches(".sha256")
                    ),
                ));
            }
            format!("names {want}, as SHA256SUMS lists it")
        } else {
            return Err(coded(
                FILE_REFUSED,
                "listed",
                format!(
                    "SHA256SUMS does not list {}, and the bundle does not carry it",
                    said(name)
                ),
            ));
        };
        file_rows.push(ok(name, detail));
    }

    // Each asset: its own signature, provenance and SBOM, or a report row
    // saying it was not in <DIR>.
    let mut asset_rows = Vec::new();
    for asset in &assets {
        match present.get(asset) {
            Some(bytes) => asset_rows.extend(asset_checks(
                asset, bytes, &members, release, &signer, o.version, &tag, &commit, root,
            )?),
            None => {
                let mut skipped = vec!["signature", "provenance"];
                if !is_docs(asset, release) {
                    skipped.push("sbom");
                }
                for check in skipped {
                    asset_rows.push(ok(
                        &format!("{check} {asset}"),
                        format!("not checked: {asset} is not in {}", o.dir.display()),
                    ));
                }
            }
        }
    }

    check_commit(&commit, &commit_object, &tag_obj)?;
    check_holds_an_asset(&present, o.dir)?;
    rows.push(ok(
        "commit",
        format!("{commit}, the commit the signing certificates name; git/tag {tag} points at it"),
    ));
    rows.extend(file_rows);
    rows.extend(asset_rows);
    Ok(Report::new("update-verify-release", rows, EXIT_REFUSED))
}

/// The commit check's last part, made after every other check: `git/tag`
/// points at the commit the certificates name, and `git/commit` is that
/// commit's object.
fn check_commit(commit: &str, object: &[u8], tag: &GitTag) -> Result<()> {
    if tag.object != commit || tag.kind != "commit" {
        return Err(coded(
            COMMIT_REFUSED,
            "commit",
            format!(
                "git/tag points at the {} {}, not the commit {commit}",
                said(&tag.kind),
                said(&tag.object)
            ),
        ));
    }
    let id = git_id("commit", object, commit.len()).ok_or_else(|| coded(COMMIT_REFUSED, "commit", format!("the certificates name the source commit {}, which is not a SHA-1 or SHA-256 object id", said(commit))))?;
    if id != commit {
        return Err(coded(COMMIT_REFUSED, "commit", format!("git/commit is the object {id}, and the signing certificates name the source commit {commit}")));
    }
    Ok(())
}

/// `<DIR>` holds at least one file `SHA256SUMS` lists. A `<DIR>` of only
/// `.sha256` files, or of nothing but the bundle, would pass with every asset
/// row "not checked": nothing the operator holds would have been verified.
fn check_holds_an_asset(present: &BTreeMap<String, Vec<u8>>, dir: &Path) -> Result<()> {
    if present.is_empty() {
        return Err(coded(
            FILE_REFUSED,
            "listed",
            format!(
                "{} holds none of the files SHA256SUMS lists, so no release file in it was checked",
                dir.display()
            ),
        ));
    }
    Ok(())
}

/// The docs archive carries a signature and provenance, and no SBOM.
fn is_docs(asset: &str, release: &Release) -> bool {
    asset == format!("{}-docs.tar.gz", release.component)
}

/// One asset's signature, provenance and (not for the docs archive) SBOM rows.
#[allow(clippy::too_many_arguments)]
fn asset_checks(
    asset: &str,
    bytes: &[u8],
    members: &BTreeMap<String, Vec<u8>>,
    release: &Release,
    signer: &Signer,
    version: &str,
    tag: &str,
    commit: &str,
    root: &TrustRoot,
) -> Result<Vec<Check>> {
    let refused = |check: &str, why: String| coded(ATTESTATION_REFUSED, check, why);
    let mut rows = Vec::new();
    let sig_name = format!("{asset}.sigstore.json");
    let sig = members.get(&sig_name).ok_or_else(|| {
        refused(
            "signature",
            format!("the bundle has no {sig_name}, {asset}'s own signature"),
        )
    })?;
    let expect = signature::Expect {
        signer: &signer.repo,
        version,
        workflow: &signer.workflow,
        signing_workflow: &signer.signing_workflow,
        workflow_name: &signer.workflow_name,
    };
    let t = signature::verify_tagged(
        bytes,
        &String::from_utf8_lossy(sig),
        Format::Sigstore,
        &expect,
        release.tag_prefix,
        root,
    )
    .map_err(|r| {
        refused(
            "signature",
            format!(
                "{asset} does not verify from {sig_name} for {} at {tag}: {r}",
                signer.repo
            ),
        )
    })?;
    if t.source_digest.as_deref() != Some(commit) {
        return Err(coded(
            COMMIT_REFUSED,
            "commit",
            format!(
                "{sig_name}'s certificate names the source commit {}, not {commit}",
                t.source_digest.as_deref().unwrap_or("none")
            ),
        ));
    }
    rows.push(ok(
        &format!("signature {asset}"),
        format!(
            "signed by {} (Rekor entry {})",
            t.verified.identity, t.verified.log_index
        ),
    ));

    let sha = goat_selfupdate::sha256_hex(bytes);
    rows.extend(attestation_checks(
        asset,
        &sha,
        "the bundle",
        |f| members.get(f).map(Vec::as_slice),
        release,
        signer,
        tag,
        commit,
        root,
    )?);
    Ok(rows)
}

/// `asset`'s provenance and (not for the docs archive) SBOM rows, at the
/// digest `sha`: each from the release's `<component>.intoto.jsonl` and
/// `<component>.spdx.intoto.jsonl`, which `file` reads from `from` (the
/// bundle, the surface, `<DIR>`), verified for `signer`'s release workflow at
/// `tag`, the provenance naming `commit` alone (ADR 1317 decision 3, ADR 1318
/// decision 6). The offline bundle, `update` and online `verify-release`
/// share it.
#[allow(clippy::too_many_arguments)]
pub(crate) fn attestation_checks<'a>(
    asset: &str,
    sha: &str,
    from: &str,
    file: impl Fn(&str) -> Option<&'a [u8]>,
    release: &Release,
    signer: &Signer,
    tag: &str,
    commit: &str,
    root: &TrustRoot,
) -> Result<Vec<Check>> {
    let mut rows = Vec::new();
    let signer_url = format!(
        "https://github.com/{}/.github/workflows/{}",
        signer.repo, signer.signing_workflow
    );
    // Held to the same signer, release workflow and tag as the asset's signature (ADR 1317 decision 3).
    let component = signature::Component {
        repo: &signer.repo,
        tag,
        signer: &signer_url,
    };
    let release_workflow = signature::ReleaseWorkflow {
        file: &signer.workflow,
        name: &signer.workflow_name,
    };
    let mut wanted = vec![(
        "provenance",
        Kind::Provenance,
        format!("{}.intoto.jsonl", release.component),
    )];
    if !is_docs(asset, release) {
        wanted.push((
            "sbom",
            Kind::Sbom,
            format!("{}.spdx.intoto.jsonl", release.component),
        ));
    }
    for (check, kind, name) in wanted {
        let lines = file(&name).ok_or_else(|| {
            coded(
                ATTESTATION_REFUSED,
                check,
                format!("{from} has no {name}, which holds {asset}'s {check} attestation"),
            )
        })?;
        let whose = format!("for {asset} (sha256 {sha}) by {} at {tag}", signer.repo);
        let a = attestation(check, &name, lines, asset, &whose, commit, |line| {
            signature::verify_attestation_for_release(
                kind,
                asset,
                sha,
                line,
                &component,
                release_workflow,
                root,
            )
        })?;
        rows.push(ok(
            &format!("{check} {asset}"),
            format!("{name}: Rekor entry {}", a.verified.log_index),
        ));
    }
    Ok(rows)
}

/// One attestation row: the first line of `file` that `verify` accepts, held
/// to the row's own predicate and, for provenance, to the certificates'
/// commit. `whose` names the asset, signer and tag, for the refusal.
fn attestation(
    check: &str,
    file: &str,
    lines: &[u8],
    asset: &str,
    whose: &str,
    commit: &str,
    verify: impl Fn(&str) -> Result<Attested, Refusal>,
) -> Result<Attested> {
    let mut why = Vec::new();
    for (n, line) in String::from_utf8_lossy(lines)
        .lines()
        .enumerate()
        .filter(|(_, l)| !l.trim().is_empty())
    {
        match verify(line) {
            Ok(a) => {
                check_predicate(check, file, asset, &a.statement)?;
                if check == "provenance" {
                    check_provenance_commit(file, asset, &a.statement, commit)?;
                }
                return Ok(a);
            }
            Err(r) => why.push(format!("line {}: {r}", n + 1)),
        }
    }
    Err(coded(
        ATTESTATION_REFUSED,
        check,
        format!(
            "no attestation in {file} verifies {whose}: {}",
            why.join("; ")
        ),
    ))
}

/// The predicate an SBOM attestation carries (ADR 1318). The SBOM row
/// refuses any other, so a provenance line in the SBOM file is not an SBOM.
const SBOM_PREDICATE: &str = "https://spdx.dev/Document/v2.3";

/// A verified attestation holds the predicate its row reads: SLSA provenance
/// v1 for provenance, the SPDX document for the SBOM.
fn check_predicate(check: &str, file: &str, asset: &str, statement: &[u8]) -> Result<()> {
    let want = if check == "sbom" {
        SBOM_PREDICATE
    } else {
        signature::attestation::PREDICATE_TYPE
    };
    let v: serde_json::Value = serde_json::from_slice(statement).unwrap_or_default();
    let got = v
        .get("predicateType")
        .and_then(|t| t.as_str())
        .unwrap_or("none");
    if got != want {
        return Err(coded(ATTESTATION_REFUSED, check, format!("{file}'s attestation of {asset} has the predicate {}, and the {check} row reads only {want}", said(got))));
    }
    Ok(())
}

/// Every commit a provenance names is the commit the certificates name, and it
/// names at least one.
fn check_provenance_commit(file: &str, asset: &str, statement: &[u8], commit: &str) -> Result<()> {
    let named = provenance_commits(statement);
    if named.is_empty() || named.iter().any(|c| c != commit) {
        return Err(coded(
            COMMIT_REFUSED,
            "commit",
            format!(
                "{file}'s provenance of {asset} names the source commits [{}], not {commit} alone",
                named.join(", ")
            ),
        ));
    }
    Ok(())
}

/// The git commits an SLSA provenance's resolved dependencies name.
fn provenance_commits(statement: &[u8]) -> Vec<String> {
    let v: serde_json::Value = serde_json::from_slice(statement).unwrap_or_default();
    v.pointer("/predicate/buildDefinition/resolvedDependencies")
        .and_then(|d| d.as_array())
        .map(|deps| {
            deps.iter()
                .filter_map(|d| d.pointer("/digest/gitCommit"))
                .filter_map(|c| c.as_str())
                .map(str::to_ascii_lowercase)
                .collect()
        })
        .unwrap_or_default()
}

/// `a` and `b` are one file (the bundle may sit in `<DIR>`).
fn same_file(a: &Path, b: &Path) -> bool {
    match (std::fs::canonicalize(a), std::fs::canonicalize(b)) {
        (Ok(a), Ok(b)) => a == b,
        _ => false,
    }
}

/// A claim from the bundle in a refusal: plain, or escaped and cut short.
fn said(s: &str) -> String {
    if s.len() <= 120 && s.chars().all(|c| c.is_ascii_graphic()) {
        s.to_string()
    } else {
        format!(
            "\"{}\"",
            s.chars().take(120).collect::<String>().escape_default()
        )
    }
}

/// A git object's id in the object format of an id `hex_len` long: the
/// SHA-1 (40 hex) or SHA-256 (64 hex) of `<kind> <len>\0<body>`. None for
/// any other length.
fn git_id(kind: &str, body: &[u8], hex_len: usize) -> Option<String> {
    let mut framed = format!("{kind} {}\0", body.len()).into_bytes();
    framed.extend_from_slice(body);
    match hex_len {
        40 => Some(
            ring::digest::digest(&ring::digest::SHA1_FOR_LEGACY_USE_ONLY, &framed)
                .as_ref()
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect(),
        ),
        64 => Some(goat_selfupdate::sha256_hex(&framed)),
        _ => None,
    }
}

/// The header of a git tag object (`git cat-file tag <tag>`).
#[derive(Debug)]
struct GitTag {
    object: String,
    kind: String,
    tag: String,
}

impl GitTag {
    fn parse(body: &[u8]) -> Result<Self, String> {
        let text = std::str::from_utf8(body).map_err(|_| "it is not UTF-8 text".to_string())?;
        let mut fields: BTreeMap<&str, &str> = BTreeMap::new();
        for line in text.lines() {
            if line.is_empty() {
                break;
            }
            let (k, v) = line
                .split_once(' ')
                .ok_or_else(|| format!("the header line {} has no value", said(line)))?;
            if fields.insert(k, v).is_some() {
                return Err(format!("its header names {} twice", said(k)));
            }
        }
        let get = |k: &str| {
            fields
                .get(k)
                .map(|v| v.to_string())
                .ok_or_else(|| format!("its header has no {k}"))
        };
        Ok(GitTag {
            object: get("object")?.to_ascii_lowercase(),
            kind: get("type")?,
            tag: get("tag")?,
        })
    }
}

/// An uncompressed POSIX (ustar) tar's regular files, by name. A leading
/// `./` is dropped; directory entries are allowed and carry nothing. Any
/// other entry (a link, a device, a pax or GNU long-name header), a name
/// with `..` or a leading `/`, a repeated name or a bad header checksum is
/// refused.
fn read_tar(bytes: &[u8]) -> Result<BTreeMap<String, Vec<u8>>, String> {
    let mut out = BTreeMap::new();
    let mut off = 0usize;
    loop {
        let h = bytes.get(off..off + 512).ok_or("it ends inside a header")?;
        if h.iter().all(|&b| b == 0) {
            return Ok(out);
        }
        let want = octal(&h[148..156]).ok_or("a header's checksum field is not octal")?;
        let sum: u64 = h
            .iter()
            .enumerate()
            .map(|(i, &b)| {
                if (148..156).contains(&i) {
                    32
                } else {
                    u64::from(b)
                }
            })
            .sum();
        if sum != want {
            return Err(format!("the header at byte {off} fails its checksum"));
        }
        let cstr = |f: &[u8]| -> Result<String, String> {
            let end = f.iter().position(|&b| b == 0).unwrap_or(f.len());
            String::from_utf8(f[..end].to_vec())
                .map_err(|_| format!("the name at byte {off} is not UTF-8"))
        };
        let base = cstr(&h[0..100])?;
        let prefix = if &h[257..262] == b"ustar" {
            cstr(&h[345..500])?
        } else {
            String::new()
        };
        let full = if prefix.is_empty() {
            base
        } else {
            format!("{prefix}/{base}")
        };
        let name = full.trim_start_matches("./").to_string();
        let size = usize::try_from(
            octal(&h[124..136]).ok_or_else(|| format!("{}'s size is not octal", said(&name)))?,
        )
        .map_err(|_| "a size too large".to_string())?;
        off += 512;
        let end = off
            .checked_add(size)
            .filter(|&e| e <= bytes.len())
            .ok_or_else(|| format!("{} runs past the end", said(&name)))?;
        match h[156] {
            b'0' | 0 => {
                if name.is_empty()
                    || name.starts_with('/')
                    || name
                        .split('/')
                        .any(|p| p == ".." || p == "." || p.is_empty())
                {
                    return Err(format!(
                        "the member name {} is not a plain relative path",
                        said(&name)
                    ));
                }
                if out.insert(name.clone(), bytes[off..end].to_vec()).is_some() {
                    return Err(format!("it holds {} twice", said(&name)));
                }
            }
            b'5' if size == 0 => {}
            t => {
                return Err(format!(
                    "{} is a tar entry of type {}, not a plain file",
                    said(&name),
                    said(&(t as char).to_string())
                ))
            }
        }
        off = end.div_ceil(512) * 512;
    }
}

fn octal(f: &[u8]) -> Option<u64> {
    let s = std::str::from_utf8(f)
        .ok()?
        .trim_matches(|c: char| c == '\0' || c == ' ');
    if s.is_empty() {
        return Some(0);
    }
    u64::from_str_radix(s, 8).ok()
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    const FIX: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/offline");

    /// An uncompressed ustar of `members`, in order.
    fn tar(members: &[(&str, &[u8])]) -> Vec<u8> {
        let mut out = Vec::new();
        for (name, body) in members {
            out.extend(header(name, body.len(), b'0'));
            out.extend_from_slice(body);
            out.resize(out.len().div_ceil(512) * 512, 0);
        }
        out.resize(out.len() + 1024, 0);
        out
    }

    fn header(name: &str, size: usize, kind: u8) -> Vec<u8> {
        let mut h = vec![0u8; 512];
        h[..name.len()].copy_from_slice(name.as_bytes());
        h[100..107].copy_from_slice(b"0000644");
        h[124..135].copy_from_slice(format!("{size:011o}").as_bytes());
        h[156] = kind;
        h[257..263].copy_from_slice(b"ustar\0");
        h[263..265].copy_from_slice(b"00");
        h[148..156].copy_from_slice(b"        ");
        let sum: u32 = h.iter().map(|&b| u32::from(b)).sum();
        h[148..155].copy_from_slice(format!("{sum:06o}\0").as_bytes());
        h
    }

    fn fixture(release: &str, file: &str) -> Vec<u8> {
        std::fs::read(format!("{FIX}/{release}/{file}")).unwrap()
    }

    const MEMBERS: [&str; 3] = [
        "SHA256SUMS",
        "SHA256SUMS.cosign-bundle",
        "SHA256SUMS.sigstore.json",
    ];

    /// Each fixture release's tag, and the commit its signing certificates
    /// name (1.3.6.1.4.1.57264.1.13), as published.
    fn published(release: &str) -> (&'static str, &'static str) {
        match release {
            "goatbuilder-v0.18.9" => (
                "goatbuilder/v0.18.9",
                "64bc7ed2f2f9b76a062669d0f7dc0ec36c5f2fe8",
            ),
            "goat-cli-v0.5.21" => (
                "goat-cli-v0.5.21",
                "67664d0e0a53f1a01cdbc6895335ae19c7818c17",
            ),
            _ => unreachable!(),
        }
    }

    /// A stand-in commit object: the published ones name people, so the
    /// fixtures carry none, and a stand-in hashes to its own id.
    const COMMIT: &[u8] = b"tree 4b825dc642cb6eb9a060e54bf8d69288fbee4904\nauthor Example Releaser <releaser@example.org> 0 +0000\ncommitter Example Releaser <releaser@example.org> 0 +0000\n\nrelease\n";

    fn tag_object(object: &str, tag: &str) -> Vec<u8> {
        format!("object {object}\ntype commit\ntag {tag}\ntagger Example Releaser <releaser@example.org> 0 +0000\n\n{tag}\n").into_bytes()
    }

    /// The bundle of a published release, built from its real checksums and
    /// signatures, a tag object naming the published commit and a stand-in
    /// commit object: layout 1, with no per-asset member (the releases cut so
    /// far publish none).
    pub(crate) fn bundle_of(release: &str, change: Option<(&str, Vec<u8>)>) -> Vec<u8> {
        let (tag, commit) = published(release);
        let mut m: Vec<(String, Vec<u8>)> = vec![("layout".into(), b"1\n".to_vec())];
        m.extend(MEMBERS.iter().map(|f| (f.to_string(), fixture(release, f))));
        m.push(("git/tag".into(), tag_object(commit, tag)));
        m.push(("git/commit".into(), COMMIT.to_vec()));
        if let Some((name, body)) = change {
            match m.iter_mut().find(|(n, _)| *n == name) {
                Some(e) => e.1 = body,
                None => m.push((name.into(), body)),
            }
        }
        tar(&m
            .iter()
            .map(|(n, b)| (n.as_str(), b.as_slice()))
            .collect::<Vec<_>>())
    }

    /// A release directory holding the release's `.sha256` files and `bundle`.
    pub(crate) fn release_dir(release: &str, bundle: &[u8]) -> tempfile::TempDir {
        let d = tempfile::tempdir().unwrap();
        for e in std::fs::read_dir(format!("{FIX}/{release}")).unwrap() {
            let e = e.unwrap();
            let n = e.file_name().to_string_lossy().to_string();
            if n.ends_with(".sha256") {
                std::fs::copy(e.path(), d.path().join(&n)).unwrap();
            }
        }
        std::fs::write(d.path().join("release-offline-bundle.tar"), bundle).unwrap();
        d
    }

    fn run(dir: &Path, version: &str) -> Result<Report> {
        let root = TrustRoot::parse(signature::EMBEDDED_ROOT, "embedded").unwrap();
        let bundle = dir.join("release-offline-bundle.tar");
        verify_with(
            &Bundled {
                dir,
                bundle: &bundle,
                version,
                signer: None,
                trusted_root: None,
            },
            &root,
        )
    }

    /// A refusal as `<code>: <message>`: a coded error displays its message
    /// alone, so the code is read back from it.
    fn code<T>(r: Result<T>) -> String {
        let Err(e) = r else {
            panic!("verified; a refusal was expected")
        };
        let code = e
            .downcast_ref::<goat_errors::Coded>()
            .map_or("no code", |c| c.code.as_str());
        format!("{code}: {e:#}")
    }

    /// goatbuilder/v0.18.9 and goat-cli-v0.5.21, as published, pass every
    /// check from a bundle of their real checksums and signatures (both
    /// signature files for the declared signer at the tag, the tag object,
    /// every `.sha256`, each absent binary a report row) and reach the last,
    /// the commit object, which a stand-in fails against the commit the
    /// certificates name.
    #[test]
    fn a_published_goatbuilder_and_goat_release_pass_every_check_up_to_the_commit_object() {
        for (release, version) in [
            ("goatbuilder-v0.18.9", "0.18.9"),
            ("goat-cli-v0.5.21", "0.5.21"),
        ] {
            let (_, commit) = published(release);
            let d = release_dir(release, &bundle_of(release, None));
            let e = code(run(d.path(), version));
            let stand_in = git_id("commit", COMMIT, 40).unwrap();
            assert!(e.contains(COMMIT_REFUSED) && e.contains(&format!("git/commit is the object {stand_in}, and the signing certificates name the source commit {commit}")), "{release}: {e}");
        }
    }

    /// The commit check passes when the tag names the commit the certificates
    /// name and the commit object hashes to it; it refuses either otherwise.
    #[test]
    fn the_commit_check_holds_the_tag_and_the_object_to_the_certificates() {
        let id = git_id("commit", COMMIT, 40).unwrap();
        let tag = GitTag::parse(&tag_object(&id, "goatbuilder/v0.18.9")).unwrap();
        check_commit(&id, COMMIT, &tag).unwrap();
        let other = "64bc7ed2f2f9b76a062669d0f7dc0ec36c5f2fe8";
        assert!(format!(
            "{:#}",
            check_commit(
                other,
                COMMIT,
                &GitTag::parse(&tag_object(other, "t")).unwrap()
            )
            .unwrap_err()
        )
        .contains("git/commit is the object"));
        assert!(format!(
            "{:#}",
            check_commit(
                &id,
                COMMIT,
                &GitTag::parse(&tag_object(other, "t")).unwrap()
            )
            .unwrap_err()
        )
        .contains("git/tag points at the commit 64bc7ed2"));
        let sha256 = git_id("commit", COMMIT, 64).unwrap();
        check_commit(
            &sha256,
            COMMIT,
            &GitTag::parse(&tag_object(&sha256, "t")).unwrap(),
        )
        .unwrap();
    }

    /// One changed byte in any member is refused, by the check that reads it.
    #[test]
    fn one_changed_byte_in_any_member_is_refused() {
        let release = "goatbuilder-v0.18.9";
        let (tag, commit) = published(release);
        for (name, code_want) in [
            ("layout", BUNDLE_REFUSED),
            ("SHA256SUMS", SIGNATURE_REFUSED),
            ("SHA256SUMS.cosign-bundle", SIGNATURE_REFUSED),
            ("SHA256SUMS.sigstore.json", SIGNATURE_REFUSED),
            ("git/tag", COMMIT_REFUSED),
        ] {
            let mut body = match name {
                "layout" => b"1\n".to_vec(),
                "git/tag" => tag_object(commit, tag),
                _ => fixture(release, name),
            };
            // A byte inside the content that matters: the layout's version,
            // a checksum's hex digit, a signature's base64, the tag's object id.
            let at = match name {
                "layout" => 0,
                "SHA256SUMS" => 3,
                "git/tag" => 9,
                _ => {
                    let s = String::from_utf8_lossy(&body);
                    s.find("MEU")
                        .or_else(|| s.find("MEY"))
                        .map(|i| i + 10)
                        .unwrap_or(body.len() / 2)
                }
            };
            body[at] = if body[at] == b'A' { b'B' } else { b'A' };
            let d = release_dir(release, &bundle_of(release, Some((name, body))));
            let e = code(run(d.path(), "0.18.9"));
            assert!(
                e.contains(code_want) && !e.contains("git/commit is the object"),
                "{name}: refused before the commit object, by its own check: {e}"
            );
        }
    }

    /// A member layout 1 does not name, a layout this binary does not know,
    /// a link, a repeated name and a missing member are each refused.
    #[test]
    fn what_the_layout_does_not_name_is_refused() {
        let release = "goatbuilder-v0.18.9";
        let d = release_dir(
            release,
            &bundle_of(release, Some(("trusted_root.json", b"{}".to_vec()))),
        );
        let e = code(run(d.path(), "0.18.9"));
        assert!(
            e.contains(BUNDLE_REFUSED)
                && e.contains("trusted_root.json")
                && e.contains("does not name"),
            "{e}"
        );

        // Layout 1 names `<asset>.sigstore.json` only for an asset SHA256SUMS lists.
        let d = release_dir(
            release,
            &bundle_of(release, Some(("notes.txt.sigstore.json", b"{}".to_vec()))),
        );
        let e = code(run(d.path(), "0.18.9"));
        assert!(
            e.contains(BUNDLE_REFUSED)
                && e.contains("notes.txt.sigstore.json")
                && e.contains("does not name"),
            "{e}"
        );

        let d = release_dir(
            release,
            &bundle_of(release, Some(("layout", b"2\n".to_vec()))),
        );
        let e = code(run(d.path(), "0.18.9"));
        assert!(
            e.contains(BUNDLE_REFUSED)
                && e.contains("layout version 2")
                && e.contains("a later goatbuilder reads it"),
            "{e}"
        );

        let mut linked = header("SHA256SUMS.sigstore.json", 0, b'2');
        linked.resize(1536, 0);
        assert!(read_tar(&linked).unwrap_err().contains("not a plain file"));

        let twice = tar(&[("layout", b"1"), ("layout", b"1")]);
        assert!(read_tar(&twice).unwrap_err().contains("twice"));

        for bad in ["../layout", "/layout", "git//tag"] {
            assert!(
                read_tar(&tar(&[(bad, b"1")]))
                    .unwrap_err()
                    .contains("not a plain relative path"),
                "{bad}"
            );
        }

        let d = release_dir(release, &tar(&[("layout", b"1\n")]));
        let e = code(run(d.path(), "0.18.9"));
        assert!(
            e.contains(BUNDLE_REFUSED) && e.contains("has no git/tag"),
            "{e}"
        );
    }

    /// The version names the tag: a bundle for another version is refused,
    /// and the tag says whether the release is goat's or goatbuilder's.
    #[test]
    fn the_tag_must_be_the_release_version() {
        let release = "goatbuilder-v0.18.9";
        let d = release_dir(release, &bundle_of(release, None));
        let e = code(run(d.path(), "0.18.8"));
        assert!(
            e.contains(COMMIT_REFUSED) && e.contains("goatbuilder/v0.18.8 or goat-cli-v0.18.8"),
            "{e}"
        );
    }

    /// Every file in <DIR> is accounted for: a file neither listed nor in the
    /// bundle is refused, and a copy of a bundle member must match it.
    #[test]
    fn every_file_in_the_directory_is_accounted_for() {
        let release = "goatbuilder-v0.18.9";
        let d = release_dir(release, &bundle_of(release, None));
        std::fs::write(d.path().join("notes.txt"), "hello").unwrap();
        let e = code(run(d.path(), "0.18.9"));
        assert!(e.contains(FILE_REFUSED) && e.contains("notes.txt"), "{e}");

        let d = release_dir(release, &bundle_of(release, None));
        std::fs::write(
            d.path().join("SHA256SUMS.cosign-bundle"),
            fixture(release, "SHA256SUMS.cosign-bundle"),
        )
        .unwrap();
        std::fs::write(d.path().join("SHA256SUMS"), fixture(release, "SHA256SUMS")).unwrap();
        // The stand-in commit object fails only the last check: reaching it
        // means the copies passed the digests check.
        let e = code(run(d.path(), "0.18.9"));
        assert!(
            e.starts_with(COMMIT_REFUSED) && e.contains("git/commit is the object"),
            "copies of bundle members pass the digests check: {e}"
        );

        let mut other = fixture(release, "SHA256SUMS");
        other.push(b'\n');
        std::fs::write(d.path().join("SHA256SUMS"), other).unwrap();
        let e = code(run(d.path(), "0.18.9"));
        assert!(
            e.contains(FILE_REFUSED) && e.contains("differs from the bundle's SHA256SUMS"),
            "{e}"
        );

        let d = release_dir(release, &bundle_of(release, None));
        std::fs::write(d.path().join("goatbuilder-linux-amd64"), "not the binary").unwrap();
        let e = code(run(d.path(), "0.18.9"));
        assert!(
            e.contains(FILE_REFUSED) && e.contains("goatbuilder-linux-amd64 is sha256"),
            "{e}"
        );
    }

    /// An asset in <DIR> needs its own signature in the bundle, then its
    /// provenance, then (not the docs archive) its SBOM.
    #[test]
    fn an_asset_present_needs_its_own_signature_provenance_and_sbom() {
        let root = TrustRoot::parse(signature::EMBEDDED_ROOT, "embedded").unwrap();
        let release = &RELEASES[0];
        let signer = signers_for(release, None).remove(0);
        let members = BTreeMap::new();
        let e = code(asset_checks(
            "goatbuilder-linux-amd64",
            b"x",
            &members,
            release,
            &signer,
            "0.18.9",
            "goatbuilder/v0.18.9",
            "64bc7ed2f2f9b76a062669d0f7dc0ec36c5f2fe8",
            &root,
        ));
        assert!(
            e.starts_with(ATTESTATION_REFUSED)
                && e.contains("goatbuilder-linux-amd64.sigstore.json"),
            "{e}"
        );
        assert!(
            is_docs("goatbuilder-docs.tar.gz", release)
                && !is_docs("goatbuilder-linux-amd64", release)
        );
    }

    /// A `<DIR>` holding none of the files `SHA256SUMS` lists is refused, and
    /// one holding any is not. `run` reaches this check only after the commit
    /// check, which the stand-in commit object fails, so it is tested here.
    #[test]
    fn a_release_dir_with_no_listed_file_is_refused() {
        let dir = Path::new("/srv/release");
        let e = code(check_holds_an_asset(&BTreeMap::new(), dir));
        assert!(
            e.starts_with(FILE_REFUSED)
                && e.contains("/srv/release holds none of the files SHA256SUMS lists"),
            "{e}"
        );
        check_holds_an_asset(
            &BTreeMap::from([("goatbuilder-linux-amd64".to_string(), b"x".to_vec())]),
            dir,
        )
        .unwrap();
    }

    /// An object's id is git's: the empty blob's and empty tree's well-known
    /// ids, in both object formats, and a tag object's header is read.
    #[test]
    fn an_object_hashes_to_its_git_id() {
        assert_eq!(
            git_id("blob", b"", 40).as_deref(),
            Some("e69de29bb2d1d6434b8b29ae775ad8c2e48c5391")
        );
        assert_eq!(
            git_id("tree", b"", 40).as_deref(),
            Some("4b825dc642cb6eb9a060e54bf8d69288fbee4904")
        );
        assert_eq!(
            git_id("blob", b"", 64).as_deref(),
            Some("473a0f4c3be8a93681a267e3b1e9a7dcda1185436fe141f7749120a303721813")
        );
        assert_eq!(git_id("blob", b"", 41), None);
        let t = GitTag::parse(&tag_object(
            "64BC7ED2F2F9B76A062669D0F7DC0EC36C5F2FE8",
            "goatbuilder/v0.18.9",
        ))
        .unwrap();
        assert_eq!(
            (t.object.as_str(), t.kind.as_str(), t.tag.as_str()),
            (
                "64bc7ed2f2f9b76a062669d0f7dc0ec36c5f2fe8",
                "commit",
                "goatbuilder/v0.18.9"
            )
        );
        assert!(GitTag::parse(b"object a\nobject b\n")
            .unwrap_err()
            .contains("twice"));
    }

    /// The provenance's commit is read from its resolved dependencies.
    #[test]
    fn the_provenance_commit_is_its_resolved_dependency() {
        let st = serde_json::json!({"predicate": {"buildDefinition": {"resolvedDependencies": [{"uri": "git+https://github.com/o/r@refs/tags/t", "digest": {"gitCommit": "ABC"}}]}}});
        assert_eq!(
            provenance_commits(st.to_string().as_bytes()),
            vec!["abc".to_string()]
        );
        assert!(provenance_commits(b"{}").is_empty());
    }

    /// A provenance passes only when it names the certificates' commit and no
    /// other: none, another, or that one beside another is refused.
    #[test]
    fn a_provenance_must_name_the_certificates_commit_alone() {
        let want = "64bc7ed2f2f9b76a062669d0f7dc0ec36c5f2fe8";
        let other = "5c70d7d0ba11f0852f06374fface421d30c3d934";
        let st = |commits: &[&str]| {
            serde_json::json!({"predicate": {"buildDefinition": {"resolvedDependencies": commits.iter().map(|c| serde_json::json!({"digest": {"gitCommit": c}})).collect::<Vec<_>>()}}}).to_string().into_bytes()
        };
        check_provenance_commit(
            "goatbuilder.intoto.jsonl",
            "goatbuilder-linux-amd64",
            &st(&[want]),
            want,
        )
        .unwrap();
        for (case, commits) in [
            ("none", vec![]),
            ("another", vec![other]),
            ("mixed", vec![want, other]),
        ] {
            let e = code(check_provenance_commit(
                "goatbuilder.intoto.jsonl",
                "goatbuilder-linux-amd64",
                &st(&commits),
                want,
            ));
            assert!(
                e.starts_with(COMMIT_REFUSED) && e.contains(&format!("not {want} alone")),
                "{case}: {e}"
            );
        }
    }

    /// The attestation loop holds the line that verifies to its row: an SBOM
    /// file whose verifying line is a SLSA provenance is refused at the SBOM
    /// row, and a provenance naming another commit at the commit check. The
    /// verifier is a stand-in that accepts every line: no published goat or
    /// goatbuilder release carries a per-asset signature, so `run` cannot reach
    /// this loop with real ones.
    #[test]
    fn the_verified_attestation_is_held_to_its_row_and_the_commit() {
        let want = "64bc7ed2f2f9b76a062669d0f7dc0ec36c5f2fe8";
        let other = "5c70d7d0ba11f0852f06374fface421d30c3d934";
        let slsa = signature::attestation::PREDICATE_TYPE;
        let st = |p: &str, commit: &str| {
            serde_json::json!({"predicateType": p, "predicate": {"buildDefinition": {"resolvedDependencies": [{"digest": {"gitCommit": commit}}]}}}).to_string()
        };
        let accept = |line: &str| -> Result<Attested, Refusal> {
            Ok(Attested {
                verified: signature::Verified {
                    identity: "stand-in".into(),
                    log_index: 1,
                    integrated_time: 0,
                },
                statement: line.as_bytes().to_vec(),
            })
        };
        let row = |check: &str, file: &str, lines: String| {
            attestation(
                check,
                file,
                lines.as_bytes(),
                "goatbuilder-linux-amd64",
                "for goatbuilder-linux-amd64",
                want,
                accept,
            )
        };
        row("provenance", "goatbuilder.intoto.jsonl", st(slsa, want)).unwrap();
        row(
            "sbom",
            "goatbuilder.spdx.intoto.jsonl",
            st(SBOM_PREDICATE, want),
        )
        .unwrap();
        let e = code(row("sbom", "goatbuilder.spdx.intoto.jsonl", st(slsa, want)));
        assert!(
            e.starts_with(ATTESTATION_REFUSED) && e.contains("the sbom row reads only"),
            "{e}"
        );
        let e = code(row(
            "provenance",
            "goatbuilder.intoto.jsonl",
            st(slsa, other),
        ));
        assert!(
            e.starts_with(COMMIT_REFUSED) && e.contains(&format!("not {want} alone")),
            "{e}"
        );
        let none = |_: &str| -> Result<Attested, Refusal> {
            Err(Refusal {
                check: "statement",
                detail: "not this file".into(),
            })
        };
        let e = code(attestation(
            "provenance",
            "goatbuilder.intoto.jsonl",
            b"x\n\ny\n",
            "a",
            "for a",
            want,
            none,
        ));
        assert!(
            e.starts_with(ATTESTATION_REFUSED) && e.contains("line 1:") && e.contains("line 3:"),
            "{e}"
        );
    }

    /// Each row reads only its own predicate: a provenance statement is not an
    /// SBOM, and an SBOM statement is not a provenance.
    #[test]
    fn each_attestation_row_reads_only_its_own_predicate() {
        let st = |p: &str| {
            serde_json::json!({"predicateType": p})
                .to_string()
                .into_bytes()
        };
        let slsa = signature::attestation::PREDICATE_TYPE;
        check_predicate("provenance", "goatbuilder.intoto.jsonl", "a", &st(slsa)).unwrap();
        check_predicate(
            "sbom",
            "goatbuilder.spdx.intoto.jsonl",
            "a",
            &st(SBOM_PREDICATE),
        )
        .unwrap();
        for (check, p) in [
            ("sbom", slsa),
            ("provenance", SBOM_PREDICATE),
            ("sbom", "https://cyclonedx.org/bom"),
        ] {
            let e = code(check_predicate(check, "f", "a", &st(p)));
            assert!(
                e.starts_with(ATTESTATION_REFUSED)
                    && e.contains(&format!("the {check} row reads only")),
                "{check} {p}: {e}"
            );
        }
        assert!(code(check_predicate("sbom", "f", "a", b"{}")).contains("has the predicate none,"));
    }
}
