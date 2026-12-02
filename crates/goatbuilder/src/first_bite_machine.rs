//! Whether first-bite is installed and capturing as its machine declares, read on
//! the machine: `doctor --target first-bite --site <site> --live`, for the type
//! file's `checks: [first-bite]` (docs/design/goatbuilder-build-targets.md section
//! 3.2). It reads again what `ops/ansible/first-bite-deploy.yml` checked when it
//! installed: the release in place, the settings file capturing on the declared
//! interface and decoding with the installed dictionary, the service running, and
//! adds that the declared interface is on the machine. One shell command over
//! Ansible reads, and changes nothing; the declaration is the machine's own
//! inventory value, as the play reads it. A fact that could not be read is
//! unknown, which is not a pass.

use std::path::Path;

use crate::push;
use crate::Check;

/// The name a type file lists in `checks:`.
pub(crate) const KEY: &str = "first-bite";

/// Where the release-file role puts the component's archive, as the play sets it.
const HOME: &str = "/opt/goat/releases/first-bite";
/// The settings file first-bite's installer writes.
const ENV: &str = "/etc/first-bite/first-bite.env";
/// Where the installer puts a declared dictionary.
const DICT: &str = "/etc/first-bite/dictionary";

/// What is read: one `GBFB <what> <value...>` line per fact. Ansible fills the
/// two declarations from the machine's inventory before the shell runs.
fn read_cmd() -> String {
    [
        "echo GBFB declared-interface {{ (first_bite_interface | default('')) | string | quote }}".to_string(),
        "echo GBFB declared-dictionary {{ (first_bite_dictionary | default('')) | string | quote }}".to_string(),
        format!("echo \"GBFB current $(readlink -e {HOME}/current 2>/dev/null)\""),
        format!("echo \"GBFB env-read $(test -r {ENV} && echo yes || echo no)\""),
        format!("echo \"GBFB env-interface $(sed -n 's/^FIRST_BITE_INTERFACE=//p' {ENV} 2>/dev/null | tail -n 1)\""),
        format!("echo \"GBFB env-dictionary $(sed -n 's/^BITE_DICT_PATH=//p' {ENV} 2>/dev/null | tail -n 1)\""),
        "echo \"GBFB link $(ip -o link show dev {{ (first_bite_interface | default('')) | string | quote }} >/dev/null 2>&1 && echo present || echo absent)\"".to_string(),
        "echo \"GBFB unit $(systemctl show first-bite --property=LoadState,ActiveState,SubState,NRestarts 2>/dev/null | tr '\\n' ' ')\"".to_string(),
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

/// A settings value as the play compares it: the last line, quotes taken off.
fn unquote(v: &str) -> &str {
    let v = v.trim();
    v.strip_prefix('"')
        .and_then(|s| s.strip_suffix('"'))
        .unwrap_or(v)
}

/// What a machine's facts say: its installed archive's name and its restarts,
/// and what is off. `Err` when a fact was not read.
#[derive(Debug, PartialEq)]
pub(crate) struct Judged {
    pub archive: String,
    pub restarts: String,
    pub off: Vec<String>,
}

/// Judge a machine's facts. `Err` when a fact was not read.
pub(crate) fn judge(facts: &str) -> Result<Judged, String> {
    let line = |what: &str| -> Option<String> {
        facts.lines().map(str::trim).find_map(|l| {
            let rest = l.strip_prefix("GBFB ")?;
            if rest == what {
                return Some(String::new());
            }
            rest.strip_prefix(&format!("{what} "))
                .map(|v| v.trim().to_string())
        })
    };
    let need = |what: &str| line(what).ok_or_else(|| format!("{what} was not read"));
    let iface = need("declared-interface")?;
    let dict = need("declared-dictionary")?;
    let current = need("current")?;
    let env_read = need("env-read")?;
    let env_iface = need("env-interface")?;
    let env_dict = need("env-dictionary")?;
    let link = need("link")?;
    let unit = need("unit")?;
    let prop = |k: &str| {
        unit.split_whitespace()
            .find_map(|p| p.strip_prefix(&format!("{k}=")))
            .unwrap_or("")
            .to_string()
    };
    if prop("LoadState").is_empty() || prop("ActiveState").is_empty() {
        return Err("the first-bite service's state was not read".into());
    }
    let mut off = Vec::new();
    if iface.is_empty() {
        off.push("the machine declares no first_bite_interface (GB-415)".to_string());
    } else if link != "present" {
        off.push(format!(
            "the declared interface {iface} is not on the machine"
        ));
    }
    let archive = current.rsplit('/').next().unwrap_or("").to_string();
    if current.is_empty() {
        off.push(format!("no first-bite release is in place ({HOME}/current is absent): phase 13 installed none, or its last install failed"));
    }
    if env_read != "yes" {
        off.push(format!(
            "{ENV} is not there: first-bite's installer has not run"
        ));
    } else {
        let got = unquote(&env_iface);
        if !iface.is_empty() && got != iface {
            off.push(format!(
                "{ENV} captures on {}, not the declared {iface} (GB-416)",
                if got.is_empty() { "nothing" } else { got }
            ));
        }
        if !dict.is_empty() && unquote(&env_dict) != DICT {
            let got = unquote(&env_dict);
            off.push(format!("{ENV} does not decode with the installed dictionary {dict} (BITE_DICT_PATH is {}; GB-416)", if got.is_empty() { "unset" } else { got }));
        }
    }
    if prop("LoadState") != "loaded" {
        off.push(format!("the first-bite service is {}", prop("LoadState")));
    } else if prop("ActiveState") != "active" || prop("SubState") != "running" {
        off.push(format!(
            "the first-bite service is {}/{}, not active/running",
            prop("ActiveState"),
            prop("SubState")
        ));
    }
    Ok(Judged {
        archive,
        restarts: prop("NRestarts"),
        off,
    })
}

/// The `--live` row of one machine.
pub(crate) fn row(repo: &Path, inv: &[String], node: &str) -> Check {
    let name = format!("first-bite {node}");
    let fix = Some("run join-node phase 13 for this machine again (it installs the pinned release and checks its settings), or correct what the row names, then run this again".to_string());
    match read(repo, inv, node).and_then(|f| judge(&f)) {
        Ok(j) if j.off.is_empty() => Check {
            name,
            ok: true,
            detail: format!("installed and capturing: {} is in place, the settings capture on the declared interface, which is on the machine, and the service is running (restarts since start: {})", j.archive, j.restarts),
            fix: None,
        },
        Ok(j) => Check { name, ok: false, detail: format!("not as declared: {}", j.off.join("; ")), fix },
        Err(why) => Check { name, ok: false, detail: format!("UNKNOWN — not read: {why}"), fix: None },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const GOOD: &str = "vm-node-1 | CHANGED | rc=0 >>\n\
GBFB declared-interface tap0\n\
GBFB declared-dictionary weather-station\n\
GBFB current /opt/goat/releases/first-bite/0123abcd/first-bite-1.1.0-x86_64-linux-gnu.tar.gz\n\
GBFB env-read yes\n\
GBFB env-interface tap0\n\
GBFB env-dictionary \"/etc/first-bite/dictionary\"\n\
GBFB link present\n\
GBFB unit LoadState=loaded ActiveState=active SubState=running NRestarts=0 \n";

    #[test]
    fn a_machine_installed_and_capturing_as_declared_passes() {
        let j = judge(GOOD).unwrap();
        assert_eq!(j.off, Vec::<String>::new());
        assert_eq!(j.archive, "first-bite-1.1.0-x86_64-linux-gnu.tar.gz");
        assert_eq!(j.restarts, "0");
    }

    #[test]
    fn with_no_dictionary_declared_the_settings_dictionary_is_not_judged() {
        let facts = GOOD
            .replace("declared-dictionary weather-station", "declared-dictionary")
            .replace(
                "env-dictionary \"/etc/first-bite/dictionary\"",
                "env-dictionary",
            );
        assert_eq!(judge(&facts).unwrap().off, Vec::<String>::new());
    }

    #[test]
    fn each_part_off_on_its_own_is_named() {
        for (from, to, says) in [
            ("declared-interface tap0", "declared-interface", "declares no first_bite_interface"),
            ("link present", "link absent", "the declared interface tap0 is not on the machine"),
            ("GBFB current /opt/goat/releases/first-bite/0123abcd/first-bite-1.1.0-x86_64-linux-gnu.tar.gz", "GBFB current", "no first-bite release is in place"),
            ("env-interface tap0", "env-interface eth9", "captures on eth9, not the declared tap0"),
            ("env-interface tap0", "env-interface", "captures on nothing, not the declared tap0"),
            ("env-dictionary \"/etc/first-bite/dictionary\"", "env-dictionary /tmp/other", "BITE_DICT_PATH is /tmp/other"),
            ("ActiveState=active SubState=running", "ActiveState=failed SubState=failed", "is failed/failed, not active/running"),
            ("ActiveState=active SubState=running", "ActiveState=activating SubState=auto-restart", "is activating/auto-restart"),
            ("LoadState=loaded ActiveState=active", "LoadState=not-found ActiveState=inactive", "the first-bite service is not-found"),
        ] {
            assert!(GOOD.contains(from), "{from}");
            let off = judge(&GOOD.replace(from, to)).unwrap().off;
            assert!(off.len() == 1 && off[0].contains(says), "{from} -> {to}: {off:?}");
        }
    }

    #[test]
    fn no_settings_file_is_named_once() {
        let facts = GOOD
            .replace("env-read yes", "env-read no")
            .replace("env-interface tap0", "env-interface")
            .replace(
                "env-dictionary \"/etc/first-bite/dictionary\"",
                "env-dictionary",
            );
        let off = judge(&facts).unwrap().off;
        assert!(
            off.len() == 1 && off[0].contains("installer has not run"),
            "{off:?}"
        );
    }

    #[test]
    fn a_fact_that_was_not_read_is_unknown_and_never_a_pass() {
        for gone in [
            "GBFB declared-interface",
            "GBFB declared-dictionary",
            "GBFB current",
            "GBFB env-read",
            "GBFB env-interface",
            "GBFB env-dictionary",
            "GBFB link",
            "GBFB unit",
        ] {
            let facts: String = GOOD
                .lines()
                .filter(|l| !l.starts_with(gone))
                .map(|l| format!("{l}\n"))
                .collect();
            assert!(judge(&facts).is_err(), "{gone}");
        }
        assert!(judge(&GOOD.replace(
            "LoadState=loaded ActiveState=active SubState=running NRestarts=0 ",
            ""
        ))
        .is_err());
    }

    #[test]
    fn the_read_takes_both_declarations_from_the_inventory_and_changes_nothing() {
        let cmd = read_cmd();
        // Each declared value reaches the shell quoted, never as shell text.
        assert_eq!(
            cmd.matches("{{ (first_bite_interface | default('')) | string | quote }}")
                .count(),
            2
        );
        assert_eq!(
            cmd.matches("{{ (first_bite_dictionary | default('')) | string | quote }}")
                .count(),
            1
        );
        assert_eq!(cmd.matches("{{").count(), 3, "nothing else is templated");
        for verb in [
            "rm ",
            "sed -i",
            "systemctl restart",
            "systemctl start",
            "tee ",
            " > /",
        ] {
            assert!(!cmd.contains(verb), "{verb}");
        }
    }
}
