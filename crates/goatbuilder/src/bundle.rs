//! `goatbuilder bundle <env> --site <site>`: the site bundle (ADR 1277, ADR 1279;
//! docs/design/site-bundle.md, build order step 2). One directory per goatnet,
//! site and architecture, holding what a stand-up would otherwise download:
//!
//!   site-bundle-<env>-<site>-<arch>/
//!     manifest.json   every item: kind, name, digest, source; the checkout
//!                     commit, the digest of the pin table, the tools used
//!     images/         one OCI image layout holding every image the site's pins name
//!     packages.txt    with `--ubuntu`: the site's package set (ops/scripts/bundle-packages.py
//!                     --group <site>_hosts: a role's list the site switches off is not in it)
//!     apt-sources.tsv with `--ubuntu`: each other apt source that set needs, with its key pin
//!     apt/            with `--ubuntu`: a partial mirror of that Ubuntu release, and of
//!                     each other source under apt/sources/<name>/ with its signing key
//!     bin/<sha256>    each file the roles download, named by its declared digest
//!     manifest.json.sigstore.json
//!                     with `--sign`: the builder's keyless signature over manifest.json
//!
//! Built here: the images (copied by digest with `crane`, so a pinned digest is
//! the digest in the layout), the package mirror (resolved by
//! ops/scripts/bundle-apt.sh in the release's container, pinned by digest in
//! ops/goatbuilder/bundle-ubuntu.yaml; each other apt source in
//! ops/goatbuilder/apt-sources.yaml whose packages the site installs, such as
//! Docker's, with its key checked against the sha256 its role pins), the binaries (each download
//! ops/scripts/bundle-binaries.py lists with a declared digest and a URL,
//! fetched and checked against that digest) and the manifest. The manifest
//! names each declared download the bundle does not carry, and why: its URL is
//! learned only at run time, or it has no declared digest; and each package no
//! source carries. `--dry-run` prints what would be copied and writes
//! nothing.
//!
//! The bundle's own signature is optional (ADR 1279 decision 4): nothing in a
//! bundle is trusted because it is signed, since each item is checked against
//! the checkout where it is used. `--sign` signs manifest.json keylessly with
//! cosign, as the operator, so a person receiving the bundle can see who built
//! it; the manifest names every item by its digest. A run with `--bundle`
//! checks a signature that is there and names the signer, refuses one that does
//! not verify (GB-621), and says so when there is none.

use std::path::{Path, PathBuf};

use anyhow::Result;
use serde_json::json;

use crate::runner::Cmd;
use crate::{Check, Report, EXIT_OK, EXIT_REFUSED};

pub struct Options<'a> {
    pub env: &'a str,
    pub site: &'a str,
    pub arch: &'a str,
    pub out: Option<&'a Path>,
    /// The Ubuntu release whose packages the bundle mirrors (a key of
    /// ops/goatbuilder/bundle-ubuntu.yaml); none, and the bundle holds no packages.
    pub ubuntu: Option<&'a str>,
    /// Sign manifest.json keylessly with cosign, as the operator (ADR 1279 decision 4).
    pub sign: bool,
    pub dry_run: bool,
}

/// The builder's signature over manifest.json, a Sigstore bundle, beside it.
pub const SIGNATURE: &str = "manifest.json.sigstore.json";

/// The release's codename and pinned container, from ops/goatbuilder/bundle-ubuntu.yaml.
fn ubuntu_container(repo: &Path, release: &str) -> std::result::Result<(String, String), String> {
    let file = repo.join("ops/goatbuilder/bundle-ubuntu.yaml");
    let v: serde_yaml::Value = std::fs::read_to_string(&file)
        .ok()
        .and_then(|t| serde_yaml::from_str(&t).ok())
        .unwrap_or_default();
    let r = &v["releases"][release];
    match (r["codename"].as_str(), r["image"].as_str()) {
        (Some(c), Some(i)) if i.contains("@sha256:") => Ok((c.to_string(), i.to_string())),
        _ => Err(format!("GB-539: {} declares no container pinned by digest for Ubuntu {release}, so its packages cannot be resolved. Nothing was written.", file.display())),
    }
}

/// ops/scripts/bundle-packages.py for the site's hosts (`--group <site>_hosts`), with `extra`.
fn bundle_packages(repo: &Path, site: &str, extra: &[&str]) -> Result<String> {
    let script = repo.join("ops/scripts/bundle-packages.py");
    let group = format!("{}_hosts", site.replace('-', "_"));
    let o = Cmd::new("python3")
        .arg(&script)
        .arg("--repo")
        .arg(repo)
        .args(["--group", &group])
        .args(extra)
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
                "GB-587: {} failed: {}",
                script.display(),
                String::from_utf8_lossy(&o.stderr).trim()
            ),
        )
        .into());
    }
    Ok(String::from_utf8_lossy(&o.stdout).into_owned())
}

