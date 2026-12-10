//! Whether a simple boundary is doing its job, read on the machine:
//! `doctor --target simple-boundary --site <site> --live`, for a type whose
//! file lists `checks: [simple-boundary]` (docs/design/simple-boundary-node.md
//! section 8). One shell command over Ansible reads, as root because the
//! receiver file is root's alone, and changes nothing; the judging is here. A
//! fact that could not be read is unknown, which is not a pass.

use std::path::Path;

use crate::push;
use crate::Check;

/// The name a type file lists in `checks:`.
pub(crate) const KEY: &str = "simple-boundary";

/// The boundary monitor's port, fixed in its unit (`ops/simple-bn/systemd/bn-monitor.service`).
const MONITOR_PORT: u16 = 8740;

/// How recent the tunnel's last WireGuard handshake must be. WireGuard renews
/// the session every two minutes while the sender sends, so three is one missed.
const HANDSHAKE_SECONDS: u64 = 180;

/// What is read: one `GBSB <what> <value...>` line per fact. The values are
/// never addresses of the receiver; the receiver file is read for its
/// encryption and tunnel interface lines only.
const READ: &str = concat!(
    "E=/etc/simple-bn/receiver.env; ",
    "for u in simple-bn-sender bn-monitor; do echo \"GBSB unit $u $(systemctl is-active $u 2>/dev/null || true)\"; done; ",
    "echo \"GBSB file $(stat -c '%a %U' $E 2>/dev/null || echo absent)\"; ",
    "echo \"GBSB enc $(sed -n 's/^SIMPLE_BN_ENCRYPTION=//p' $E 2>/dev/null)\"; ",
    "W=$(sed -n 's/^SIMPLE_BN_WG_INTERFACE=//p' $E 2>/dev/null); ",
    "echo \"GBSB mesh $(ip -4 -o addr show wt0 2>/dev/null | awk '{print $4}' | cut -d/ -f1)\"; ",
    "echo \"GBSB listen $(ss -Hltn 'sport = :8740' 2>/dev/null | awk '{print $4}' | tr '\\n' ' ')\"; ",
    "if [ -n \"$W\" ] && [ \"$W\" != none ]; then echo \"GBSB wg $W $(wg show \"$W\" latest-handshakes 2>/dev/null | awk '{print $2}' | sort -n | tail -1) $(date +%s)\"; fi; ",
    "if command -v swanctl >/dev/null 2>&1; then echo \"GBSB sas $(swanctl --list-sas 2>/dev/null | grep -c ESTABLISHED) $(swanctl --list-sas 2>/dev/null | grep -c INSTALLED)\"; fi"
);

