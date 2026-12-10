//! Whether each vendor bridge a vendor gateway's goatnet configures is installed and
//! running, read on the machine: `doctor --target vendor-gateway --site <site> --live`,
//! for the type file's `checks: [vendor-bridges]` (docs/design/goatbuilder-build-
//! targets.md section 3.2). It reads again what `ops/ansible/vendor-bridge-deploy.yml`
//! made: for each bridge the machine's `vendor_bridges` names, the version `current`
//! names, the release it came from, the three configuration files root's and read by
//! the service's group, and the service running as its own user. One shell command
//! over Ansible reads, and changes nothing; the bridges are the machine's own
//! inventory value, as the play reads it. A fact that could not be read is unknown,
//! which is not a pass.

use std::path::Path;

use crate::push;
use crate::Check;

/// The name a type file lists in `checks:`.
pub(crate) const KEY: &str = "vendor-bridges";

/// Where each bridge's install.sh puts its versions (vendor-bridges' INSTALL.md).
const OPT: &str = "/opt/vendor-bridges";
/// Where the release-file role puts each bridge's verified archive, as the play sets it.
const RELEASES: &str = "/opt/goat/releases";
/// Where the play writes the goatnet's configuration.
const ETC: &str = "/etc/vendor-bridges";
/// The service's user and group, which install.sh creates.
const USER: &str = "vendor-bridges";
/// The owner and mode the play writes each configuration file with.
const FILE_RULE: &str = "root:vendor-bridges 640";

const CONNECT_SECONDS: u64 = 20;
const READ_SECONDS: u64 = 120;

/// The play's rule for a bridge's name, as Jinja reads it: `\Z`, not `$`, which in
/// Python also matches before a trailing newline. Then any character outside the rule
/// is refused once more, so a newline can never reach the shell's list.
const NAME_FILTER: &str =
    r"select('match', '^[a-z0-9]+(-[a-z0-9]+)*\Z') | reject('search', '[^a-z0-9-]')";

/// What is read: one `GBVG <what> <value...>` line per fact, each printed with
/// printf, which reads no backslash in a value. Ansible fills the bridge names from
/// the machine's inventory before the shell runs, keeping only names the play
/// accepts, with how many it read and how many it kept; the shell neither globs nor
/// runs them. Each path is compared resolved, as the play compares them, and the
/// archive in place is hashed, as the play holds it to its directory's name.
fn read_cmd() -> String {
    let names = "(vendor_bridges | default({})) | list";
    let kept = format!("{names} | map('string') | {NAME_FILTER}");
    format!(
        "set -f; B={{{{ {kept} | join(' ') | quote }}}}; \
printf 'GBVG names %s\\n' {{{{ {names} | length }}}}; \
printf 'GBVG declared %s\\n' \"$B\"; \
printf 'GBVG accepted %s\\n' {{{{ {kept} | list | length }}}}; \
for b in $B; do \
c=\"{OPT}/$b/current\"; h=\"{RELEASES}/vendor-bridge-$b\"; r=$(readlink -e \"$h/current\" 2>/dev/null); \
printf 'GBVG %s link %s\\n' \"$b\" \"$(test -L \"$c\" && printf yes || printf no)\"; \
printf 'GBVG %s ohome %s\\n' \"$b\" \"$(realpath -e \"{OPT}/$b\" 2>/dev/null)\"; \
printf 'GBVG %s current %s\\n' \"$b\" \"$(readlink -e \"$c\" 2>/dev/null)\"; \
printf 'GBVG %s home %s\\n' \"$b\" \"$(realpath -e \"$h\" 2>/dev/null)\"; \
printf 'GBVG %s release %s\\n' \"$b\" \"$r\"; \
printf 'GBVG %s release-file %s\\n' \"$b\" \"$(test -L \"$h/current\" && test -n \"$r\" && test -f \"$r\" && printf yes || printf no)\"; \
printf 'GBVG %s release-sha %s\\n' \"$b\" \"$(test -n \"$r\" && sha256sum \"$r\" 2>/dev/null | cut -d ' ' -f 1)\"; \
for f in \"$b.yml\" fabric.json5 \"$b.env\"; do printf 'GBVG %s file %s %s\\n' \"$b\" \"$f\" \"$(stat -c '%U:%G %a' \"{ETC}/$f\" 2>/dev/null || printf missing)\"; done; \
printf 'GBVG %s unit %s\\n' \"$b\" \"$(systemctl show \"vendor-bridges-$b.service\" --property=LoadState,ActiveState,SubState,UnitFileState,NRestarts,User 2>/dev/null | tr '\\n' ' ')\"; \
done"
    )
}

