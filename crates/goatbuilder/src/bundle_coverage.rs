//! `standup --offline --bundle DIR`: the bundle covers the run, or the run is
//! refused before phase 1 (GB-548; docs/design/site-bundle.md section 6).
//!
//! An offline run fetches nothing, so everything it would download must be in the
//! bundle. Each kind is compared with what this checkout declares, not with what
//! the manifest says it holds:
//!
//! - images: every digest the site's pins name is in the bundle's image layout;
//! - binaries: every download `ops/scripts/bundle-binaries.py --arch <arch>
//!   --group <site>_hosts` lists with a declared digest is `bin/<sha256>`, and
//!   its bytes have that digest (on a goatlite, `--preset lite`: what a goatlite
//!   runs), and the manifest has a binary item with that digest and the dest
//!   the role downloads to (the run puts each one there from the manifest); a
//!   download with no declared digest cannot be carried, so it is missing (a
//!   download the site selects none of is not needed); a bundle with no
//!   manifest is refused before this (GB-458);
//! - packages: each name of the declared set the bundle was built from
//!   (`packages.txt`) is a mirrored `package` item whose file is in `apt/pool`;
//!   a package the build left out (`not_in_bundle`), or a bundle with no
//!   package mirror, is missing.
//!
//! An online run is not checked here: it fetches what the bundle lacks and names it.

use std::path::Path;

use anyhow::Result;

use crate::runner::Cmd;

/// Each item an offline run needs that the bundle at `dir` does not hold, by kind
/// and name. Empty when the bundle covers the run.
pub(crate) fn missing(repo: &Path, dir: &Path, site: &str) -> Result<Vec<String>> {
    let mut out = Vec::new();
    let m: serde_json::Value = std::fs::read_to_string(dir.join("manifest.json"))
        .ok()
        .and_then(|t| serde_json::from_str(&t).ok())
        .unwrap_or_default();
    // The run puts each download where its role looks from the manifest's binary
    // items (standup-bundle-sources.yml): by digest and the dest the role names.
    let placed: Vec<(&str, &str)> = m["items"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|i| i["kind"] == "binary")
        .filter_map(|i| Some((i["digest"].as_str()?, i["dest"].as_str()?)))
        .collect();

    let held = layout_digests(&dir.join("images"));
    for r in crate::bundle::images(repo, site)? {
        let digest = r.rsplit_once('@').map(|(_, d)| d).unwrap_or("");
        if !held.iter().any(|h| h == digest) {
            out.push(format!("image {r}: its digest is not in images/"));
        }
    }

    let arch = m["arch"].as_str().unwrap_or("amd64");
    for row in binaries(repo, site, arch)? {
        let task = format!(
            "{} ({})",
            row["task"].as_str().unwrap_or("?"),
            row["file"].as_str().unwrap_or("?")
        );
        match (row["check"].as_str(), row["sha256"].as_str()) {
            (Some("unselected"), _) => {}
            (_, Some(sha)) => {
                let f = dir.join("bin").join(sha);
                if !f.is_file() {
                    out.push(format!("binary {task}: bin/{sha} is not in the bundle"));
                } else if sha256_file(&f) != sha {
                    out.push(format!("binary {task}: bin/{sha} does not have that digest"));
                }
                let dest = row["dest"].as_str().unwrap_or("?");
                let digest = format!("sha256:{sha}");
                if !placed.iter().any(|(d, p)| *d == digest && *p == dest) {
                    out.push(format!("binary {task}: the manifest has no binary item for {digest} at {dest}, so the run would not put it where the role looks"));
                }
            }
            (check, None) => out.push(format!("binary {task}: no declared digest ({}), so no bundle can carry it and the run would fetch it", check.unwrap_or("?"))),
        }
    }

    // Packages: the declared set the bundle was built from (packages.txt) is each
    // a mirrored item whose file is in the pool; the build names what it left out.
    let mut named: Vec<&str> = Vec::new();
    for k in m["not_in_bundle"].as_array().into_iter().flatten() {
        let why = k["why"].as_str().unwrap_or("not in the bundle");
        if k["kind"] == "packages" {
            out.push(format!("packages: {why}"));
        } else if k["kind"] == "package" {
            let name = k["name"].as_str().unwrap_or("?");
            named.push(name);
            out.push(format!("package {name}: {why}"));
        }
    }
    let items: Vec<&serde_json::Value> = m["items"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|i| i["kind"] == "package")
        .collect();
    for i in &items {
        let source = i["source"].as_str().unwrap_or("");
        if !dir.join(source).is_file() {
            out.push(format!(
                "package {}: {source} is not in the bundle",
                i["name"].as_str().unwrap_or("?")
            ));
        }
    }
    let declared = std::fs::read_to_string(dir.join("packages.txt")).unwrap_or_default();
    for name in declared
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
    {
        if !named.contains(&name) && !items.iter().any(|i| i["name"] == name) {
            out.push(format!(
                "package {name}: declared, and not mirrored in apt/"
            ));
        }
    }
    Ok(out)
}

