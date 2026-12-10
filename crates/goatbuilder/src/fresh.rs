//! Contract clause C3 (fresh source) on a real run.
//!
//! The check is `ops/scripts/fresh-source.sh`, the one both avenues run before
//! the first host is touched (ADR 1201): a checkout behind the trunk in
//! `ops/ansible` or `ops/pins` is refused (GB-064), a trunk that cannot be
//! fetched is refused unless the run is `--offline` (GB-065), a checkout ahead
//! of the trunk is run with a warning naming its commits. The trunk commit the
//! check judged against is handed to every `ansible-preflight.sh` of the same
//! run (`GOAT_FRESH_SOURCE_TRUNK`), so all of its plays are judged against one
//! commit.
//!
//! An assembled tree (goatcore at the overlay's `goatcore.ref`, the public
//! layers goatstuff and goatrodeo at its `goatstuff.ref` and `goatrodeo.ref`,
//! the overlay's pre-disclosure patches, the overlay copied over them) carries a
//! `.goat-assembled` marker at its root. The same script hands such a tree to
//! `ops/scripts/lib/source_of_record.py`, which reads every line of the marker
//! (`goatcore_ref`, `overlay_commit`, `overlay_path`, `<layer>_ref` and
//! `<layer>_path` for each public layer, `embargo`) and judges the tree against
//! the commits and patches it names. This module runs that one script for both
//! kinds of tree, so the binary and the scripts give the same verdict on the
//! same tree. It reads the marker itself only to refuse a tree whose goatcore
//! carries no `source_of_record.py`. The trunk handed to the plays of an
//! assembled tree is `goatcore_ref`; the rollback-ledger role records the
//! commits and the patch ids in every row a play from the tree writes.

use crate::runner::Cmd;
use std::path::Path;

use anyhow::Result;

use crate::Check;

/// The environment variable that carries the judged trunk commit to the plays.
pub const TRUNK_ENV: &str = "GOAT_FRESH_SOURCE_TRUNK";

/// What the check said.
pub struct Fresh {
    /// The trunk commit judged against; empty on an offline run with no cached trunk.
    pub trunk: String,
    /// One row for the report: ok (current, ahead, offline) or refused.
    pub check: Check,
}

impl Fresh {
    pub fn refused(&self) -> bool {
        !self.check.ok
    }
}

/// The fresh-source command a real run starts: what a dry run prints for it,
/// and what [`check`] runs (one builder, so the two cannot differ).
pub fn command(repo: &Path) -> Cmd {
    command_naming_tag(repo).0
}

/// Whether HEAD was read to be at or on top of this build's release tag, and
/// whether the command names it (the tag in HEAD's history and the script
/// takes the option).
struct TagState {
    at_tag: bool,
    named: bool,
}

/// [`command`], and whether it names this build's release tag. The tag goes
/// as an argument (arguments reach no child, so the plays the run starts and
/// the script avenue stay judged against main; the pinned trunk carries the
/// verdict to the plays), and only to a plain checkout (no assembled marker:
/// an assembled tree is judged by its marker's commits) whose own script lists
/// the option, with the tag at HEAD or an ancestor of it (the operator's own
/// commits on top: the script decides whether they are its own or main's).
/// Every other checkout gets main's
/// command line: a script from before the option (the goatbuilder/v0.10.0 tag
/// is one) refuses an option it does not know.
fn command_naming_tag(repo: &Path) -> (Cmd, TagState) {
    let mut cmd = Cmd::new(repo.join("ops/scripts/fresh-source.sh"));
    cmd.args(["--repo".as_ref(), repo.as_os_str()]);
    let at_tag = release_tag_probe(repo).is_some_and(tag_listed);
    let named = at_tag && script_takes_release_tag(repo);
    if named {
        cmd.args(["--release-tag".to_string(), release_tag()]);
    }
    (cmd, TagState { at_tag, named })
}

/// Whether the checkout's own fresh-source.sh takes `--release-tag`: an arm of
/// its option list, a line starting `--release-tag)`. Read from the file the
/// run is about to start, not from a version, so a script from before the
/// option is never handed it.
pub fn script_takes_release_tag(repo: &Path) -> bool {
    std::fs::read_to_string(repo.join("ops/scripts/fresh-source.sh")).is_ok_and(|s| {
        s.lines()
            .any(|l| l.trim_start().starts_with("--release-tag)"))
    })
}

/// Whether HEAD is exactly the commit of the local tag of this build's
/// release (`refs/tags/goatbuilder/v<this version>`), whatever the
/// checkout's script: doctor's checkout row. A run's fresh-source check then
/// asks the trunk remote (or, offline, the tag and the version it carries)
/// whether it is the release.
pub fn at_release_tag(repo: &Path) -> bool {
    tag_read(repo, "--points-at").is_some_and(tag_listed)
}

/// The number of commits HEAD carries on top of the local tag of this build's
/// release, when the tag is in HEAD's history and none of those commits is on
/// the cached `origin/main` (they are the operator's own, not main's): doctor's
/// checkout row for a detached HEAD past the tag. `None` otherwise, and for
/// HEAD exactly at the tag ([`at_release_tag`]).
pub fn on_top_of_release_tag(repo: &Path) -> Option<usize> {
    if !tag_read(repo, "--merged").is_some_and(tag_listed) {
        return None;
    }
    let git = |args: &[&str]| -> Option<String> {
        let mut cmd = Cmd::new("git");
        cmd.args(args.iter().map(|a| a.to_string()))
            .current_dir(repo);
        let o = cmd.output().ok()?;
        o.status
            .success()
            .then(|| String::from_utf8_lossy(&o.stdout).trim().to_string())
    };
    let range = format!("refs/tags/{}..HEAD", release_tag());
    let all: usize = git(&["rev-list", "--count", &range])?.parse().ok()?;
    let has_trunk = git(&[
        "rev-parse",
        "--verify",
        "--quiet",
        "refs/remotes/origin/main",
    ])
    .is_some();
    let own: usize = if has_trunk {
        git(&["rev-list", "--count", &range, "^refs/remotes/origin/main"])?
            .parse()
            .ok()?
    } else {
        all
    };
    (all > 0 && own == all).then_some(all)
}

fn tag_listed(mut cmd: Cmd) -> bool {
    let want = format!("refs/tags/{}", release_tag());
    match cmd.output() {
        Ok(o) if o.status.success() => String::from_utf8_lossy(&o.stdout)
            .lines()
            .any(|l| l.split_whitespace().last() == Some(want.as_str())),
        _ => false,
    }
}

/// The local release tag, listed only when it (peeled) is HEAD's commit
/// (`--points-at`) or in HEAD's history (`--merged`), and nothing otherwise;
/// it exits 0 either way. None for a directory that is no git checkout, where
/// there is no tag to ask about.
fn tag_read(repo: &Path, how: &str) -> Option<Cmd> {
    if !repo.join(".git").exists() {
        return None;
    }
    let mut cmd = Cmd::new("git");
    cmd.args([
        "for-each-ref".to_string(),
        how.to_string(),
        "HEAD".to_string(),
        format!("refs/tags/{}", release_tag()),
    ])
    .current_dir(repo);
    Some(cmd)
}

/// The read a run makes before its fresh-source command, which it decides:
/// whether the local release tag is in HEAD's history ([`tag_read`] with
/// `--merged`), only for a plain checkout (None for an assembled tree, whose
/// command is main's). A dry run prints it before the fresh-source line.
pub fn release_tag_probe(repo: &Path) -> Option<Cmd> {
    if !matches!(marker(repo), Ok(None)) {
        return None;
    }
    tag_read(repo, "--merged")
}

/// The line a refusal adds when the binary did not name its release tag to
/// the script. The tag not in HEAD's history: the two checkouts a run may go
/// from. HEAD at or on top of the tag (its script predates the option): why it
/// was judged against the trunk.
fn rule_line(detail: &str, at_tag: bool) -> Option<String> {
    let trunk = detail
        .split_once("is behind ")
        .and_then(|(_, r)| r.split_whitespace().next())
        .map(str::to_string)
        .or_else(|| {
            // "could not fetch <remote> <branch>, so ..."
            let mut w = detail.split_once("could not fetch ")?.1.split_whitespace();
            let (r, b) = (w.next()?, w.next().unwrap_or("main").trim_end_matches(','));
            Some(format!("{r}/{b}"))
        })
        .or_else(|| {
            // "fetched <remote>, but it has no <branch> branch to judge against."
            let r = detail.split_once("fetched ")?.1.split([',', ' ']).next()?;
            let b = detail
                .split_once("has no ")
                .and_then(|(_, t)| t.split_whitespace().next())
                .unwrap_or("main");
            Some(format!("{r}/{b}"))
        })?;
    let tag = release_tag();
    Some(if at_tag {
        format!("  HEAD is at or on top of {tag}, the release of this goatbuilder, but this checkout's ops/scripts/fresh-source.sh predates the release-tag option, so it was judged against {trunk}.")
    } else {
        format!("  A run goes from a checkout at or on top of {tag} (the release of this goatbuilder), with only its own commits on top, or from one current with {trunk}; this checkout was judged against {trunk}.")
    })
}

/// Run the check for `repo`. `GOAT_DEPLOY_OFFLINE=1` (`--offline`) and an
/// already-pinned `GOAT_FRESH_SOURCE_TRUNK` reach the script through the
/// environment, as they do from the script avenue; so do the overlay and
/// public-layer checkouts of an assembled tree (`GOAT_OVERLAY_DIR`,
/// `GOAT_OVERLAY_TRUNK_REMOTE`, `GOAT_GOATSTUFF_DIR`, `GOAT_GOATRODEO_DIR`)
/// when its marker does not name them.
pub fn check(repo: &Path) -> Result<Fresh> {
    check_with(repo, &[], &[])
}