/// The facts one machine printed, or why there are none.
fn read(repo: &Path, inv: &[String], node: &str) -> Result<String, String> {
    let mut args = inv.to_vec();
    // BatchMode: an unknown host key or a password prompt fails at once; -T bounds
    // the connection.
    args.extend([
        "-T".into(),
        CONNECT_SECONDS.to_string(),
        "--ssh-extra-args=-o BatchMode=yes".into(),
    ]);
    args.extend([
        node.to_string(),
        "-b".into(),
        "-m".into(),
        "shell".into(),
        "-a".into(),
        read_cmd(),
    ]);
    let mut c = push::ansible_cmd(repo, "ansible", &args);
    c.stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::null());
    let child = c
        .spawn()
        .map_err(|e| format!("could not start ansible: {e}"))?;
    let out =
        crate::small_computer::with_deadline(child, std::time::Duration::from_secs(READ_SECONDS))
            .map_err(|e| format!("{e} (ansible did not answer within {READ_SECONDS} s)"))?;
    let text = String::from_utf8_lossy(&out).to_string();
    let first = text
        .lines()
        .find(|l| !l.trim().is_empty())
        .unwrap_or("ansible answered nothing")
        .trim()
        .to_string();
    if !first.contains("| CHANGED") && !first.contains("| SUCCESS") {
        return Err(first.chars().take(160).collect());
    }
    Ok(text)
}

/// A bridge name as the play accepts it (the release component is
/// `vendor-bridge-<bridge>`): words of lower-case letters and digits joined by single
/// hyphens, the rule `NAME_RULE` gives Jinja.
fn is_bridge_name(b: &str) -> bool {
    b.split('-').all(|w| {
        !w.is_empty()
            && w.chars()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit())
    })
}

/// A version as the play's release file names it (`vendor-bridge-deploy.yml`, step 1).
fn is_version(v: &str) -> bool {
    !v.is_empty()
        && v != "current"
        && v != "previous"
        && v.chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '+' | '~' | '-'))
}

/// The directory's SHA-256 and the version of a release in place, when its resolved
/// path has the play's shape under the resolved home:
/// `<home>/<64 hex>/vendor-bridges-<bridge>_<version>_linux_(amd64|arm64).tar.gz`.
fn release_version(home: &str, bridge: &str, release: &str) -> Option<(String, String)> {
    let rest = release.strip_prefix(home)?.strip_prefix('/')?;
    let (sha, file) = rest.split_once('/')?;
    if sha.len() != 64
        || !sha
            .bytes()
            .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
    {
        return None;
    }
    let mid = file.strip_prefix(&format!("vendor-bridges-{bridge}_"))?;
    let v = mid
        .strip_suffix("_linux_amd64.tar.gz")
        .or_else(|| mid.strip_suffix("_linux_arm64.tar.gz"))?;
    is_version(v).then(|| (sha.to_string(), v.to_string()))
}

/// What one bridge on the machine is: its installed version and the service's
/// restarts, when it is as the play made it.
#[derive(Debug, PartialEq)]
pub(crate) struct Bridge {
    pub name: String,
    pub version: String,
    pub restarts: String,
}

/// What a machine's facts say: each bridge as installed, and what is off.
#[derive(Debug, PartialEq)]
pub(crate) struct Judged {
    pub bridges: Vec<Bridge>,
    pub off: Vec<String>,
}

