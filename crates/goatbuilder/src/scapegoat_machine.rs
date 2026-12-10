//! Whether scapegoat is installed and running as its pin says, read on the
//! machine: `doctor --target scapegoat --site <site> --live`, for the type
//! file's `checks: [scapegoat]` (docs/design/goatbuilder-build-targets.md
//! section 3.12). It reads again what `ops/ansible/scapegoat-deploy.yml` left:
//! the release in place, the record of the release the play installed, the
//! version the installed program carries, the site configuration, and the
//! service. One shell command over Ansible reads, and changes nothing. A fact
//! that could not be read is unknown, which is not a pass.

use std::path::Path;

use crate::push;
use crate::Check;

/// The name a type file lists in `checks:`.
pub(crate) const KEY: &str = "scapegoat";

/// Where the release-file role puts the component's archive, as the play sets it.
const HOME: &str = "/opt/goat/releases/scapegoat";
/// The SHA-256 of the archive the play last installed, written after its checks passed.
const RECORD: &str = "/opt/scapegoat/goat-release";
/// The installed program's version, in the file the installer copies.
const VERSION_FILE: &str = "/opt/scapegoat/scapegoat/core/__init__.py";
/// The site configuration the play writes from `scapegoat_toml`.
const CONF: &str = "/etc/scapegoat/scapegoat.toml";

/// What is read: one `GBSG <what> <value...>` line per fact.
fn read_cmd() -> String {
    [
        format!("echo \"GBSG current $(readlink -e {HOME}/current 2>/dev/null)\""),
        format!("echo \"GBSG record $(head -n 1 {RECORD} 2>/dev/null)\""),
        format!("echo \"GBSG version $(sed -n 's/^VERSION = \\\"\\(.*\\)\\\"$/\\1/p' {VERSION_FILE} 2>/dev/null | tail -n 1)\""),
        format!("echo \"GBSG conf $(test -s {CONF} && echo present || echo absent)\""),
        "echo \"GBSG unit $(systemctl show scapegoat.service --property=LoadState,ActiveState,SubState,NRestarts 2>/dev/null | tr '\\n' ' ')\"".to_string(),
    ]
    .join("; ")
}