fn check_with(repo: &Path, set: &[(&str, &str)], unset: &[&str]) -> Result<Fresh> {
    if let Some(m) = marker(repo)? {
        if !repo.join(SOURCE_OF_RECORD).is_file() {
            return Ok(Fresh {
                trunk: m.goatcore_ref.clone(),
                check: Check {
                    name: "fresh-source".into(),
                    ok: false,
                    detail: format!(
                        "GB-065 REFUSE — this tree is assembled ({}) but its goatcore has no {SOURCE_OF_RECORD} to judge it with (contract C3).",
                        m.describe()
                    ),
                    fix: Some("move goatcore.ref to a goatcore commit that carries the check, re-assemble, and run from the new tree".into()),
                },
            });
        }
    }
    let (mut cmd, tag) = command_naming_tag(repo);
    let plain = matches!(marker(repo), Ok(None));
    for (k, v) in set {
        cmd.env(k, v);
    }
    for k in unset {
        cmd.env_remove(k);
    }
    let out = cmd.output().map_err(|e| {
        goat_errors::coded(
            "GB-320",
            format!("could not start ops/scripts/fresh-source.sh: {e}"),
        )
    })?;
    let said = String::from_utf8_lossy(&out.stderr).trim_end().to_string();
    let trunk = String::from_utf8_lossy(&out.stdout).trim().to_string();
    let check = if out.status.success() {
        let detail = if said.is_empty() {
            format!("checkout current with the trunk at {}", short(&trunk))
        } else {
            said.lines()
                .map(|l| l.trim_start_matches("fresh-source: "))
                .collect::<Vec<_>>()
                .join("\n")
        };
        Check {
            name: "fresh-source".into(),
            ok: true,
            detail,
            fix: None,
        }
    } else {
        let fix = said
            .lines()
            .find_map(|l| l.trim_start().strip_prefix("fix: "))
            .unwrap_or("git fetch <trunk remote> main and bring this checkout onto it")
            .to_string();
        let mut detail = said
            .lines()
            .filter(|l| !l.trim_start().starts_with("fix: "))
            .map(|l| l.trim_start_matches("fresh-source: "))
            .collect::<Vec<_>>()
            .join("\n");
        // GB-064 and GB-065 name the rule. A script given the tag names it
        // itself; for any other plain checkout (its script may predate the
        // option) the binary adds the line. An assembled tree's refusal is
        // about its marker's commits, where the tag does not apply: no line.
        let code = detail
            .lines()
            .any(|l| l.starts_with("GB-064 REFUSE") || l.starts_with("GB-065 REFUSE"));
        if code && plain && !tag.named {
            if let Some(line) = rule_line(&detail, tag.at_tag) {
                detail.push('\n');
                detail.push_str(&line);
            }
        }
        Check {
            name: "fresh-source".into(),
            ok: false,
            detail,
            fix: Some(fix),
        }
    };
    Ok(Fresh { trunk, check })
}

/// The commit a driver whose plays each run `ansible-preflight.sh` (federate)
/// hands them in [`TRUNK_ENV`], judged once here as standup and deploy judge
/// it: a checkout at this build's release tag is judged against the tag, which
/// the script in a play is never told. `None` leaves each play to judge for
/// itself, as before: a value the operator already pinned, a check that
/// refused (the plays refuse with the same rule), one that could not run, or an
/// offline run with no cached trunk.
pub fn trunk_for_plays(repo: &Path) -> Option<String> {
    if std::env::var_os(TRUNK_ENV).is_some() {
        return None;
    }
    trunk_of(check(repo))
}

fn trunk_of(f: Result<Fresh>) -> Option<String> {
    match f {
        Ok(f) if !f.refused() && !f.trunk.is_empty() => Some(f.trunk),
        _ => None,
    }
}

/// The release tag of this build: `goatbuilder/v<its version>`. A checkout at
/// it, or on top of it with only its own commits, is the release this
/// goatbuilder is, so it is judged against the tag in place of the trunk's main
/// (doctor's checkout row and C3 alike).
pub fn release_tag() -> String {
    format!("goatbuilder/v{}", env!("CARGO_PKG_VERSION"))
}

/// The marker an assembled tree carries at its root (the overlay's assemble step).
pub const MARKER: &str = ".goat-assembled";
/// The check an assembled tree is judged by, in the tree's own goatcore.
const SOURCE_OF_RECORD: &str = "ops/scripts/lib/source_of_record.py";

/// The public layers an assemble step may copy between goatcore and the
/// overlay, in the order it copies them; the same list as `PUBLIC_LAYERS` in
/// `source_of_record.py`. Marker keys `<name>_ref` and `<name>_path`.
pub const PUBLIC_LAYERS: [&str; 2] = ["goatstuff", "goatrodeo"];

/// One public layer the marker records.
#[derive(Debug, PartialEq, Clone)]
pub struct Layer {
    /// The layer's name (one of `PUBLIC_LAYERS`).
    pub name: String,
    /// The layer commit copied into the tree.
    pub commit: String,
    /// Where that checkout is, when the marker names it.
    pub path: Option<String>,
}

/// What `.goat-assembled` says.
#[derive(Debug, PartialEq, Default)]
pub struct Marker {
    /// The goatcore commit the tree was built from.
    pub goatcore_ref: String,
    /// The overlay commit copied over it; `-dirty` when the overlay had uncommitted changes.
    pub overlay_commit: String,
    /// Where the overlay checkout is, when the marker names it.
    pub overlay_path: Option<String>,
    /// The public layers copied between goatcore and the overlay, in assembly order;
    /// empty when the marker records none.
    pub public: Vec<Layer>,
    /// The ids of the pre-disclosure patches applied (`embargo=<id>/<kind>.patch:<sha256>,…`), sorted.
    pub embargo: Vec<String>,
}

impl Marker {
    /// One line naming what the tree was built from.
    pub fn describe(&self) -> String {
        let mut s = format!("goatcore {}", short(&self.goatcore_ref));
        for l in &self.public {
            s.push_str(&format!(" + {} {}", l.name, short(&l.commit)));
        }
        if !self.embargo.is_empty() {
            s.push_str(&format!(
                " + pre-disclosure patches {}",
                self.embargo.join(", ")
            ));
        }
        s.push_str(&format!(" + overlay {}", short(&self.overlay_commit)));
        s
    }
}

/// Read the marker at `repo`'s root: `None` when there is none (a plain checkout).
pub fn marker(repo: &Path) -> Result<Option<Marker>> {
    let p = repo.join(MARKER);
    if !p.is_file() {
        return Ok(None);
    }
    let text = std::fs::read_to_string(&p)
        .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", p.display())))?;
    parse_marker(&text).map(Some).map_err(|e| {
        goat_errors::coded("GB-259", format!("{MARKER} in {}: {e}", repo.display())).into()
    })
}

fn parse_marker(text: &str) -> Result<Marker> {
    let get = |k: &str| {
        text.lines()
            .filter_map(|l| l.trim().split_once('='))
            .find(|(n, _)| n.trim() == k)
            .map(|(_, v)| v.trim().to_string())
            .filter(|v| !v.is_empty())
    };
    let goatcore_ref = get("goatcore_ref").ok_or_else(|| {
        anyhow::Error::from(goat_errors::coded(
            "GB-259",
            "no goatcore_ref= line".to_string(),
        ))
    })?;
    let overlay_commit = get("overlay_commit").ok_or_else(|| {
        anyhow::Error::from(goat_errors::coded(
            "GB-259",
            "no overlay_commit= line".to_string(),
        ))
    })?;
    let mut embargo: Vec<String> = get("embargo")
        .unwrap_or_default()
        .split(',')
        .filter_map(|e| e.trim().split_once('/').map(|(id, _)| id.to_string()))
        .filter(|id| !id.is_empty())
        .collect();
    embargo.sort();
    embargo.dedup();
    Ok(Marker {
        goatcore_ref,
        overlay_commit,
        overlay_path: get("overlay_path").or_else(|| get("overlay_dir")),
        public: PUBLIC_LAYERS
            .iter()
            .filter_map(|n| {
                get(&format!("{n}_ref")).map(|commit| Layer {
                    name: n.to_string(),
                    commit,
                    path: get(&format!("{n}_path")),
                })
            })
            .collect(),
        embargo,
    })
}