/// Judge a machine's facts. `Err` when a fact was not read.
pub(crate) fn judge(facts: &str) -> Result<Judged, String> {
    let line = |what: &str| -> Option<String> {
        facts.lines().map(str::trim).find_map(|l| {
            let rest = l.strip_prefix("GBVG ")?;
            if rest == what {
                return Some(String::new());
            }
            rest.strip_prefix(&format!("{what} "))
                .map(|v| v.trim().to_string())
        })
    };
    let need = |what: &str| line(what).ok_or_else(|| format!("{what} was not read"));
    let count = |what: &str| -> Result<usize, String> {
        need(what)?
            .parse()
            .map_err(|_| format!("the count {what} was not read"))
    };
    let names = count("names")?;
    let declared = need("declared")?;
    let accepted = count("accepted")?;
    let rejected = names.saturating_sub(accepted);
    let mut bridges = Vec::new();
    let mut off = Vec::new();
    if rejected > 0 {
        off.push(format!(
            "vendor_bridges names {rejected} {} that {} not a bridge's name (words of lower-case letters and digits joined by hyphens), so nothing is read for {}",
            if rejected == 1 { "key" } else { "keys" },
            if rejected == 1 { "is" } else { "are" },
            if rejected == 1 { "it" } else { "them" }
        ));
    }
    let words = declared.split_whitespace().count();
    if words != accepted {
        off.push(format!("the filter accepted {accepted} bridge names and the declared line has {words}: a name split the line, so not every bridge was read"));
    }
    if names == 0 {
        off.push(
            "the machine's vendor_bridges names no bridge, so none is configured (GB-469)"
                .to_string(),
        );
    }
    for b in declared.split_whitespace() {
        if !is_bridge_name(b) {
            off.push(format!(
                "vendor_bridges names {b:?}, which is not a bridge's name"
            ));
            continue;
        }
        let link = need(&format!("{b} link"))?;
        let ohome = need(&format!("{b} ohome"))?;
        let current = need(&format!("{b} current"))?;
        let home = need(&format!("{b} home"))?;
        let release = need(&format!("{b} release"))?;
        let release_file = need(&format!("{b} release-file"))?;
        let release_sha = need(&format!("{b} release-sha"))?;
        let unit = need(&format!("{b} unit"))?;
        let prop = |k: &str| {
            unit.split_whitespace()
                .find_map(|p| p.strip_prefix(&format!("{k}=")))
                .unwrap_or("")
                .to_string()
        };
        if prop("LoadState").is_empty() || prop("ActiveState").is_empty() {
            return Err(format!(
                "the state of vendor-bridges-{b}.service was not read"
            ));
        }
        let before = off.len();
        // The installed version: `current` a link to <OPT>/<bridge>/<version>.
        let installed = if current.is_empty() {
            off.push(format!("no version of {b} is installed ({OPT}/{b}/current is absent): phase 13 installed none, or its last install failed"));
            None
        } else if link != "yes" {
            off.push(format!(
                "{OPT}/{b}/current is not a link to an installed version"
            ));
            None
        } else {
            // Resolved on both sides, as the play compares them: /opt/vendor-bridges may
            // itself be a link.
            match current
                .strip_prefix(&format!("{ohome}/"))
                .filter(|v| !ohome.is_empty() && is_version(v))
            {
                Some(v) => Some(v.to_string()),
                None => {
                    off.push(format!(
                        "{OPT}/{b}/current names {current}, which is not {OPT}/{b}/<version>"
                    ));
                    None
                }
            }
        };
        // The release in place: the verified archive the release-file role put there.
        let released = if home.is_empty() || release.is_empty() || release_file != "yes" {
            off.push(format!("the release {b} is installed from is not in place ({RELEASES}/vendor-bridge-{b}/current does not name an archive)"));
            None
        } else {
            match release_version(&home, b, &release) {
                Some((sha, _)) if release_sha != sha => {
                    off.push(format!("{RELEASES}/vendor-bridge-{b}/current names {release}, which is not a verified archive of {b}: its SHA-256 is not the name of its directory"));
                    None
                }
                Some((_, v)) => Some(v),
                None => {
                    off.push(format!("{RELEASES}/vendor-bridge-{b}/current names {release}, which is not a verified archive of {b}"));
                    None
                }
            }
        };
        if let (Some(i), Some(r)) = (&installed, &released) {
            if i != r {
                off.push(format!("the installed version {i} is not the release in place, {r}: phase 13's last install of {b} did not finish"));
            }
        }
        for f in [
            format!("{b}.yml"),
            "fabric.json5".to_string(),
            format!("{b}.env"),
        ] {
            let got = need(&format!("{b} file {f}"))?;
            if got != FILE_RULE {
                off.push(format!(
                    "{ETC}/{f} is {}, not {FILE_RULE}",
                    if got.is_empty() { "unread" } else { &got }
                ));
            }
        }
        let service = format!("vendor-bridges-{b}.service");
        if prop("LoadState") != "loaded" {
            off.push(format!("{service} is {}", prop("LoadState")));
        } else {
            if prop("ActiveState") != "active" || prop("SubState") != "running" {
                off.push(format!(
                    "{service} is {}/{}, not active/running",
                    prop("ActiveState"),
                    prop("SubState")
                ));
            } else if prop("User") != USER {
                let user = prop("User");
                off.push(format!(
                    "{service} runs as {}, not {USER}",
                    if user.is_empty() { "root" } else { &user }
                ));
            }
            if prop("UnitFileState") != "enabled" {
                let state = prop("UnitFileState");
                off.push(format!(
                    "{service} is {}, not enabled: it does not start again after a reboot",
                    if state.is_empty() { "unread" } else { &state }
                ));
            }
        }
        if off.len() == before {
            bridges.push(Bridge {
                name: b.to_string(),
                version: installed.unwrap_or_default(),
                restarts: prop("NRestarts"),
            });
        }
    }
    Ok(Judged { bridges, off })
}