/// The site's package set, one per line: a role's list the site switches off is not in it.
fn package_set(repo: &Path, site: &str) -> Result<String> {
    Ok(bundle_packages(repo, site, &[])?
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty())
        .map(|l| format!("{l}\n"))
        .collect())
}

/// Each apt source other than the archive the site's set needs (ops/goatbuilder/apt-sources.yaml),
/// with the sha256 its role pins for the source's key.
fn apt_sources(repo: &Path, site: &str) -> Result<Vec<serde_json::Value>> {
    let t = bundle_packages(repo, site, &["--sources"])?;
    Ok(serde_json::from_str(&t).map_err(|e| {
        goat_errors::coded(
            "GB-587",
            format!("GB-587: bundle-packages.py --sources printed no list: {e}"),
        )
    })?)
}

/// apt-sources.tsv as bundle-apt.sh reads it: name, uri, suite, components, key URL, key sha256.
fn apt_sources_tsv(sources: &[serde_json::Value]) -> String {
    sources
        .iter()
        .map(|s| {
            let comps: Vec<&str> = s["components"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|c| c.as_str())
                .collect();
            [
                s["name"].as_str(),
                s["uri"].as_str(),
                s["suite"].as_str(),
                Some(&comps.join(" ")),
                s["key_url"].as_str(),
                s["key_sha256"].as_str(),
            ]
            .map(|f| f.unwrap_or(""))
            .join("\t")
                + "\n"
        })
        .collect()
}

/// Each suite's InRelease in the mirror, with the Date the archive signed it.
fn in_release_dates(apt: &Path) -> Vec<serde_json::Value> {
    let mut out: Vec<serde_json::Value> = std::fs::read_dir(apt.join("dists"))
        .map(|rd| {
            rd.filter_map(|e| e.ok())
                .filter_map(|e| {
                    let t = std::fs::read_to_string(e.path().join("InRelease")).ok()?;
                    let date = t
                        .lines()
                        .find_map(|l| l.strip_prefix("Date: "))
                        .unwrap_or("")
                        .to_string();
                    Some(json!({"suite": e.file_name().to_string_lossy(), "date": date}))
                })
                .collect()
        })
        .unwrap_or_default();
    out.sort_by(|a, b| a["suite"].as_str().cmp(&b["suite"].as_str()));
    out
}

fn row(name: &str, detail: String) -> Check {
    Check {
        name: name.into(),
        ok: true,
        detail,
        fix: None,
    }
}

/// The member groups whose images the site runs: the site's hosts, and its
/// observability hosts when it declares any.
fn members(repo: &Path, site: &str) -> Vec<String> {
    let us = site.replace('-', "_");
    let mut m = vec![format!("{us}_hosts")];
    if repo
        .join("ops/ansible/group_vars")
        .join(format!("{us}_obs_hosts"))
        .is_dir()
    {
        m.push(format!("{us}_obs_hosts"));
    }
    m
}

/// A goatlite's checkout: its images are the lite preset's, before anything is rendered.
pub(crate) fn is_lite(repo: &Path) -> bool {
    std::fs::read_to_string(repo.join("goatlite.yaml"))
        .is_ok_and(|t| t.lines().any(|l| l.trim() == "preset: lite"))
}

/// Every image the site's pins name, by digest, in the order the pre-pull reads
/// them (ops/scripts/standup-images.py), each once.
pub(crate) fn images(repo: &Path, site: &str) -> Result<Vec<String>> {
    let script = repo.join("ops/scripts/standup-images.py");
    let mut out: Vec<String> = Vec::new();
    let runs: Vec<Vec<String>> = if is_lite(repo) {
        vec![vec!["--preset".into(), "lite".into()]]
    } else {
        members(repo, site)
            .into_iter()
            .map(|g| vec!["--member".into(), g])
            .collect()
    };
    for args in runs {
        let o = Cmd::new("python3")
            .arg(&script)
            .args(&args)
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
                    "GB-587: {} {} failed: {}",
                    script.display(),
                    args.join(" "),
                    String::from_utf8_lossy(&o.stderr).trim()
                ),
            )
            .into());
        }
        for l in String::from_utf8_lossy(&o.stdout)
            .lines()
            .map(str::trim)
            .filter(|l| !l.is_empty())
        {
            if !out.iter().any(|x| x == l) {
                out.push(l.to_string());
            }
        }
    }
    Ok(out)
}

fn on_path(tool: &str) -> bool {
    std::env::var_os("PATH")
        .is_some_and(|p| std::env::split_paths(&p).any(|d| d.join(tool).is_file()))
}