/// The refusal for a bundle that does not cover an offline run.
pub(crate) fn check(repo: &Path, dir: &Path, site: &str) -> Result<()> {
    let gone = missing(repo, dir, site)?;
    if gone.is_empty() {
        return Ok(());
    }
    Err(goat_errors::coded(
        "GB-548",
        format!(
            "GB-548: --offline --bundle {}: the run fetches nothing, and the bundle lacks {} item(s) it needs:\n  {}\nNothing was changed.",
            dir.display(),
            gone.len(),
            gone.join("\n  ")
        ),
    )
    .into())
}

/// Every download the roles declare, for one architecture, as
/// ops/scripts/bundle-binaries.py lists them with the site's variables (the
/// group_vars of its hosts' group). The bundle writer and this check read the
/// same list.
pub(crate) fn binaries(repo: &Path, site: &str, arch: &str) -> Result<Vec<serde_json::Value>> {
    let script = repo.join("ops/scripts/bundle-binaries.py");
    let group = format!("{}_hosts", site.replace('-', "_"));
    // A goatlite needs only what a goatlite runs: a playbook it never runs is unselected.
    let preset: &[&str] = if crate::bundle::is_lite(repo) {
        &["--preset", "lite"]
    } else {
        &[]
    };
    let o = Cmd::new("python3")
        .arg(&script)
        .args(["--arch", arch, "--group", &group])
        .args(preset)
        .current_dir(repo)
        .output()
        .map_err(|e| {
            goat_errors::coded(
                "GB-320",
                format!("could not start python3 for {}: {e}", script.display()),
            )
        })?;
    if !o.status.success() {
        return Err(goat_errors::coded(
            "GB-587",
            format!(
                "GB-587: {} --arch {arch} failed: {}",
                script.display(),
                String::from_utf8_lossy(&o.stderr).trim()
            ),
        )
        .into());
    }
    Ok(
        serde_json::from_slice::<Vec<serde_json::Value>>(&o.stdout).map_err(|e| {
            goat_errors::coded(
                "GB-587",
                format!(
                    "GB-587: {} --arch {arch} printed no list: {e}",
                    script.display()
                ),
            )
        })?,
    )
}

fn layout_digests(dir: &Path) -> Vec<String> {
    let Ok(t) = std::fs::read_to_string(dir.join("index.json")) else {
        return Vec::new();
    };
    let Ok(v) = serde_json::from_str::<serde_json::Value>(&t) else {
        return Vec::new();
    };
    v["manifests"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|m| m["digest"].as_str().map(String::from))
                .collect()
        })
        .unwrap_or_default()
}

fn sha256_file(p: &Path) -> String {
    use sha2::{Digest, Sha256};
    std::fs::read(p)
        .map(|b| format!("{:x}", Sha256::digest(b)))
        .unwrap_or_default()
}