/// The facts one machine printed, or why there are none.
fn read(repo: &Path, inv: &[String], node: &str) -> Result<String, String> {
    let mut args = inv.to_vec();
    args.extend([
        node.to_string(),
        "-b".into(),
        "-m".into(),
        "shell".into(),
        "-a".into(),
        READ.into(),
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

/// Judge a machine's facts: (what holds, what is off). `Err` when a fact was not read.
pub(crate) fn judge(facts: &str) -> Result<(Vec<String>, Vec<String>), String> {
    let line = |what: &str| {
        facts.lines().map(str::trim).find_map(|l| {
            l.strip_prefix(&format!("GBSB {what}"))
                .filter(|r| r.is_empty() || r.starts_with(' '))
                .map(str::trim)
                .map(String::from)
        })
    };
    let (mut held, mut off) = (Vec::new(), Vec::new());
    for unit in ["simple-bn-sender", "bn-monitor"] {
        match line(&format!("unit {unit}"))
            .ok_or_else(|| format!("{unit}'s state was not read"))?
            .as_str()
        {
            "active" => held.push(format!("{unit} running")),
            "" => off.push(format!("{unit} is not found")),
            s => off.push(format!("{unit} is {s}")),
        }
    }
    match line("file")
        .ok_or("the receiver file's mode was not read")?
        .as_str()
    {
        "600 root" => held.push("the receiver file is root's alone (600)".into()),
        "absent" => off.push("/etc/simple-bn/receiver.env is not there".into()),
        m => off.push(format!("/etc/simple-bn/receiver.env is {m}, not 600 root")),
    }
    let mesh = line("mesh").ok_or("the mesh address was not read")?;
    let listen = line("listen").ok_or("the monitor's listening address was not read")?;
    let addrs: Vec<&str> = listen.split_whitespace().collect();
    let want = format!("{mesh}:{MONITOR_PORT}");
    if mesh.is_empty() {
        off.push("the machine has no mesh address (wt0), which the monitor answers on".into());
    } else if addrs.is_empty() {
        off.push(format!("nothing listens on port {MONITOR_PORT}"));
    } else if addrs.iter().all(|a| *a == want) {
        held.push(format!(
            "the monitor answers on the mesh address only ({want})"
        ));
    } else {
        off.push(format!(
            "the monitor listens on {} as well as or instead of the mesh address",
            addrs
                .iter()
                .filter(|a| **a != want)
                .copied()
                .collect::<Vec<_>>()
                .join(", ")
        ));
    }
    let enc = line("enc").ok_or("the encryption stage was not read")?;
    match enc.as_str() {
        "none" => held.push("encryption stage 0 (plain; synthetic data only)".into()),
        "wireguard" => {
            let wg = line("wg").ok_or("stage 1, and the tunnel interface was not read")?;
            let w: Vec<&str> = wg.split_whitespace().collect();
            let (iface, last, now) = match w.as_slice() {
                [i, l, n] => (*i, l.parse::<u64>().ok(), n.parse::<u64>().ok()),
                [i, n] => (*i, None, n.parse::<u64>().ok()),
                _ => return Err(format!("stage 1, and the tunnel {wg:?} was not read")),
            };
            match (last, now) {
                (Some(l), Some(n)) if l > 0 && n.saturating_sub(l) <= HANDSHAKE_SECONDS => held
                    .push(format!(
                        "stage 1: tunnel {iface} up, last handshake {} s ago",
                        n.saturating_sub(l)
                    )),
                (Some(l), Some(n)) if l > 0 => off.push(format!(
                    "stage 1: tunnel {iface}'s last handshake was {} s ago",
                    n.saturating_sub(l)
                )),
                (_, Some(_)) => off.push(format!(
                    "stage 1: tunnel {iface} has never had a handshake with the receiver"
                )),
                _ => return Err(format!("stage 1, and the tunnel {wg:?} was not read")),
            }
        }
        "ipsec" => {
            let sas = line("sas")
                .ok_or("stage 2 (IPsec), and its security associations were not read")?;
            let n: Vec<u64> = sas
                .split_whitespace()
                .filter_map(|x| x.parse().ok())
                .collect();
            match n.as_slice() {
                [ike, child] if *ike >= 1 && *child >= 1 => held.push(format!(
                    "stage 2: IPsec up ({ike} IKE SA established, {child} child SA installed)"
                )),
                [ike, child] => off.push(format!(
                    "stage 2: IPsec not up ({ike} IKE SA established, {child} child SA installed)"
                )),
                _ => {
                    return Err(format!(
                        "stage 2 (IPsec), and its security associations {sas:?} were not read"
                    ))
                }
            }
        }
        "receiver-transport" => {
            held.push("stage 2 with the receiver's own transport, which this does not read".into())
        }
        "" => return Err("the encryption stage was not read".into()),
        s => off.push(format!(
            "the receiver file names encryption {s}, which is no stage"
        )),
    }
    Ok((held, off))
}

/// The `--live` row of one machine.
pub(crate) fn row(repo: &Path, inv: &[String], node: &str) -> Check {
    let name = format!("simple boundary {node}");
    let fix = Some("run join-node phase 13 for the machine again (simple-bn.yml), and for a tunnel that is not up, check the receiver's side (docs/design/simple-boundary-node.md section 8)".to_string());
    match read(repo, inv, node).and_then(|f| judge(&f)) {
        Ok((held, off)) if off.is_empty() => Check {
            name,
            ok: true,
            detail: held.join("; "),
            fix: None,
        },
        Ok((_, off)) => Check {
            name,
            ok: false,
            detail: off.join("; "),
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

    const STAGE0: &str = "vm-node-1 | CHANGED | rc=0 >>\nGBSB unit simple-bn-sender active\nGBSB unit bn-monitor active\nGBSB file 600 root\nGBSB enc none\nGBSB mesh 100.127.0.9\nGBSB listen 100.127.0.9:8740 \n";

    #[test]
    fn a_boundary_at_stage_0_doing_its_job_passes() {
        let (held, off) = judge(STAGE0).unwrap();
        assert!(off.is_empty(), "{off:?}");
        assert!(
            held.iter().any(|h| h.contains("mesh address only"))
                && held.iter().any(|h| h.contains("stage 0")),
            "{held:?}"
        );
    }

    #[test]
    fn each_part_off_on_its_own_is_named() {
        for (from, to, says) in [
            (
                "simple-bn-sender active",
                "simple-bn-sender failed",
                "simple-bn-sender is failed",
            ),
            (
                "bn-monitor active",
                "bn-monitor ",
                "bn-monitor is not found",
            ),
            (
                "file 600 root",
                "file 644 root",
                "is 644 root, not 600 root",
            ),
            ("file 600 root", "file absent", "is not there"),
            (
                "listen 100.127.0.9:8740 ",
                "listen 0.0.0.0:8740 ",
                "listens on 0.0.0.0:8740",
            ),
            (
                "listen 100.127.0.9:8740 ",
                "listen 100.127.0.9:8740 127.0.0.1:8740 ",
                "listens on 127.0.0.1:8740",
            ),
            (
                "listen 100.127.0.9:8740 ",
                "listen ",
                "nothing listens on port 8740",
            ),
            ("mesh 100.127.0.9", "mesh ", "no mesh address"),
        ] {
            let (_, off) = judge(&STAGE0.replace(from, to)).unwrap();
            assert!(
                off.len() == 1 && off[0].contains(says),
                "{from} -> {to}: {off:?}"
            );
        }
    }

    #[test]
    fn stage_1_is_held_to_a_recent_handshake() {
        let s1 = STAGE0.replace("enc none", "enc wireguard");
        let at = |l: &str| format!("{s1}GBSB wg sbn-rcv {l} 1000000\n");
        let (held, off) = judge(&at("999900")).unwrap();
        assert!(
            off.is_empty()
                && held
                    .iter()
                    .any(|h| h.contains("tunnel sbn-rcv up, last handshake 100 s ago")),
            "{held:?} {off:?}"
        );
        let (_, off) = judge(&at("999000")).unwrap();
        assert!(off[0].contains("last handshake was 1000 s ago"), "{off:?}");
        let (_, off) = judge(&at("0")).unwrap();
        assert!(off[0].contains("never had a handshake"), "{off:?}");
        assert!(
            judge(&s1).is_err(),
            "stage 1 with no tunnel line is unknown"
        );
    }

    #[test]
    fn stage_2_is_held_to_an_installed_sa() {
        let s2 = STAGE0.replace("enc none", "enc ipsec");
        let (held, off) = judge(&format!("{s2}GBSB sas 1 1\n")).unwrap();
        assert!(
            off.is_empty() && held.iter().any(|h| h.contains("IPsec up")),
            "{held:?} {off:?}"
        );
        let (_, off) = judge(&format!("{s2}GBSB sas 1 0\n")).unwrap();
        assert!(off[0].contains("IPsec not up"), "{off:?}");
        assert!(judge(&s2).is_err(), "stage 2 with no SA line is unknown");
    }

    #[test]
    fn a_fact_that_was_not_read_is_unknown_and_never_a_pass() {
        for gone in [
            "GBSB unit simple-bn-sender",
            "GBSB file",
            "GBSB enc",
            "GBSB mesh",
            "GBSB listen",
        ] {
            let facts: String = STAGE0
                .lines()
                .filter(|l| !l.starts_with(gone))
                .map(|l| format!("{l}\n"))
                .collect();
            assert!(judge(&facts).is_err(), "{gone}");
        }
        assert!(judge(&STAGE0.replace("enc none", "enc ")).is_err());
    }
}