fn sha256_file(p: &Path) -> String {
    use sha2::{Digest, Sha256};
    std::fs::read(p)
        .map(|b| format!("{:x}", Sha256::digest(b)))
        .unwrap_or_default()
}

/// The digests an OCI layout's index.json names (its manifests, and the
/// annotations crane records with each image's reference).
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

/// Name each manifest of the layout's index.json by its pin, `<repo>@<digest>`,
/// in the annotation the containerd image store reads on `docker load`.
fn name_images(dir: &Path, refs: &[String]) -> std::io::Result<()> {
    let path = dir.join("index.json");
    let Ok(text) = std::fs::read_to_string(&path) else {
        return Ok(());
    };
    let Ok(mut v) = serde_json::from_str::<serde_json::Value>(&text) else {
        return Ok(());
    };
    if let Some(ms) = v["manifests"].as_array_mut() {
        for m in ms {
            let Some(d) = m["digest"].as_str().map(String::from) else {
                continue;
            };
            if let Some(r) = refs.iter().find(|r| r.ends_with(&format!("@{d}"))) {
                let (name, _) = r.rsplit_once('@').unwrap_or((r.as_str(), ""));
                let name = name
                    .rsplit_once(':')
                    .filter(|(_, t)| !t.contains('/'))
                    .map(|(n, _)| n)
                    .unwrap_or(name);
                m["annotations"]["io.containerd.image.name"] =
                    serde_json::json!(format!("{name}@{d}"));
            }
        }
    }
    std::fs::write(&path, serde_json::to_string(&v).unwrap_or(text))
}

