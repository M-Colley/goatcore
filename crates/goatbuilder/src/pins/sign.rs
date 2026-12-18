//! Regenerating the intent and signing it with the CA key.

use super::*;

/// What a regeneration did: the files written, and which intents CHANGED —
/// the only ones a re-sign may touch (an ECDSA signature is fresh every time,
/// so re-signing an unchanged intent is a diff that lands a pull request of
/// nothing but .sig files; measured five such PRs in one morning).
pub struct Regen {
    pub wrote: Vec<String>,
    pub changed_intents: Vec<String>,
}

pub fn regenerate(repo: &Path) -> Result<Regen> {
    let r = render_all(repo)?;
    let p = Paths::new(repo);
    let mut wrote = Vec::new();
    for (_, path, text) in &r.pins {
        std::fs::write(path, text).map_err(|e| {
            anyhow::Error::from(goat_errors::coded(
                "GB-254",
                format!("{}: {e}", path.display()),
            ))
        })?;
        wrote.push(p.rel(path));
    }
    let mut changed_intents = Vec::new();
    for (g, path, text, _doc, changed) in &r.intents {
        if let Some(d) = path.parent() {
            std::fs::create_dir_all(d)
                .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", d.display())))?;
        }
        std::fs::write(path, text).map_err(|e| {
            anyhow::Error::from(goat_errors::coded(
                "GB-254",
                format!("{}: {e}", path.display()),
            ))
        })?;
        wrote.push(p.rel(path));
        if *changed {
            changed_intents.push(g.clone());
        }
    }
    Ok(Regen {
        wrote,
        changed_intents,
    })
}

/// The CA key for a goatnet's intent: `GOAT_CA_KEY_<GOATNET>` when set, else
/// ~/.goat/state/<ca-name>/ca.key.age, the name derived from the
/// intent's ca_id (`dev-<name>-ecdsa-<date>`). Returns (key path, override
/// variable, ca_id); whether the file exists is the caller's refusal, in its
/// driver's words.
pub fn ca_key_for(intent: &Path, goatnet: &str) -> Result<(String, String, String)> {
    let ca = std::fs::read_to_string(intent)
        .ok()
        .and_then(|t| serde_json::from_str::<Value>(&t).ok())
        .and_then(|v| v.get("ca_id").and_then(|c| c.as_str()).map(String::from))
        .unwrap_or_default();
    if ca.is_empty() {
        return Err(goat_errors::coded(
            "GB-035",
            format!("intent for goatnet {goatnet} declares no ca_id"),
        )
        .into());
    }
    let override_var = format!("GOAT_CA_KEY_{}", goatnet.to_uppercase().replace('-', "_"));
    let key = match std::env::var(&override_var) {
        Ok(k) if !k.is_empty() => k,
        _ => {
            let s = ca.trim_start_matches("dev-");
            let name = match s.find("-ecdsa-") {
                Some(i) => &s[..i],
                None => s,
            };
            if name.is_empty() {
                return Err(goat_errors::coded(
                    "GB-035",
                    format!("cannot derive a CA name from ca_id '{ca}' (goatnet {goatnet})"),
                )
                .into());
            }
            format!(
                "{}/{name}/ca.key.age",
                crate::settings::state_dir_abs_global()
            )
        }
    };
    Ok((key, override_var, ca))
}

/// `intent-sign` for one goatnet's intent, from the enrollment module root.
/// The audit log is the project's (`settings::ca_audit_log_abs_global`), named
/// on the call, so the entry lands in one file whatever the tool was built from.
pub fn sign_intent(repo: &Path, intent: &Path, key: &str) -> Result<Vec<String>> {
    let out =
        sign_intent_cmd(repo, intent, &goatnet_rung(repo, intent)?, key)
            .output()
            .map_err(|e| {
                goat_errors::coded(
            "GB-320",
            format!("could not start env GOFIPS140=v1.0.0-c2097c7c go run ./cmd/intent-sign: {e}"),
        )
            })?;
    if !out.status.success() {
        return Err(goat_errors::coded(
            "GB-022",
            format!(
                "intent-sign for {} failed: {}",
                intent.display(),
                String::from_utf8_lossy(&out.stderr).trim()
            ),
        )
        .into());
    }
    Ok(String::from_utf8_lossy(&out.stdout)
        .lines()
        .map(String::from)
        .collect())
}

