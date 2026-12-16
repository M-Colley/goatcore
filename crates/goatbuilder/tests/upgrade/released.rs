//! The released goatbuilder binaries the upgrade tests run, read from
//! `$GOATBUILDER_UPGRADE_DIR/<version>/goatbuilder-<os>-<arch>` and checked
//! against the pins in releases.sha256 (filled by fetch.sh). With the variable
//! unset a test says it did not run and passes, unless
//! `GOATBUILDER_UPGRADE_REQUIRED=1`.

use std::path::PathBuf;

use sha2::{Digest, Sha256};

pub fn asset() -> String {
    let os = match std::env::consts::OS {
        "macos" => "darwin",
        o => o,
    };
    let arch = match std::env::consts::ARCH {
        "x86_64" => "amd64",
        "aarch64" => "arm64",
        a => a,
    };
    format!("goatbuilder-{os}-{arch}")
}

/// The pinned SHA-256 of `<version>/<asset>`.
pub fn pin(version: &str, asset: &str) -> Option<String> {
    let want = format!("{version}/{asset}");
    include_str!("releases.sha256").lines().find_map(|l| {
        let (sum, path) = l.split_once("  ")?;
        (path == want).then(|| sum.to_string())
    })
}

/// The released binary for `version`, checked against its pin; `None`, with
/// the reason printed, when the test cannot run here.
pub fn binary(version: &str) -> Option<PathBuf> {
    let required = std::env::var("GOATBUILDER_UPGRADE_REQUIRED").as_deref() == Ok("1");
    let skip = |why: String| -> Option<PathBuf> {
        assert!(!required, "GOATBUILDER_UPGRADE_REQUIRED=1 and {why}");
        eprintln!("upgrade test NOT RUN for {version}: {why}");
        None
    };
    let asset = asset();
    let Some(want) = pin(version, &asset) else {
        return skip(format!("releases.sha256 pins no {version}/{asset}"));
    };
    let Some(dir) = std::env::var_os("GOATBUILDER_UPGRADE_DIR") else {
        return skip(
            "GOATBUILDER_UPGRADE_DIR is unset (tests/upgrade/fetch.sh <dir> fills one)".into(),
        );
    };
    let path = PathBuf::from(dir).join(version).join(&asset);
    let Ok(bytes) = std::fs::read(&path) else {
        return skip(format!("no {}", path.display()));
    };
    let got: String = Sha256::digest(&bytes)
        .iter()
        .map(|x| format!("{x:02x}"))
        .collect();
    assert_eq!(
        got,
        want,
        "{} is not the released {version} binary (its SHA-256 differs from the pin)",
        path.display()
    );
    Some(path)
}

/// `v<MAJOR>.<MINOR>.<PATCH>` as numbers.
fn parse(tag: &str) -> Option<(u32, u32, u32)> {
    let mut n = tag
        .strip_prefix('v')?
        .split('.')
        .map(|x| x.parse::<u32>().ok());
    Some((n.next()??, n.next()??, n.next()??))
}

/// Every 0.x release pinned in releases.sha256 at or after `from`, oldest
/// first. A release pinned later is tested without a change to any test.
#[allow(dead_code)] // each test file includes this module and uses part of it
pub fn pinned_0x(from: (u32, u32, u32)) -> Vec<String> {
    let mut v: Vec<(u32, u32, u32)> = include_str!("releases.sha256")
        .lines()
        .filter_map(|l| l.split_once("  ")?.1.split('/').next())
        .filter_map(parse)
        .filter(|&t| t.0 == 0 && t >= from)
        .collect();
    v.sort();
    v.dedup();
    v.iter().map(|(a, b, c)| format!("v{a}.{b}.{c}")).collect()
}

/// The newest 0.x release pinned in releases.sha256.
#[allow(dead_code)] // each test file includes this module and uses part of it
pub fn newest_pinned_0x() -> String {
    pinned_0x((0, 0, 0))
        .pop()
        .expect("releases.sha256 pins no 0.x release")
}

/// The pinned SHA-256 of a published release file, `<version>/<file>`, in
/// signatures.sha256 (filled by hand when a release is pinned; fetch.sh reads
/// the same file).
#[allow(dead_code)] // each test file includes this module and uses part of it
pub fn signature_pin(version: &str, file: &str) -> Option<String> {
    let want = format!("{version}/{file}");
    include_str!("signatures.sha256").lines().find_map(|l| {
        let (sum, path) = l.split_once("  ")?;
        (path == want).then(|| sum.to_string())
    })
}