pub fn bundle(repo: &Path, o: &Options) -> Result<Report> {
    let out: PathBuf = o.out.map(Path::to_path_buf).unwrap_or_else(|| {
        PathBuf::from(crate::settings::state_dir_abs(repo))
            .join(format!("site-bundle-{}-{}-{}", o.env, o.site, o.arch))
    });
    let refs = images(repo, o.site)?;
    let mut checks = vec![row(
        "banner",
        format!(
            "bundle: env={}  site={}  arch={}  out={}{}",
            o.env,
            o.site,
            o.arch,
            out.display(),
            if o.dry_run {
                "  (DRY RUN — nothing is copied)"
            } else {
                ""
            }
        ),
    )];
    if refs.is_empty() {
        checks.push(row(
            "note",
            format!(
                "the pin table names no image for {}: the bundle holds none",
                o.site
            ),
        ));
    }
    // The host's image cache (GOATBUILDER_IMAGE_CACHE): an image whose digest it holds
    // whole is copied from it, with no registry request; crane pulls only the rest.
    let cache = crate::image_cache::dir();
    let digest_of = |r: &String| {
        r.rsplit_once('@')
            .map(|(_, d)| d.to_string())
            .unwrap_or_default()
    };
    let (cached, to_pull): (Vec<String>, Vec<String>) = refs.iter().cloned().partition(|r| {
        cache
            .as_deref()
            .is_some_and(|c| crate::image_cache::holds(c, &digest_of(r)))
    });
    let pull = |dst: &Path| -> Vec<String> {
        let mut a = vec!["pull".to_string(), "--format".into(), "oci".into()];
        a.extend(to_pull.iter().cloned());
        a.push(dst.display().to_string());
        a
    };
    if !to_pull.is_empty() {
        checks.push(row(
            "cmd",
            format!("crane {}", pull(&out.join("images")).join(" ")),
        ));
    }
    for r in &refs {
        let from = match &cache {
            Some(c) if cached.contains(r) => format!("  (from the image cache {})", c.display()),
            _ => String::new(),
        };
        checks.push(row("image", format!("{r}{from}")));
    }
    let ubuntu = match o
        .ubuntu
        .map(|r| ubuntu_container(repo, r).map(|c| (r, c)))
        .transpose()
    {
        Ok(u) => u,
        Err(why) => {
            checks.push(Check { name: "failed".into(), ok: false, detail: why, fix: Some("name a release ops/goatbuilder/bundle-ubuntu.yaml declares, or declare the release's official image there by digest".into()) });
            return Ok(Report::new("bundle", checks, EXIT_REFUSED));
        }
    };
    let apt_script = repo.join("ops/scripts/bundle-apt.sh");
    let docker_args = |image: &str, dst: &Path| -> Vec<String> {
        vec![
            "run".into(),
            "--rm".into(),
            "--platform".into(),
            format!("linux/{}", o.arch),
            "-v".into(),
            format!("{}:/out", dst.display()),
            "-v".into(),
            format!("{}:/bundle-apt.sh:ro", apt_script.display()),
            image.to_string(),
            "bash".into(),
            "/bundle-apt.sh".into(),
            "/out".into(),
        ]
    };
    match &ubuntu {
        Some((release, (_, image))) => {
            checks.push(row(
                "cmd",
                format!("docker {}", docker_args(image, &out).join(" ")),
            ));
            checks.push(row("note", format!("the package mirror (apt/): the site's package set and every dependency, from Ubuntu {release}'s archive")));
        }
        None => checks.push(row(
            "note",
            "no --ubuntu release named: the bundle holds no packages, and a stand-up fetches them"
                .into(),
        )),
    }
    let downloads = crate::bundle_coverage::binaries(repo, o.site, o.arch)?;
    let plan = bin_plan(&downloads);
    for (sha, urls, _) in &plan.fetch {
        checks.push(row("binary", format!("bin/{sha} <- {}", urls.join(" | "))));
    }
    for n in &plan.not_carried {
        checks.push(row(
            "note",
            format!(
                "not in the bundle: {} ({}): {}",
                n["task"].as_str().unwrap_or("?"),
                n["file"].as_str().unwrap_or("?"),
                n["why"].as_str().unwrap_or("?")
            ),
        ));
    }
    if o.sign {
        checks.push(row("cmd", format!("cosign {}", sign_args(&out).join(" "))));
    }
    if o.dry_run {
        return Ok(Report::new("bundle", checks, EXIT_REFUSED));
    }
    // A manifest.json in --out says the bundle is finished. An earlier build's
    // goes before anything is written, so a build that stops leaves none, and
    // so does its signature, which is over that manifest.
    for stale in [out.join("manifest.json"), out.join(SIGNATURE)] {
        if stale.exists() {
            std::fs::remove_file(&stale)
                .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", stale.display())))?;
        }
    }
    if o.sign && !on_path("cosign") {
        checks.push(Check { name: "failed".into(), ok: false, detail: "GB-620: goatbuilder bundle --sign signs the manifest with cosign, and cosign is not on PATH. Nothing was written.".into(), fix: Some("install cosign, or build without --sign: a run does not need the bundle's signature (ADR 1279)".into()) });
        return Ok(Report::new("bundle", checks, EXIT_REFUSED));
    }
    if !on_path("crane") {
        checks.push(Check { name: "failed".into(), ok: false, detail: "GB-455: goatbuilder bundle copies each image by its digest with crane, and crane is not on PATH. Nothing was written.".into(), fix: Some("install crane (go-containerregistry), then run again".into()) });
        return Ok(Report::new("bundle", checks, EXIT_REFUSED));
    }
    if ubuntu.is_some() && !on_path("docker") {
        checks.push(Check { name: "failed".into(), ok: false, detail: "GB-540: goatbuilder bundle --ubuntu resolves the site's packages in the release's container, with docker, and docker is not on PATH. Nothing was written.".into(), fix: Some("install docker, or run without --ubuntu for a bundle that holds no packages".into()) });
        return Ok(Report::new("bundle", checks, EXIT_REFUSED));
    }
    std::fs::create_dir_all(out.join("images")).map_err(|e| {
        goat_errors::coded("GB-254", format!("{}: {e}", out.join("images").display()))
    })?;
    if let Some(c) = &cache {
        for r in &cached {
            crate::image_cache::copy(c, &out.join("images"), &digest_of(r), false).map_err(
                |e| {
                    goat_errors::coded(
                        "GB-254",
                        format!(
                            "{}: copying {r} from the image cache {}: {e}",
                            out.join("images").display(),
                            c.display()
                        ),
                    )
                },
            )?;
        }
    }
    if !to_pull.is_empty() {
        let status = Cmd::new("crane")
            .args(pull(&out.join("images")))
            .status()
            .map_err(|e| goat_errors::coded("GB-320", format!("could not start crane: {e}")))?;
        if !status.success() {
            checks.push(Check { name: "failed".into(), ok: false, detail: format!("crane pull exited {}: the images were not all copied", status.code().unwrap_or(1)), fix: Some("read crane's message above (a registry that refused, a digest it no longer holds), then run again".into()) });
            return Ok(Report::new("bundle", checks, EXIT_REFUSED));
        }
        // What was pulled goes into the cache for the next bundle on this host. A cache
        // that cannot be written leaves this bundle whole, and is named.
        if let Some(c) = &cache {
            for r in &to_pull {
                if let Err(e) =
                    crate::image_cache::copy(&out.join("images"), c, &digest_of(r), true)
                {
                    checks.push(row(
                        "note",
                        format!("not added to the image cache {}: {r}: {e}", c.display()),
                    ));
                }
            }
        }
    }
    // Each image named in the layout by its pin (io.containerd.image.name), so
    // a host's `docker load` registers it under the pinned digest the pre-pull
    // looks for, and pulls none of them again.
    name_images(&out.join("images"), &refs).map_err(|e| {
        goat_errors::coded(
            "GB-254",
            format!("{}: {e}", out.join("images/index.json").display()),
        )
    })?;
    // Every pinned digest is in the layout, or the bundle is not written.
    let held = layout_digests(&out.join("images"));
    let missing: Vec<&String> = refs
        .iter()
        .filter(|r| {
            r.rsplit_once('@')
                .is_none_or(|(_, d)| !held.iter().any(|h| h == d))
        })
        .collect();
    if !missing.is_empty() {
        checks.push(Check { name: "failed".into(), ok: false, detail: format!("the image layout does not hold the pinned digest of: {}", missing.iter().map(|s| s.as_str()).collect::<Vec<_>>().join(", ")), fix: Some("each pin names an image by digest; a copy that changes the digest is not the pinned image".into()) });
        return Ok(Report::new("bundle", checks, EXIT_REFUSED));
    }
    // With --ubuntu, the package mirror: the set, then the release's container
    // resolves and copies it (ops/scripts/bundle-apt.sh).
    let wrote =
        |p: &Path, e: std::io::Error| goat_errors::coded("GB-254", format!("{}: {e}", p.display()));
    let mut items: Vec<serde_json::Value> = refs
        .iter()
        .map(|r| {
            let (name, digest) = r.rsplit_once('@').unwrap_or((r.as_str(), ""));
            json!({"kind": "image", "name": name, "digest": digest, "source": r})
        })
        .collect();
    // The binaries: each declared digest with a URL, fetched once into bin/.
    if let Err(why) = fetch_binaries(&out.join("bin"), &plan) {
        checks.push(Check { name: "failed".into(), ok: false, detail: why, fix: Some("read which download failed above (an address that could not be reached, a release that no longer serves the file, bytes that changed since the digest was declared), then run again".into()) });
        return Ok(Report::new("bundle", checks, EXIT_REFUSED));
    }
    items.extend(plan.carried.iter().cloned());
    let mut not_in_bundle = plan.not_carried.clone();
    let mut ubuntu_record = serde_json::Value::Null;
    let mut apt_sources_record: Vec<serde_json::Value> = Vec::new();
    match &ubuntu {
        Some((release, (codename, image))) => {
            std::fs::write(out.join("packages.txt"), package_set(repo, o.site)?)
                .map_err(|e| wrote(&out.join("packages.txt"), e))?;
            let sources = apt_sources(repo, o.site)?;
            std::fs::write(out.join("apt-sources.tsv"), apt_sources_tsv(&sources))
                .map_err(|e| wrote(&out.join("apt-sources.tsv"), e))?;
            let abs = out.canonicalize().map_err(|e| wrote(&out, e))?;
            let status = Cmd::new("docker")
                .args(docker_args(image, &abs))
                .status()
                .map_err(|e| {
                    goat_errors::coded("GB-320", format!("could not start docker: {e}"))
                })?;
            if !status.success() {
                checks.push(Check { name: "failed".into(), ok: false, detail: format!("bundle-apt.sh in {image} exited {}: the package mirror was not written", status.code().unwrap_or(1)), fix: Some("read its message above (an archive that could not be reached, an index whose digest did not match), then run again".into()) });
                return Ok(Report::new("bundle", checks, EXIT_REFUSED));
            }
            let tsv = std::fs::read_to_string(abs.join("apt/packages.tsv"))
                .map_err(|e| wrote(&abs.join("apt/packages.tsv"), e))?;
            for l in tsv.lines() {
                if let [name, version, arch, sha, path] = l.split('\t').collect::<Vec<_>>()[..] {
                    items.push(json!({"kind": "package", "name": name, "version": version, "arch": arch, "digest": format!("sha256:{sha}"), "source": format!("apt/{path}")}));
                }
            }
            for p in std::fs::read_to_string(abs.join("apt/not-in-archive.txt"))
                .unwrap_or_default()
                .lines()
                .filter(|l| !l.trim().is_empty())
            {
                not_in_bundle.push(json!({"kind": "package", "name": p.trim(), "why": format!("Ubuntu {release}'s archive does not carry it: it comes from another apt source")}));
            }
            ubuntu_record = json!({"release": release, "codename": codename, "image": image, "in_release": in_release_dates(&abs.join("apt"))});
            // Each other source the mirror holds, with the key the run checks against the role's pin.
            for s in &sources {
                let name = s["name"].as_str().unwrap_or("");
                let key = ["asc", "gpg"]
                    .iter()
                    .map(|e| format!("apt/sources/{name}/key.{e}"))
                    .find(|k| abs.join(k).is_file())
                    .unwrap_or_default();
                apt_sources_record.push(json!({"name": name, "uri": s["uri"], "suite": s["suite"].as_str().unwrap_or("").replace("{codename}", codename), "components": s["components"], "key_sha256": s["key_sha256"], "key": key}));
            }
        }
        None => {
            not_in_bundle.push(json!({"kind": "packages", "why": "no --ubuntu release was named"}))
        }
    }
    let commit = Cmd::new("git")
        .args(["rev-parse", "HEAD"])
        .current_dir(repo)
        .output()
        .ok()
        .filter(|o| o.status.success())
        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
        .unwrap_or_default();
    let crane = Cmd::new("crane")
        .arg("version")
        .output()
        .ok()
        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
        .unwrap_or_default();
    let manifest = json!({
        "schema": "goatbuilder.site-bundle/v1",
        "env": o.env,
        "site": o.site,
        "arch": o.arch,
        "commit": commit,
        "pin_table_sha256": sha256_file(&repo.join("ops/pins/fleet-pins.yaml")),
        "built_at": chrono::Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string(),
        "tools": [{"name": "crane", "version": crane}],
        "ubuntu": ubuntu_record,
        "apt_sources": apt_sources_record,
        "items": items,
        "not_in_bundle": not_in_bundle,
    });
    std::fs::write(
        out.join("manifest.json"),
        serde_json::to_string_pretty(&manifest).unwrap_or_default() + "\n",
    )
    .map_err(|e| {
        goat_errors::coded(
            "GB-254",
            format!("{}: {e}", out.join("manifest.json").display()),
        )
    })?;
    let packages = items.iter().filter(|i| i["kind"] == "package").count();
    checks.push(row(
        "written",
        format!(
            "{} ({} images, {} binaries, {packages} packages)",
            out.join("manifest.json").display(),
            refs.len(),
            plan.fetch.len()
        ),
    ));
    if o.sign {
        match sign(&out) {
            Ok(by) => checks.push(row(
                "signed",
                format!("{}: {by}", out.join(SIGNATURE).display()),
            )),
            Err(why) => {
                checks.push(Check { name: "failed".into(), ok: false, detail: why, fix: Some("read cosign's message above, then run again with --sign; the bundle itself is complete, and a run does not need its signature (ADR 1279)".into()) });
                return Ok(Report::new("bundle", checks, EXIT_REFUSED));
            }
        }
    }
    let mut r = Report::new("bundle", checks, EXIT_REFUSED);
    r.exit = EXIT_OK;
    Ok(r)
}