/// The goatnet_rung (ADR 1282) of the goatnet an intent is for. Each member's
/// rung is its own group's, else the one group_vars/all.yml declares; the
/// goatnet's is "prod" when any member's is, else the first member's, else
/// empty (not declared). Every declared value is checked, so a misspelled rung
/// on one member is refused whatever the others declare (GB-696). intent-sign
/// refuses a development CA on prod.
pub fn goatnet_rung(repo: &Path, intent: &Path) -> Result<String> {
    let text = std::fs::read_to_string(intent).map_err(|e| {
        anyhow::Error::from(goat_errors::coded(
            "GB-254",
            format!("{}: {e}", intent.display()),
        ))
    })?;
    let doc: Value = serde_json::from_str(&text).map_err(|e| {
        anyhow::Error::from(goat_errors::coded(
            "GB-254",
            format!("{}: {e}", intent.display()),
        ))
    })?;
    let p = Paths::new(repo);
    let rung_in = |vars: &BTreeMap<String, (Value, String)>, at: &str| -> Result<Option<String>> {
        match vars.get("goatnet_rung") {
            None | Some((Value::Null, _)) => Ok(None),
            Some((Value::String(r), _)) if r.trim().is_empty() => Ok(None),
            Some((Value::String(r), _))
                if ["dev", "preprod", "prod", "lab"].contains(&r.trim()) =>
            {
                Ok(Some(r.trim().to_string()))
            }
            Some((v, _)) => Err(goat_errors::coded(
                "GB-696",
                format!(
                    "{at} declares goatnet_rung: {v}, which is not one of dev, preprod, prod or lab"
                ),
            )
            .into()),
        }
    };
    let global = rung_in(&all_scope_vars(&p)?, "group_vars/all.yml")?;
    let mut rungs = Vec::new();
    for m in doc
        .get("members")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
    {
        let own = rung_in(
            &scope_vars(&p, &p.group_vars().join(m))?,
            &format!("group_vars/{m}"),
        )?;
        rungs.extend(own.or_else(|| global.clone()));
    }
    if rungs.is_empty() {
        rungs.extend(global);
    }
    Ok(if rungs.iter().any(|r| r == "prod") {
        "prod".to_string()
    } else {
        rungs.into_iter().next().unwrap_or_default()
    })
}

/// The command that signs one goatnet's intent with its CA key: what
/// [`sign_intent`] runs, and what a dry run prints for it. It hands
/// intent-sign the goatnet's rung ([`goatnet_rung`]), so a development CA is
/// refused on prod.
pub fn sign_intent_cmd(repo: &Path, intent: &Path, rung: &str, key: &str) -> Cmd {
    let home = std::env::var("HOME").unwrap_or_default();
    let audit = crate::settings::ca_audit_log_abs_global();
    let rung = format!("GOATNET_RUNG={rung}");
    // Through `env` so the build carries the Go Cryptographic Module
    // (docs/design/validated-encryption-every-hop.md row 8).
    let mut c = Cmd::new("env");
    c.current_dir(repo.join("ops/enrollment")).args([
        "GOFIPS140=v1.0.0-c2097c7c",
        &rung,
        "go",
        "run",
        "./cmd/intent-sign",
        "--intent",
        intent.to_str().unwrap_or(""),
        "--root-key",
        key,
        "--age-identity",
        &format!("{home}/.config/age/keys.txt"),
        "--audit-log",
        &audit,
    ]);
    c
}

/// A regenerated tree whose only difference from main is detached signatures
/// (or no difference) has nothing to land: the pin is already merged.
pub fn nothing_to_land(changed_paths: &[String]) -> bool {
    changed_paths.iter().all(|p| p.ends_with(".sig"))
}