fn short(sha: &str) -> &str {
    if sha.is_empty() {
        "(none cached)"
    } else {
        &sha[..sha.len().min(9)]
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::path::PathBuf;
    use std::process::Command;

    fn git(dir: &Path, args: &[&str]) {
        let st = Command::new("git")
            .current_dir(dir)
            .args(args)
            .env("GIT_AUTHOR_NAME", "t")
            .env("GIT_AUTHOR_EMAIL", "t@t")
            .env("GIT_COMMITTER_NAME", "t")
            .env("GIT_COMMITTER_EMAIL", "t@t")
            .status()
            .unwrap();
        assert!(st.success(), "git {args:?}");
    }

    /// A bare trunk `origin` with ops/ansible and the real script, and a clone of it.
    fn pair(tag: &str) -> (crate::testdir::Held<PathBuf>, PathBuf, PathBuf) {
        let root = crate::testdir::path(&format!("gb-fresh-{tag}-"));
        fs::create_dir_all(&root).unwrap();
        let (bare, a, b) = (root.join("o.git"), root.join("a"), root.join("b"));
        git(&root, &["init", "-q", "--bare", "o.git"]);
        git(&bare, &["symbolic-ref", "HEAD", "refs/heads/main"]);
        git(&root, &["init", "-q", "-b", "main", "a"]);
        fs::create_dir_all(a.join("ops/ansible")).unwrap();
        fs::create_dir_all(a.join("ops/scripts")).unwrap();
        fs::create_dir_all(a.join("docs")).unwrap();
        fs::write(a.join("ops/ansible/x"), "1").unwrap();
        let script =
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts/fresh-source.sh");
        crate::test_support::copied_executable(&script, &a.join("ops/scripts/fresh-source.sh"));
        git(&a, &["add", "-A"]);
        git(&a, &["commit", "-qm", "base"]);
        git(&a, &["remote", "add", "origin", bare.to_str().unwrap()]);
        git(&a, &["push", "-q", "origin", "main"]);
        git(&root, &["clone", "-q", bare.to_str().unwrap(), "b"]);
        (root, a, b)
    }

    // The trunk remote is named on the child, as the hermetic harness names it.
    fn run(b: &Path) -> Fresh {
        check_with(
            b,
            &[("GOAT_ANSIBLE_TRUNK_REMOTE", "origin")],
            &[TRUNK_ENV, "GOAT_DEPLOY_OFFLINE"],
        )
        .unwrap()
    }

    /// A list of commits longer than one pipe buffer: the script prints its
    /// first lines and still reaches its count line and its fix (behind), and
    /// still runs (ahead). Cutting the list with `head` under `pipefail` ended
    /// the script on SIGPIPE before both.
    #[test]
    fn a_long_list_of_commits_keeps_its_count_and_its_fix() {
        let (root, a, b) = pair("long");
        let long = "x".repeat(1000);
        for i in 0..100 {
            fs::write(a.join("ops/ansible/x"), format!("{i}")).unwrap();
            git(&a, &["commit", "-qam", &format!("role change {i} {long}")]);
        }
        git(&a, &["push", "-q", "origin", "main"]);
        let f = run(&b);
        assert!(f.refused());
        assert!(
            f.check.detail.contains("100 commit(s)") && f.check.detail.contains("… and 90 more"),
            "{}",
            f.check.detail
        );
        assert!(
            f.check.detail.contains("would remove on the host"),
            "{}",
            f.check.detail
        );
        assert!(
            f.check
                .fix
                .as_deref()
                .unwrap()
                .contains("pull --ff-only origin main"),
            "{:?}",
            f.check.fix
        );

        git(&b, &["pull", "-q", "--ff-only", "origin", "main"]);
        git(&b, &["checkout", "-qb", "feat"]);
        for i in 0..100 {
            fs::write(b.join("docs-f"), format!("{i}")).unwrap();
            git(&b, &["add", "-A"]);
            git(
                &b,
                &["commit", "-qm", &format!("feature commit {i} {long}")],
            );
        }
        let f = run(&b);
        assert!(!f.refused(), "{}", f.check.detail);
        assert!(
            f.check.detail.contains("100 commit(s)") && f.check.detail.contains("… and 95 more"),
            "{}",
            f.check.detail
        );
        drop(root);
    }

    /// A checkout exactly at this build's release tag (goatbuilder/v<this
    /// version>) is judged against the tag, not main: it runs with main ahead
    /// of it, from a full clone and from a shallow clone of the tag, and offline
    /// against the local tag.
    #[test]
    fn a_checkout_at_this_builds_release_tag_runs_against_the_tag() {
        let (root, a, _b) = pair("reltag");
        let tag = release_commit(&a);
        git(&a, &["push", "-q", "origin", &format!("refs/tags/{tag}")]);
        fs::write(a.join("ops/ansible/x"), "2").unwrap();
        git(&a, &["commit", "-qam", "role change after the release"]);
        git(&a, &["push", "-q", "origin", "main"]);
        let bare = root.join("o.git");

        let full = root.join("full");
        git(&root, &["clone", "-q", bare.to_str().unwrap(), "full"]);
        git(&full, &["checkout", "-q", "--detach", &tag]);
        let head = String::from_utf8(
            Command::new("git")
                .current_dir(&full)
                .args(["rev-parse", "HEAD"])
                .output()
                .unwrap()
                .stdout,
        )
        .unwrap()
        .trim()
        .to_string();
        let f = run(&full);
        assert!(!f.refused(), "{}", f.check.detail);
        assert_eq!(
            f.trunk, head,
            "the tag's commit is the commit the plays are judged against"
        );
        assert!(f.check.detail.contains(&tag), "{}", f.check.detail);
        // federate hands that commit to its plays, whose own script would
        // otherwise judge the tag against main and refuse (GB-064).
        assert_eq!(trunk_of(Ok(run(&full))).as_deref(), Some(head.as_str()));

        let f = check_with(
            &full,
            &[
                ("GOAT_ANSIBLE_TRUNK_REMOTE", "origin"),
                ("GOAT_DEPLOY_OFFLINE", "1"),
            ],
            &[TRUNK_ENV],
        )
        .unwrap();
        assert!(
            !f.refused(),
            "the release tag is an ancestor of the cached main: {}",
            f.check.detail
        );
        assert_eq!(f.trunk, head);

        let url = format!("file://{}", bare.display());
        git(
            &root,
            &[
                "clone", "-q", "--depth", "1", "--branch", &tag, &url, "shallow",
            ],
        );
        let shallow = root.join("shallow");
        let f = run(&shallow);
        assert!(!f.refused(), "{}", f.check.detail);
        assert_eq!(f.trunk, head);

        let f = check_with(
            &shallow,
            &[
                ("GOAT_ANSIBLE_TRUNK_REMOTE", "origin"),
                ("GOAT_DEPLOY_OFFLINE", "1"),
            ],
            &[TRUNK_ENV],
        )
        .unwrap();
        assert!(!f.refused(), "{}", f.check.detail);
        assert_eq!(f.trunk, head);
        assert!(
            f.check.detail.contains(&tag) && f.check.detail.contains("OFFLINE"),
            "{}",
            f.check.detail
        );
        drop(root);
    }

    /// A checkout of this build's release tag with the operator's own commit
    /// on top (a site's spire.yml, as the federation page's step 3 has the
    /// reader commit) is judged against the tag, not main: the binary names
    /// the tag, the script accepts HEAD on top of it, warns naming the commit,
    /// and hands the tag's commit to the plays, whose pinned check then sees
    /// nothing missing. Offline the same. A checkout whose history does not
    /// hold the tag is still refused when behind, and so is one that went past
    /// the tag along main (its commits on top are main's, not its own).
    #[test]
    fn a_checkout_on_top_of_this_builds_release_tag_runs_against_the_tag() {
        let (root, a, _b) = pair("reltag-ontop");
        let tag = release_commit(&a);
        git(
            &a,
            &["push", "-q", "origin", "main", &format!("refs/tags/{tag}")],
        );
        fs::write(a.join("ops/ansible/x"), "2").unwrap();
        git(&a, &["commit", "-qam", "role change after the release"]);
        git(&a, &["push", "-q", "origin", "main"]);
        let bare = root.join("o.git");

        let full = root.join("full");
        git(&root, &["clone", "-q", bare.to_str().unwrap(), "full"]);
        git(&full, &["checkout", "-q", "--detach", &tag]);
        let tag_sha = head(&full);
        commit_file(
            &full,
            "ops/ansible/group_vars/alder_hosts/spire.yml",
            "spire_federation_enabled: true\n",
            "alder: publish the SPIRE bundle endpoint",
        );
        assert!(
            command(&full).line().contains("--release-tag"),
            "{}",
            command(&full).line()
        );
        let f = run(&full);
        assert!(!f.refused(), "{}", f.check.detail);
        assert_eq!(
            f.trunk, tag_sha,
            "the tag's commit is the commit the plays are judged against"
        );
        assert!(
            f.check
                .detail
                .contains(&format!("on top of the release tag {tag}")),
            "{}",
            f.check.detail
        );
        assert!(
            f.check.detail.contains("WARN")
                && f.check
                    .detail
                    .contains("alder: publish the SPIRE bundle endpoint"),
            "{}",
            f.check.detail
        );
        assert_eq!(trunk_of(Ok(run(&full))).as_deref(), Some(tag_sha.as_str()));
        // A play's own check, under the pinned trunk: nothing missing.
        let o = Command::new(full.join("ops/scripts/fresh-source.sh"))
            .args(["--repo", full.to_str().unwrap(), "--quiet"])
            .env("GOAT_ANSIBLE_TRUNK_REMOTE", "origin")
            .env(TRUNK_ENV, &tag_sha)
            .env_remove("GOAT_DEPLOY_OFFLINE")
            .output()
            .unwrap();
        assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stderr));

        let f = check_with(
            &full,
            &[
                ("GOAT_ANSIBLE_TRUNK_REMOTE", "origin"),
                ("GOAT_DEPLOY_OFFLINE", "1"),
            ],
            &[TRUNK_ENV],
        )
        .unwrap();
        assert!(!f.refused(), "offline: {}", f.check.detail);
        assert_eq!(f.trunk, tag_sha);

        // From a shallow clone of the tag, the same.
        let url = format!("file://{}", bare.display());
        git(
            &root,
            &[
                "clone", "-q", "--depth", "1", "--branch", &tag, &url, "shallow",
            ],
        );
        let shallow = root.join("shallow");
        commit_file(
            &shallow,
            "ops/ansible/group_vars/alder_hosts/spire.yml",
            "spire_federation_enabled: true\n",
            "alder: publish the SPIRE bundle endpoint",
        );
        let f = run(&shallow);
        assert!(!f.refused(), "shallow: {}", f.check.detail);
        assert_eq!(f.trunk, tag_sha);

        // Past the tag along main, behind origin/main: judged against main.
        let along = root.join("along");
        git(&root, &["clone", "-q", bare.to_str().unwrap(), "along"]);
        fs::write(a.join("docs/n"), "n").unwrap();
        git(&a, &["add", "-A"]);
        git(&a, &["commit", "-qm", "docs after the role change"]);
        git(&a, &["push", "-q", "origin", "main"]);
        fs::write(a.join("ops/ansible/x"), "3").unwrap();
        git(&a, &["commit", "-qam", "second role change"]);
        git(&a, &["push", "-q", "origin", "main"]);
        git(&along, &["fetch", "-q", "origin"]);
        git(&along, &["checkout", "-q", "--detach", "origin/main~1"]);
        let f = run(&along);
        assert!(
            f.refused()
                && f.check.detail.contains("GB-064")
                && f.check.detail.contains("second role change"),
            "{}",
            f.check.detail
        );

        // A checkout whose history does not hold the tag, behind: refused.
        let beside = root.join("beside");
        git(&root, &["clone", "-q", bare.to_str().unwrap(), "beside"]);
        git(
            &beside,
            &["checkout", "-q", "--detach", &format!("{tag}~1")],
        );
        commit_file(
            &beside,
            "ops/ansible/group_vars/alder_hosts/spire.yml",
            "x\n",
            "beside the release",
        );
        assert!(
            !command(&beside).line().contains("--release-tag"),
            "{}",
            command(&beside).line()
        );
        let f = run(&beside);
        assert!(
            f.refused() && f.check.detail.contains("GB-064"),
            "{}",
            f.check.detail
        );
        assert!(
            f.check.detail.contains("at or on top of"),
            "{}",
            f.check.detail
        );
        drop(root);
    }

    /// A release checkout of this build's tag carrying one role, with main one
    /// role change past the tag: (root, the checkout, the tag, the tag's commit).
    fn release_checkout_with_a_role(
        name: &str,
    ) -> (crate::testdir::Held<PathBuf>, PathBuf, String, String) {
        let (root, a, _b) = pair(name);
        fs::create_dir_all(a.join("ops/ansible/roles/spire/tasks")).unwrap();
        fs::write(
            a.join("ops/ansible/roles/spire/tasks/main.yml"),
            "- name: as released\n",
        )
        .unwrap();
        fs::create_dir_all(a.join("ops/ansible/group_vars")).unwrap();
        fs::write(
            a.join("ops/ansible/group_vars/all.yml"),
            "island_write_classes: []\n",
        )
        .unwrap();
        let tag = release_commit(&a);
        git(
            &a,
            &["push", "-q", "origin", "main", &format!("refs/tags/{tag}")],
        );
        fs::write(a.join("ops/ansible/x"), "2").unwrap();
        git(&a, &["commit", "-qam", "role change after the release"]);
        git(&a, &["push", "-q", "origin", "main"]);
        let full = root.join("full");
        git(
            &root,
            &["clone", "-q", root.join("o.git").to_str().unwrap(), "full"],
        );
        git(&full, &["checkout", "-q", "--detach", &tag]);
        let tag_sha = head(&full);
        (root, full, tag, tag_sha)
    }

    /// A release checkout with its own config, as a goatlite and its federation
    /// write it (every kind of file the round 4 checkouts carried past the tag
    /// under ops/ansible and ops/pins), committed, modified or untracked, runs
    /// against the tag.
    #[test]
    fn on_the_release_tag_the_sites_own_config_runs_against_the_tag() {
        let (root, full, _tag, tag_sha) = release_checkout_with_a_role("reltag-site");
        let site = [
            "ops/ansible/group_vars/.groupvars-parity.yaml",
            "ops/ansible/group_vars/alder_hosts/spire.yml",
            "ops/ansible/group_vars/alder_hosts/vars.yml",
            "ops/ansible/group_vars/alder_hosts/pins.yml",
            "ops/ansible/inventory/doors-groupvars.ini",
            "ops/ansible/inventory/doors.ini",
            "ops/ansible/inventory/doors.yaml",
            "ops/ansible/inventory/mgmt-hosts.ini",
            "ops/ansible/netbird_acl_matrix.yml",
            "ops/ansible/netbird_acl_taxonomy.yml",
            "ops/pins/lite-pins.yaml",
        ];
        for f in site {
            fs::create_dir_all(full.join(f).parent().unwrap()).unwrap();
            fs::write(full.join(f), "site\n").unwrap();
        }
        git(&full, &["add", "-A"]);
        git(
            &full,
            &[
                "commit",
                "-qm",
                "alder: the goatlite render and the bundle endpoint",
            ],
        );
        fs::write(
            full.join("ops/ansible/group_vars/all.yml"),
            "island_write_classes: []\npeering_wg_fips_waived_reason: \"rehearsal\"\n",
        )
        .unwrap();
        for f in [
            "ops/ansible/group_vars/alder_hosts/peerings.yml",
            "ops/ansible/group_vars/birch_core/peering-values.yml",
            "ops/ansible/group_vars/birch_edge/switches.yml",
            "ops/ansible/inventory/peering-edges.ini",
        ] {
            fs::create_dir_all(full.join(f).parent().unwrap()).unwrap();
            fs::write(full.join(f), "allocated\n").unwrap();
        }
        let f = run(&full);
        assert!(!f.refused(), "the site's own config: {}", f.check.detail);
        assert_eq!(f.trunk, tag_sha);
        drop(root);
    }

    /// On the release tag, a role edited by hand, uncommitted or committed, or a
    /// file the tag does not have beside the roles, is refused with GB-064,
    /// naming it, with the fix of putting it back as the tag has it, never a
    /// rebase onto main. Put back, the checkout runs.
    #[test]
    fn on_the_release_tag_an_upstream_file_that_differs_is_refused() {
        let (root, full, tag, _tag_sha) = release_checkout_with_a_role("reltag-upstream");
        commit_file(
            &full,
            "ops/ansible/group_vars/alder_hosts/spire.yml",
            "spire_federation_enabled: true\n",
            "alder: publish the SPIRE bundle endpoint",
        );
        let role = "ops/ansible/roles/spire/tasks/main.yml";
        fs::write(full.join(role), "- name: changed by hand\n").unwrap();
        let f = run(&full);
        assert!(
            f.refused() && f.check.detail.contains("GB-064") && f.check.detail.contains(role),
            "uncommitted: {}",
            f.check.detail
        );
        assert!(
            f.check.detail.contains("differ from the release tag"),
            "{}",
            f.check.detail
        );
        let fix = f.check.fix.clone().unwrap();
        assert!(
            fix.contains(&format!("checkout {tag} -- {role}")) && !fix.contains("rebase"),
            "{fix}"
        );

        git(
            &full,
            &[
                "commit",
                "-qam",
                "alder: a role changed on the release checkout",
            ],
        );
        let f = run(&full);
        assert!(
            f.refused() && f.check.detail.contains("GB-064") && f.check.detail.contains(role),
            "committed: {}",
            f.check.detail
        );
        let fix = f.check.fix.clone().unwrap();
        assert!(
            fix.contains(&format!("checkout {tag} -- {role}")) && !fix.contains("rebase"),
            "{fix}"
        );

        git(&full, &["checkout", &tag, "--", role]);
        let f = run(&full);
        assert!(!f.refused(), "put back: {}", f.check.detail);

        let extra = "ops/ansible/roles/spire/tasks/extra.yml";
        fs::write(full.join(extra), "- name: new\n").unwrap();
        let f = run(&full);
        assert!(
            f.refused() && f.check.detail.contains(extra),
            "untracked: {}",
            f.check.detail
        );
        assert!(
            f.check
                .fix
                .as_deref()
                .unwrap()
                .contains(&format!("remove what {tag} does not have: {extra}")),
            "{:?}",
            f.check.fix
        );
        drop(root);
    }

    /// ops/pins/fleet-pins.yaml is the site's only in part: tutorial 01 adds the
    /// goatnet's row under `goatnets:` and its `deviations:` under a component.
    /// Those changes run against the tag; a component's image changed is
    /// refused, naming the file, and the fix keeps the site's keys. Compared as
    /// YAML where PyYAML is installed (else byte for byte, which refuses both).
    #[test]
    fn on_the_release_tag_fleet_pins_differs_only_in_the_sites_keys() {
        let (root, a, _b) = pair("reltag-fleetpins");
        let pins = "ops/pins/fleet-pins.yaml";
        fs::create_dir_all(a.join("ops/pins")).unwrap();
        fs::write(a.join(pins), "goatnets: {}\ncomponents:\n  spire:\n    var: spire_image\n    image: spire@sha256:aa\n").unwrap();
        let tag = release_commit(&a);
        git(
            &a,
            &["push", "-q", "origin", "main", &format!("refs/tags/{tag}")],
        );
        fs::write(a.join("ops/ansible/x"), "2").unwrap();
        git(&a, &["commit", "-qam", "role change after the release"]);
        git(&a, &["push", "-q", "origin", "main"]);
        let full = root.join("full");
        git(
            &root,
            &["clone", "-q", root.join("o.git").to_str().unwrap(), "full"],
        );
        git(&full, &["checkout", "-q", "--detach", &tag]);

        fs::write(full.join(pins), "goatnets:\n  alder:\n    members: [alder_hosts]\ncomponents:\n  spire:\n    var: spire_image\n    image: spire@sha256:aa\n    deviations:\n      alder: {absent: true, reason: not run here}\n").unwrap();
        let yaml = Command::new("python3")
            .args(["-c", "import yaml"])
            .status()
            .is_ok_and(|s| s.success());
        let f = run(&full);
        if yaml {
            assert!(
                !f.refused(),
                "the goatnet's row and deviations: {}",
                f.check.detail
            );
        } else {
            assert!(
                f.refused() && f.check.detail.contains(pins),
                "without PyYAML, byte for byte: {}",
                f.check.detail
            );
        }

        fs::write(full.join(pins), "goatnets:\n  alder:\n    members: [alder_hosts]\ncomponents:\n  spire:\n    var: spire_image\n    image: spire@sha256:bb\n").unwrap();
        let f = run(&full);
        assert!(
            f.refused() && f.check.detail.contains("GB-064") && f.check.detail.contains(pins),
            "an image changed: {}",
            f.check.detail
        );
        let fix = f.check.fix.clone().unwrap();
        assert!(
            fix.contains("keep only the goatnets: rows")
                && !fix.contains(&format!("checkout {tag} --"))
                && !fix.contains("rebase"),
            "{fix}"
        );
        drop(root);
    }

    /// A checkout behind main hands the plays nothing: each play's own check
    /// refuses it, with the rule, as before.
    #[test]
    fn a_refused_checkout_hands_the_plays_no_trunk() {
        let (root, a, b) = pair("behind");
        fs::write(a.join("ops/ansible/x"), "2").unwrap();
        git(&a, &["commit", "-qam", "role change"]);
        git(&a, &["push", "-q", "origin", "main"]);
        let f = run(&b);
        assert!(f.refused(), "{}", f.check.detail);
        assert_eq!(trunk_of(Ok(f)), None);
        drop(root);
    }

    /// The release commit, as a release makes it: this build's version in
    /// crates/goatbuilder/Cargo.toml, tagged (annotated) with this build's
    /// release tag. Returns the tag.
    fn release_commit(a: &Path) -> String {
        fs::create_dir_all(a.join("crates/goatbuilder")).unwrap();
        fs::write(
            a.join("crates/goatbuilder/Cargo.toml"),
            format!(
                "[package]\nname = \"goatbuilder\"\nversion = \"{}\"\n",
                env!("CARGO_PKG_VERSION")
            ),
        )
        .unwrap();
        git(a, &["add", "-A"]);
        git(a, &["commit", "-qm", "release"]);
        let tag = release_tag();
        git(a, &["tag", "-a", "-m", "release", &tag]);
        tag
    }

    /// A fresh-source.sh from before `--release-tag`: its argument loop
    /// refuses any option it does not know (exit 2), as the old script did.
    /// The same older argument loop, refusing as behind origin/main.
    const OLDER_REFUSING: &str = "#!/usr/bin/env bash\nset -euo pipefail\nwhile [ $# -gt 0 ]; do\n  case \"$1\" in\n    --repo|--remote) shift 2 ;;\n    --offline|--quiet) shift ;;\n    *) echo \"fresh-source: unknown argument $1\" >&2; exit 2 ;;\n  esac\ndone\necho \"fresh-source: GB-064 REFUSE — this checkout is behind origin/main in what a deploy reads (ops/ansible ops/pins); refusing before any host is touched (contract C3).\" >&2\nexit 1\n";

    const OLDER_SCRIPT: &str = "#!/usr/bin/env bash\nset -euo pipefail\nREPO=.\nwhile [ $# -gt 0 ]; do\n  case \"$1\" in\n    --repo) REPO=\"$2\"; shift 2 ;;\n    --remote) shift 2 ;;\n    --offline|--quiet) shift ;;\n    *) echo \"fresh-source: unknown argument $1\" >&2; exit 2 ;;\n  esac\ndone\ngit -C \"$REPO\" rev-parse HEAD\n";

    /// The binary runs the checkout's own script. A checkout whose script
    /// predates `--release-tag` (an assembled tree whose goatcore.ref is older
    /// than this build, or a plain checkout) runs as it ran before: the
    /// argument is passed only to a checkout exactly at this build's release
    /// tag, whose script knows it.
    #[test]
    fn a_checkout_whose_script_predates_the_release_tag_option_runs_as_before() {
        let (root, _a, b) = pair("reltag-older");
        crate::test_support::executable(&b.join("ops/scripts/fresh-source.sh"), OLDER_SCRIPT);
        let f = run(&b);
        assert!(!f.refused(), "{}", f.check.detail);
        assert!(
            !command(&b).line().contains("--release-tag"),
            "{}",
            command(&b).line()
        );

        // An assembled tree: the marker, and the source-of-record check it names.
        let head = String::from_utf8(
            Command::new("git")
                .current_dir(&b)
                .args(["rev-parse", "HEAD"])
                .output()
                .unwrap()
                .stdout,
        )
        .unwrap()
        .trim()
        .to_string();
        fs::write(
            b.join(MARKER),
            format!(
                "goatcore_ref={head}\noverlay_commit=0123456789abcdef0123456789abcdef01234567\n"
            ),
        )
        .unwrap();
        fs::create_dir_all(b.join("ops/scripts/lib")).unwrap();
        fs::write(b.join(SOURCE_OF_RECORD), "").unwrap();
        let f = run(&b);
        assert!(!f.refused(), "assembled: {}", f.check.detail);
        drop(root);
    }

    /// The release tag that exists today was cut before `--release-tag`: a
    /// checkout exactly at a tag of this build's name whose own script does
    /// not take the option is judged as main judges it (no argument, no exit
    /// 2), plain and assembled.
    #[test]
    fn a_checkout_at_the_tag_whose_script_predates_the_option_is_judged_as_on_main() {
        let (root, a, _b) = pair("reltag-oldtag");
        crate::test_support::executable(&a.join("ops/scripts/fresh-source.sh"), OLDER_SCRIPT);
        let tag = release_commit(&a);
        git(
            &a,
            &["push", "-q", "origin", "main", &format!("refs/tags/{tag}")],
        );
        git(
            &root,
            &["clone", "-q", root.join("o.git").to_str().unwrap(), "full"],
        );
        let full = root.join("full");
        git(&full, &["checkout", "-q", "--detach", &tag]);
        assert!(at_release_tag(&full));
        assert!(
            !command(&full).line().contains("--release-tag"),
            "{}",
            command(&full).line()
        );
        let f = run(&full);
        assert!(!f.refused(), "{}", f.check.detail);

        let head = String::from_utf8(
            Command::new("git")
                .current_dir(&full)
                .args(["rev-parse", "HEAD"])
                .output()
                .unwrap()
                .stdout,
        )
        .unwrap()
        .trim()
        .to_string();
        fs::write(
            full.join(MARKER),
            format!(
                "goatcore_ref={head}\noverlay_commit=0123456789abcdef0123456789abcdef01234567\n"
            ),
        )
        .unwrap();
        fs::create_dir_all(full.join("ops/scripts/lib")).unwrap();
        fs::write(full.join(SOURCE_OF_RECORD), "").unwrap();
        assert!(
            !command(&full).line().contains("--release-tag"),
            "{}",
            command(&full).line()
        );
        let f = run(&full);
        assert!(!f.refused(), "assembled: {}", f.check.detail);
        drop(root);
    }

    /// At the tag with a script from before the option, a refusal says HEAD is
    /// at the tag and why it was judged against main, not that a run goes from
    /// the tag; off the tag, the same script's refusal names the rule.
    #[test]
    fn at_the_tag_with_a_script_from_before_the_option_the_refusal_says_why() {
        let (root, a, _b) = pair("reltag-oldrefuse");
        crate::test_support::executable(&a.join("ops/scripts/fresh-source.sh"), OLDER_REFUSING);
        let tag = release_commit(&a);
        let f = run(&a);
        assert!(
            f.refused() && f.check.detail.contains("GB-064"),
            "{}",
            f.check.detail
        );
        assert!(
            f.check
                .detail
                .contains(&format!("HEAD is at or on top of {tag}"))
                && f.check.detail.contains("predates the release-tag option"),
            "{}",
            f.check.detail
        );
        assert!(
            !f.check
                .detail
                .contains("A run goes from a checkout at or on top of"),
            "{}",
            f.check.detail
        );

        // A checkout whose history does not hold the tag: the rule.
        git(&a, &["checkout", "-q", "--detach", "HEAD~1"]);
        crate::test_support::executable(&a.join("ops/scripts/fresh-source.sh"), OLDER_REFUSING);
        fs::write(a.join("ops/ansible/x"), "3").unwrap();
        git(&a, &["commit", "-qam", "beside the release"]);
        let f = run(&a);
        assert!(
            f.refused()
                && f.check
                    .detail
                    .contains("A run goes from a checkout at or on top of"),
            "{}",
            f.check.detail
        );
        assert!(
            !f.check.detail.contains("predates the release-tag option"),
            "{}",
            f.check.detail
        );
        drop(root);
    }

    /// An assembled tree is judged by its marker's commits, never by the tag:
    /// at the tag, with a script that takes the option, it gets no argument,
    /// and its refusals carry no line about the release tag.
    #[test]
    fn an_assembled_tree_at_the_tag_gets_no_release_tag_and_no_rule_line() {
        let (root, a, _b) = pair("reltag-assembled");
        let tag = release_commit(&a);
        git(
            &a,
            &["push", "-q", "origin", "main", &format!("refs/tags/{tag}")],
        );
        git(
            &root,
            &["clone", "-q", root.join("o.git").to_str().unwrap(), "full"],
        );
        let full = root.join("full");
        git(&full, &["checkout", "-q", "--detach", &tag]);
        let head = String::from_utf8(
            Command::new("git")
                .current_dir(&full)
                .args(["rev-parse", "HEAD"])
                .output()
                .unwrap()
                .stdout,
        )
        .unwrap()
        .trim()
        .to_string();
        fs::write(
            full.join(MARKER),
            format!(
                "goatcore_ref={head}\noverlay_commit=0123456789abcdef0123456789abcdef01234567\n"
            ),
        )
        .unwrap();
        fs::create_dir_all(full.join("ops/scripts/lib")).unwrap();
        // The source-of-record check refuses as it does for an overlay behind its trunk.
        fs::write(full.join(SOURCE_OF_RECORD), "import sys\nsys.stderr.write(\"fresh-source: GB-064 REFUSE \\u2014 this tree's overlay commit 0123456 is behind the overlay's origin/main in what a deploy reads\\n\")\nsys.exit(1)\n").unwrap();
        assert!(
            !command(&full).line().contains("--release-tag"),
            "{}",
            command(&full).line()
        );
        let f = run(&full);
        assert!(
            f.refused() && f.check.detail.contains("GB-064"),
            "{}",
            f.check.detail
        );
        assert!(
            !f.check.detail.contains("(the release of this goatbuilder)"),
            "{}",
            f.check.detail
        );
        drop(root);
    }

    /// The rule line follows from the refusal, not from what the commits it
    /// lists are called: a listed commit whose subject names the tag does not
    /// hide it.
    #[test]
    fn a_listed_commit_naming_the_tag_does_not_hide_the_rule_line() {
        let (root, a, b) = pair("reltag-subject");
        fs::write(a.join("ops/ansible/x"), "2").unwrap();
        git(
            &a,
            &[
                "commit",
                "-qam",
                &format!("docs(gate): row measured against {}", release_tag()),
            ],
        );
        git(&a, &["push", "-q", "origin", "main"]);
        let f = run(&b);
        assert!(
            f.refused() && f.check.detail.contains("GB-064"),
            "{}",
            f.check.detail
        );
        assert!(
            f.check.detail.contains("(the release of this goatbuilder)"),
            "{}",
            f.check.detail
        );
        drop(root);
    }

    /// Offline, a hand-made annotated tag of this build's name on an older
    /// main commit (on the cached main, but not the release: its Cargo.toml
    /// is not at this version) is refused as the same HEAD without a tag is.
    #[test]
    fn offline_a_hand_made_tag_on_an_older_main_commit_is_refused() {
        let (root, a, b) = pair("reltag-oldmain");
        fs::write(a.join("ops/ansible/x"), "2").unwrap();
        git(&a, &["commit", "-qam", "role change on main"]);
        git(&a, &["push", "-q", "origin", "main"]);
        git(&b, &["fetch", "-q", "origin"]);
        git(&b, &["checkout", "-q", "--detach"]);
        git(&b, &["tag", "-a", "-m", "made by hand", &release_tag()]);
        let f = check_with(
            &b,
            &[
                ("GOAT_ANSIBLE_TRUNK_REMOTE", "origin"),
                ("GOAT_DEPLOY_OFFLINE", "1"),
            ],
            &[TRUNK_ENV],
        )
        .unwrap();
        assert!(
            f.refused() && f.check.detail.contains("GB-064"),
            "{}",
            f.check.detail
        );
        drop(root);
    }

    /// `--release-tag` with no value is a usage error that says so.
    #[test]
    fn the_release_tag_option_with_no_value_says_so() {
        let (root, _a, b) = pair("reltag-novalue");
        let o = Command::new(b.join("ops/scripts/fresh-source.sh"))
            .args(["--repo", b.to_str().unwrap(), "--release-tag"])
            .output()
            .unwrap();
        let err = String::from_utf8_lossy(&o.stderr);
        assert_eq!(o.status.code(), Some(2), "{err}");
        assert!(
            err.contains("--release-tag needs a value") && !err.contains("unbound variable"),
            "{err}"
        );
        drop(root);
    }

    /// The script run with no tag argument: what the script avenue and the
    /// binary's child plays start.
    fn script_alone(b: &Path, env: &[(&str, &str)]) -> std::process::Output {
        let mut c = Command::new(b.join("ops/scripts/fresh-source.sh"));
        c.args(["--repo", b.to_str().unwrap()])
            .env("GOAT_ANSIBLE_TRUNK_REMOTE", "origin")
            .env_remove(TRUNK_ENV)
            .env_remove("GOAT_DEPLOY_OFFLINE");
        for (k, v) in env {
            c.env(k, v);
        }
        c.output().unwrap()
    }

    /// The release tag reaches the script only as the argument the binary
    /// adds: a variable in the operator's environment widens nothing, so the
    /// script avenue and every child play stay judged against main.
    #[test]
    fn the_release_tag_comes_from_the_binary_not_the_environment() {
        let (root, a, _b) = pair("reltag-env");
        let tag = release_tag();
        git(&a, &["tag", "-a", "-m", "release", &tag]);
        git(&a, &["push", "-q", "origin", &format!("refs/tags/{tag}")]);
        fs::write(a.join("ops/ansible/x"), "2").unwrap();
        git(&a, &["commit", "-qam", "role change after the release"]);
        git(&a, &["push", "-q", "origin", "main"]);
        git(
            &root,
            &["clone", "-q", root.join("o.git").to_str().unwrap(), "full"],
        );
        let full = root.join("full");
        git(&full, &["checkout", "-q", "--detach", &tag]);
        for var in ["GOAT_FRESH_SOURCE_RELEASE_TAG", "GOAT_RELEASE_TAG"] {
            let o = script_alone(&full, &[(var, tag.as_str())]);
            assert_eq!(
                o.status.code(),
                Some(1),
                "{var} exported: {}",
                String::from_utf8_lossy(&o.stderr)
            );
            assert!(
                String::from_utf8_lossy(&o.stderr).contains("GB-064"),
                "{}",
                String::from_utf8_lossy(&o.stderr)
            );
        }
        drop(root);
    }

    /// Offline, only the release tag passes: an annotated tag whose commit is
    /// on the cached main. A local tag of that name on a commit off main (a
    /// lightweight one, or an annotated one) is refused as the same HEAD
    /// without a tag is.
    #[test]
    fn offline_a_local_tag_off_main_is_refused() {
        let (root, a, b) = pair("reltag-forged");
        let tag = release_tag();
        fs::write(a.join("ops/ansible/x"), "2").unwrap();
        git(&a, &["commit", "-qam", "role change on main"]);
        git(&a, &["push", "-q", "origin", "main"]);
        // b is behind main and makes a commit of its own, off main.
        fs::write(b.join("ops/ansible/y"), "local").unwrap();
        git(&b, &["add", "-A"]);
        git(&b, &["commit", "-qm", "local change"]);
        git(&b, &["fetch", "-q", "origin"]);
        git(&b, &["checkout", "-q", "--detach"]);
        let offline = |b: &Path| {
            check_with(
                b,
                &[
                    ("GOAT_ANSIBLE_TRUNK_REMOTE", "origin"),
                    ("GOAT_DEPLOY_OFFLINE", "1"),
                ],
                &[TRUNK_ENV],
            )
            .unwrap()
        };
        for annotated in [false, true] {
            if annotated {
                git(&b, &["tag", "-f", "-a", "-m", "not the release", &tag]);
            } else {
                git(&b, &["tag", "-f", &tag]);
            }
            let f = offline(&b);
            assert!(
                f.refused() && f.check.detail.contains("GB-064"),
                "annotated={annotated}: {}",
                f.check.detail
            );
        }
        drop(root);
    }

    /// The trunk remote does not answer: the refusal says the tag could not be
    /// checked, not that HEAD is neither.
    #[test]
    fn an_unreachable_remote_says_the_tag_could_not_be_checked() {
        let (root, a, _b) = pair("reltag-down");
        let tag = release_tag();
        git(&a, &["tag", "-a", "-m", "release", &tag]);
        git(&a, &["push", "-q", "origin", &format!("refs/tags/{tag}")]);
        git(
            &root,
            &["clone", "-q", root.join("o.git").to_str().unwrap(), "full"],
        );
        let full = root.join("full");
        git(&full, &["checkout", "-q", "--detach", &tag]);
        git(
            &full,
            &[
                "remote",
                "set-url",
                "origin",
                root.join("gone.git").to_str().unwrap(),
            ],
        );
        let f = run(&full);
        assert!(
            f.refused() && f.check.detail.contains("GB-065"),
            "{}",
            f.check.detail
        );
        assert!(
            f.check.detail.contains(&tag) && f.check.detail.contains("could not be checked"),
            "{}",
            f.check.detail
        );
        assert!(!f.check.detail.contains("is neither"), "{}", f.check.detail);
        drop(root);
    }

    /// The rule line names the trunk branch the script judged against, main or
    /// the one GOAT_ANSIBLE_TRUNK_BRANCH named, in both GB-065 wordings.
    #[test]
    fn the_rule_line_names_the_trunk_branch() {
        let cases = [
            ("fresh-source: GB-065 REFUSE — could not fetch origin main, so this checkout", "origin/main"),
            ("fresh-source: GB-065 REFUSE — could not fetch mirror deploy, so this checkout", "mirror/deploy"),
            ("fresh-source: GB-065 REFUSE — fetched origin, but it has no main branch to judge against.", "origin/main"),
            ("fresh-source: GB-065 REFUSE — fetched mirror, but it has no deploy branch to judge against.", "mirror/deploy"),
        ];
        for (detail, trunk) in cases {
            let line = rule_line(detail, false).unwrap();
            assert!(
                line.contains(&format!("current with {trunk};")),
                "{detail} -> {line}"
            );
        }
    }

    /// Any other tag is judged as before, and the refusal names the rule: the
    /// release tag equal to this build's version, or current main.
    #[test]
    fn a_checkout_at_another_tag_is_refused_naming_the_rule() {
        let (root, a, _b) = pair("othertag");
        let other = "goatbuilder/v0.0.1";
        git(&a, &["tag", "-a", "-m", "release", other]);
        git(&a, &["push", "-q", "origin", &format!("refs/tags/{other}")]);
        fs::write(a.join("ops/ansible/x"), "2").unwrap();
        git(&a, &["commit", "-qam", "role change after the release"]);
        git(&a, &["push", "-q", "origin", "main"]);
        let bare = root.join("o.git");

        git(&root, &["clone", "-q", bare.to_str().unwrap(), "full"]);
        let full = root.join("full");
        git(&full, &["checkout", "-q", "--detach", other]);
        let f = run(&full);
        assert!(
            f.refused() && f.check.detail.contains("GB-064"),
            "{}",
            f.check.detail
        );
        assert!(
            f.check.detail.contains(&release_tag())
                && f.check.detail.contains("current with origin/main"),
            "{}",
            f.check.detail
        );

        let url = format!("file://{}", bare.display());
        git(
            &root,
            &[
                "clone", "-q", "--depth", "1", "--branch", other, &url, "shallow",
            ],
        );
        let f = run(&root.join("shallow"));
        assert!(
            f.refused() && f.check.detail.contains("GB-065"),
            "{}",
            f.check.detail
        );
        assert!(
            f.check.detail.contains(&release_tag())
                && f.check.detail.contains("current with origin/main"),
            "{}",
            f.check.detail
        );
        drop(root);
    }

    #[test]
    fn current_runs_behind_refuses_ahead_warns() {
        let (root, a, b) = pair("c3");
        let f = run(&b);
        assert!(!f.refused(), "{}", f.check.detail);
        assert_eq!(f.trunk.len(), 40);

        // The trunk gains a role change this checkout lacks: refused, GB-064, with the command.
        fs::write(a.join("ops/ansible/x"), "2").unwrap();
        git(&a, &["commit", "-qam", "role change"]);
        git(&a, &["push", "-q", "origin", "main"]);
        let f = run(&b);
        assert!(f.refused());
        assert!(
            f.check.detail.contains("GB-064") && f.check.detail.contains("role change"),
            "{}",
            f.check.detail
        );
        assert!(f
            .check
            .fix
            .as_deref()
            .unwrap()
            .contains("pull --ff-only origin main"));

        // Brought current, then a branch with its own commit: runs, and names it.
        git(&b, &["pull", "-q", "--ff-only", "origin", "main"]);
        git(&b, &["checkout", "-qb", "feat"]);
        fs::create_dir_all(b.join("docs")).unwrap();
        fs::write(b.join("docs/f"), "f").unwrap();
        git(&b, &["add", "-A"]);
        git(&b, &["commit", "-qm", "feature commit"]);
        let f = run(&b);
        assert!(!f.refused());
        assert!(
            f.check.detail.contains("WARN") && f.check.detail.contains("feature commit"),
            "{}",
            f.check.detail
        );

        // A trunk change outside what a deploy reads does not block a branch.
        fs::create_dir_all(a.join("docs")).unwrap();
        fs::write(a.join("docs/d"), "d").unwrap();
        git(&a, &["add", "-A"]);
        git(&a, &["commit", "-qm", "docs only"]);
        git(&a, &["push", "-q", "origin", "main"]);
        assert!(!run(&b).refused());

        // The trunk cannot be fetched: refused, GB-065, naming --offline.
        git(&b, &["remote", "set-url", "origin", "/nonexistent/o.git"]);
        let f = run(&b);
        assert!(f.refused());
        assert!(
            f.check.detail.contains("GB-065") && f.check.detail.contains("--offline"),
            "{}",
            f.check.detail
        );
        let _ = fs::remove_dir_all(root);
    }

    fn head(dir: &Path) -> String {
        let out = Command::new("git")
            .arg("-C")
            .arg(dir)
            .args(["rev-parse", "HEAD"])
            .output()
            .unwrap();
        String::from_utf8_lossy(&out.stdout).trim().to_string()
    }

    fn commit_file(dir: &Path, rel: &str, body: &str, msg: &str) {
        let f = dir.join(rel);
        fs::create_dir_all(f.parent().unwrap()).unwrap();
        fs::write(f, body).unwrap();
        git(dir, &["add", "-A"]);
        git(dir, &["commit", "-qm", msg]);
    }

    const OVERLAY_DIR_ENV: &str = "GOAT_OVERLAY_DIR";
    const OVERLAY_REMOTE_ENV: &str = "GOAT_OVERLAY_TRUNK_REMOTE";

    /// An overlay trunk (bare), two overlay checkouts of it, and an assembled
    /// tree: a goatcore commit carrying the real check scripts, with the
    /// overlay's goatcore.ref and the marker beside it.
    fn assembled_fixture(tag: &str) -> (crate::testdir::Held<PathBuf>, PathBuf, PathBuf, PathBuf) {
        let root = crate::testdir::path(&format!("gb-assembled-{tag}-"));
        fs::create_dir_all(&root).unwrap();
        let (bare, ov, other, tree) = (
            root.join("ov.git"),
            root.join("ov"),
            root.join("other"),
            root.join("tree"),
        );
        git(&root, &["init", "-q", "--bare", "ov.git"]);
        git(&bare, &["symbolic-ref", "HEAD", "refs/heads/main"]);
        git(&root, &["init", "-q", "-b", "main", "tree"]);
        let scripts = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../ops/scripts");
        fs::create_dir_all(tree.join("ops/scripts/lib")).unwrap();
        crate::test_support::copied_executable(
            &scripts.join("fresh-source.sh"),
            &tree.join("ops/scripts/fresh-source.sh"),
        );
        crate::test_support::copied_executable(
            &scripts.join("lib/source_of_record.py"),
            &tree.join(SOURCE_OF_RECORD),
        );
        commit_file(&tree, "ops/ansible/x", "1", "goatcore base");
        let gref = head(&tree);
        git(&root, &["init", "-q", "-b", "main", "ov"]);
        commit_file(&ov, "goatcore.ref", &format!("{gref}\n"), "overlay base");
        git(&ov, &["remote", "add", "origin", bare.to_str().unwrap()]);
        git(&ov, &["push", "-q", "origin", "main"]);
        git(&root, &["clone", "-q", bare.to_str().unwrap(), "other"]);
        fs::write(tree.join("goatcore.ref"), format!("{gref}\n")).unwrap();
        fs::write(
            tree.join(MARKER),
            format!("goatcore_ref={gref}\noverlay_commit={}\n", head(&ov)),
        )
        .unwrap();
        (root, ov, other, tree)
    }

    fn run_assembled(tree: &Path, overlay: Option<&Path>, offline: bool) -> Fresh {
        let mut set: Vec<(&str, &str)> = vec![(OVERLAY_REMOTE_ENV, "origin")];
        let mut unset = vec![
            TRUNK_ENV,
            "GOAT_OVERLAY_REMOTE",
            "GOAT_GOATSTUFF_DIR",
            "GOAT_GOATRODEO_DIR",
        ];
        let o = overlay
            .map(|p| p.to_str().unwrap().to_string())
            .unwrap_or_default();
        if overlay.is_some() {
            set.push((OVERLAY_DIR_ENV, o.as_str()));
        } else {
            unset.push(OVERLAY_DIR_ENV);
        }
        if offline {
            set.push(("GOAT_DEPLOY_OFFLINE", "1"));
        } else {
            unset.push("GOAT_DEPLOY_OFFLINE");
        }
        check_with(tree, &set, &unset).unwrap()
    }

    #[test]
    fn marker_parses_every_line_the_check_reads() {
        let m = parse_marker("goatcore_ref=abc\noverlay_commit=def-dirty\n").unwrap();
        assert_eq!(
            m,
            Marker {
                goatcore_ref: "abc".into(),
                overlay_commit: "def-dirty".into(),
                ..Default::default()
            }
        );
        let m = parse_marker("goatcore_ref=abc\noverlay_commit=def\noverlay_path=/o\n").unwrap();
        assert_eq!(m.overlay_path.as_deref(), Some("/o"));
        assert_eq!(
            parse_marker("goatcore_ref=abc\noverlay_commit=def\noverlay_dir=/d\n")
                .unwrap()
                .overlay_path
                .as_deref(),
            Some("/d")
        );
        let m = parse_marker(
            "goatcore_ref=abc\ngoatstuff_ref=fed\noverlay_commit=def\ngoatstuff_path=/s\nembargo=B/core.patch:11,A/core.patch:22,A/stuff.patch:33\n",
        )
        .unwrap();
        assert_eq!(
            m.public,
            vec![Layer {
                name: "goatstuff".into(),
                commit: "fed".into(),
                path: Some("/s".into())
            }]
        );
        assert_eq!(m.embargo, vec!["A".to_string(), "B".to_string()]);
        assert_eq!(
            m.describe(),
            "goatcore abc + goatstuff fed + pre-disclosure patches A, B + overlay def"
        );
        // goatrodeo, the second public layer: recorded after goatstuff whatever the line order.
        let m = parse_marker("goatcore_ref=abc\ngoatrodeo_ref=bee\ngoatrodeo_path=/r\ngoatstuff_ref=fed\noverlay_commit=def\n").unwrap();
        assert_eq!(
            m.public,
            vec![
                Layer {
                    name: "goatstuff".into(),
                    commit: "fed".into(),
                    path: None
                },
                Layer {
                    name: "goatrodeo".into(),
                    commit: "bee".into(),
                    path: Some("/r".into())
                },
            ]
        );
        assert_eq!(
            m.describe(),
            "goatcore abc + goatstuff fed + goatrodeo bee + overlay def"
        );
        assert!(parse_marker("goatcore_ref=abc\n").is_err());
        assert!(parse_marker("overlay_commit=def\n").is_err());
        assert!(parse_marker("goatcore_ref=\noverlay_commit=def\n").is_err());
        // A plain checkout carries no marker: the script judges it against its trunk.
        let d = crate::testdir::path("gb-nomarker-");
        fs::create_dir_all(&d).unwrap();
        assert!(marker(&d).unwrap().is_none());
        let _ = fs::remove_dir_all(d);
    }

    #[test]
    fn assembled_current_runs_and_hands_the_goatcore_ref() {
        let (root, ov, _, tree) = assembled_fixture("cur");
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(!f.refused(), "{}", f.check.detail);
        assert_eq!(f.trunk, head(&tree));
        assert!(
            f.check.detail.contains("assembled tree: goatcore"),
            "{}",
            f.check.detail
        );
        // The overlay checkout named in the marker instead of the environment.
        let m = fs::read_to_string(tree.join(MARKER)).unwrap();
        fs::write(
            tree.join(MARKER),
            format!("{m}overlay_path={}\n", ov.display()),
        )
        .unwrap();
        assert!(!run_assembled(&tree, None, false).refused());
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn assembled_goatcore_not_as_declared_refuses() {
        let (root, ov, _, tree) = assembled_fixture("gref");
        // goatcore.ref declares another commit than the tree was built from.
        fs::write(
            tree.join("goatcore.ref"),
            "0123456789012345678901234567890123456789\n",
        )
        .unwrap();
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(f.refused());
        assert!(
            f.check.detail.contains("GB-064")
                && f.check
                    .detail
                    .contains("goatcore.ref in this tree names 012345678"),
            "{}",
            f.check.detail
        );
        assert!(f.check.fix.as_deref().unwrap().contains("assemble.sh"));
        // The declaration matches, but the goatcore checkout moved off it.
        let gref = head(&tree);
        fs::write(tree.join("goatcore.ref"), format!("{gref}\n")).unwrap();
        commit_file(&tree, "ops/ansible/y", "1", "moved");
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(f.refused());
        assert!(
            f.check.detail.contains("GB-064") && f.check.detail.contains("checkout is at"),
            "{}",
            f.check.detail
        );
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn assembled_overlay_behind_refuses_ahead_warns_dirty_refuses() {
        let (root, ov, other, tree) = assembled_fixture("ov");
        // The overlay trunk gains a docs-only change: not what a deploy reads, runs.
        commit_file(&other, "docs/findings/f.md", "f", "docs only");
        git(&other, &["push", "-q", "origin", "main"]);
        assert!(!run_assembled(&tree, Some(&ov), false).refused());

        // The overlay trunk gains a pins change the tree lacks: refused, GB-064, named.
        commit_file(&other, "ops/pins/fleet-pins.yaml", "p", "pin bump");
        git(&other, &["push", "-q", "origin", "main"]);
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(f.refused());
        assert!(
            f.check.detail.contains("GB-064") && f.check.detail.contains("pin bump"),
            "{}",
            f.check.detail
        );
        assert!(!f.check.detail.contains("docs only"), "{}", f.check.detail);

        // Assembled from an overlay commit on top of the trunk: runs, names it.
        git(&ov, &["pull", "-q", "--ff-only", "origin", "main"]);
        commit_file(
            &ov,
            "ops/ansible/group_vars/g/vars.yml",
            "v",
            "overlay change",
        );
        for rel in [
            "ops/pins/fleet-pins.yaml",
            "ops/ansible/group_vars/g/vars.yml",
            "docs/findings/f.md",
        ] {
            fs::create_dir_all(tree.join(rel).parent().unwrap()).unwrap();
            fs::copy(ov.join(rel), tree.join(rel)).unwrap();
        }
        let gref = head(&tree);
        fs::write(
            tree.join(MARKER),
            format!("goatcore_ref={gref}\noverlay_commit={}\n", head(&ov)),
        )
        .unwrap();
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(!f.refused(), "{}", f.check.detail);
        assert!(
            f.check.detail.contains("WARN") && f.check.detail.contains("overlay change"),
            "{}",
            f.check.detail
        );

        // Assembled from uncommitted overlay changes: refused, as the script avenue refuses it.
        fs::write(
            tree.join(MARKER),
            format!("goatcore_ref={gref}\noverlay_commit={}-dirty\n", head(&ov)),
        )
        .unwrap();
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(f.refused());
        assert!(
            f.check.detail.contains("GB-064") && f.check.detail.contains("uncommitted"),
            "{}",
            f.check.detail
        );
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn assembled_overlay_unknown_unreachable_or_unnamed_refuses() {
        let (root, ov, _, tree) = assembled_fixture("un");
        // No overlay checkout named: refused, naming the variable; offline runs.
        let f = run_assembled(&tree, None, false);
        assert!(f.refused());
        assert!(
            f.check.detail.contains("GB-065")
                && f.check.fix.as_deref().unwrap().contains(OVERLAY_DIR_ENV),
            "{}",
            f.check.detail
        );
        let f = run_assembled(&tree, None, true);
        assert!(
            !f.refused() && f.check.detail.contains("OFFLINE"),
            "{}",
            f.check.detail
        );

        // The overlay trunk cannot be fetched: GB-065; offline judges the cached trunk.
        git(&ov, &["remote", "set-url", "origin", "/nonexistent/ov.git"]);
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(f.refused());
        assert!(
            f.check.detail.contains("GB-065") && f.check.detail.contains("--offline"),
            "{}",
            f.check.detail
        );
        let f = run_assembled(&tree, Some(&ov), true);
        assert!(
            !f.refused() && f.check.detail.contains("OFFLINE"),
            "{}",
            f.check.detail
        );

        // An overlay commit the checkout does not have: refused.
        let gref = head(&tree);
        fs::write(
            tree.join(MARKER),
            format!("goatcore_ref={gref}\noverlay_commit=unknown\n"),
        )
        .unwrap();
        let f = run_assembled(&tree, Some(&ov), true);
        assert!(f.refused());
        assert!(
            f.check.detail.contains("not in the overlay checkout"),
            "{}",
            f.check.detail
        );
        let _ = fs::remove_dir_all(root);
    }

    /// A goatstuff checkout layered into the tree: the binary judges it as the scripts do.
    #[test]
    fn assembled_goatstuff_is_judged() {
        let (root, ov, _, tree) = assembled_fixture("gs");
        git(&root, &["init", "-q", "-b", "main", "stuff"]);
        let stuff = root.join("stuff");
        commit_file(
            &stuff,
            "ops/ansible/roles/y/tasks/main.yml",
            "- debug: msg=stuff\n",
            "goatstuff",
        );
        let sref = head(&stuff);
        fs::create_dir_all(tree.join("ops/ansible/roles/y/tasks")).unwrap();
        fs::copy(
            stuff.join("ops/ansible/roles/y/tasks/main.yml"),
            tree.join("ops/ansible/roles/y/tasks/main.yml"),
        )
        .unwrap();
        let gref = head(&tree);
        fs::write(
            tree.join(MARKER),
            format!(
                "goatcore_ref={gref}\noverlay_commit={}\ngoatstuff_ref={sref}\ngoatstuff_path={}\n",
                head(&ov),
                stuff.display()
            ),
        )
        .unwrap();
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(!f.refused(), "{}", f.check.detail);
        assert!(
            f.check
                .detail
                .contains(&format!("goatstuff {}", &sref[..12])),
            "{}",
            f.check.detail
        );
        // A goatstuff file edited after assembly: refused.
        fs::write(
            tree.join("ops/ansible/roles/y/tasks/main.yml"),
            "- debug: msg=hand\n",
        )
        .unwrap();
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(f.refused());
        assert!(
            f.check.detail.contains("differ from goatstuff"),
            "{}",
            f.check.detail
        );
        let _ = fs::remove_dir_all(root);
    }

    /// goatrodeo layered after goatstuff: a byte-identical file runs, one edited after
    /// assembly is refused, and the same tree with no goatrodeo in its marker is judged
    /// as before (the goatrodeo file is then a stray goatcore change).
    #[test]
    fn assembled_goatrodeo_is_judged_like_goatstuff() {
        let (root, ov, _, tree) = assembled_fixture("gr");
        git(&root, &["init", "-q", "-b", "main", "rodeo"]);
        let rodeo = root.join("rodeo");
        let rel = "ops/ansible/roles/airdefenders/tasks/main.yml";
        commit_file(&rodeo, rel, "- debug: msg=rodeo\n", "goatrodeo");
        let rref = head(&rodeo);
        fs::create_dir_all(tree.join("ops/ansible/roles/airdefenders/tasks")).unwrap();
        fs::copy(rodeo.join(rel), tree.join(rel)).unwrap();
        let gref = head(&tree);
        let with = format!(
            "goatcore_ref={gref}\noverlay_commit={}\ngoatrodeo_ref={rref}\ngoatrodeo_path={}\n",
            head(&ov),
            rodeo.display()
        );
        fs::write(tree.join(MARKER), &with).unwrap();
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(!f.refused(), "{}", f.check.detail);
        assert!(
            f.check
                .detail
                .contains(&format!("goatrodeo {}", &rref[..12])),
            "{}",
            f.check.detail
        );
        // Edited after assembly: refused.
        fs::write(tree.join(rel), "- debug: msg=hand\n").unwrap();
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(f.refused());
        assert!(
            f.check.detail.contains("differ from goatrodeo"),
            "{}",
            f.check.detail
        );
        // No goatrodeo in the marker: unchanged behaviour, the file comes from no layer.
        fs::copy(rodeo.join(rel), tree.join(rel)).unwrap();
        fs::write(
            tree.join(MARKER),
            format!("goatcore_ref={gref}\noverlay_commit={}\n", head(&ov)),
        )
        .unwrap();
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(f.refused());
        assert!(
            f.check.detail.contains("nor the overlay") && !f.check.detail.contains("goatrodeo"),
            "{}",
            f.check.detail
        );
        let _ = fs::remove_dir_all(root);
    }

    /// A pre-disclosure patch recorded in the marker: the patched file runs, any other change is refused.
    #[test]
    fn assembled_pre_disclosure_patch_is_accepted_only_as_recorded() {
        let (root, ov, _, tree) = assembled_fixture("emb");
        let patch = "diff --git a/ops/ansible/x b/ops/ansible/x\nindex d00491f..0cfbf08 100644\n--- a/ops/ansible/x\n+++ b/ops/ansible/x\n@@ -1 +1 @@\n-1\n\\ No newline at end of file\n+2\n\\ No newline at end of file\n";
        commit_file(&ov, "embargo/A/core.patch", patch, "embargo A");
        commit_file(&ov, "embargo/A/README.md", "# A\n", "embargo A readme");
        git(&ov, &["push", "-q", "origin", "main"]);
        for rel in ["embargo/A/core.patch", "embargo/A/README.md"] {
            fs::create_dir_all(tree.join(rel).parent().unwrap()).unwrap();
            fs::copy(ov.join(rel), tree.join(rel)).unwrap();
        }
        fs::write(tree.join("ops/ansible/x"), "2").unwrap();
        let digest = {
            let out = Command::new("python3")
                .args(["-c", "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())"])
                .arg(tree.join("embargo/A/core.patch"))
                .output()
                .unwrap();
            String::from_utf8_lossy(&out.stdout).trim().to_string()
        };
        let gref = head(&tree);
        let body = format!("goatcore_ref={gref}\noverlay_commit={}\n", head(&ov));
        fs::write(
            tree.join(MARKER),
            format!("{body}embargo=A/core.patch:{digest}\n"),
        )
        .unwrap();
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(!f.refused(), "{}", f.check.detail);
        assert!(
            f.check.detail.contains("pre-disclosure patches A"),
            "{}",
            f.check.detail
        );
        // The marker does not record the patch the overlay carries: refused.
        fs::write(tree.join(MARKER), &body).unwrap();
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(
            f.refused()
                && f.check
                    .detail
                    .contains("not the ones the overlay commit declares"),
            "{}",
            f.check.detail
        );
        // Recorded, but the file is not as the patch makes it: refused.
        fs::write(
            tree.join(MARKER),
            format!("{body}embargo=A/core.patch:{digest}\n"),
        )
        .unwrap();
        fs::write(tree.join("ops/ansible/x"), "3").unwrap();
        let f = run_assembled(&tree, Some(&ov), false);
        assert!(
            f.refused()
                && f.check
                    .detail
                    .contains("pre-disclosure patches change are not"),
            "{}",
            f.check.detail
        );
        let _ = fs::remove_dir_all(root);
    }

    /// A goatcore without the assembled-tree check cannot judge the tree: refused before the script runs.
    #[test]
    fn assembled_without_the_check_refuses() {
        let (root, _, _, tree) = assembled_fixture("nocheck");
        fs::remove_file(tree.join(SOURCE_OF_RECORD)).unwrap();
        let f = check_with(&tree, &[], &[TRUNK_ENV]).unwrap();
        assert!(f.refused());
        assert!(
            f.check.detail.contains("GB-065") && f.check.detail.contains(SOURCE_OF_RECORD),
            "{}",
            f.check.detail
        );
        let _ = fs::remove_dir_all(root);
    }
}