/// What the bundle does with each declared download (ops/scripts/bundle-binaries.py).
struct BinPlan {
    /// Each digest to fetch once: (sha256, the URLs to try in order, the first
    /// task that names it).
    fetch: Vec<(String, Vec<String>, String)>,
    /// A manifest item per declared download the bundle carries.
    carried: Vec<serde_json::Value>,
    /// A `not_in_bundle` entry per download the bundle cannot carry, with why.
    not_carried: Vec<serde_json::Value>,
}

/// Every download with a declared digest has a bundle path, `bin/<sha256>`, or
/// is named with the reason it has none. A download the site selects none of
/// is not needed.
fn bin_plan(rows: &[serde_json::Value]) -> BinPlan {
    let mut p = BinPlan {
        fetch: Vec::new(),
        carried: Vec::new(),
        not_carried: Vec::new(),
    };
    for r in rows {
        let check = r["check"].as_str().unwrap_or("?");
        if check == "unselected" {
            continue;
        }
        let task = r["task"].as_str().unwrap_or("?");
        let named = |why: String| json!({"kind": "binary", "file": r["file"], "task": r["task"], "item": r["item"], "sha256": r["sha256"], "dest": r["dest"], "why": why});
        // The rendered URL, or, where the role learns it at run time, the
        // addresses the role itself would use, in its order (bundle_urls).
        let urls: Vec<String> = match r["url"].as_str().filter(|u| !u.is_empty()) {
            Some(u) => vec![u.to_string()],
            None => r["bundle_urls"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|u| u.as_str().map(String::from))
                .collect(),
        };
        match r["sha256"].as_str().filter(|s| !s.is_empty()) {
            Some(sha) if !urls.is_empty() => {
                if !p.fetch.iter().any(|(s, _, _)| s == sha) {
                    p.fetch.push((sha.to_string(), urls.clone(), task.to_string()));
                }
                // The file's name: the dest's last segment, or, for a dest that
                // is a directory, the URL's.
                let last = |p: &str| p.split(['?', '#']).next().unwrap_or("").rsplit('/').next().unwrap_or("").to_string();
                let name = Some(last(r["dest"].as_str().unwrap_or(""))).filter(|n| !n.is_empty()).or_else(|| Some(last(&urls[0])).filter(|n| !n.is_empty())).unwrap_or_else(|| task.to_string());
                p.carried.push(json!({"kind": "binary", "name": name, "digest": format!("sha256:{sha}"), "source": format!("bin/{sha}"), "url": urls[0], "file": r["file"], "task": r["task"], "item": r["item"], "dest": r["dest"]}));
            }
            Some(_) => p.not_carried.push(named("the checkout declares no address the bundle can fetch it from: its URL is learned only at run time".into())),
            None => p.not_carried.push(named(format!("it has no declared digest ({check}), so no bundle can carry it"))),
        }
    }
    p
}