/// The `--live` row of one machine.
pub(crate) fn row(repo: &Path, inv: &[String], node: &str) -> Check {
    let name = format!("vendor-bridges {node}");
    let fix = Some("run join-node phase 13 for this machine again (it installs each pinned bridge and writes its configuration), or correct what the row names, then run this again".to_string());
    match read(repo, inv, node).and_then(|f| judge(&f)) {
        Ok(j) if j.off.is_empty() => {
            let each: Vec<String> = j
                .bridges
                .iter()
                .map(|b| {
                    format!(
                        "{} {} (restarts since start: {})",
                        b.name, b.version, b.restarts
                    )
                })
                .collect();
            Check {
                name,
                ok: true,
                detail: format!("installed and running: {}; each the version of its release in place, its configuration {FILE_RULE}, and its service enabled and running as {USER}", each.join(", ")),
                fix: None,
            }
        }
        Ok(j) => Check {
            name,
            ok: false,
            detail: format!("not as configured: {}", j.off.join("; ")),
            fix,
        },
        Err(why) => Check {
            name,
            ok: false,
            detail: format!("UNKNOWN — not read: {why}"),
            fix: None,
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SHA: &str = "68e7850889f4e0d9e5f330f5d01ce5b76b3b405053248bd75b173d439992c3ec";

    fn good() -> String {
        format!(
            "gateway-1 | CHANGED | rc=0 >>\n\
GBVG names 1\n\
GBVG declared picogrid-ecn\n\
GBVG accepted 1\n\
GBVG picogrid-ecn link yes\n\
GBVG picogrid-ecn ohome /opt/vendor-bridges/picogrid-ecn\n\
GBVG picogrid-ecn current /opt/vendor-bridges/picogrid-ecn/0.1.0\n\
GBVG picogrid-ecn home /opt/goat/releases/vendor-bridge-picogrid-ecn\n\
GBVG picogrid-ecn release /opt/goat/releases/vendor-bridge-picogrid-ecn/{SHA}/vendor-bridges-picogrid-ecn_0.1.0_linux_amd64.tar.gz\n\
GBVG picogrid-ecn release-file yes\n\
GBVG picogrid-ecn release-sha {SHA}\n\
GBVG picogrid-ecn file picogrid-ecn.yml root:vendor-bridges 640\n\
GBVG picogrid-ecn file fabric.json5 root:vendor-bridges 640\n\
GBVG picogrid-ecn file picogrid-ecn.env root:vendor-bridges 640\n\
GBVG picogrid-ecn unit LoadState=loaded ActiveState=active SubState=running UnitFileState=enabled NRestarts=0 User=vendor-bridges \n"
        )
    }

    fn off(facts: &str) -> Vec<String> {
        judge(facts).unwrap_or_else(|e| panic!("{e}: {facts}")).off
    }

    #[test]
    fn a_bridge_installed_from_its_release_and_running_as_configured_passes() {
        let j = judge(&good()).unwrap();
        assert_eq!(j.off, Vec::<String>::new());
        assert_eq!(
            j.bridges,
            vec![Bridge {
                name: "picogrid-ecn".into(),
                version: "0.1.0".into(),
                restarts: "0".into()
            }]
        );
    }

    #[test]
    fn an_arm64_release_passes_as_amd64_does() {
        assert_eq!(
            off(&good().replace("_linux_amd64.tar.gz", "_linux_arm64.tar.gz")),
            Vec::<String>::new()
        );
    }

    #[test]
    fn under_linked_roots_the_resolved_paths_are_compared_and_pass() {
        // /opt/goat and /opt/vendor-bridges each a link to a data volume, as the play allows.
        let g = good()
            .replace("/opt/goat/releases/", "/srv/data/goat/releases/")
            .replace(
                "/opt/vendor-bridges/picogrid-ecn",
                "/srv/data/vendor-bridges/picogrid-ecn",
            );
        assert_eq!(off(&g), Vec::<String>::new());
    }

    #[test]
    fn an_installed_version_other_than_the_release_in_place_fails() {
        // The release-file role moved the release; install.sh then failed, and the
        // version before still runs.
        let o = off(&good().replace("picogrid-ecn_0.1.0_linux", "picogrid-ecn_0.2.0_linux"));
        assert!(
            o.len() == 1
                && o[0].contains("the installed version 0.1.0 is not the release in place, 0.2.0"),
            "{o:?}"
        );
    }

    #[test]
    fn each_part_off_on_its_own_is_named() {
        let g = good();
        for (from, to, says) in [
            ("link yes", "link no", "/opt/vendor-bridges/picogrid-ecn/current is not a link"),
            ("current /opt/vendor-bridges/picogrid-ecn/0.1.0", "current", "no version of picogrid-ecn is installed"),
            ("current /opt/vendor-bridges/picogrid-ecn/0.1.0", "current /srv/picogrid-ecn/0.1.0", "which is not /opt/vendor-bridges/picogrid-ecn/<version>"),
            ("current /opt/vendor-bridges/picogrid-ecn/0.1.0", "current /opt/vendor-bridges/picogrid-ecn/current", "which is not /opt/vendor-bridges/picogrid-ecn/<version>"),
            ("ohome /opt/vendor-bridges/picogrid-ecn", "ohome", "which is not /opt/vendor-bridges/picogrid-ecn/<version>"),
            (&format!("release /opt/goat/releases/vendor-bridge-picogrid-ecn/{SHA}/vendor-bridges-picogrid-ecn_0.1.0_linux_amd64.tar.gz"), "release", "the release picogrid-ecn is installed from is not in place"),
            (&format!("{SHA}/vendor-bridges-picogrid-ecn_0.1.0"), "0123abcd/vendor-bridges-picogrid-ecn_0.1.0", "is not a verified archive of picogrid-ecn"),
            ("vendor-bridges-picogrid-ecn_0.1.0_linux_amd64", "vendor-bridges-other_0.1.0_linux_amd64", "is not a verified archive of picogrid-ecn"),
            (&format!("release-sha {SHA}"), "release-sha 0000000000000000000000000000000000000000000000000000000000000000", "its SHA-256 is not the name of its directory"),
            ("home /opt/goat/releases/vendor-bridge-picogrid-ecn", "home", "the release picogrid-ecn is installed from is not in place"),
            ("release-file yes", "release-file no", "the release picogrid-ecn is installed from is not in place"),
            ("file picogrid-ecn.yml root:vendor-bridges 640", "file picogrid-ecn.yml root:root 644", "/etc/vendor-bridges/picogrid-ecn.yml is root:root 644, not root:vendor-bridges 640"),
            ("file fabric.json5 root:vendor-bridges 640", "file fabric.json5 missing", "/etc/vendor-bridges/fabric.json5 is missing"),
            ("file picogrid-ecn.env root:vendor-bridges 640", "file picogrid-ecn.env root:vendor-bridges 644", "picogrid-ecn.env is root:vendor-bridges 644"),
            ("ActiveState=active SubState=running", "ActiveState=inactive SubState=dead", "vendor-bridges-picogrid-ecn.service is inactive/dead, not active/running"),
            ("ActiveState=active SubState=running", "ActiveState=activating SubState=auto-restart", "is activating/auto-restart"),
            ("LoadState=loaded ActiveState=active", "LoadState=not-found ActiveState=inactive", "vendor-bridges-picogrid-ecn.service is not-found"),
            ("UnitFileState=enabled", "UnitFileState=disabled", "vendor-bridges-picogrid-ecn.service is disabled, not enabled: it does not start again after a reboot"),
            ("User=vendor-bridges", "User=", "runs as root, not vendor-bridges"),
        ] {
            assert!(g.contains(from), "{from}");
            let j = judge(&g.replace(from, to)).unwrap();
            assert!(j.off.len() == 1 && j.off[0].contains(says), "{from} -> {to}: {:?}", j.off);
            assert!(j.bridges.is_empty(), "{from}");
        }
    }

    #[test]
    fn no_bridge_configured_fails_with_the_code_that_names_it() {
        let o =
            off("gateway-1 | CHANGED | rc=0 >>\nGBVG names 0\nGBVG declared\nGBVG accepted 0\n");
        assert!(
            o.len() == 1 && o[0].contains("names no bridge") && o[0].contains("GB-469"),
            "{o:?}"
        );
    }

    #[test]
    fn every_configured_bridge_is_judged() {
        let g = good();
        let second = g
            .lines()
            .filter(|l| l.starts_with("GBVG picogrid-ecn "))
            .map(|l| {
                l.replace("picogrid-ecn", "other-bridge").replace(
                    "ActiveState=active SubState=running",
                    "ActiveState=failed SubState=failed",
                )
            })
            .collect::<Vec<_>>()
            .join("\n");
        let facts = g
            .replace(
                "declared picogrid-ecn",
                "declared picogrid-ecn other-bridge",
            )
            .replace("names 1", "names 2")
            .replace("accepted 1", "accepted 2");
        let j = judge(&format!("{facts}\n{second}\n")).unwrap();
        assert_eq!(j.bridges.len(), 1);
        assert!(
            j.off.len() == 1
                && j.off[0].contains("vendor-bridges-other-bridge.service is failed/failed"),
            "{:?}",
            j.off
        );
    }

    #[test]
    fn names_the_play_refuses_are_left_out_before_the_shell_and_counted() {
        let o = off("x | CHANGED | rc=0 >>\nGBVG names 2\nGBVG declared\nGBVG accepted 0\n");
        assert!(
            o.iter()
                .any(|m| m.contains("vendor_bridges names 2 keys that are not a bridge's name")),
            "{o:?}"
        );
        // A name the shell printed that the filter should have left out is refused too.
        for bad in ["Pico", "-x", "a/b", "a.b", "a-", "a--b"] {
            assert!(!is_bridge_name(bad), "{bad}");
            let o = off(&format!(
                "x | CHANGED | rc=0 >>\nGBVG names 1\nGBVG declared {bad}\nGBVG accepted 1\n"
            ));
            assert!(
                o.len() == 1 && o[0].contains("not a bridge's name"),
                "{bad}: {o:?}"
            );
        }
        for good_name in ["picogrid-ecn", "a", "a1-b2-c3"] {
            assert!(is_bridge_name(good_name), "{good_name}");
        }
    }

    #[test]
    fn a_name_the_declared_line_lost_fails_and_never_vanishes() {
        // A key ending in a newline splits the declared line: the shell printed fewer
        // names on it than the filter accepted.
        let o = off(&good().replace("accepted 1", "accepted 2"));
        assert!(
            o.iter()
                .any(|m| m
                    .contains("the filter accepted 2 bridge names and the declared line has 1")),
            "{o:?}"
        );
        let o = off(&good()
            .replace("names 1", "names 3")
            .replace("accepted 1", "accepted 2"));
        assert!(
            o.iter()
                .any(|m| m.contains("vendor_bridges names 1 key that is not a bridge's name")),
            "{o:?}"
        );
        assert!(
            o.iter()
                .any(|m| m.contains("accepted 2 bridge names and the declared line has 1")),
            "{o:?}"
        );
    }

    #[test]
    fn a_fact_that_was_not_read_is_unknown_and_never_a_pass() {
        let g = good();
        for gone in [
            "GBVG names",
            "GBVG declared",
            "GBVG accepted",
            "GBVG picogrid-ecn link",
            "GBVG picogrid-ecn ohome",
            "GBVG picogrid-ecn current",
            "GBVG picogrid-ecn home",
            "GBVG picogrid-ecn release ",
            "GBVG picogrid-ecn release-file",
            "GBVG picogrid-ecn release-sha",
            "GBVG picogrid-ecn file picogrid-ecn.yml",
            "GBVG picogrid-ecn file fabric.json5",
            "GBVG picogrid-ecn file picogrid-ecn.env",
            "GBVG picogrid-ecn unit",
        ] {
            let facts: String = g
                .lines()
                .filter(|l| !l.starts_with(gone))
                .map(|l| format!("{l}\n"))
                .collect();
            assert!(judge(&facts).is_err(), "{gone}");
        }
        assert!(judge(&g.replace("LoadState=loaded ActiveState=active SubState=running UnitFileState=enabled NRestarts=0 User=vendor-bridges ", "")).is_err());
    }

    #[test]
    fn the_read_filters_the_names_with_the_plays_rule_prints_them_as_data_and_changes_nothing() {
        let cmd = read_cmd();
        let filter = r"(vendor_bridges | default({})) | list | map('string') | select('match', '^[a-z0-9]+(-[a-z0-9]+)*\Z') | reject('search', '[^a-z0-9-]')";
        // The names reach the shell filtered by the play's rule, with nothing but those
        // characters (a trailing newline included), and quoted.
        assert!(
            cmd.starts_with(&format!(
                "set -f; B={{{{ {filter} | join(' ') | quote }}}}; "
            )),
            "{cmd}"
        );
        assert!(
            cmd.contains(&format!("{{{{ {filter} | list | length }}}}")),
            "{cmd}"
        );
        assert!(
            cmd.contains("{{ (vendor_bridges | default({})) | list | length }}"),
            "{cmd}"
        );
        assert_eq!(cmd.matches("{{").count(), 3, "nothing else is templated");
        // Every line is printed with printf, never echo, which reads backslashes.
        assert!(!cmd.contains("echo"), "{cmd}");
        // Both sides of each comparison are resolved paths, and the archive is hashed.
        for part in [
            "readlink -e \"$h/current\"",
            "realpath -e \"$h\"",
            "realpath -e \"/opt/vendor-bridges/$b\"",
            "sha256sum",
            "UnitFileState",
        ] {
            assert!(cmd.contains(part), "{part}: {cmd}");
        }
        for verb in [
            "rm ",
            "sed -i",
            "systemctl restart",
            "systemctl start",
            "systemctl stop",
            "tee ",
            " > /",
            "chmod",
            "chown",
        ] {
            assert!(!cmd.contains(verb), "{verb}");
        }
    }
}