/// The release's published SHA256SUMS and SHA256SUMS.cosign-bundle, read from
/// `$GOATBUILDER_UPGRADE_DIR/<version>/` and checked against their pins; `None`,
/// with the reason printed, when the test cannot run here.
#[allow(dead_code)] // each test file includes this module and uses part of it
pub fn published_signature(version: &str) -> Option<(Vec<u8>, Vec<u8>)> {
    let required = std::env::var("GOATBUILDER_UPGRADE_REQUIRED").as_deref() == Ok("1");
    let skip = |why: String| -> Option<(Vec<u8>, Vec<u8>)> {
        assert!(!required, "GOATBUILDER_UPGRADE_REQUIRED=1 and {why}");
        eprintln!("upgrade test NOT RUN for {version}'s signature: {why}");
        None
    };
    let Some(dir) = std::env::var_os("GOATBUILDER_UPGRADE_DIR") else {
        return skip(
            "GOATBUILDER_UPGRADE_DIR is unset (tests/upgrade/fetch.sh <dir> fills one)".into(),
        );
    };
    let mut out = Vec::new();
    for file in ["SHA256SUMS", "SHA256SUMS.cosign-bundle"] {
        let Some(want) = signature_pin(version, file) else {
            return skip(format!("signatures.sha256 pins no {version}/{file}"));
        };
        let path = PathBuf::from(&dir).join(version).join(file);
        let Ok(bytes) = std::fs::read(&path) else {
            return skip(format!("no {}", path.display()));
        };
        let got: String = Sha256::digest(&bytes)
            .iter()
            .map(|x| format!("{x:02x}"))
            .collect();
        assert_eq!(
            got,
            want,
            "{} is not the published {version} {file} (its SHA-256 differs from the pin)",
            path.display()
        );
        out.push(bytes);
    }
    let bundle = out.pop().unwrap();
    Some((out.pop().unwrap(), bundle))
}

/// The release's published provenance and SBOM attestations
/// (`goatbuilder.intoto.jsonl`, `goatbuilder.spdx.intoto.jsonl`, from 0.18.10),
/// each that signatures.sha256 pins, read from `$GOATBUILDER_UPGRADE_DIR/<version>/`
/// and checked against its pin: what an E3 surface serves beside the
/// signature. Empty for a release that publishes none.
#[allow(dead_code)] // each test file includes this module and uses part of it
pub fn published_attestations(version: &str) -> Vec<(String, Vec<u8>)> {
    let Some(dir) = std::env::var_os("GOATBUILDER_UPGRADE_DIR") else {
        return Vec::new();
    };
    ["goatbuilder.intoto.jsonl", "goatbuilder.spdx.intoto.jsonl"]
        .into_iter()
        .filter_map(|file| {
            let want = signature_pin(version, file)?;
            let path = PathBuf::from(&dir).join(version).join(file);
            let bytes = std::fs::read(&path)
                .unwrap_or_else(|e| panic!("signatures.sha256 pins {version}/{file}, and {} cannot be read ({e}): run tests/upgrade/fetch.sh", path.display()));
            let got: String = Sha256::digest(&bytes)
                .iter()
                .map(|x| format!("{x:02x}"))
                .collect();
            assert_eq!(
                got,
                want,
                "{} is not the published {version} {file} (its SHA-256 differs from the pin)",
                path.display()
            );
            Some((file.to_string(), bytes))
        })
        .collect()
}

/// The build under test, and its version as `--version` reports it.
///
/// Without `GOATBUILDER_CANDIDATE`, cargo's build of this tree. With it set to
/// a directory holding a release's published files for this platform
/// (`goatbuilder-<os>-<arch>`, `SHA256SUMS` and `SHA256SUMS.cosign-bundle`, as
/// `ops/goatbuilder/upgrade-candidate.sh` downloads them), that release's
/// binary: gate rows E1 to E3 name the 1.0 build, not a build of `main`. The
/// binary must be the one its `SHA256SUMS` lists; a candidate that is set and
/// unusable is a failure, never a quiet return to cargo's build.
#[allow(dead_code)] // each test file includes this module and uses part of it
pub struct UnderTest {
    pub bin: PathBuf,
    pub version: String,
    /// The binary's SHA-256.
    pub sha256: String,
    /// The candidate's published `SHA256SUMS` and bundle; `None` for cargo's build.
    pub published: Option<(Vec<u8>, Vec<u8>)>,
}