/// Fetch each planned digest into `dir/<sha256>`: written to a `.part` file,
/// checked, then renamed, so `bin/` holds only files with their digest. A file
/// already there with its digest is kept. Each address is tried in order until
/// one answers; bytes with another digest, or no address answering, stop the
/// bundle.
fn fetch_binaries(dir: &Path, plan: &BinPlan) -> std::result::Result<(), String> {
    use std::time::Duration;
    if plan.fetch.is_empty() {
        return Ok(());
    }
    std::fs::create_dir_all(dir).map_err(|e| format!("GB-254: {}: {e}", dir.display()))?;
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(30))
        .timeout_read(Duration::from_secs(120))
        .build();
    for (sha, urls, task) in &plan.fetch {
        let to = dir.join(sha);
        if to.is_file() && sha256_file(&to) == *sha {
            continue;
        }
        let part = dir.join(format!("{sha}.part"));
        let mut tried = Vec::new();
        let mut got = None;
        for url in urls {
            match fetch_one(&agent, url, &part) {
                Ok(d) => {
                    got = Some((url, d));
                    break;
                }
                Err(why) => tried.push(format!("{url}: {why}")),
            }
        }
        let Some((url, fetched)) = got else {
            let _ = std::fs::remove_file(&part);
            return Err(format!("GB-541: {task}: could not be fetched from any address the checkout declares ({}). The manifest was not written.", tried.join("; ")));
        };
        if fetched != *sha {
            let _ = std::fs::remove_file(&part);
            return Err(format!("GB-542: {task}: {url} has sha256 {fetched}, and the checkout declares {sha}: it is not the declared file, so it is not in the bundle. The manifest was not written."));
        }
        std::fs::rename(&part, &to).map_err(|e| format!("GB-254: {}: {e}", to.display()))?;
    }
    Ok(())
}