/// The facts one machine printed, or why there are none.
fn read(repo: &Path, inv: &[String], node: &str) -> Result<String, String> {
    let mut args = inv.to_vec();
    args.extend([
        node.to_string(),
        "-b".into(),
        "-m".into(),
        "shell".into(),
        "-a".into(),
        read_cmd(),
    ]);
    let out = push::ansible_cmd(repo, "ansible", &args)
        .output()
        .map_err(|e| format!("could not start ansible: {e}"))?;
    let text = String::from_utf8_lossy(&out.stdout).to_string();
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

/// What a machine's facts say: the installed version, the release it came
/// from, its restarts, and what is off. `Err` when a fact was not read.
#[derive(Debug, PartialEq)]
pub(crate) struct Judged {
    pub version: String,
    pub release: String,
    pub restarts: String,
    pub off: Vec<String>,
}

/// Judge a machine's facts. `Err` when a fact was not read.
pub(crate) fn judge(facts: &str) -> Result<Judged, String> {
    let line = |what: &str| -> Option<String> {
        facts.lines().map(str::trim).find_map(|l| {
            let rest = l.strip_prefix("GBSG ")?;
            if rest == what {
                return Some(String::new());
            }
            rest.strip_prefix(&format!("{what} "))
                .map(|v| v.trim().to_string())
        })
    };
    let need = |what: &str| line(what).ok_or_else(|| format!("{what} was not read"));
    let current = need("current")?;
    let record = need("record")?;
    let version = need("version")?;
    let conf = need("conf")?;
    let unit = need("unit")?;
    let prop = |k: &str| {
        unit.split_whitespace()
            .find_map(|p| p.strip_prefix(&format!("{k}=")))
            .unwrap_or("")
            .to_string()
    };
    if prop("LoadState").is_empty() || prop("ActiveState").is_empty() {
        return Err("the scapegoat service's state was not read".into());
    }
    let mut off = Vec::new();
    // The release in place: <HOME>/<sha256>/scapegoat-<version>.tar.gz.
    let mut parts = current.rsplit('/');
    let archive = parts.next().unwrap_or("").to_string();
    let sha = parts.next().unwrap_or("").to_string();
    let pinned = archive
        .strip_prefix("scapegoat-")
        .and_then(|a| a.strip_suffix(".tar.gz"))
        .unwrap_or("")
        .to_string();
    if current.is_empty() {
        off.push(format!("no scapegoat release is in place ({HOME}/current is absent): phase 13 installed none, or its last install failed"));
    } else if record.is_empty() {
        off.push(format!(
            "{RECORD} records no release: phase 13 has not finished an install of {archive}"
        ));
    } else if record != sha {
        off.push(format!("the release installed ({RECORD}: {}) is not the one in place ({archive}, {}): phase 13 has not finished installing it", short(&record), short(&sha)));
    }
    if version.is_empty() {
        off.push(format!(
            "no installed version is read from {VERSION_FILE}: scapegoat's installer has not run"
        ));
    } else if !pinned.is_empty() && version != pinned {
        off.push(format!(
            "the installed program is {version}, not the release in place's {pinned}"
        ));
    }
    if conf != "present" {
        off.push(format!(
            "{CONF} is absent or empty: the machine's scapegoat_toml was not written (GB-604)"
        ));
    }
    if prop("LoadState") != "loaded" {
        off.push(format!("the scapegoat service is {}", prop("LoadState")));
    } else if prop("ActiveState") != "active" || prop("SubState") != "running" {
        off.push(format!(
            "the scapegoat service is {}/{}, not active/running",
            prop("ActiveState"),
            prop("SubState")
        ));
    }
    Ok(Judged {
        version,
        release: if archive.is_empty() {
            String::new()
        } else {
            format!("{archive} ({})", short(&sha))
        },
        restarts: prop("NRestarts"),
        off,
    })
}

/// A SHA-256 as a row shows it.
fn short(sha: &str) -> &str {
    sha.get(..12).unwrap_or(sha)
}

/// The `--live` row of one machine.
pub(crate) fn row(repo: &Path, inv: &[String], node: &str) -> Check {
    let name = format!("scapegoat {node}");
    let fix = Some("run join-node phase 13 for this machine again (it writes scapegoat.toml and installs the pinned release), or correct what the row names, then run this again".to_string());
    match read(repo, inv, node).and_then(|f| judge(&f)) {
        Ok(j) if j.off.is_empty() => Check {
            name,
            ok: true,
            detail: format!("installed and running: scapegoat {} from {}, scapegoat.toml present, the service running (restarts since start: {})", j.version, j.release, j.restarts),
            fix: None,
        },
        Ok(j) => Check { name, ok: false, detail: format!("not as pinned: {}", j.off.join("; ")), fix },
        Err(why) => Check { name, ok: false, detail: format!("UNKNOWN — not read: {why}"), fix: None },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SHA: &str = "a763c2506b8834e51b85388260b366046039df603eaa37b801b1bd05e2878b37";

    fn good() -> String {
        format!(
            "c2-1 | CHANGED | rc=0 >>\n\
GBSG current /opt/goat/releases/scapegoat/{SHA}/scapegoat-0.1.0.tar.gz\n\
GBSG record {SHA}\n\
GBSG version 0.1.0\n\
GBSG conf present\n\
GBSG unit LoadState=loaded ActiveState=active SubState=running NRestarts=0 \n"
        )
    }

    /// What the read printed on a systemd host where the play had installed
    /// scapegoat 0.1.0, then with the service stopped and scapegoat.toml emptied.
    const MEASURED: &str = "sg-build-c | CHANGED | rc=0 >>
GBSG current /opt/goat/releases/scapegoat/a763c2506b8834e51b85388260b366046039df603eaa37b801b1bd05e2878b37/scapegoat-0.1.0.tar.gz
GBSG record a763c2506b8834e51b85388260b366046039df603eaa37b801b1bd05e2878b37
GBSG version 0.1.0
GBSG conf present
GBSG unit NRestarts=0 LoadState=loaded ActiveState=active SubState=running
";
    const MEASURED_STOPPED: &str = "sg-build-c | CHANGED | rc=0 >>
GBSG current /opt/goat/releases/scapegoat/a763c2506b8834e51b85388260b366046039df603eaa37b801b1bd05e2878b37/scapegoat-0.1.0.tar.gz
GBSG record a763c2506b8834e51b85388260b366046039df603eaa37b801b1bd05e2878b37
GBSG version 0.1.0
GBSG conf absent
GBSG unit NRestarts=0 LoadState=loaded ActiveState=inactive SubState=dead 
";

    #[test]
    fn what_a_real_install_printed_is_judged() {
        assert_eq!(judge(MEASURED).unwrap().off, Vec::<String>::new());
        let off = judge(MEASURED_STOPPED).unwrap().off;
        assert_eq!(off.len(), 2, "{off:?}");
        assert!(
            off[0].contains("GB-604") && off[1].contains("inactive/dead"),
            "{off:?}"
        );
    }

    #[test]
    fn a_machine_installed_and_running_at_its_pin_passes() {
        let j = judge(&good()).unwrap();
        assert_eq!(j.off, Vec::<String>::new());
        assert_eq!(j.version, "0.1.0");
        assert_eq!(j.release, "scapegoat-0.1.0.tar.gz (a763c2506b88)");
        assert_eq!(j.restarts, "0");
    }

    #[test]
    fn each_part_off_on_its_own_is_named() {
        let other = "0".repeat(64);
        for (from, to, says) in [
            (
                format!("GBSG record {SHA}"),
                "GBSG record".to_string(),
                "records no release".to_string(),
            ),
            (
                format!("GBSG record {SHA}"),
                format!("GBSG record {other}"),
                "is not the one in place (scapegoat-0.1.0.tar.gz, a763c2506b88)".to_string(),
            ),
            (
                "GBSG version 0.1.0".into(),
                "GBSG version 0.0.9".into(),
                "the installed program is 0.0.9, not the release in place's 0.1.0".into(),
            ),
            (
                "GBSG version 0.1.0".into(),
                "GBSG version".into(),
                "scapegoat's installer has not run".into(),
            ),
            (
                "GBSG conf present".into(),
                "GBSG conf absent".into(),
                "scapegoat_toml was not written (GB-604)".into(),
            ),
            (
                "ActiveState=active SubState=running".into(),
                "ActiveState=failed SubState=failed".into(),
                "is failed/failed, not active/running".into(),
            ),
            (
                "ActiveState=active SubState=running".into(),
                "ActiveState=activating SubState=auto-restart".into(),
                "is activating/auto-restart".into(),
            ),
            (
                "LoadState=loaded ActiveState=active".into(),
                "LoadState=not-found ActiveState=inactive".into(),
                "the scapegoat service is not-found".into(),
            ),
        ] {
            let g = good();
            assert!(g.contains(&from), "{from}");
            let off = judge(&g.replace(&from, &to)).unwrap().off;
            assert!(
                off.len() == 1 && off[0].contains(&says),
                "{from} -> {to}: {off:?}"
            );
        }
    }

    #[test]
    fn no_release_in_place_is_named_once_for_the_release() {
        let g = good().replace(
            &format!("GBSG current /opt/goat/releases/scapegoat/{SHA}/scapegoat-0.1.0.tar.gz"),
            "GBSG current",
        );
        let off = judge(&g).unwrap().off;
        assert!(
            off.len() == 1 && off[0].contains("no scapegoat release is in place"),
            "{off:?}"
        );
    }

    #[test]
    fn a_fact_that_was_not_read_is_unknown_and_never_a_pass() {
        for gone in [
            "GBSG current",
            "GBSG record",
            "GBSG version",
            "GBSG conf",
            "GBSG unit",
        ] {
            let facts: String = good()
                .lines()
                .filter(|l| !l.starts_with(gone))
                .map(|l| format!("{l}\n"))
                .collect();
            assert!(judge(&facts).is_err(), "{gone}");
        }
        assert!(judge(&good().replace(
            "LoadState=loaded ActiveState=active SubState=running NRestarts=0 ",
            ""
        ))
        .is_err());
    }

    #[test]
    fn the_read_templates_nothing_and_changes_nothing() {
        let cmd = read_cmd();
        assert!(!cmd.contains("{{"), "nothing is templated: {cmd}");
        for verb in [
            "rm ",
            "sed -i",
            "systemctl restart",
            "systemctl start",
            "tee ",
            " > /",
            "install.sh",
        ] {
            assert!(!cmd.contains(verb), "{verb}");
        }
    }

    /// The version read takes the installed program's own constant: run the
    /// read's `sed` on the line scapegoat 0.1.0 ships.
    #[test]
    fn the_version_read_takes_the_programs_constant() {
        let d = tempfile::tempdir().unwrap();
        let f = d.path().join("__init__.py");
        std::fs::write(&f, "\"\"\"core\"\"\"\n\nVERSION = \"0.1.0\"\n").unwrap();
        let line = read_cmd()
            .split("; ")
            .find(|l| l.contains("GBSG version"))
            .unwrap()
            .replace(VERSION_FILE, f.to_str().unwrap());
        let out = std::process::Command::new("sh")
            .arg("-c")
            .arg(&line)
            .output()
            .unwrap();
        assert_eq!(String::from_utf8_lossy(&out.stdout), "GBSG version 0.1.0\n");
    }
}