#[allow(dead_code)] // each test file includes this module and uses part of it
pub fn under_test() -> &'static UnderTest {
    static U: std::sync::OnceLock<UnderTest> = std::sync::OnceLock::new();
    U.get_or_init(|| {
        let u = match std::env::var_os("GOATBUILDER_CANDIDATE") {
            Some(dir) => {
                let u = candidate(std::path::Path::new(&dir), &asset())
                    .unwrap_or_else(|e| panic!("GOATBUILDER_CANDIDATE: {e}"));
                // The version the run was asked for is the one the binary reports.
                if let Ok(want) = std::env::var("GOATBUILDER_CANDIDATE_VERSION") {
                    assert_eq!(
                        u.version, want,
                        "GOATBUILDER_CANDIDATE reports {} and the run names {want}",
                        u.version
                    );
                }
                u
            }
            None => {
                let bin = PathBuf::from(env!("CARGO_BIN_EXE_goatbuilder"));
                let version = version_of(&bin).expect("cargo's build reports its version");
                let sha256 = hex(&std::fs::read(&bin).expect("cargo's build"));
                UnderTest {
                    bin,
                    version,
                    sha256,
                    published: None,
                }
            }
        };
        // A receipt per test binary, naming what it ran, so a caller can prove
        // the candidate reached every test (ops/goatbuilder/upgrade-candidate.sh).
        if let Some(dir) = std::env::var_os("GOATBUILDER_CANDIDATE_RECEIPTS") {
            let me = std::env::current_exe().expect("the test binary's path");
            let name = me
                .file_name()
                .expect("a file name")
                .to_string_lossy()
                .to_string();
            std::fs::write(
                std::path::Path::new(&dir).join(format!("{name}.receipt")),
                format!("{} {}", u.bin.display(), u.sha256),
            )
            .expect("write the receipt");
        }
        eprintln!(
            "build under test: {} ({}), {}",
            u.bin.display(),
            u.version,
            if u.published.is_some() {
                "a published candidate"
            } else {
                "cargo's build of this tree"
            }
        );
        u
    })
}

fn hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|x| format!("{x:02x}"))
        .collect()
}

/// `goatbuilder --version`'s last word.
fn version_of(bin: &std::path::Path) -> Result<String, String> {
    let o = std::process::Command::new(bin)
        .arg("--version")
        .env("GOAT_NO_FUN", "1")
        .output()
        .map_err(|e| format!("{} does not run: {e}", bin.display()))?;
    if !o.status.success() {
        return Err(format!(
            "{} --version exits {:?}",
            bin.display(),
            o.status.code()
        ));
    }
    String::from_utf8_lossy(&o.stdout)
        .split_whitespace()
        .last()
        .map(str::to_string)
        .ok_or_else(|| format!("{} --version printed nothing", bin.display()))
}

/// The candidate in `dir`, checked: its binary for `asset` is the one its
/// `SHA256SUMS` lists, and its bundle is present.
#[allow(dead_code)] // each test file includes this module and uses part of it
pub fn candidate(dir: &std::path::Path, asset: &str) -> Result<UnderTest, String> {
    let read =
        |f: &str| std::fs::read(dir.join(f)).map_err(|e| format!("{}: {e}", dir.join(f).display()));
    let bin = dir.join(asset);
    let bytes = read(asset)?;
    let sums = read("SHA256SUMS")?;
    let bundle = read("SHA256SUMS.cosign-bundle")?;
    let got = hex(&bytes);
    // Exactly one line names the asset, as `<sha256>  <asset>`; a binary-mode
    // marker or a second line is refused (the script applies the same rule).
    let text = String::from_utf8_lossy(&sums);
    let named: Vec<&str> = text
        .lines()
        .map(|l| l.trim_end_matches('\r'))
        .filter(|l| {
            let name = l.split_whitespace().nth(1).unwrap_or("");
            name == asset || name.strip_prefix('*') == Some(asset)
        })
        .collect();
    let [line] = named[..] else {
        return Err(format!(
            "{}/SHA256SUMS names {asset} {} times, not once",
            dir.display(),
            named.len()
        ));
    };
    let Some((want, _)) = line.split_once("  ").filter(|(_, n)| *n == asset) else {
        return Err(format!(
            "{}/SHA256SUMS: {line:?} is not `<sha256>  {asset}`",
            dir.display()
        ));
    };
    if want != got {
        return Err(format!(
            "{} has SHA-256 {got}; its SHA256SUMS lists {want}",
            bin.display()
        ));
    }
    let version = version_of(&bin)?;
    Ok(UnderTest {
        bin,
        version,
        sha256: got,
        published: Some((sums, bundle)),
    })
}

/// The pinned 0.x releases from `from` that are older than the build under
/// test, oldest first: an upgrade goes forward. With cargo's build, which
/// reports the newest release until it is bumped, that is every one of them.
#[allow(dead_code)] // each test file includes this module and uses part of it
pub fn pinned_0x_before_under_test(from: (u32, u32, u32)) -> Vec<String> {
    let u = under_test();
    pinned_0x_before(from, u.published.as_ref().map(|_| u.version.as_str()))
}

/// The pinned 0.x releases from `from` older than `candidate` by semver
/// precedence (`1.0.0-rc.1` is newer than every 0.x), oldest first; every one
/// of them when there is no candidate.
#[allow(dead_code)] // each test file includes this module and uses part of it
pub fn pinned_0x_before(from: (u32, u32, u32), candidate: Option<&str>) -> Vec<String> {
    pinned_0x(from)
        .into_iter()
        .filter(|v| candidate.is_none_or(|c| goat_selfupdate::is_outdated(&v[1..], c)))
        .collect()
}