/// One address into `part`, returning the digest of what was written. A server
/// fault, a rate limit or a cut-off body is tried again; an answer such as 404,
/// or a name that does not resolve, is final for this address.
fn fetch_one(agent: &ureq::Agent, url: &str, part: &Path) -> std::result::Result<String, String> {
    use sha2::{Digest, Sha256};
    use std::time::Duration;
    let mut last = String::new();
    for attempt in 0..3u32 {
        if attempt > 0 {
            std::thread::sleep(Duration::from_secs(2u64 << attempt));
        }
        match agent.get(url).call() {
            Ok(resp) => {
                let mut hasher = Sha256::default();
                let copied = std::fs::File::create(part).and_then(|f| {
                    let mut w = HashingWriter {
                        inner: std::io::BufWriter::new(f),
                        hasher: &mut hasher,
                    };
                    std::io::copy(&mut resp.into_reader(), &mut w)?;
                    std::io::Write::flush(&mut w.inner)
                });
                match copied {
                    Ok(()) => return Ok(format!("{:x}", hasher.finalize())),
                    Err(e) => last = format!("the download was cut off: {e}"),
                }
            }
            Err(ureq::Error::Status(code, _)) if code != 429 && code < 500 => {
                return Err(format!("the server answered {code}"))
            }
            Err(ureq::Error::Status(code, _)) => last = format!("the server answered {code}"),
            Err(ureq::Error::Transport(t)) if t.kind() == ureq::ErrorKind::Dns => {
                return Err(t.to_string())
            }
            Err(ureq::Error::Transport(t)) => last = t.to_string(),
        }
    }
    Err(last)
}

/// A writer that hashes what it writes.
struct HashingWriter<'a, W: std::io::Write> {
    inner: W,
    hasher: &'a mut sha2::Sha256,
}

impl<W: std::io::Write> std::io::Write for HashingWriter<'_, W> {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        let n = self.inner.write(buf)?;
        sha2::Digest::update(self.hasher, &buf[..n]);
        Ok(n)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.inner.flush()
    }
}

/// cosign's arguments for the builder's keyless signature over `out`'s manifest.
fn sign_args(out: &Path) -> Vec<String> {
    vec![
        "sign-blob".into(),
        "--yes".into(),
        "--bundle".into(),
        out.join(SIGNATURE).display().to_string(),
        out.join("manifest.json").display().to_string(),
    ]
}

/// Sign `out`'s manifest with cosign, then check the signature as a run will.
/// Returns who signed; on any failure no signature is left beside the manifest.
fn sign(out: &Path) -> std::result::Result<String, String> {
    let status = Cmd::new("cosign")
        .args(sign_args(out))
        .status()
        .map_err(|e| {
            format!("GB-620: could not start cosign: {e}. The bundle is written, unsigned.")
        })?;
    let drop_sig = || {
        let _ = std::fs::remove_file(out.join(SIGNATURE));
    };
    if !status.success() {
        drop_sig();
        return Err(format!("GB-620: cosign sign-blob exited {}: the manifest is not signed. The bundle is written, unsigned.", status.code().unwrap_or(1)));
    }
    signed_by(out)
        .unwrap_or_else(|| Err("GB-620: cosign wrote no signature".into()))
        .map_err(|why| {
            drop_sig();
            format!("{why}. The bundle is written, unsigned.")
        })
}

/// Who signed `dir`'s manifest, checked against the Sigstore trusted root
/// (the public instance's, and GOATBUILDER_UPDATE_TRUSTED_ROOT's): None when
/// there is no signature, Err (GB-621) when one is there and does not verify.
pub(crate) fn signed_by(dir: &Path) -> Option<std::result::Result<String, String>> {
    let sig = std::fs::read_to_string(dir.join(SIGNATURE)).ok()?;
    let refused = |why: String| {
        format!(
            "GB-621: {}: the bundle's signature does not verify: {why}",
            dir.join(SIGNATURE).display()
        )
    };
    Some((|| {
        let manifest = std::fs::read(dir.join("manifest.json"))
            .map_err(|e| refused(format!("manifest.json cannot be read ({e})")))?;
        let root = crate::update::signature::TrustRoot::resolve()
            .map_err(|e| refused(format!("the trusted root cannot be read ({e})")))?;
        let s = crate::update::signature::verify_signer(&manifest, &sig, &root)
            .map_err(|r| refused(r.to_string()))?;
        let at = chrono::DateTime::from_timestamp(s.integrated_time, 0)
            .map(|t| t.format("%Y-%m-%dT%H:%M:%SZ").to_string())
            .unwrap_or_default();
        Ok(format!(
            "signed by {} (issuer {}), logged {at}, Rekor log index {}",
            s.identity, s.issuer, s.log_index
        ))
    })())
}

/// A run's `--bundle DIR` is this run's site bundle, or the run is refused before
/// phase 1 (GB-458): its manifest is read, it is a site bundle, and it is for
/// this goatnet and site. A signature beside the manifest is checked, and one
/// that does not verify refuses the run (GB-621); none is needed. Returns the
/// line that says which.
pub(crate) fn check_for(dir: &Path, env: &str, site: &str) -> Result<String> {
    let refuse = |why: String| -> anyhow::Error {
        goat_errors::coded(
            "GB-458",
            format!(
                "GB-458: --bundle {}: {why}. Nothing was changed.",
                dir.display()
            ),
        )
        .into()
    };
    let text = std::fs::read_to_string(dir.join("manifest.json"))
        .map_err(|e| refuse(format!("its manifest.json cannot be read ({e})")))?;
    let m: serde_json::Value =
        serde_json::from_str(&text).map_err(|_| refuse("its manifest.json is not JSON".into()))?;
    if m["schema"] != "goatbuilder.site-bundle/v1" {
        return Err(refuse(
            "it is not a site bundle (manifest schema goatbuilder.site-bundle/v1)".into(),
        ));
    }
    if m["env"] != env || m["site"] != site {
        return Err(refuse(format!(
            "it was built for {}/{}, and this run is {env}/{site}",
            m["env"].as_str().unwrap_or("?"),
            m["site"].as_str().unwrap_or("?")
        )));
    }
    if !dir.join("images/index.json").is_file() {
        return Err(refuse(
            "it holds no image layout (images/index.json)".into(),
        ));
    }
    match signed_by(dir) {
        None => Ok(format!("--bundle {}: unsigned. A run does not need the bundle's signature: each item is checked against this checkout where it is used (ADR 1279)", dir.display())),
        Some(Ok(by)) => Ok(format!("--bundle {}: {by}. Each item is still checked against this checkout where it is used (ADR 1279)", dir.display())),
        Some(Err(why)) => Err(goat_errors::coded("GB-621", format!("{why}. Nothing was changed.")).into()),
    }
}
