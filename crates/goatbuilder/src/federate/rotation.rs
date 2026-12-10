//! `goatbuilder federate rotate <partner> <key>`: replace one key of a running
//! peering and run the command again from the first phase it changes
//! (docs/design/federation-key-rotation.md §5).
//!
//! Built: `leaves`, the peering leaves (K3). Phase 8 runs the leaf helper with
//! `--rotate` (`ops/federation/standup/peering_leaf_material.py`). It mints
//! and validates the new pairs beside a copy of the old ones (mode 0600) and
//! commits the rotation by renaming that directory to
//! `<work>/pki/.rotation-pending`. It then installs the new pairs and removes
//! the directory, old pairs included. A run killed after the commit is
//! finished by the next one from the pairs already minted, or rolled back to
//! the old pairs; it never mints a third. The run is phases 8 to 14. Phase 10 stops, as in every run, for the review of what apply rendered,
//! now with the new leaves, and phase 12 installs them. Once phase 8 has
//! passed, the command that carries on is the plain resume
//! (`goatbuilder federate <partner> --from 11`), so following a stop or a
//! failure never mints another set. Nothing the partner holds changes, so
//! no `rotation.json` is written: phase 3 and our package are untouched.
//!
//! Built: `carrier`, the forwarder carrier keys (K5): phase 2 passes the
//! rotation's id to the plays it runs, and goat-peering-wg and
//! goat-peering-forwarder each move the carrier's key in place, once, to
//! `.previous-<id>/` and make a new one (their `tasks/carrier-key.yml`). The id
//! is kept in `<work>/.rotation-carrier` from the start of the rotation until
//! phase 2 passes, so a resumed rotation passes the same id and sets nothing
//! aside twice. The keys are exchanged within phase 2's own forwarder sequence
//! (forwarder.rs), so nothing the partner holds changes, and no `rotation.json`
//! is written. The run is phases 2 to 14.
//!
//! Built: `transport`, the peering's WireGuard key (K4). Before
//! anything runs, the rotation's id is kept in `<work>/.rotation-transport`
//! and written as the nonce of `<work>/rotation.json`, once (§7 item 1c).
//! Phase 2 passes the id to goat-peering-wg, which moves the key aside, once,
//! to `.previous-<id>/`, makes a new one and restarts the link onto it (its
//! `tasks/transport-key.yml` and `tasks/transport-live.yml`). Phase 3 hashes
//! `rotation.json`, so it measures the new key into a new package, and phase
//! 5 offers that package to the partner. The run is phases 2 to 14. The
//! partner's phase 5 takes it once both sides compare its digest on the call
//! (`--accept-partner-package`, ADR 1229); until their phase 11 runs, the
//! tunnel is down (§3 K4).
//!
//! Built: `ipsec-leaf` and `ipsec-ca`, the IPsec credentials of an
//! `ipsec-fips` peering (K6, §8). The run is phases 11 to 14. Phase 11's
//! `peering-edge.yml` gets the rotation's id and kind (and, for `ipsec-ca`, the
//! partner's read-back of our new CA, `--partner-holds-ipsec-ca`, GB-303), and
//! goat-peering-edge checks the leaf an operator staged, sets the live pair
//! aside once, switches, re-authenticates and rolls back (its
//! `tasks/rotate.yml`). The rotation's record, `<work>/.rotation-ipsec`, is
//! written before phase 11 and removed once it passed; a resume of another kind
//! or read-back is refused (GB-298). `--retire <id>` passes the retire step,
//! which removes the set-aside key. A peering whose agreement chose another
//! transport has no IPsec leaf (GB-189).
//!
//! Built: `signing`, our package signing key (K1, ADR 1289 decisions 4 and 5).
//! `--new-seed <file>` names the operator's new seed (GB-496 when it is
//! missing, not a seed, or the current one), and a seed another peering also
//! resolves is refused (GB-495, naming it). The stage copies the current seed
//! beside itself as `<seed>.previous-<id>` (0600), writes `<work>/rotation.json`
//! once and the new seed over the file (a temporary file renamed, 0600). The
//! run is phases 3 to 5: phase 3 signs our package with the new seed, and
//! phase 5's directory step hands the key over with the previous seed
//! (`FED_PREVIOUS_SIGNING_KEY`) and stops at confirmation 1 with our new key
//! to read aloud. A resumed run keeps the id and takes no second seed. On a
//! peering with no directory the copy is removed at once; removing it once the
//! directory binds the new key is not built.
//!
//! `ca` runs in stages (ADR 1242; `ca_stages.rs`): `rotate <partner> ca`
//! prints where the rotation stands, an unknown stage word is GB-282, and a
//! stage's preconditions are checked (GB-318, GB-319) before its run.

use std::path::Path;

use anyhow::Result;

pub use super::ca_stages::CaArgs;
use super::run::Surface;

/// The stage word: `goatbuilder federate rotate <partner> <key>`. A peering
/// can never be named this (config.rs RESERVED_PEERING_NAMES).
pub const VERB: &str = "rotate";
use super::{Options, Phase};

/// `goatbuilder federate rotate <partner> <key>`.
#[derive(clap::Args, Debug)]
pub struct RotateArgs {
    /// The partner whose peering's key is replaced (the peering name, as declared).
    pub partner: String,
    /// The key: leaves, carrier, ipsec-leaf, ipsec-ca, transport, signing or ca. This build rotates leaves, carrier, ipsec-leaf, ipsec-ca, transport and signing, and our CA in stages (ca with a stage word; ca alone prints where its rotation stands).
    pub key: String,
    /// ipsec-ca only: the partner's attestation that it placed our new IPsec CA
    /// beside its current one: the sha256 fingerprint it read back from the file
    /// it placed. goatbuilder checks the fingerprint is our staged CA's; it
    /// cannot check the partner's edge.
    #[arg(long = "partner-holds-ipsec-ca", value_name = "SHA256")]
    pub partner_holds_ipsec_ca: Option<String>,
    /// ipsec-leaf or ipsec-ca: run the retire step of this rotation id, which
    /// removes the set-aside key. Only once phase 14 passed here after the
    /// switch (check the partner's on the call), and only while no other
    /// rotation is under way.
    #[arg(long, value_name = "ID")]
    pub retire: Option<String>,
    /// For `signing` only: the file of our new Ed25519 seed, made by hand like
    /// the first (64 hex characters or 32 bytes base64). It is written over
    /// the seed this peering signs with, and the current one is kept beside it
    /// for the directory hand-over (ADR 1289).
    #[arg(long, value_name = "FILE")]
    pub new_seed: Option<std::path::PathBuf>,
    /// For `ca` only, the stage: announce, switch, retire, gap or distrust.
    /// Without it, `rotate <partner> ca` prints where the rotation stands.
    pub stage: Option<String>,
    /// `ca announce` and `ca gap`: our next CA's certificate (PEM, the certificate alone).
    #[arg(long, value_name = "PEM")]
    pub next_ca: Option<std::path::PathBuf>,
    /// `ca gap`: the CA may be compromised; never overlapped, retired at once.
    #[arg(long)]
    pub compromised: bool,
    /// `ca switch --back`: before phase 14 passes, put back the leaves the switch replaced.
    #[arg(long)]
    pub back: bool,
    /// `ca switch --and-retire`: switch and retire in one run, so each of our
    /// nodes restarts once: our package and the agreement name our next CA
    /// alone, and phase 8 re-issues our leaves under it.
    #[arg(long)]
    pub and_retire: bool,
    /// `ca distrust`: the fingerprint of the partner's CA this peering stops
    /// trusting now and never trusts again (sha256:<hex>, as read aloud).
    #[arg(long, value_name = "SHA256")]
    pub fingerprint: Option<String>,
    /// `ca distrust` of the partner's last trusted CA: data from the partner
    /// stops until a package naming another CA is confirmed. Without it, that
    /// distrust is refused.
    #[arg(long)]
    pub data_from_partner_stops: bool,
    /// The environment the peering is declared on.
    #[arg(long)]
    pub env: Option<String>,
    /// Which party we are.
    #[arg(long = "as", value_name = "SOVEREIGN")]
    pub as_party: Option<String>,
    /// The ansible group the edge runs in (default <partner>_edge).
    #[arg(long)]
    pub edge_group: Option<String>,
    /// The working directory (default $FED_WORK, else /var/lib/goat-federation/<partner>).
    #[arg(long)]
    pub work: Option<String>,
    /// Start at this phase instead of the key's first; a start after that
    /// phase replaces nothing.
    #[arg(long, default_value_t = 1)]
    pub from: u32,
    /// Print the phases and commands; change nothing.
    #[arg(long)]
    pub dry_run: bool,
}

impl RotateArgs {
    /// What `ca` takes after it.
    pub fn ca_args(&self) -> CaArgs {
        CaArgs {
            stage: self.stage.clone(),
            next_ca: self.next_ca.clone(),
            compromised: self.compromised,
            back: self.back,
            and_retire: self.and_retire,
            fingerprint: self.fingerprint.clone(),
            data_from_partner_stops: self.data_from_partner_stops,
        }
    }

    pub fn options<'a>(&'a self, mock: Option<&'a Path>, table: bool) -> Options<'a> {
        Options {
            with: &self.partner,
            env: self.env.as_deref(),
            r#as: self.as_party.as_deref(),
            edge_group: self.edge_group.as_deref(),
            work: self.work.as_deref(),
            mock,
            from: self.from,
            to: 99,
            dry_run: self.dry_run,
            table,
        }
    }
}

/// Whether this build rotates a key, and if not, why.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Gate {
    Built,
    /// Refused with GB-189, with the reason. Every key is built today; a key
    /// added to `rotate` before its rotation is starts here.
    #[allow(dead_code)]
    NotBuilt(&'static str),
    /// Rotated in stages, each its own run (`ca_stages.rs`).
    Stages,
}

/// The keys `rotate` names, and whether this build rotates each. A key moves
/// to `Built` only together with what makes its rotation safe end to end:
/// `transport` moved once the partner's phase 5 could take our new package
/// (ADR 1229, `confirm::incoming`).
pub const KEYS: &[(&str, Gate)] = &[
    ("leaves", Gate::Built),
    ("carrier", Gate::Built),
    ("ipsec-leaf", Gate::Built),
    ("ipsec-ca", Gate::Built),
    ("transport", Gate::Built),
    ("signing", Gate::Built),
    ("ca", Gate::Stages),
];

/// A rotation of keys phase 2 makes, under way: its id, and the file that
/// keeps it until phase 2 passes.
#[derive(Debug, Clone, PartialEq)]
pub struct Pending {
    pub id: String,
    pub file: std::path::PathBuf,
}

/// The file that keeps a carrier rotation's id in the working directory.
pub const CARRIER_FILE: &str = ".rotation-carrier";

/// The file that keeps a peering key rotation's id in the working directory.
pub const TRANSPORT_FILE: &str = ".rotation-transport";

/// The rotation record phase 3 reads (`run.rs`, `Paths::rotation`).
pub const RECORD_FILE: &str = "rotation.json";

/// The id of the carrier rotation under way in `work`, or a new one, written
/// to `<work>/.rotation-carrier` before anything runs.
#[cfg_attr(not(test), allow(dead_code))]
pub fn carrier_rotation(work: &Path) -> Result<Pending> {
    pending(work, CARRIER_FILE, "carrier")
}

/// The id of the peering key rotation under way in `work`, or a new one,
/// written to `<work>/.rotation-transport` before anything runs; then
/// `<work>/rotation.json` names it, so phase 3 measures a new package. The
/// record is written only when it does not already name this rotation, so a
/// resumed rotation leaves its bytes, and phase 3's digest, as they were.
fn transport_rotation_with_write(work: &Path, persist: bool) -> Result<Pending> {
    let t = pending_with_write(work, TRANSPORT_FILE, "transport", persist)?;
    if persist {
        write_transport_record(work, &t.id)?;
    }
    Ok(t)
}

fn write_transport_record(work: &Path, id: &str) -> Result<()> {
    let record = work.join(RECORD_FILE);
    let want = format!("{{\"key\":\"transport\",\"nonce\":\"{id}\"}}\n");
    if std::fs::read_to_string(&record).ok().as_deref() != Some(want.as_str()) {
        std::fs::create_dir_all(work)
            .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", work.display())))?;
        std::fs::write(&record, want)
            .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", record.display())))?;
    }
    Ok(())
}

/// A new rotation id: `<prefix>-<UTC time to the nanosecond>`, such as
/// `carrier-20261208T234343123456789Z`. The roles set a key aside once per id
/// (`.previous-<id>/`), so an id names one rotation: a second rotation that
/// took the id of the one before it would find that directory, move nothing
/// and make no new key. `taken` says whether an id is in use already.
pub(super) fn new_rotation_id(prefix: &str, taken: &dyn Fn(&str) -> bool) -> String {
    let base = format!(
        "{prefix}-{}",
        chrono::Utc::now().format("%Y%m%dT%H%M%S%9fZ")
    );
    let mut id = base.clone();
    let mut k = 1;
    while taken(&id) {
        k += 1;
        id = format!("{base}-{k}");
    }
    id
}

/// The id kept in `<work>/<name>`, or a new one (written there when
/// `persist` is true).
fn pending(work: &Path, name: &str, prefix: &str) -> Result<Pending> {
    pending_with_write(work, name, prefix, true)
}

fn pending_with_write(work: &Path, name: &str, prefix: &str, persist: bool) -> Result<Pending> {
    let file = work.join(name);
    let kept = std::fs::read_to_string(&file)
        .ok()
        .map(|s| s.trim().to_string());
    let id = match kept.filter(|s| !s.is_empty()) {
        Some(id) => id,
        None => {
            let id = new_rotation_id(prefix, &|_| false);
            if persist {
                std::fs::create_dir_all(work).map_err(|e| {
                    goat_errors::coded("GB-254", format!("{}: {e}", work.display()))
                })?;
                std::fs::write(&file, format!("{id}\n")).map_err(|e| {
                    goat_errors::coded("GB-254", format!("{}: {e}", file.display()))
                })?;
            }
            id
        }
    };
    if !id
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
    {
        return Err(goat_errors::coded(
            "GB-321",
            format!(
                "{} holds '{id}', which is not a rotation id; remove the file to start the rotation again",
                file.display()
            ),
        )
        .into());
    }
    Ok(Pending { id, file })
}

/// `vars` before every `-e fed_work=` of phase 2's plays.
fn phase_2_vars(phases: &mut [Phase], vars: &str) {
    for p in phases.iter_mut().filter(|p| p.n == 2) {
        p.cmd = p
            .cmd
            .replace(" -e fed_work='", &format!("{vars} -e fed_work='"));
    }
}

/// Phase 2 passes the carrier rotation's id to every play it runs, before
/// each play's `-e fed_work=`: goat-peering-wg's for the edge's carrier, and
/// goat-peering-forwarder's, with the peering's entry name, for the
/// forwarder's. A phase 2 without a forwarder has no carrier, and the edge's
/// role ignores the id when it has no carrier.
pub(super) fn carrier(phases: &mut [Phase], c: &Pending, partner: &str) {
    let vars = format!(
        " -e peering_wg_carrier_rotation='{id}' -e peering_forwarder_carrier_rotation='{id}' -e peering_forwarder_carrier_rotation_name='{partner}'",
        id = c.id
    );
    phase_2_vars(phases, &vars);
}

/// Phase 2 passes the peering key rotation's id to every play it runs, before
/// each play's `-e fed_work=`. Only goat-peering-wg reads it; an edge whose
/// transport is not WireGuard has no such key and ignores it.
pub(super) fn transport(phases: &mut [Phase], t: &Pending) -> Result<()> {
    inject(
        phases,
        2,
        &format!(" -e peering_wg_transport_rotation='{}'", t.id),
        "the peering key rotation",
    )
}

/// The run that rotates the peering key: phases 2 to 14, nothing skipped,
/// recorded as a `rotate` run. A start after phase 2 is kept and rotates
/// nothing, and writes no record. Until phase 2 passes, the command that
/// carries on is `rotate <partner> transport` again, which reads the same id.
/// The tunnel is down from phase 2 until the partner's phase 11 runs with
/// our new package (§3 K4): the partner runs `goatbuilder federate <us>
/// --from 5 --accept-partner-package <digest>`, the digest compared on the
/// call (ADR 1229).
#[cfg_attr(not(test), allow(dead_code))]
pub fn transport_run<'a>(o: &Options<'a>, work: &Path) -> Result<(Options<'a>, Surface)> {
    transport_run_with_write(o, work, true)
}

fn transport_run_with_write<'a>(
    o: &Options<'a>,
    work: &Path,
    persist: bool,
) -> Result<(Options<'a>, Surface)> {
    let from = o.from.max(2);
    let s = Surface {
        stage: "rotate",
        again: (from <= 2).then(|| format!("goatbuilder federate {VERB} {} transport", o.with)),
        rotate_transport: if from <= 2 {
            Some(transport_rotation_with_write(work, persist)?)
        } else {
            None
        },
        resume: false,
        ..Default::default()
    };
    Ok((Options { from, to: 14, ..*o }, s))
}

/// The run that rotates the carrier keys: phases 2 to 14, nothing skipped,
/// recorded as a `rotate` run. A start after phase 2 is kept and rotates
/// nothing: phase 2 is not in that run. Until phase 2 passes, the command
/// that carries on is `rotate <partner> carrier` again, which reads the same
/// id and so is the resume.
#[cfg_attr(not(test), allow(dead_code))]
pub fn carrier_run<'a>(o: &Options<'a>, work: &Path) -> Result<(Options<'a>, Surface)> {
    carrier_run_with_write(o, work, true)
}

fn carrier_run_with_write<'a>(
    o: &Options<'a>,
    work: &Path,
    persist: bool,
) -> Result<(Options<'a>, Surface)> {
    let from = o.from.max(2);
    let s = Surface {
        stage: "rotate",
        again: (from <= 2).then(|| format!("goatbuilder federate {VERB} {} carrier", o.with)),
        rotate_carrier: if from <= 2 {
            Some(pending_with_write(work, CARRIER_FILE, "carrier", persist)?)
        } else {
            None
        },
        resume: false,
        ..Default::default()
    };
    Ok((Options { from, to: 14, ..*o }, s))
}

/// The file that keeps an IPsec rotation's record until phase 11 passes.
pub const IPSEC_FILE: &str = ".rotation-ipsec";

/// The IPsec rotations of this peering, as this side ran them: each one's id,
/// kind, read-back, and when its phase 11 switched, its phase 14 passed after
/// the switch, and its retire step ran. The retire step is allowed only for a
/// rotation whose phase 14 passed here.
pub const IPSEC_LEDGER: &str = "ipsec-rotations.json";

/// An IPsec credential rotation (K6) for phase 11: its id, its kind (`leaf` or
/// `ca`), the partner's read-back of our new CA for `ca`, whether this run is
/// the retire step, and the record that keeps it (none for a retire).
#[derive(Debug, Clone, PartialEq)]
pub struct Ipsec {
    pub id: String,
    pub kind: &'static str,
    pub readback: Option<String>,
    pub retire: bool,
    pub file: Option<std::path::PathBuf>,
}

fn rotation_id_ok(id: &str) -> bool {
    !id.is_empty()
        && id
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
}

/// A sha256 fingerprint as read aloud (64 hex digits, either case, with or
/// without `sha256:`), in one form: `sha256:` and lowercase. `None` when it is
/// not one.
fn fingerprint(f: &str) -> Option<String> {
    let t = f.trim();
    let h = t
        .strip_prefix("sha256:")
        .or_else(|| t.strip_prefix("SHA256:"))
        .unwrap_or(t)
        .to_ascii_lowercase();
    (h.len() == 64 && h.chars().all(|c| c.is_ascii_hexdigit())).then(|| format!("sha256:{h}"))
}

/// The ledger of this peering's IPsec rotations (`IPSEC_LEDGER`): a list of
/// objects with `id`, `kind`, `readback` (for `ca`, the partner's attestation),
/// and the times `started`, `switched` (phase 11 passed), `accepted` (phase 14
/// passed after the switch) and `retired`.
fn ledger_read(work: &Path) -> Result<Vec<serde_json::Value>> {
    let f = work.join(IPSEC_LEDGER);
    match std::fs::read_to_string(&f) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Vec::new()),
        Err(e) => Err(goat_errors::coded(
            "GB-298",
            format!("{} cannot be read: {e}. Nothing ran", f.display()),
        )
        .into()),
        Ok(t) => serde_json::from_str::<serde_json::Value>(&t)
            .ok()
            .and_then(|v| v.get("rotations").and_then(|r| r.as_array()).cloned())
            .ok_or_else(|| {
                goat_errors::coded(
                    "GB-298",
                    format!(
                        "{} is not a ledger of IPsec rotations; it was left as it is. Nothing ran",
                        f.display()
                    ),
                )
                .into()
            }),
    }
}

fn ledger_write(work: &Path, rows: &[serde_json::Value]) -> Result<()> {
    let f = work.join(IPSEC_LEDGER);
    let tmp = f.with_extension("json.tmp");
    std::fs::write(
        &tmp,
        format!("{}\n", serde_json::json!({ "rotations": rows })),
    )
    .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", tmp.display())))?;
    std::fs::rename(&tmp, &f)
        .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", f.display())))?;
    Ok(())
}

/// Set `field` to now on the ledger rows `pick` chooses; best effort, as the
/// phase it records has already passed.
fn ledger_mark(
    work: &Path,
    field: &str,
    pick: &dyn Fn(&serde_json::Value) -> bool,
) -> Option<String> {
    let warn = |e: String| {
        Some(format!(
            "{} was not updated ({field}): {e}. Until it is, a new IPsec rotation does not wait for this one's retire, and --retire does not see it; check the working folder and record it by hand",
            work.join(IPSEC_LEDGER).display()
        ))
    };
    let mut rows = match ledger_read(work) {
        Ok(r) => r,
        Err(e) => return warn(e.to_string()),
    };
    let now = chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true);
    let mut changed = false;
    for r in rows.iter_mut().filter(|r| pick(r)) {
        r[field] = serde_json::json!(now);
        changed = true;
    }
    if changed {
        if let Err(e) = ledger_write(work, &rows) {
            return warn(e.to_string());
        }
    }
    None
}

fn has(r: &serde_json::Value, field: &str) -> bool {
    r.get(field)
        .and_then(|v| v.as_str())
        .is_some_and(|v| !v.is_empty())
}

/// The transport the agreement in `work` chose, if it can be read.
fn agreed_transport(work: &Path) -> Option<String> {
    let t = std::fs::read_to_string(work.join("agreement.json")).ok()?;
    let v: serde_json::Value = serde_json::from_str(&t).ok()?;
    v.get("transport")?.get("kind")?.as_str().map(String::from)
}

/// The IPsec rotation for `key` (`ipsec-leaf` or `ipsec-ca`), refused before
/// anything runs when the flags or the peering do not fit, else the one under
/// way in `work` (same kind and read-back) or a new one, recorded first.
#[cfg_attr(not(test), allow(dead_code))]
pub fn ipsec_rotation(
    work: &Path,
    partner: &str,
    key: &str,
    readback: Option<&str>,
    retire: Option<&str>,
    phase_11_in_run: bool,
) -> Result<Ipsec> {
    ipsec_rotation_with_write(work, partner, key, readback, retire, phase_11_in_run, true)
}

fn ipsec_rotation_with_write(
    work: &Path,
    partner: &str,
    key: &str,
    readback: Option<&str>,
    retire: Option<&str>,
    phase_11_in_run: bool,
    persist: bool,
) -> Result<Ipsec> {
    let kind = if key == "ipsec-ca" { "ca" } else { "leaf" };
    match agreed_transport(work).as_deref() {
        Some("ipsec-fips") => {}
        other => {
            return Err(goat_errors::coded(
                "GB-189",
                format!(
                    "`rotate {partner} {key}` rotates the IPsec leaf of an ipsec-fips peering, and this peering's agreement ({}) chose {}: its keys are rotated with leaves, carrier or transport",
                    work.join("agreement.json").display(),
                    other.unwrap_or("no transport this goatbuilder can read")
                ),
            )
            .into())
        }
    }
    let file = work.join(IPSEC_FILE);
    let ledger = ledger_read(work)?;
    if let Some(id) = retire {
        if !rotation_id_ok(id) {
            return Err(goat_errors::coded(
                "GB-189",
                format!("--retire '{id}' is not a rotation id (letters, digits, '-' and '_')"),
            )
            .into());
        }
        if readback.is_some() {
            return Err(goat_errors::coded(
                "GB-189",
                format!("--retire and --partner-holds-ipsec-ca do not go together: the retire step of '{id}' moves no CA and takes no attestation. Nothing ran"),
            )
            .into());
        }
        if file.exists() {
            return Err(goat_errors::coded(
                "GB-298",
                format!("{} records an IPsec rotation under way, so '{id}' is not retired: finish that rotation first (the command that started it), then retire. Nothing ran", file.display()),
            )
            .into());
        }
        let row = ledger.iter().find(|r| r["id"].as_str() == Some(id));
        let Some(row) =
            row.filter(|r| has(r, "switched") && has(r, "accepted") && !has(r, "retired"))
        else {
            return Err(goat_errors::coded(
                "GB-309",
                format!(
                    "the retire step finds no confirmed rotation to retire: {} shows no IPsec rotation '{id}' whose phase 11 switched and whose phase 14 passed here after the switch{}. Retire only an id the rotation printed, once phase 14 passed here after the switch, and the partner says theirs did. Nothing ran",
                    work.join(IPSEC_LEDGER).display(),
                    match row { Some(r) if has(r, "retired") => " (it is already retired)", Some(_) => " (phase 14 has not passed here since its switch)", None => "" }
                ),
            )
            .into());
        };
        let rkind = if row["kind"].as_str() == Some("ca") {
            "ca"
        } else {
            "leaf"
        };
        if rkind != kind {
            return Err(goat_errors::coded(
                "GB-298",
                format!("'{id}' was an ipsec-{rkind} rotation, not {key}: retire it as `rotate {partner} ipsec-{rkind} --retire {id}`. Nothing ran"),
            )
            .into());
        }
        return Ok(Ipsec {
            id: id.to_string(),
            kind: rkind,
            readback: None,
            retire: true,
            file: None,
        });
    }
    let readback = match (kind, readback) {
        ("ca", Some(f)) if fingerprint(f).is_some() => fingerprint(f),
        ("ca", got) => {
            return Err(goat_errors::coded(
                "GB-303",
                format!(
                    "`rotate {partner} ipsec-ca` switches to a leaf of our new CA only with the partner's attestation that it placed that CA: pass --partner-holds-ipsec-ca <sha256>, the fingerprint the partner read back from the file it placed ({}). Nothing ran",
                    match got { Some(f) => format!("'{f}' is not 64 hex digits"), None => "it was not given".to_string() }
                ),
            )
            .into())
        }
        (_, _) => None,
    };
    if let Ok(t) = std::fs::read_to_string(&file) {
        let v: Option<serde_json::Value> = serde_json::from_str(&t).ok();
        let (k, id, r) = match &v {
            Some(v) => (
                v["kind"].as_str().unwrap_or(""),
                v["id"].as_str().unwrap_or(""),
                v["readback"].as_str().and_then(fingerprint),
            ),
            None => ("", "", None),
        };
        if !matches!(k, "leaf" | "ca") || !rotation_id_ok(id) {
            return Err(goat_errors::coded(
                "GB-298",
                format!(
                    "{} is not a rotation record (it is empty, not JSON, or has no kind and id), so the rotation under way is not known. Read it, and the edge's /etc/swanctl/.previous-*/ directories, before removing it. Nothing ran",
                    file.display()
                ),
            )
            .into());
        }
        if k != kind || r != readback {
            return Err(goat_errors::coded(
                "GB-298",
                format!(
                    "{} records the IPsec rotation '{id}' (ipsec-{k}{}), which is not the one asked for ({key}{}). Finish it with the command that started it. Removing the file starts a new rotation id; the edge keeps .previous-{id}/ as it is (after a GB-302 rollback, with the old pair live), and nothing removes it yet. Nothing ran",
                    file.display(),
                    r.as_deref().map(|r| format!(", read-back {r}")).unwrap_or_default(),
                    readback.as_deref().map(|r| format!(", read-back {r}")).unwrap_or_default(),
                ),
            )
            .into());
        }
        return Ok(Ipsec {
            id: id.to_string(),
            kind,
            readback,
            retire: false,
            file: Some(file),
        });
    }
    if let Some(open) = ledger
        .iter()
        .find(|r| has(r, "switched") && !has(r, "retired"))
    {
        let (oid, ok) = (
            open["id"].as_str().unwrap_or(""),
            open["kind"].as_str().unwrap_or("leaf"),
        );
        return Err(goat_errors::coded(
            "GB-298",
            format!(
                "the IPsec rotation '{oid}' switched and is not retired, so its set-aside pair is still on the edge: retire it first, once phase 14 passed here after the switch and the partner says theirs did: goatbuilder federate {VERB} {partner} ipsec-{ok} --retire {oid}. Nothing ran"
            ),
        )
        .into());
    }
    let id = new_rotation_id("ipsec", &|id| {
        ledger.iter().any(|r| r["id"].as_str() == Some(id))
    });
    // A run that leaves phase 11 out rotates nothing, so it records nothing.
    if !phase_11_in_run {
        return Ok(Ipsec {
            id,
            kind,
            readback,
            retire: false,
            file: None,
        });
    }
    if persist {
        write_ipsec_record_and_ledger(work, &file, kind, &id, readback.as_deref(), ledger)?;
    }
    Ok(Ipsec {
        id,
        kind,
        readback,
        retire: false,
        file: Some(file),
    })
}

fn write_ipsec_record_and_ledger(
    work: &Path,
    file: &Path,
    kind: &str,
    id: &str,
    readback: Option<&str>,
    mut rows: Vec<serde_json::Value>,
) -> Result<()> {
    let mut rec = serde_json::json!({"kind": kind, "id": id});
    if let Some(r) = readback {
        rec["readback"] = serde_json::json!(r);
    }
    std::fs::create_dir_all(work)
        .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", work.display())))?;
    std::fs::write(file, format!("{rec}\n"))
        .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", file.display())))?;
    let mut row = serde_json::json!({
        "id": id,
        "kind": kind,
        "started": chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true),
    });
    if let Some(r) = readback {
        row["readback"] = serde_json::json!(r);
    }
    rows.push(row);
    ledger_write(work, &rows)
}

fn commit_pending(p: &Pending, label: &str, work: &Path) -> Result<()> {
    let kept = std::fs::read_to_string(&p.file)
        .ok()
        .map(|v| v.trim().to_string())
        .filter(|v| !v.is_empty());
    match kept {
        Some(existing) if existing == p.id => Ok(()),
        Some(existing) => Err(goat_errors::coded(
            "GB-298",
            format!(
                "{} records {label} rotation '{existing}', not '{}'; run the command again so it resumes '{existing}'. Nothing ran",
                p.file.display(),
                p.id
            ),
        )
        .into()),
        None => {
            std::fs::create_dir_all(work)
                .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", work.display())))?;
            std::fs::write(&p.file, format!("{}\n", p.id))
                .map_err(|e| goat_errors::coded("GB-254", format!("{}: {e}", p.file.display())))?;
            Ok(())
        }
    }
}

/// Persist any rotation record prepared in memory by [`rotate`] once
/// `Run::begin` holds `PeeringLock` on a real execution (`!dry_run` and no
/// `--mock`). Re-checks `<work>` state under the lock so concurrent callers
/// cannot overwrite an in-flight rotation.
pub(super) fn commit_surface(partner: &str, s: &Surface, work: &Path) -> Result<()> {
    if let Some(c) = &s.rotate_carrier {
        commit_pending(c, "carrier", work)?;
    }
    if let Some(t) = &s.rotate_transport {
        commit_pending(t, "peering key", work)?;
        write_transport_record(work, &t.id)?;
    }
    if let Some(i) = &s.rotate_ipsec {
        if let Some(file) = &i.file {
            let ledger = ledger_read(work)?;
            if let Ok(t) = std::fs::read_to_string(file) {
                let v: Option<serde_json::Value> = serde_json::from_str(&t).ok();
                let (k, id, r) = match &v {
                    Some(v) => (
                        v["kind"].as_str().unwrap_or(""),
                        v["id"].as_str().unwrap_or(""),
                        v["readback"].as_str().and_then(fingerprint),
                    ),
                    None => ("", "", None),
                };
                if k != i.kind || id != i.id || r != i.readback {
                    return Err(goat_errors::coded(
                        "GB-298",
                        format!(
                            "{} changed before this run took the peering lock ('{id}'); run the command again to resume or inspect the record. Nothing ran",
                            file.display()
                        ),
                    )
                    .into());
                }
            } else {
                if let Some(open) = ledger
                    .iter()
                    .find(|r| has(r, "switched") && !has(r, "retired"))
                {
                    let (oid, ok) = (
                        open["id"].as_str().unwrap_or(""),
                        open["kind"].as_str().unwrap_or("leaf"),
                    );
                    return Err(goat_errors::coded(
                        "GB-298",
                        format!(
                            "the IPsec rotation '{oid}' switched and is not retired, so its set-aside pair is still on the edge: retire it first, once phase 14 passed here after the switch and the partner says theirs did: goatbuilder federate {VERB} {partner} ipsec-{ok} --retire {oid}. Nothing ran"
                        ),
                    )
                    .into());
                }
                write_ipsec_record_and_ledger(
                    work,
                    file,
                    i.kind,
                    &i.id,
                    i.readback.as_deref(),
                    ledger,
                )?;
            }
        }
    }
    Ok(())
}

/// Phase 11 passes the IPsec rotation to its play, before its `-e fed_work=`.
/// Only goat-peering-edge reads these values.
pub(super) fn ipsec(phases: &mut [Phase], i: &Ipsec) -> Result<()> {
    let mut vars = format!(
        " -e peering_edge_rotation='{}' -e peering_edge_rotation_kind='{}'",
        i.id, i.kind
    );
    if let Some(r) = &i.readback {
        vars.push_str(&format!(" -e peering_edge_rotation_ca_readback='{r}'"));
    }
    if i.retire {
        vars.push_str(" -e peering_edge_rotation_retire='true'");
    }
    inject(phases, 11, &vars, "the IPsec rotation")
}

/// Put `vars` before every `-e fed_work=` of phase `n`, and refuse when there
/// is none: a rotation whose values reach no play would run the phase as a
/// plain one and report the rotation done.
fn inject(phases: &mut [Phase], n: u32, vars: &str, what: &str) -> Result<()> {
    let mut made = 0;
    for p in phases.iter_mut().filter(|p| p.n == n) {
        made += p.cmd.matches(" -e fed_work='").count();
        p.cmd = p
            .cmd
            .replace(" -e fed_work='", &format!("{vars} -e fed_work='"));
    }
    if made == 0 {
        return Err(goat_errors::coded(
            "GB-328",
            format!("phase {n} has no play to pass {what} to (no `-e fed_work=` in its command); nothing ran"),
        )
        .into());
    }
    Ok(())
}

/// The run that rotates the IPsec leaf: phases 11 to 14, nothing skipped,
/// recorded as a `rotate` run. A start after phase 11 is kept and rotates
/// nothing: phase 11 is not in that run.
pub fn ipsec_run<'a>(o: &Options<'a>, i: Ipsec, again: String) -> (Options<'a>, Surface) {
    let from = o.from.max(11);
    let s = Surface {
        stage: "rotate",
        again: (from <= 11).then_some(again),
        rotate_ipsec: (from <= 11).then_some(i),
        resume: false,
        ..Default::default()
    };
    (Options { from, to: 14, ..*o }, s)
}

/// Phase 8 replaces every leaf: `--rotate` on the leaf helper, and nothing
/// else in the plan changes.
pub(super) fn leaves(phases: &mut [Phase]) {
    for p in phases.iter_mut().filter(|p| p.n == 8) {
        p.cmd.push_str(" --rotate");
    }
}

/// A rotation of our signing key (K1, ADR 1289): its id, the seed file the
/// peering resolves (FED_SIGNING_KEY), and the copy of the previous seed kept
/// beside it for the directory hand-over.
#[derive(Debug, Clone, PartialEq)]
pub struct Signing {
    pub id: String,
    pub seed: std::path::PathBuf,
    pub previous: std::path::PathBuf,
}

/// An Ed25519 seed, 64 hex characters or 32 bytes base64, as FED_SIGNING_KEY
/// holds it.
pub fn seed_bytes(path: &Path) -> std::result::Result<[u8; 32], String> {
    use base64::Engine as _;
    let text = std::fs::read_to_string(path)
        .map_err(|e| format!("{} cannot be read: {e}", path.display()))?;
    let t = text.trim();
    let bytes: Option<Vec<u8>> = if t.len() == 64 && t.bytes().all(|c| c.is_ascii_hexdigit()) {
        (0..32)
            .map(|i| u8::from_str_radix(&t[2 * i..2 * i + 2], 16).ok())
            .collect()
    } else {
        base64::engine::general_purpose::STANDARD.decode(t).ok()
    };
    bytes
        .and_then(|b| <[u8; 32]>::try_from(b.as_slice()).ok())
        .ok_or_else(|| {
            format!(
                "{} is not an Ed25519 seed (64 hex characters or 32 bytes base64)",
                path.display()
            )
        })
}

/// The copy of the previous seed, beside the seed itself.
fn previous_of(seed: &Path, id: &str) -> std::path::PathBuf {
    let name = seed
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default();
    seed.with_file_name(format!("{name}.previous-{id}"))
}

/// `bytes` written to a new file at `to`, 0600, synced: never over an existing one.
fn write_new_0600(to: &Path, bytes: &[u8]) -> std::io::Result<()> {
    use std::io::Write as _;
    use std::os::unix::fs::OpenOptionsExt as _;
    let mut f = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(to)?;
    f.write_all(bytes)?;
    f.sync_all()
}

/// The new seed's file written over the seed: a temporary file beside it
/// (0600) renamed into place, so the seed holds the old bytes or the new ones.
fn replace_seed(seed: &Path, new_seed: &Path, id: &str) -> Result<()> {
    let g254 = |e: std::io::Error, p: &Path| -> anyhow::Error {
        goat_errors::coded("GB-254", format!("{}: {e}", p.display())).into()
    };
    let text = std::fs::read_to_string(new_seed).map_err(|e| g254(e, new_seed))?;
    let tmp = seed.with_file_name(format!(
        "{}.new-{id}",
        seed.file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_default()
    ));
    let _ = std::fs::remove_file(&tmp);
    write_new_0600(&tmp, format!("{}\n", text.trim()).as_bytes()).map_err(|e| g254(e, &tmp))?;
    std::fs::rename(&tmp, seed).map_err(|e| g254(e, seed))?;
    Ok(())
}

/// The signing key rotation under way in `work`, or a new one. A new one
/// needs `--new-seed` (GB-496 when it is missing, not a seed, or the current
/// one): the current seed is copied beside itself as `<seed>.previous-<id>`
/// (0600), `<work>/rotation.json` records the rotation once, and the new
/// seed is written over the seed. A rotation is under way when
/// `rotation.json` names `signing` and its copy is beside the seed: with the
/// new seed in place the run goes on with the same id and takes no second
/// seed; stopped before the new seed was written, it takes `--new-seed` under
/// the same id.
pub fn signing_rotation(work: &Path, seed: &Path, new_seed: Option<&Path>) -> Result<Signing> {
    signing_stage(work, seed, new_seed, true)
}

/// The rotation [`signing_rotation`] would make, for `--dry-run` and
/// `--mock`: the same checks and refusals, and no file written.
pub fn signing_plan(work: &Path, seed: &Path, new_seed: Option<&Path>) -> Result<Signing> {
    signing_stage(work, seed, new_seed, false)
}

fn signing_stage(
    work: &Path,
    seed: &Path,
    new_seed: Option<&Path>,
    write: bool,
) -> Result<Signing> {
    let g496 = |m: String| -> anyhow::Error {
        goat_errors::coded("GB-496", format!("`rotate signing`: {m}; nothing changed")).into()
    };
    let current = seed_bytes(seed).map_err(|e| g496(format!("the current seed {e}")))?;
    let new = match new_seed {
        Some(p) => Some(seed_bytes(p).map_err(|e| g496(format!("--new-seed {e}")))?),
        None => None,
    };
    let record = work.join(RECORD_FILE);
    let under_way = std::fs::read_to_string(&record)
        .ok()
        .and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok())
        .filter(|v| v["key"] == "signing")
        .and_then(|v| v["nonce"].as_str().map(String::from))
        .filter(|id| rotation_id_ok(id) && previous_of(seed, id).is_file());
    if let Some(id) = under_way {
        let previous = previous_of(seed, &id);
        let prev = seed_bytes(&previous)
            .map_err(|e| g496(format!("the previous seed kept for rotation {id}: {e}")))?;
        if current != prev {
            if new.is_some_and(|n| n != current) {
                return Err(g496(format!(
                    "rotation {id} is under way, and its new seed is already at {}; --new-seed names another seed. Carry on with `rotate <partner> signing` alone",
                    seed.display()
                )));
            }
            return Ok(Signing {
                id,
                seed: seed.to_path_buf(),
                previous,
            });
        }
        let (Some(n), Some(p)) = (new, new_seed) else {
            return Err(g496(format!(
                "rotation {id} stopped before its new seed was written: give the new seed with --new-seed <file>"
            )));
        };
        if n == current {
            return Err(g496(format!(
                "--new-seed {} is the current seed",
                p.display()
            )));
        }
        if write {
            replace_seed(seed, p, &id)?;
        }
        return Ok(Signing {
            id,
            seed: seed.to_path_buf(),
            previous,
        });
    }
    let (Some(n), Some(p)) = (new, new_seed) else {
        return Err(g496(
            "give the new seed with --new-seed <file>: an Ed25519 seed made by hand, like the first (64 hex characters or 32 bytes base64); goatbuilder never makes one".into(),
        ));
    };
    if n == current {
        return Err(g496(format!(
            "--new-seed {} is the current seed",
            p.display()
        )));
    }
    let id = new_rotation_id("signing", &|id| previous_of(seed, id).exists());
    let previous = previous_of(seed, &id);
    if !write {
        return Ok(Signing {
            id,
            seed: seed.to_path_buf(),
            previous,
        });
    }
    let g254 = |e: std::io::Error, p: &Path| -> anyhow::Error {
        goat_errors::coded("GB-254", format!("{}: {e}", p.display())).into()
    };
    let old = std::fs::read(seed).map_err(|e| g254(e, seed))?;
    write_new_0600(&previous, &old).map_err(|e| g254(e, &previous))?;
    std::fs::create_dir_all(work).map_err(|e| g254(e, work))?;
    std::fs::write(
        &record,
        format!("{{\"key\":\"signing\",\"nonce\":\"{id}\"}}\n"),
    )
    .map_err(|e| g254(e, &record))?;
    replace_seed(seed, p, &id)?;
    Ok(Signing {
        id,
        seed: seed.to_path_buf(),
        previous,
    })
}

/// Another peering's seed, read to compare with ours. One that cannot be
/// read or is not a seed refuses the rotation (GB-495, naming the peering and
/// the file): whether it is the same seed cannot be told.
fn other_seed(partner: &str, name: &str, path: &Path) -> Result<(String, [u8; 32])> {
    let k = seed_bytes(path).map_err(|e| {
        goat_errors::coded(
            "GB-495",
            format!("`rotate {partner} signing`: the peering(s) {name} may sign with the same seed: its seed {e}; nothing changed (ADR 1289 decision 4). Make that seed readable, or correct the goat_federation_signing_key its edge group names"),
        )
    })?;
    Ok((name.to_string(), k))
}

/// One rotation, one peering's seed (ADR 1289 decision 4): refused with
/// GB-495, naming them, when another peering signs with the same seed.
pub fn shared_seed(partner: &str, ours: [u8; 32], others: &[(String, [u8; 32])]) -> Result<()> {
    let same: Vec<&str> = others
        .iter()
        .filter(|(_, k)| *k == ours)
        .map(|(n, _)| n.as_str())
        .collect();
    if same.is_empty() {
        return Ok(());
    }
    Err(goat_errors::coded(
        "GB-495",
        format!(
            "`rotate {partner} signing`: the peering(s) {} sign with the same seed, so rotating it would change the key they present too; nothing changed (ADR 1289 decision 4). On a directory, which binds one key per party, every peering of ours signs with one seed, so a party with two or more peerings cannot rotate its signing key yet: rotating a shared seed for every peering together waits on a later decision. Without a directory, give this peering a seed of its own first",
            same.join(", ")
        ),
    )
    .into())
}

/// The run that rotates our signing key: phases 3 to 5, recorded as a
/// `rotate` run. Phase 3 signs our package with the new seed; phase 5's
/// directory step hands the key over with the previous seed and stops at
/// confirmation 1, where the partner reads our new key. A later start is the
/// ordinary run from there and hands nothing over.
pub fn signing_run<'a>(o: &Options<'a>, r: &Signing) -> (Options<'a>, Surface) {
    let from = o.from.max(3);
    let s = Surface {
        stage: "rotate",
        again: (from <= 5).then(|| format!("goatbuilder federate {VERB} {} signing", o.with)),
        previous_signing_key: (from <= 5).then(|| r.previous.clone()),
        resume: false,
        ..Default::default()
    };
    (
        Options {
            from,
            to: if from <= 5 { 5 } else { 14 },
            ..*o
        },
        s,
    )
}

/// The run that rotates the leaves: phases 8 to 14, nothing skipped, recorded
/// as a `rotate` run. A start after phase 8 (`--from 9` or later) is kept and
/// mints nothing: phase 8 is not in that run.
pub fn leaves_run<'a>(o: &Options<'a>) -> (Options<'a>, Surface) {
    let from = o.from.max(8);
    let s = Surface {
        stage: "rotate",
        again: (from <= 8).then(|| format!("goatbuilder federate {VERB} {} leaves", o.with)),
        rotate_leaves: from <= 8,
        resume: false,
        ..Default::default()
    };
    (Options { from, to: 14, ..*o }, s)
}

/// `goatbuilder federate rotate <partner> <key>`. `readback` and `retire` are
/// `--partner-holds-ipsec-ca` and `--retire`, which only the IPsec keys take;
/// `ca` holds the CA rotation's stage and its flags, which only `ca` takes.
pub fn rotate(
    repo: &Path,
    o: &Options,
    key: &str,
    readback: Option<&str>,
    retire: Option<&str>,
    new_seed: Option<&Path>,
    ca: &CaArgs,
) -> Result<crate::Report> {
    refused(o.with, key)?;
    refused_stage(o.with, key, ca.stage.as_deref())?;
    if readback.is_some() && key != "ipsec-ca" {
        return Err(goat_errors::coded("GB-189", format!("--partner-holds-ipsec-ca belongs to `goatbuilder federate rotate {} ipsec-ca`, not to `rotate {} {key}`", o.with, o.with)).into());
    }
    if retire.is_some() && !key.starts_with("ipsec-") {
        return Err(goat_errors::coded("GB-189", format!("--retire belongs to `goatbuilder federate rotate {} ipsec-leaf|ipsec-ca`, not to `rotate {} {key}`", o.with, o.with)).into());
    }
    if new_seed.is_some() && key != "signing" {
        return Err(goat_errors::coded("GB-189", format!("--new-seed belongs to `goatbuilder federate rotate {} signing`, not to `rotate {} {key}`", o.with, o.with)).into());
    }
    match key {
        "ca" => super::ca_stages::run(repo, o, ca),
        "signing" => {
            let work = super::work_dir(o);
            let SigningSeeds {
                seed,
                no_directory,
                others,
            } = signing_seeds(repo, o, &work)?;
            let ours = seed_bytes(&seed).map_err(|e| {
                goat_errors::coded(
                    "GB-496",
                    format!("`rotate signing`: the current seed {e}; nothing changed"),
                )
            })?;
            shared_seed(o.with, ours, &others)?;
            // --dry-run and --mock run nothing on a host: they change no file.
            let write = !o.dry_run && o.mock.is_none();
            let r = if write {
                signing_rotation(Path::new(&work), &seed, new_seed)?
            } else {
                signing_plan(Path::new(&work), &seed, new_seed)?
            };
            let (o, mut s) = signing_run(o, &r);
            if no_directory && write {
                // No directory to hand over to: the copy is not kept.
                let _ = std::fs::remove_file(&r.previous);
                s.previous_signing_key = None;
            }
            super::federate_with(repo, &o, &mut s)
        }
        "ipsec-leaf" | "ipsec-ca" => {
            // Two drivers: refused before the rotation's record is written.
            if super::declares_two_drivers(repo, o) {
                return Err(super::rotation_not_built(o.with));
            }
            let work = super::work_dir(o);
            let i = ipsec_rotation_with_write(
                Path::new(&work),
                o.with,
                key,
                readback,
                retire,
                o.from <= 11,
                false,
            )?;
            let mut again = format!("goatbuilder federate {VERB} {} {key}", o.with);
            if let Some(r) = &i.readback {
                again.push_str(&format!(" --partner-holds-ipsec-ca {r}"));
            }
            if i.retire {
                again.push_str(&format!(" --retire {}", i.id));
            }
            let (o, mut s) = ipsec_run(o, i, again);
            super::federate_with(repo, &o, &mut s)
        }
        "leaves" => {
            let (o, mut s) = leaves_run(o);
            super::federate_with(repo, &o, &mut s)
        }
        "carrier" => {
            no_carrier_refused(repo, o)?;
            let work = super::work_dir(o);
            let (o, mut s) = carrier_run_with_write(o, Path::new(&work), false)?;
            super::federate_with(repo, &o, &mut s)
        }
        "transport" => {
            let work = super::work_dir(o);
            let (o, mut s) = transport_run_with_write(o, Path::new(&work), false)?;
            super::federate_with(repo, &o, &mut s)
        }
        // A key marked Built without its run here is a mistake in this file.
        k => Err(goat_errors::coded(
            "GB-322",
            format!("`rotate {} {k}` is marked built but has no run", o.with),
        )
        .into()),
    }
}

/// What [`signing_seeds`] resolves for a signing key rotation.
struct SigningSeeds {
    /// The seed file this peering signs with.
    seed: std::path::PathBuf,
    /// The peering has no directory (FED_NO_DIRECTORY).
    no_directory: bool,
    /// Every other peering's seed that can be read, with its name.
    others: Vec<(String, [u8; 32])>,
}

/// The seed this peering signs with, as the run resolves FED_SIGNING_KEY for
/// it (preflight::derive_inputs: its edge group's goat_federation_signing_key,
/// or secrets.federation.signing_key; else the environment), whether it has no
/// directory, and the seed of every other peering in goatbuilder.yaml that can
/// be read (ADR 1289 decision 4).
fn signing_seeds(repo: &Path, o: &Options, work: &str) -> Result<SigningSeeds> {
    let cfg = super::config::load(&super::config_path(repo, o))?;
    let resolved = |p: &super::config::Peering, edge_group: &str, name: &str| -> Option<String> {
        super::preflight::derive_inputs(repo, &cfg, p, work, edge_group, None)
            .into_iter()
            .find(|i| i.name == name)
            .and_then(|i| i.value)
            .filter(|v| !v.is_empty())
    };
    let ours = super::declaration::peering(&cfg, o.with, o.env)?;
    let edge = super::run_edge_group(o);
    let seed = ours
        .and_then(|p| resolved(p, &edge, "FED_SIGNING_KEY"))
        .or_else(|| super::runenv::var("FED_SIGNING_KEY").ok().filter(|v| !v.is_empty()))
        .ok_or_else(|| goat_errors::coded("GB-496", format!("`rotate {} signing`: no seed is set for this peering: set goat_federation_signing_key in its edge group, or secrets.federation.signing_key; nothing changed", o.with)))?;
    let no_directory = ours
        .and_then(|p| resolved(p, &edge, "FED_NO_DIRECTORY"))
        .as_deref()
        == Some("1")
        || super::runenv::var("FED_NO_DIRECTORY").is_ok_and(|v| v == "1");
    let mut others = Vec::new();
    for p in cfg
        .peerings
        .iter()
        .filter(|p| ours.is_none_or(|q| !std::ptr::eq(*p, q)))
    {
        let name = if p.environment.is_empty() {
            p.with.clone()
        } else {
            format!("{} ({})", p.with, p.environment)
        };
        let theirs = resolved(p, &format!("{}_edge", p.with), "FED_SIGNING_KEY")
            .unwrap_or_else(|| seed.clone());
        if theirs == seed {
            // The same file is the same seed; ours is read, and refused when
            // unreadable, before the comparison.
            if let Ok(k) = seed_bytes(Path::new(&seed)) {
                others.push((name, k));
            }
        } else {
            others.push(other_seed(o.with, &name, Path::new(&theirs))?);
        }
    }
    Ok(SigningSeeds {
        seed: std::path::PathBuf::from(seed),
        no_directory,
        others,
    })
}

/// The carrier is the forwarder's (docs/design/peering-forwarder.md §2): a
/// peering no forwarder relays has none, and its edge's role ignores a carrier
/// rotation's id, so the run would pass having changed no key. Refused before
/// anything runs, and before the id is kept. A peering has a forwarder when
/// goatbuilder.yaml declares one, or when its edge group's hand-written
/// group_vars turn on `peering_wg_via_forwarder` (a hand-run deployment's
/// declaration, the role's own switch for the carrier), read in the group the
/// run deploys to ([`super::run_edge_group`]). An undeclared peering
/// is left to the run's own refusal (GB-149).
fn no_carrier_refused(repo: &Path, o: &Options) -> Result<()> {
    let cfg = super::config::load(&super::config_path(repo, o))?;
    let Some(p) = super::declaration::peering(&cfg, o.with, o.env)? else {
        return Ok(());
    };
    if p.forwarder.is_some() {
        // goatbuilder applies this forwarder: phase 2 runs its play with the
        // rotation's id after copying the edge's new carrier key
        // (forwarder::splice), so the forwarder takes the new key itself.
        return Ok(());
    }
    let edge_group = super::run_edge_group(o);
    if !super::peering_files::via_forwarder(repo, &edge_group) {
        return Err(goat_errors::coded(
            "GB-317",
            format!(
                "`rotate {w} carrier`: peering {w} on {env} declares no forwarder, neither in goatbuilder.yaml nor as `peering_wg_via_forwarder: true` in its edge group's group_vars, so its edge has no carrier to rotate (the carrier is the link to a peering forwarder, docs/design/peering-forwarder.md). Nothing ran (GB-317). Rotate its peering key with `rotate {w} transport` once that is built, or its leaves with `rotate {w} leaves`",
                w = o.with,
                env = p.environment
            ),
        )
        .into());
    }
    // A forwarder declared by hand: its entry, with the edge's carrier public
    // key, is in the operator's own group_vars, which a rotation cannot
    // change, and the edge's new key only exists once phase 2 has made it on
    // the edge. Rotating would leave the carrier down, so nothing runs.
    Err(goat_errors::coded(
        "GB-312",
        format!(
            "`rotate {w} carrier`: peering {w} on {env} is relayed by a forwarder declared by hand (`peering_wg_via_forwarder: true` in {edge_group}'s group_vars; goatbuilder.yaml does not declare it). Nothing ran (GB-312). The forwarder holds the edge's carrier public key in peering_forwarder_peerings[name={w}].edge_carrier_public_key, in its hand-written group_vars, which this rotation cannot change; the new value would be the edge's new carrier public key, which phase 2 makes on the edge, so it cannot be known before the rotation runs; and peering-forwarder.yml is the play that applies it. A rotation would leave the carrier down. To rotate this carrier, declare the forwarder on the peering in goatbuilder.yaml (`forwarder:` with its endpoint), run `goatbuilder federate allocate`, review and commit what it writes, and run `goatbuilder federate rotate {w} carrier` again: phase 2 then gives the forwarder the edge's new key itself",
            w = o.with,
            env = p.environment
        ),
    )
    .into())
}

/// The refusal for a key this build does not rotate, before anything runs.
pub fn refused(partner: &str, key: &str) -> Result<()> {
    let built = || {
        KEYS.iter()
            .filter(|(_, g)| *g == Gate::Built)
            .map(|(k, _)| *k)
            .collect::<Vec<_>>()
            .join(", ")
    };
    match KEYS.iter().find(|(k, _)| *k == key) {
        Some((_, Gate::Built)) => Ok(()),
        Some((k, Gate::NotBuilt(why))) => Err(goat_errors::coded(
            "GB-189",
            format!(
                "`rotate {partner} {k}` is designed, not built (docs/design/federation-key-rotation.md §5): {why}. This goatbuilder rotates {}",
                built()
            ),
        )
        .into()),
        Some((_, Gate::Stages)) => Ok(()),
        None => Err(goat_errors::coded(
            "GB-189",
            format!(
                "`rotate` takes one of {}, not '{key}'",
                KEYS.iter().map(|(k, _)| *k).collect::<Vec<_>>().join(", ")
            ),
        )
        .into()),
    }
}

/// A stage word is for `ca` alone; any other key given one is refused
/// before anything runs.
pub fn refused_stage(partner: &str, key: &str, stage: Option<&str>) -> Result<()> {
    match stage {
        Some(w) if key != "ca" => Err(goat_errors::coded(
            "GB-189",
            format!("`rotate {partner} {key}` takes no stage word ('{w}' given); only `rotate {partner} ca` runs in stages"),
        )
        .into()),
        _ => Ok(()),
    }
}

/// After phase `n` of a run passed. Once a rotate run's phase 8 has minted the
/// new leaves, the run carries on as the plain one: no `rotate` command is
/// offered again (it would mint another set), and the default resume is.
pub(super) fn after_phase(s: &mut Surface, n: u32, work: &Path) -> Vec<String> {
    let mut warnings = Vec::new();
    // Phase 14 passed: every IPsec rotation that switched and has not been
    // accepted since is accepted now, which is what allows its retire step.
    // Only a ledger that exists is touched: a peering with no IPsec rotation
    // has none.
    if n == 14 && work.join(IPSEC_LEDGER).exists() {
        warnings.extend(ledger_mark(work, "accepted", &|r| {
            has(r, "switched") && !has(r, "accepted")
        }));
    }
    if s.rotate_leaves && n == 8 {
        s.rotate_leaves = false;
        s.again = None;
    }
    // Phase 2 made and exchanged the new carrier keys, or made the new
    // peering key and put it on the interface: that rotation's phase 2 is
    // done, and a later run passes no id. `rotation.json` stays: phase 3
    // hashes it from now on (§7 item 1c).
    // Phase 11 passed the IPsec rotation to the edge, which switched (or
    // retired): its record is done, and a later run passes nothing.
    if n == 11 {
        if let Some(i) = s.rotate_ipsec.take() {
            s.again = None;
            let field = if i.retire { "retired" } else { "switched" };
            warnings.extend(ledger_mark(work, field, &|r| {
                r["id"].as_str() == Some(i.id.as_str())
            }));
            if let Some(f) = i.file {
                let _ = std::fs::remove_file(f);
            }
        }
    }
    if n == 2 {
        if s.rotate_carrier.is_some() || s.rotate_transport.is_some() {
            s.again = None;
        }
        for p in [s.rotate_carrier.take(), s.rotate_transport.take()]
            .into_iter()
            .flatten()
        {
            let _ = std::fs::remove_file(&p.file);
        }
    }
    warnings
}

#[cfg(test)]
mod tests {
    use super::*;

    fn code(e: &anyhow::Error) -> &str {
        e.downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.as_str())
            .unwrap_or_default()
    }

    /// `transport` is rotated now that the partner's phase 5 takes our new
    /// package (ADR 1229, `confirm::incoming`).
    #[test]
    fn transport_is_rotated_now_that_the_partner_can_receive_our_new_package() {
        assert!(refused("xab", "transport").is_ok());
    }

    const OLD_HEX: &str = "1111111111111111111111111111111111111111111111111111111111111111";
    const NEW_HEX: &str = "2222222222222222222222222222222222222222222222222222222222222222";

    /// A peering's working folder and its seed file (0600), holding `seed`.
    fn signing_work(seed: &str) -> (tempfile::TempDir, std::path::PathBuf, std::path::PathBuf) {
        use std::os::unix::fs::PermissionsExt;
        let d = tempfile::tempdir().unwrap();
        let work = d.path().join("work");
        std::fs::create_dir_all(&work).unwrap();
        let f = d.path().join("signing.key");
        std::fs::write(&f, format!("{seed}\n")).unwrap();
        std::fs::set_permissions(&f, std::fs::Permissions::from_mode(0o600)).unwrap();
        (d, work, f)
    }

    fn mode(p: &Path) -> u32 {
        use std::os::unix::fs::PermissionsExt;
        std::fs::metadata(p).unwrap().permissions().mode() & 0o777
    }

    /// `signing` rotates now: its stage keeps the previous seed for the
    /// directory hand-over, and the partner's phase 5 re-binds our new key
    /// (ADR 1289).
    #[test]
    fn signing_is_rotated_now_that_the_partner_can_re_bind_our_new_key() {
        assert!(refused("xab", "signing").is_ok());
    }

    /// The new seed is the operator's: missing, not a seed, or the current
    /// one is refused with GB-496 before anything changes.
    #[test]
    fn a_missing_or_wrong_new_seed_is_refused_gb_496_and_nothing_changes() {
        let (d, work, seed) = signing_work(OLD_HEX);
        let e = signing_rotation(&work, &seed, None).unwrap_err();
        assert_eq!(code(&e), "GB-496", "{e}");
        assert!(e.to_string().contains("--new-seed"), "{e}");
        let bad = d.path().join("bad");
        std::fs::write(&bad, "not a seed\n").unwrap();
        for f in [bad.clone(), d.path().join("absent"), seed.clone()] {
            let e = signing_rotation(&work, &seed, Some(&f)).unwrap_err();
            assert_eq!(code(&e), "GB-496", "{}: {e}", f.display());
        }
        let same = d.path().join("same");
        std::fs::write(&same, format!("{OLD_HEX}\n")).unwrap();
        let e = signing_rotation(&work, &seed, Some(&same)).unwrap_err();
        assert_eq!(code(&e), "GB-496", "{e}");
        assert!(e.to_string().contains("the current"), "{e}");
        assert_eq!(std::fs::read_to_string(&seed).unwrap().trim(), OLD_HEX);
        assert_eq!(
            std::fs::read_dir(&work).unwrap().count(),
            0,
            "nothing written in the working folder"
        );
        assert_eq!(
            std::fs::read_dir(d.path()).unwrap().count(),
            4,
            "no copy beside the seed"
        );
    }

    /// The stage keeps the current seed beside itself (0600), writes the new
    /// one over the file (0600), and records the rotation once.
    #[test]
    fn the_stage_keeps_the_previous_seed_writes_the_new_one_and_records_the_rotation() {
        let (d, work, seed) = signing_work(OLD_HEX);
        let new = d.path().join("new.seed");
        std::fs::write(&new, format!("{NEW_HEX}\n")).unwrap();
        let r = signing_rotation(&work, &seed, Some(&new)).unwrap();
        assert!(r.id.starts_with("signing-"), "{}", r.id);
        assert_eq!(
            r.previous,
            d.path().join(format!("signing.key.previous-{}", r.id))
        );
        assert_eq!(
            std::fs::read_to_string(&r.previous).unwrap().trim(),
            OLD_HEX
        );
        assert_eq!(mode(&r.previous), 0o600);
        assert_eq!(std::fs::read_to_string(&seed).unwrap().trim(), NEW_HEX);
        assert_eq!(mode(&seed), 0o600);
        assert_eq!(
            std::fs::read_to_string(work.join(RECORD_FILE)).unwrap(),
            format!("{{\"key\":\"signing\",\"nonce\":\"{}\"}}\n", r.id)
        );
        // A resumed run goes on with the same id and takes no second seed.
        let again = signing_rotation(&work, &seed, None).unwrap();
        assert_eq!(again, r);
        assert_eq!(std::fs::read_to_string(&seed).unwrap().trim(), NEW_HEX);
        let other = d.path().join("other.seed");
        std::fs::write(&other, format!("{}\n", "3".repeat(64))).unwrap();
        let e = signing_rotation(&work, &seed, Some(&other)).unwrap_err();
        assert_eq!(code(&e), "GB-496", "{e}");
        assert!(e.to_string().contains(&r.id), "{e}");
        assert_eq!(
            signing_rotation(&work, &seed, Some(&new)).unwrap(),
            r,
            "the same new seed again is the resume"
        );
    }

    /// `--dry-run` and `--mock` run nothing on a host, so they change no file:
    /// the plan checks the new seed as the stage does and writes nothing, not
    /// the copy aside, not rotation.json, not the seed.
    #[test]
    fn a_dry_run_or_mock_checks_the_new_seed_and_changes_no_file() {
        let (d, work, seed) = signing_work(OLD_HEX);
        let new = d.path().join("new.seed");
        std::fs::write(&new, format!("{NEW_HEX}\n")).unwrap();
        let before: Vec<_> = std::fs::read_dir(d.path())
            .unwrap()
            .map(|e| e.unwrap().file_name())
            .collect();
        let r = signing_plan(&work, &seed, Some(&new)).unwrap();
        assert!(r.id.starts_with("signing-"), "{}", r.id);
        assert_eq!(std::fs::read_to_string(&seed).unwrap().trim(), OLD_HEX);
        assert!(!r.previous.exists(), "the copy aside was written");
        assert!(
            !work.join(RECORD_FILE).exists(),
            "rotation.json was written"
        );
        let after: Vec<_> = std::fs::read_dir(d.path())
            .unwrap()
            .map(|e| e.unwrap().file_name())
            .collect();
        assert_eq!(before, after);
        assert_eq!(
            code(&signing_plan(&work, &seed, None).unwrap_err()),
            "GB-496"
        );
        assert_eq!(
            code(&signing_plan(&work, &seed, Some(&seed)).unwrap_err()),
            "GB-496"
        );
        // A rotation under way is planned under its id, still writing nothing.
        let started = signing_rotation(&work, &seed, Some(&new)).unwrap();
        assert_eq!(signing_plan(&work, &seed, None).unwrap(), started);
    }

    /// Another peering's seed that cannot be read or is not a seed refuses
    /// the rotation (GB-495, naming the peering and the file): whether it is
    /// the same seed cannot be told.
    #[test]
    fn another_peerings_seed_that_cannot_be_read_refuses_the_rotation() {
        let (d, _work, _seed) = signing_work(OLD_HEX);
        let missing = d.path().join("xac.key");
        let e = other_seed("xab", "xac", &missing).unwrap_err();
        assert_eq!(code(&e), "GB-495", "{e}");
        let m = e.to_string();
        assert!(
            m.contains("xac") && m.contains(&missing.display().to_string()),
            "{m}"
        );
        std::fs::write(&missing, "not a seed\n").unwrap();
        assert_eq!(
            code(&other_seed("xab", "xac", &missing).unwrap_err()),
            "GB-495"
        );
        std::fs::write(&missing, format!("{NEW_HEX}\n")).unwrap();
        let (n, k) = other_seed("xab", "xac", &missing).unwrap();
        assert_eq!((n.as_str(), k), ("xac", seed_bytes(&missing).unwrap()));
    }

    /// A run stopped after the copy aside but before the new seed was written
    /// takes the new seed under the same id.
    #[test]
    fn a_rotation_stopped_before_the_new_seed_was_written_takes_it_under_the_same_id() {
        let (d, work, seed) = signing_work(OLD_HEX);
        let id = "signing-20261204T170000Z";
        std::fs::write(
            work.join(RECORD_FILE),
            format!("{{\"key\":\"signing\",\"nonce\":\"{id}\"}}\n"),
        )
        .unwrap();
        std::fs::write(
            d.path().join(format!("signing.key.previous-{id}")),
            format!("{OLD_HEX}\n"),
        )
        .unwrap();
        assert_eq!(
            code(&signing_rotation(&work, &seed, None).unwrap_err()),
            "GB-496"
        );
        let new = d.path().join("new.seed");
        std::fs::write(&new, format!("{NEW_HEX}\n")).unwrap();
        let r = signing_rotation(&work, &seed, Some(&new)).unwrap();
        assert_eq!(r.id, id);
        assert_eq!(std::fs::read_to_string(&seed).unwrap().trim(), NEW_HEX);
    }

    /// One rotation, one peering's seed (ADR 1289 decision 4): another
    /// peering on the same seed refuses it with GB-495, naming them.
    #[test]
    fn a_seed_another_peering_signs_with_is_refused_gb_495_naming_it() {
        let ours = [1u8; 32];
        assert!(shared_seed("xab", ours, &[("xac".into(), [2u8; 32])]).is_ok());
        let e = shared_seed(
            "xab",
            ours,
            &[
                ("xac".into(), [2u8; 32]),
                ("xad".into(), ours),
                ("xae".into(), ours),
            ],
        )
        .unwrap_err();
        assert_eq!(code(&e), "GB-495", "{e}");
        let m = e.to_string();
        assert!(
            m.contains("xad") && m.contains("xae") && !m.contains("xac"),
            "{m}"
        );
        assert!(m.contains("directory"), "{m}");
    }

    /// The run is phases 3 to 5: phase 3 signs our package with the new seed,
    /// and phase 5 hands the key over to the directory with the previous seed
    /// and stops for confirmation 1.
    #[test]
    fn the_signing_run_is_phases_3_to_5_with_the_previous_seed_for_the_hand_over() {
        let r = Signing {
            id: "signing-x".into(),
            seed: "/s/k".into(),
            previous: "/s/k.previous-signing-x".into(),
        };
        let (o, s) = signing_run(&opts(1), &r);
        assert_eq!((o.from, o.to), (3, 5));
        assert_eq!(s.stage, "rotate");
        assert_eq!(
            s.previous_signing_key.as_deref(),
            Some(Path::new("/s/k.previous-signing-x"))
        );
        assert_eq!(
            s.again.as_deref(),
            Some("goatbuilder federate rotate xab signing")
        );
        let (o, _) = signing_run(&opts(6), &r);
        assert!(o.from >= 6, "a later start is kept");
    }

    /// --new-seed belongs to `signing` alone.
    #[test]
    fn a_new_seed_given_to_another_key_is_refused() {
        let e = rotate(
            Path::new("/nonexistent"),
            &opts(1),
            "leaves",
            None,
            None,
            Some(Path::new("/s")),
            &CaArgs::default(),
        )
        .unwrap_err();
        assert_eq!(code(&e), "GB-189");
        assert!(e.to_string().contains("--new-seed"), "{e}");
    }

    /// `ca` runs in stages (ADR 1242): the key is taken, and its stage word
    /// is read by ca_stages. Another key takes no stage word.
    #[test]
    fn our_ca_is_rotated_in_stages_and_no_other_key_takes_a_stage_word() {
        assert!(refused("xab", "ca").is_ok());
        assert!(refused_stage("xab", "ca", Some("announce")).is_ok());
        assert!(refused_stage("xab", "leaves", None).is_ok());
        let e = refused_stage("xab", "leaves", Some("announce")).unwrap_err();
        assert_eq!(code(&e), "GB-189");
        assert!(e.to_string().contains("takes no stage word"), "{e}");
    }

    #[test]
    fn every_key_but_ca_is_built_and_ca_runs_in_stages() {
        assert_eq!(
            KEYS.iter()
                .filter(|(_, g)| *g == Gate::Built)
                .map(|(k, _)| *k)
                .collect::<Vec<_>>(),
            [
                "leaves",
                "carrier",
                "ipsec-leaf",
                "ipsec-ca",
                "transport",
                "signing"
            ]
        );
        assert!(refused("xab", "leaves").is_ok());
        assert!(refused("xab", "carrier").is_ok());
        assert!(refused("xab", "transport").is_ok());
        assert!(refused("xab", "ipsec-leaf").is_ok());
        assert!(refused("xab", "ipsec-ca").is_ok());
    }

    fn ipsec_work(kind: &str) -> tempfile::TempDir {
        let d = tempfile::tempdir().unwrap();
        std::fs::write(
            d.path().join("agreement.json"),
            format!(r#"{{"transport":{{"kind":"{kind}"}}}}"#),
        )
        .unwrap();
        d
    }
    const FP: &str = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

    /// A new IPsec rotation is recorded before anything runs; a second call
    /// resumes it with the same id; another kind or read-back is GB-298.
    #[test]
    fn an_ipsec_rotation_is_recorded_once_and_resumed_by_its_kind_and_read_back() {
        let d = ipsec_work("ipsec-fips");
        let a = ipsec_rotation(d.path(), "xab", "ipsec-ca", Some(FP), None, true).unwrap();
        assert!(a.id.starts_with("ipsec-") && a.kind == "ca" && a.readback.as_deref() == Some(FP));
        let rec = std::fs::read_to_string(d.path().join(IPSEC_FILE)).unwrap();
        assert!(rec.contains(&a.id) && rec.contains(FP), "{rec}");
        let b = ipsec_rotation(d.path(), "xab", "ipsec-ca", Some(FP), None, true).unwrap();
        assert_eq!(a.id, b.id, "a resume passes the same id");
        let e = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, None, true).unwrap_err();
        assert_eq!(code(&e), "GB-298");
        let other = format!("sha256:{}", "f".repeat(64));
        let e = ipsec_rotation(d.path(), "xab", "ipsec-ca", Some(&other), None, true).unwrap_err();
        assert_eq!(code(&e), "GB-298");
        assert!(e.to_string().contains(&a.id), "{e}");
    }

    /// `ipsec-ca` needs a 64-hex-digit read-back (GB-303), and no record is written without one.
    #[test]
    fn an_ipsec_ca_rotation_needs_a_well_formed_read_back() {
        let d = ipsec_work("ipsec-fips");
        for bad in [None, Some("abc"), Some("sha256:XYZ"), Some(&FP[..70])] {
            let e = ipsec_rotation(d.path(), "xab", "ipsec-ca", bad, None, true).unwrap_err();
            assert_eq!(code(&e), "GB-303", "{bad:?}");
        }
        assert!(!d.path().join(IPSEC_FILE).exists());
        assert!(
            ipsec_rotation(d.path(), "xab", "ipsec-ca", Some(&FP[7..]), None, true).is_ok(),
            "bare hex is accepted"
        );
    }

    /// Only an ipsec-fips peering has an IPsec leaf.
    #[test]
    fn an_ipsec_rotation_of_another_transport_is_refused() {
        for kind in ["wireguard", "quic"] {
            let d = ipsec_work(kind);
            let e = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, None, true).unwrap_err();
            assert_eq!(code(&e), "GB-189");
            assert!(e.to_string().contains(kind), "{e}");
        }
        let d = tempfile::tempdir().unwrap();
        assert_eq!(
            code(&ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, None, true).unwrap_err()),
            "GB-189"
        );
    }

    /// A rotation that switched at phase 11 and passed phase 14 afterwards,
    /// in `d`'s ledger.
    fn accepted(d: &Path, key: &str, readback: Option<&str>) -> String {
        let i = ipsec_rotation(d, "xab", key, readback, None, true).unwrap();
        let (_, mut s) = ipsec_run(&opts(11), i.clone(), "again".into());
        after_phase(&mut s, 11, d);
        after_phase(&mut s, 14, d);
        i.id
    }

    /// The retire step names its rotation, writes no record, refuses a
    /// malformed id, and takes its kind from the ledger.
    #[test]
    fn the_retire_step_names_its_rotation_and_writes_no_record() {
        let d = ipsec_work("ipsec-fips");
        let id = accepted(d.path(), "ipsec-ca", Some(FP));
        let r = ipsec_rotation(d.path(), "xab", "ipsec-ca", None, Some(&id), true).unwrap();
        assert!(r.retire && r.id == id && r.file.is_none() && r.kind == "ca");
        assert!(!d.path().join(IPSEC_FILE).exists());
        let e = ipsec_rotation(d.path(), "xab", "ipsec-ca", None, Some("x; rm -rf /"), true)
            .unwrap_err();
        assert_eq!(code(&e), "GB-189");
        // The kind is the retired rotation's, not the key's.
        let e = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, Some(&id), true).unwrap_err();
        assert_eq!(code(&e), "GB-298", "{e}");
    }

    /// Item 4: no retire while a rotation is under way; only for an id whose
    /// phase 14 passed here; never with a read-back.
    #[test]
    fn retire_needs_a_rotation_this_side_saw_pass_phase_14() {
        let d = ipsec_work("ipsec-fips");
        // Nothing in the ledger: refused.
        let e =
            ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, Some("ipsec-1"), true).unwrap_err();
        assert_eq!(code(&e), "GB-309", "{e}");
        // Under way (the record is there): refused.
        let i = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, None, true).unwrap();
        let e = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, Some(&i.id), true).unwrap_err();
        assert_eq!(code(&e), "GB-298", "{e}");
        // Switched at phase 11, phase 14 not passed yet: refused.
        let (_, mut s) = ipsec_run(&opts(11), i.clone(), "again".into());
        after_phase(&mut s, 11, d.path());
        let e = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, Some(&i.id), true).unwrap_err();
        assert_eq!(code(&e), "GB-309", "{e}");
        // Phase 14 passed: allowed.
        after_phase(&mut s, 14, d.path());
        assert!(ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, Some(&i.id), true).is_ok());
        // Never together with a read-back.
        let e =
            ipsec_rotation(d.path(), "xab", "ipsec-ca", Some(FP), Some(&i.id), true).unwrap_err();
        assert_eq!(code(&e), "GB-189", "{e}");
        // Once retired, a second retire of the same id is refused.
        let r = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, Some(&i.id), true).unwrap();
        let (_, mut s) = ipsec_run(&opts(11), r, "again".into());
        after_phase(&mut s, 11, d.path());
        let e = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, Some(&i.id), true).unwrap_err();
        assert_eq!(code(&e), "GB-309", "{e}");
    }

    /// Item 5: a new rotation is refused while an earlier one switched and was
    /// not retired, naming the retire command.
    #[test]
    fn a_new_rotation_waits_for_the_last_one_to_be_retired() {
        let d = ipsec_work("ipsec-fips");
        let id = accepted(d.path(), "ipsec-leaf", None);
        let e = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, None, true).unwrap_err();
        assert_eq!(code(&e), "GB-298", "{e}");
        assert!(e.to_string().contains(&format!("--retire {id}")), "{e}");
        assert!(!d.path().join(IPSEC_FILE).exists(), "nothing recorded");
    }

    /// The ledger's "accepted" is this side's phase 14: every message and the
    /// help say "phase 14 passed here after the switch"; "both sides" is advice.
    #[test]
    fn the_retire_wording_says_whose_phase_14_it_saw() {
        const HERE: &str = "phase 14 passed here after the switch";
        let d = ipsec_work("ipsec-fips");
        let e =
            ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, Some("ipsec-1"), true).unwrap_err();
        assert!(e.to_string().contains(HERE), "{e}");
        accepted(d.path(), "ipsec-leaf", None);
        let e = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, None, true).unwrap_err();
        assert!(e.to_string().contains(HERE), "{e}");
        use clap::CommandFactory;
        #[derive(clap::Parser)]
        struct T {
            #[command(flatten)]
            r: RotateArgs,
        }
        let help = T::command().render_long_help().to_string();
        assert!(help.contains(HERE), "{help}");
    }

    /// A ledger mark that cannot be written is a warning row, so a second
    /// rotation cannot stack on one the ledger never saw switch.
    #[test]
    fn a_ledger_that_cannot_be_written_is_a_warning() {
        let d = ipsec_work("ipsec-fips");
        let i = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, None, true).unwrap();
        let (_, mut s) = ipsec_run(&opts(11), i, "again".into());
        std::fs::remove_file(d.path().join(IPSEC_LEDGER)).unwrap();
        std::fs::create_dir(d.path().join(IPSEC_LEDGER)).unwrap();
        let w = after_phase(&mut s, 11, d.path());
        assert!(
            w.iter()
                .any(|m| m.contains(IPSEC_LEDGER) && m.contains("switched")),
            "{w:?}"
        );
        assert!(after_phase(&mut s, 3, d.path()).is_empty());
    }

    /// Item 5: the read-back is compared as a fingerprint: `sha256:` or not,
    /// upper or lower case.
    #[test]
    fn the_read_back_is_compared_as_a_fingerprint() {
        let d = ipsec_work("ipsec-fips");
        let a = ipsec_rotation(d.path(), "xab", "ipsec-ca", Some(FP), None, true).unwrap();
        let upper = FP[7..].to_uppercase();
        let b = ipsec_rotation(d.path(), "xab", "ipsec-ca", Some(&upper), None, true).unwrap();
        assert_eq!(
            a.id, b.id,
            "the same read-back, written another way, resumes"
        );
        assert_eq!(b.readback.as_deref(), Some(FP), "passed on in one form");
    }

    /// Item 5: an empty or corrupt record is refused with its own message.
    #[test]
    fn an_empty_or_corrupt_record_is_named() {
        for body in ["", "{not json", "{\"kind\":\"leaf\"}"] {
            let d = ipsec_work("ipsec-fips");
            std::fs::write(d.path().join(IPSEC_FILE), body).unwrap();
            let e = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, None, true).unwrap_err();
            assert_eq!(code(&e), "GB-298", "{body:?}");
            let m = e.to_string();
            assert!(
                m.contains(IPSEC_FILE) && m.contains("not a rotation record"),
                "{body:?}: {m}"
            );
        }
    }

    /// Item 6: a run that leaves phase 11 out writes no record.
    #[test]
    fn a_run_without_phase_11_records_nothing() {
        let d = ipsec_work("ipsec-fips");
        let i = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, None, false).unwrap();
        assert!(i.file.is_none());
        assert!(!d.path().join(IPSEC_FILE).exists());
        assert!(!d.path().join(IPSEC_LEDGER).exists());
    }

    /// Item 7: a phase with nowhere to put the values is refused, never passed over.
    #[test]
    fn an_injection_that_finds_no_place_is_refused() {
        let d = ipsec_work("ipsec-fips");
        let i = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, None, true).unwrap();
        // A rotation's values that reach no play are refused: GB-328, with
        // the federate verb's refused exit (1).
        let mut ph = vec![phase(11, "play peering-edge.yml")];
        assert_eq!(code(&ipsec(&mut ph, &i).unwrap_err()), "GB-328");
        let mut ph = vec![phase(12, "play -e fed_work='/w'")];
        assert_eq!(
            code(&ipsec(&mut ph, &i).unwrap_err()),
            "GB-328",
            "no phase 11 at all"
        );
        let t = Pending {
            id: "transport-1".into(),
            file: "/w/.rotation-transport".into(),
        };
        let mut ps = vec![phase(2, "play peering-prepare.yml")];
        assert_eq!(code(&transport(&mut ps, &t).unwrap_err()), "GB-328");
    }

    /// Item 8: the read-back is an attestation, and the help says so; the
    /// ledger records it.
    #[test]
    fn the_read_back_is_called_an_attestation_and_recorded() {
        use clap::{Args, CommandFactory};
        #[derive(clap::Parser)]
        struct T {
            #[command(flatten)]
            r: RotateArgs,
        }
        let _ = <RotateArgs as Args>::augment_args;
        let help = T::command().render_long_help().to_string();
        assert!(!help.contains("only once the partner trusts it"), "{help}");
        assert!(help.contains("attestation"), "{help}");
        let d = ipsec_work("ipsec-fips");
        accepted(d.path(), "ipsec-ca", Some(FP));
        let l = std::fs::read_to_string(d.path().join(IPSEC_LEDGER)).unwrap();
        assert!(l.contains(FP), "{l}");
    }

    /// Phase 11 alone gets the values, before its `-e fed_work=`; after phase 11
    /// passed the record is removed and nothing is offered again.
    #[test]
    fn phase_11_gets_the_rotation_and_its_record_goes_once_phase_11_passed() {
        let d = ipsec_work("ipsec-fips");
        let i = ipsec_rotation(d.path(), "xab", "ipsec-ca", Some(FP), None, true).unwrap();
        let mut ph = vec![
            phase(11, "play -e fed_work='/w'"),
            phase(12, "play -e fed_work='/w'"),
        ];
        ipsec(&mut ph, &i).unwrap();
        assert!(ph[0].cmd.contains(&format!("-e peering_edge_rotation='{}' -e peering_edge_rotation_kind='ca' -e peering_edge_rotation_ca_readback='{FP}' -e fed_work='/w'", i.id)), "{}", ph[0].cmd);
        assert_eq!(ph[1].cmd, "play -e fed_work='/w'");
        let (o, mut s) = ipsec_run(&opts(1), i, "again".into());
        assert_eq!((o.from, o.to), (11, 14));
        after_phase(&mut s, 11, d.path());
        assert!(s.rotate_ipsec.is_none() && s.again.is_none());
        assert!(!d.path().join(IPSEC_FILE).exists());
        // A new rotation waits for that one's retire, so a fresh peering here.
        let d2 = ipsec_work("ipsec-fips");
        let (o, s) = ipsec_run(
            &opts(12),
            ipsec_rotation(d2.path(), "xab", "ipsec-leaf", None, None, false).unwrap(),
            "again".into(),
        );
        assert!(
            o.from == 12 && s.rotate_ipsec.is_none(),
            "a start after phase 11 rotates nothing"
        );
    }

    fn opts(from: u32) -> Options<'static> {
        Options {
            with: "xab",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some("/nonexistent/w"),
            mock: None,
            from,
            to: 99,
            dry_run: true,
            table: false,
        }
    }

    fn phase(n: u32, cmd: &str) -> Phase {
        Phase {
            n,
            kind: "A",
            label: format!("phase {n}"),
            cmd: cmd.to_string(),
            verb: None,
        }
    }

    /// A rotation started in the same second as the one before it gets an id
    /// of its own: the roles set a key aside once per id, so a repeated id
    /// would rotate nothing.
    #[test]
    fn a_rotation_started_in_the_same_second_as_the_last_gets_a_new_id() {
        let d = tempfile::tempdir().unwrap();
        let w = Path::new("/nonexistent/w");
        for name in ["carrier", "transport"] {
            let first = if name == "carrier" {
                carrier_rotation(d.path())
            } else {
                transport_rotation_with_write(d.path(), true)
            }
            .unwrap();
            let mut s = Surface::default();
            if name == "carrier" {
                s.rotate_carrier = Some(first.clone());
            } else {
                s.rotate_transport = Some(first.clone());
            }
            after_phase(&mut s, 2, w);
            let second = if name == "carrier" {
                carrier_rotation(d.path())
            } else {
                transport_rotation_with_write(d.path(), true)
            }
            .unwrap();
            assert_ne!(first.id, second.id, "{name}");
        }
        // IPsec: a whole rotation, retired, then the next one.
        let d = ipsec_work("ipsec-fips");
        let a = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, None, true).unwrap();
        let (_, mut s) = ipsec_run(&opts(11), a.clone(), "again".into());
        after_phase(&mut s, 11, d.path());
        after_phase(&mut s, 14, d.path());
        let r = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, Some(&a.id), true).unwrap();
        let (_, mut s) = ipsec_run(&opts(11), r, "again".into());
        after_phase(&mut s, 11, d.path());
        let b = ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, None, true).unwrap();
        assert_ne!(a.id, b.id);
        let (_, mut s) = ipsec_run(&opts(11), b.clone(), "again".into());
        after_phase(&mut s, 11, d.path());
        after_phase(&mut s, 14, d.path());
        // The new rotation can itself be retired: the ledger finds its own row.
        ipsec_rotation(d.path(), "xab", "ipsec-leaf", None, Some(&b.id), true).unwrap();
    }

    /// An id already in use takes the next free suffix, and the id stays a
    /// word the roles accept.
    #[test]
    fn a_taken_rotation_id_takes_the_next_suffix() {
        let id = new_rotation_id("ipsec", &|id| !id.ends_with("-3"));
        assert!(id.ends_with("-3"), "{id}");
        let plain = new_rotation_id("carrier", &|_| false);
        let stamp = plain.strip_prefix("carrier-").unwrap();
        assert!(
            stamp.len() == 25 && stamp.ends_with('Z') && stamp.as_bytes()[8] == b'T',
            "{plain}"
        );
        assert!(
            stamp[..8]
                .bytes()
                .chain(stamp[9..24].bytes())
                .all(|b| b.is_ascii_digit()),
            "{plain}"
        );
    }

    /// Phase 2's every play gets the rotation's id and the peering's name,
    /// before its `-e fed_work=`; no other phase changes.
    #[test]
    fn a_carrier_rotation_passes_its_id_to_every_play_of_phase_2_only() {
        let play = |p: &str| {
            format!("cd 'r/ops/ansible' && ../scripts/ansible-preflight.sh -i inventory/peering-edges.ini --limit 'xab_edge' -e fed_edge_group='xab_edge' -e fed_work='/w' -e fed_counterparty='/w/theirs.canonical.json' {p}")
        };
        let two = format!(
            "({}) && ({}) && ({})",
            play("peering-prepare.yml"),
            play("peering-forwarder.yml"),
            play("peering-prepare.yml")
        );
        let mut ps = vec![phase(2, &two), phase(11, &play("peering-wg.yml"))];
        let c = Pending {
            id: "carrier-1".into(),
            file: "/w/.rotation-carrier".into(),
        };
        carrier(&mut ps, &c, "xab");
        let want = " -e peering_wg_carrier_rotation='carrier-1' -e peering_forwarder_carrier_rotation='carrier-1' -e peering_forwarder_carrier_rotation_name='xab' -e fed_work='/w'";
        assert_eq!(ps[0].cmd.matches(want).count(), 3, "{}", ps[0].cmd);
        assert_eq!(ps[1].cmd, play("peering-wg.yml"), "phase 11 is unchanged");
    }

    /// The id is written once, before anything runs, and a resumed rotation
    /// reads the same one; phase 2 passing removes it.
    #[test]
    fn a_carrier_rotation_keeps_one_id_until_phase_2_passes() {
        let d = tempfile::tempdir().unwrap();
        let a = carrier_rotation(d.path()).unwrap();
        assert!(a.id.starts_with("carrier-"), "{a:?}");
        assert_eq!(
            std::fs::read_to_string(d.path().join(CARRIER_FILE))
                .unwrap()
                .trim(),
            a.id
        );
        assert_eq!(
            carrier_rotation(d.path()).unwrap(),
            a,
            "a resumed rotation reads the same id"
        );
        let (o, mut s) = carrier_run(&opts(1), d.path()).unwrap();
        assert_eq!((o.from, o.to), (2, 14));
        assert!(!s.resume);
        assert_eq!(s.stage, "rotate");
        assert_eq!(
            s.again.as_deref(),
            Some("goatbuilder federate rotate xab carrier")
        );
        assert_eq!(s.rotate_carrier.as_ref(), Some(&a));
        after_phase(&mut s, 1, Path::new("/nonexistent/w"));
        assert!(d.path().join(CARRIER_FILE).exists(), "phase 1 leaves it");
        after_phase(&mut s, 2, Path::new("/nonexistent/w"));
        assert!(s.rotate_carrier.is_none());
        assert!(
            s.again.is_none(),
            "after phase 2 the plain resume carries on"
        );
        assert!(
            !d.path().join(CARRIER_FILE).exists(),
            "phase 2 passing removes it"
        );
        std::fs::write(d.path().join(CARRIER_FILE), "../x\n").unwrap();
        assert!(carrier_rotation(d.path())
            .unwrap_err()
            .to_string()
            .contains("is not a rotation id"));
    }

    /// A start after phase 2 rotates nothing and writes nothing.
    #[test]
    fn a_carrier_rotation_from_after_phase_2_rotates_nothing() {
        let d = tempfile::tempdir().unwrap();
        let (o, s) = carrier_run(&opts(5), d.path()).unwrap();
        assert_eq!(o.from, 5);
        assert!(s.rotate_carrier.is_none());
        assert!(s.again.is_none());
        assert!(!d.path().join(CARRIER_FILE).exists());
    }

    /// Phase 2's every play gets the peering key rotation's id before its
    /// `-e fed_work=`; no other phase changes.
    #[test]
    fn a_transport_rotation_passes_its_id_to_every_play_of_phase_2_only() {
        let play = |p: &str| format!("ansible-playbook -e fed_work='/w' {p}");
        let two = format!(
            "({}) && ({})",
            play("peering-prepare.yml"),
            play("peering-prepare.yml")
        );
        let mut ps = vec![
            phase(2, &two),
            phase(3, "goat-federation init"),
            phase(11, &play("peering-wg.yml")),
        ];
        let t = Pending {
            id: "transport-1".into(),
            file: "/w/.rotation-transport".into(),
        };
        transport(&mut ps, &t).unwrap();
        let want = " -e peering_wg_transport_rotation='transport-1' -e fed_work='/w'";
        assert_eq!(ps[0].cmd.matches(want).count(), 2, "{}", ps[0].cmd);
        assert_eq!(ps[1].cmd, "goat-federation init");
        assert_eq!(ps[2].cmd, play("peering-wg.yml"), "phase 11 is unchanged");
    }

    /// The record phase 3 reads is written once, before anything runs, with
    /// the rotation's id as its nonce. A resumed rotation keeps both, phase 2
    /// passing ends the rotation and keeps the record, and the next rotation
    /// writes a new record in its place (§7 item 1c).
    #[test]
    fn a_transport_rotation_writes_the_record_phase_3_reads_once() {
        let d = tempfile::tempdir().unwrap();
        let record = d.path().join(RECORD_FILE);
        let (o, mut s) = transport_run(&opts(1), d.path()).unwrap();
        assert_eq!((o.from, o.to), (2, 14));
        assert!(!s.resume);
        let t = s.rotate_transport.clone().expect("a rotation under way");
        assert!(t.id.starts_with("transport-"), "{t:?}");
        let want = format!("{{\"key\":\"transport\",\"nonce\":\"{}\"}}\n", t.id);
        assert_eq!(std::fs::read_to_string(&record).unwrap(), want);
        let (_, s2) = transport_run(&opts(1), d.path()).unwrap();
        assert_eq!(
            s2.rotate_transport.as_ref(),
            Some(&t),
            "a resumed rotation keeps its id"
        );
        assert_eq!(
            std::fs::read_to_string(&record).unwrap(),
            want,
            "and its record"
        );
        after_phase(&mut s, 2, Path::new("/nonexistent/w"));
        assert!(s.rotate_transport.is_none());
        assert!(
            !d.path().join(TRANSPORT_FILE).exists(),
            "phase 2 passing ends the rotation"
        );
        assert_eq!(
            std::fs::read_to_string(&record).unwrap(),
            want,
            "and keeps the record"
        );
        // A start after phase 2 rotates nothing and leaves the record alone.
        let (o, s3) = transport_run(&opts(3), d.path()).unwrap();
        assert_eq!(o.from, 3);
        assert!(s3.rotate_transport.is_none());
        assert_eq!(std::fs::read_to_string(&record).unwrap(), want);
        // The next rotation writes a new record in its place.
        std::fs::write(d.path().join(TRANSPORT_FILE), "transport-2\n").unwrap();
        let (_, s4) = transport_run(&opts(1), d.path()).unwrap();
        assert_eq!(s4.rotate_transport.unwrap().id, "transport-2");
        assert_eq!(
            std::fs::read_to_string(&record).unwrap(),
            "{\"key\":\"transport\",\"nonce\":\"transport-2\"}\n"
        );
    }

    #[test]
    fn every_key_rotates_and_an_unknown_one_is_refused() {
        let o = opts(1);
        let ca = CaArgs {
            stage: Some("annouce".into()),
            ..Default::default()
        };
        assert_eq!(
            code(&rotate(Path::new("/nonexistent"), &o, "ca", None, None, None, &ca).unwrap_err()),
            "GB-282"
        );
        let e = rotate(
            Path::new("/nonexistent"),
            &o,
            "everything",
            None,
            None,
            None,
            &CaArgs::default(),
        )
        .unwrap_err();
        assert_eq!(code(&e), "GB-189");
        assert!(
            e.to_string()
                .contains("leaves, carrier, ipsec-leaf, ipsec-ca, transport, signing, ca"),
            "{e}"
        );
    }

    #[test]
    fn dry_run_and_locked_or_undeclared_rotate_leave_work_untouched() {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let fx = repo.join("ops/goatbuilder/fixtures/goatnet-from-scratch/03-boundary-node");

        // 1. Carrier and transport --dry-run on nonexistent work dirs must not create <work>
        //    or write rotation markers / rotation.json.
        let tmp = tempfile::tempdir().unwrap();
        let missing_work = tmp.path().join("carrier-dry-work");
        let missing_s = missing_work.display().to_string();
        let carrier_mock = tempfile::tempdir().unwrap();
        let fx_cfg = std::fs::read_to_string(fx.join("goatbuilder.yaml")).unwrap();
        let carrier_cfg_text = fx_cfg.replacen(
            "    edge_class: edge\n",
            &format!(
                "    edge_class: edge\n    forwarder:\n      endpoint: 192.0.2.20\n    values:\n      cert_dir: {missing_s}/pki\n"
            ),
            1,
        );
        let carrier_cfg_path = carrier_mock.path().join("goatbuilder.yaml");
        std::fs::write(&carrier_cfg_path, carrier_cfg_text).unwrap();
        let cfg_carrier = crate::config::load(&carrier_cfg_path).unwrap();
        let vals = super::super::alloc::allocate_all(
            &cfg_carrier,
            &super::super::alloc::AllocContext::default(),
        )
        .unwrap();
        let rec = super::super::alloc::record_of(&vals, &super::super::alloc::Record::default());
        std::fs::write(
            carrier_mock.path().join(super::super::alloc::RECORD_FILE),
            super::super::alloc::record_text(&rec),
        )
        .unwrap();
        let o_carrier = Options {
            with: "hello-ally",
            env: None,
            r#as: Some("zagros"),
            edge_group: None,
            work: Some(&missing_s),
            mock: Some(carrier_mock.path()),
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let r = rotate(
            &repo,
            &o_carrier,
            "carrier",
            None,
            None,
            None,
            &CaArgs::default(),
        )
        .unwrap();
        assert_eq!(r.exit, crate::EXIT_OK);
        assert!(
            !missing_work.exists(),
            "carrier --dry-run must not create <work>"
        );

        let missing_transport = tmp.path().join("transport-dry-work");
        let missing_t_s = missing_transport.display().to_string();
        let o_transport = Options {
            with: "hello-ally",
            env: None,
            r#as: Some("zagros"),
            edge_group: None,
            work: Some(&missing_t_s),
            mock: Some(&fx),
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let r_transport = rotate(
            &repo,
            &o_transport,
            "transport",
            None,
            None,
            None,
            &CaArgs::default(),
        )
        .unwrap();
        assert_eq!(r_transport.exit, crate::EXIT_OK);
        assert!(
            !missing_transport.exists(),
            "transport --dry-run must not create <work> or rotation.json"
        );

        // 2. IPsec --dry-run must not write .rotation-ipsec or ipsec-rotations.json,
        //    so a subsequent ipsec-ca --dry-run is not wedged with GB-298.
        let ipsec_dir = ipsec_work("ipsec-fips");
        let ipsec_s = ipsec_dir.path().display().to_string();
        let o_ipsec = Options {
            with: "hello-ally",
            env: None,
            r#as: Some("zagros"),
            edge_group: None,
            work: Some(&ipsec_s),
            mock: Some(&fx),
            from: 1,
            to: 99,
            dry_run: true,
            table: false,
        };
        let r_leaf = rotate(
            &repo,
            &o_ipsec,
            "ipsec-leaf",
            None,
            None,
            None,
            &CaArgs::default(),
        )
        .unwrap();
        assert_eq!(r_leaf.exit, crate::EXIT_OK);
        assert!(
            !ipsec_dir.path().join(IPSEC_FILE).exists(),
            "ipsec-leaf --dry-run must not create .rotation-ipsec"
        );
        assert!(
            !ipsec_dir.path().join(IPSEC_LEDGER).exists(),
            "ipsec-leaf --dry-run must not create ipsec-rotations.json"
        );
        let r_ca = rotate(
            &repo,
            &o_ipsec,
            "ipsec-ca",
            Some(FP),
            None,
            None,
            &CaArgs::default(),
        )
        .expect("follow-up ipsec-ca --dry-run must not be wedged by prior dry-run");
        assert_eq!(r_ca.exit, crate::EXIT_OK);

        // 3. Undeclared peering (GB-149) without --dry-run must not write rotation files before C1 refuses.
        let fake_repo = tempfile::tempdir().unwrap();
        let gb_dir = fake_repo.path().join("ops/goatbuilder");
        std::fs::create_dir_all(&gb_dir).unwrap();
        std::fs::copy(fx.join("goatbuilder.yaml"), gb_dir.join("goatbuilder.yaml")).unwrap();
        let undeclared_work = tmp.path().join("undeclared-work");
        let undeclared_s = undeclared_work.display().to_string();
        let o_undeclared = Options {
            with: "no-such-partner",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some(&undeclared_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: false,
            table: false,
        };
        for key in ["carrier", "transport"] {
            let e = rotate(
                fake_repo.path(),
                &o_undeclared,
                key,
                None,
                None,
                None,
                &CaArgs::default(),
            )
            .unwrap_err();
            assert_eq!(code(&e), "GB-149", "{key}: {e}");
            assert!(
                !undeclared_work.exists(),
                "{key}: undeclared peering refusal must not create <work>"
            );
        }

        // 4. Held PeeringLock on real execution must refuse with GB-180 before writing .rotation-ipsec / ledger.
        let locked_dir = ipsec_work("ipsec-fips");
        let held = super::super::lock::PeeringLock::take(locked_dir.path(), "hello-ally").unwrap();
        let locked_s = locked_dir.path().display().to_string();
        let o_locked = Options {
            with: "hello-ally",
            env: None,
            r#as: Some("zagros"),
            edge_group: None,
            work: Some(&locked_s),
            mock: None,
            from: 1,
            to: 99,
            dry_run: false,
            table: false,
        };
        let locked_err = rotate(
            fake_repo.path(),
            &o_locked,
            "ipsec-leaf",
            None,
            None,
            None,
            &CaArgs::default(),
        )
        .unwrap_err();
        assert_eq!(code(&locked_err), "GB-180", "{locked_err}");
        assert!(
            !locked_dir.path().join(IPSEC_FILE).exists(),
            "locked peering must not have .rotation-ipsec written"
        );
        assert!(
            !locked_dir.path().join(IPSEC_LEDGER).exists(),
            "locked peering must not have ipsec-rotations.json written"
        );

        // 5. Once PeeringLock is free, Run::begin commits deferred rotation markers under the lock.
        drop(held);
        let i_plan = ipsec_rotation_with_write(
            locked_dir.path(),
            "hello-ally",
            "ipsec-leaf",
            None,
            None,
            true,
            false,
        )
        .unwrap();
        assert!(!locked_dir.path().join(IPSEC_FILE).exists());
        let (_, s_ipsec) = ipsec_run(&o_locked, i_plan.clone(), "again".into());
        let (mut r_begin, _) = super::super::run::Run::begin(
            "hello-ally",
            &locked_s,
            &[phase(11, "play -e fed_work='/w'")],
            11,
            14,
            &s_ipsec,
            None,
        )
        .unwrap();
        let _ = r_begin.finish("passed");
        drop(r_begin);
        let persisted = std::fs::read_to_string(locked_dir.path().join(IPSEC_FILE)).unwrap();
        assert!(persisted.contains(&i_plan.id), "{persisted}");
        let persisted_ledger =
            std::fs::read_to_string(locked_dir.path().join(IPSEC_LEDGER)).unwrap();
        assert!(persisted_ledger.contains(&i_plan.id), "{persisted_ledger}");
    }
}

/// Model-based property test of the key rotations' records (ADR 1314
/// decision 7, docs/design/fuzzing-and-property-tests.md). Random sequences
/// of rotation starts, retire steps, phases 2, 11 and 14 passing, and runs
/// stopped before they finish, run against the real code and a small
/// reference model. After every step the files in the working folder must
/// agree with the model:
///
/// - `ipsec-rotations.json` holds one row per IPsec rotation started with
///   phase 11 in its run, with its kind, read-back and the steps it reached;
///   a row is accepted only after it switched, and retired only after it was
///   accepted;
/// - at most one IPsec rotation has switched and is not retired, and a new
///   one is refused until it is;
/// - `.rotation-ipsec` is present exactly while a started rotation's phase 11
///   has not passed, and a start of another kind or read-back is refused;
/// - every rotation id is new: no IPsec id repeats in the ledger, and a carrier
///   or transport rotation never takes the id of the one before it;
/// - `.rotation-carrier` and `.rotation-transport` keep one id from the start
///   until phase 2 passes, and `rotation.json` names the transport id;
/// - the ledger is never written in place: a second name for the old ledger
///   keeps its bytes when a step changes it.
#[cfg(test)]
mod model {
    use super::*;
    use proptest::prelude::*;

    fn fp(c: char) -> String {
        format!("sha256:{}", c.to_string().repeat(64))
    }

    #[derive(Debug, Clone)]
    enum Op {
        /// `rotate <partner> ipsec-leaf|ipsec-ca`; `readback` picks the
        /// `--partner-holds-ipsec-ca` value, `phase_11` whether the run
        /// starts at or before phase 11.
        Start {
            ca: bool,
            readback: u8,
            phase_11: bool,
        },
        /// `--retire <id>`: an id from the ledger, or one it does not hold.
        Retire {
            pick: usize,
            ca: bool,
        },
        Carrier,
        Transport,
        /// A phase passes in the run under way (a plain run when none is).
        Passes(u32),
        /// The run under way stops or fails; its files stay.
        Stops,
    }

    fn op() -> impl Strategy<Value = Op> {
        prop_oneof![
            4 => (any::<bool>(), 0u8..5, prop::bool::weighted(0.85))
                .prop_map(|(ca, readback, phase_11)| Op::Start { ca, readback, phase_11 }),
            3 => (any::<usize>(), any::<bool>()).prop_map(|(pick, ca)| Op::Retire { pick, ca }),
            1 => Just(Op::Carrier),
            1 => Just(Op::Transport),
            2 => Just(Op::Passes(2)),
            5 => Just(Op::Passes(11)),
            4 => Just(Op::Passes(14)),
            2 => Just(Op::Stops),
        ]
    }

    #[derive(Debug, Clone, PartialEq)]
    struct Row {
        id: String,
        kind: String,
        readback: Option<String>,
        switched: bool,
        accepted: bool,
        retired: bool,
    }

    #[derive(Debug, Default)]
    struct Model {
        rows: Vec<Row>,
        /// `.rotation-ipsec`: kind, id, read-back.
        record: Option<(String, String, Option<String>)>,
        carrier: Option<String>,
        transport: Option<String>,
        last_carrier: Option<String>,
        last_transport: Option<String>,
    }

    fn opts(from: u32) -> Options<'static> {
        Options {
            with: "xab",
            env: None,
            r#as: None,
            edge_group: None,
            work: Some("/nonexistent/w"),
            mock: None,
            from,
            to: 99,
            dry_run: true,
            table: false,
        }
    }

    fn code(e: &anyhow::Error) -> String {
        e.downcast_ref::<goat_errors::Coded>()
            .map(|c| c.code.to_string())
            .unwrap_or_default()
    }

    fn on_disk(work: &Path) -> Vec<Row> {
        ledger_read(work)
            .unwrap()
            .iter()
            .map(|r| Row {
                id: r["id"].as_str().unwrap_or("").into(),
                kind: r["kind"].as_str().unwrap_or("").into(),
                readback: r["readback"].as_str().map(String::from),
                switched: has(r, "switched"),
                accepted: has(r, "accepted"),
                retired: has(r, "retired"),
            })
            .collect()
    }

    fn kept(work: &Path, name: &str) -> Option<String> {
        std::fs::read_to_string(work.join(name))
            .ok()
            .map(|s| s.trim().to_string())
    }

    fn agree(work: &Path, m: &Model) -> Result<(), TestCaseError> {
        let rows = on_disk(work);
        prop_assert_eq!(&rows, &m.rows);
        let ids: std::collections::BTreeSet<&str> = rows.iter().map(|r| r.id.as_str()).collect();
        prop_assert_eq!(
            ids.len(),
            rows.len(),
            "an IPsec rotation id repeats in the ledger"
        );
        for r in &rows {
            prop_assert!(
                !r.accepted || r.switched,
                "{} accepted before it switched",
                r.id
            );
            prop_assert!(
                !r.retired || r.accepted,
                "{} retired before it was accepted",
                r.id
            );
        }
        prop_assert!(rows.iter().filter(|r| r.switched && !r.retired).count() <= 1);
        let record = std::fs::read_to_string(work.join(IPSEC_FILE))
            .ok()
            .map(|t| {
                let v: serde_json::Value = serde_json::from_str(&t).unwrap();
                (
                    v["kind"].as_str().unwrap_or("").to_string(),
                    v["id"].as_str().unwrap_or("").to_string(),
                    v["readback"].as_str().map(String::from),
                )
            });
        prop_assert_eq!(&record, &m.record);
        prop_assert_eq!(kept(work, CARRIER_FILE), m.carrier.clone());
        prop_assert_eq!(kept(work, TRANSPORT_FILE), m.transport.clone());
        if let Some(t) = &m.transport {
            let rec: serde_json::Value =
                serde_json::from_str(&std::fs::read_to_string(work.join(RECORD_FILE)).unwrap())
                    .unwrap();
            prop_assert_eq!(rec["nonce"].as_str(), Some(t.as_str()));
        }
        Ok(())
    }

    proptest! {
        #[test]
        fn the_rotation_records_agree_with_their_model_after_every_step(ops in prop::collection::vec(op(), 1..40)) {
            let d = tempfile::tempdir().unwrap();
            let work = d.path();
            std::fs::write(work.join("agreement.json"), r#"{"transport":{"kind":"ipsec-fips"}}"#).unwrap();
            let mut m = Model::default();
            // The run under way, and which rotation it carries.
            let mut s: Option<Surface> = None;
            let (ledger, held) = (work.join(IPSEC_LEDGER), work.join(".held-ledger"));
            for op in ops {
                // A second name for the ledger on disk: a step that renames a
                // new ledger over it leaves these bytes; one that writes the
                // ledger in place changes them.
                let _ = std::fs::remove_file(&held);
                let before = std::fs::read(&ledger).ok();
                if before.is_some() {
                    std::fs::hard_link(&ledger, &held).unwrap();
                }
                match op {
                    Op::Start { ca, readback, phase_11 } => {
                        let key = if ca { "ipsec-ca" } else { "ipsec-leaf" };
                        let kind = if ca { "ca" } else { "leaf" };
                        let given = match readback {
                            0 => None,
                            1 => Some(fp('a')),
                            // The same fingerprint as 1, read aloud in capitals without the prefix.
                            2 => Some("A".repeat(64)),
                            3 => Some(fp('b')),
                            _ => Some("sha256:abc".to_string()),
                        };
                        let want_rb = if ca { given.as_deref().and_then(fingerprint) } else { None };
                        let got = ipsec_rotation(work, "xab", key, given.as_deref(), None, phase_11);
                        let from = if phase_11 { 11 } else { 12 };
                        if ca && want_rb.is_none() {
                            prop_assert_eq!(code(&got.unwrap_err()), "GB-303");
                        } else if let Some((rk, rid, rrb)) = m.record.clone() {
                            if rk == kind && rrb == want_rb {
                                let i = got.unwrap();
                                prop_assert_eq!(&i.id, &rid, "a resume passes the recorded id");
                                prop_assert!(i.file.is_some());
                                s = Some(ipsec_run(&opts(from), i, "again".into()).1);
                            } else {
                                prop_assert_eq!(code(&got.unwrap_err()), "GB-298");
                            }
                        } else if m.rows.iter().any(|r| r.switched && !r.retired) {
                            prop_assert_eq!(code(&got.unwrap_err()), "GB-298");
                        } else {
                            let i = got.unwrap();
                            if phase_11 {
                                m.record = Some((kind.into(), i.id.clone(), want_rb.clone()));
                                m.rows.push(Row {
                                    id: i.id.clone(),
                                    kind: kind.into(),
                                    readback: want_rb,
                                    switched: false,
                                    accepted: false,
                                    retired: false,
                                });
                            } else {
                                prop_assert!(i.file.is_none(), "a run without phase 11 records nothing");
                            }
                            s = Some(ipsec_run(&opts(from), i, "again".into()).1);
                        }
                    }
                    Op::Retire { pick, ca } => {
                        let key = if ca { "ipsec-ca" } else { "ipsec-leaf" };
                        let kind = if ca { "ca" } else { "leaf" };
                        let n = m.rows.len();
                        let id = if pick % (n + 1) == n { "ipsec-unknown".to_string() } else { m.rows[pick % (n + 1)].id.clone() };
                        let got = ipsec_rotation(work, "xab", key, None, Some(&id), true);
                        let row = m.rows.iter().find(|r| r.id == id);
                        if m.record.is_some() {
                            prop_assert_eq!(code(&got.unwrap_err()), "GB-298");
                        } else if !row.is_some_and(|r| r.switched && r.accepted && !r.retired) {
                            prop_assert_eq!(code(&got.unwrap_err()), "GB-309");
                        } else if row.is_some_and(|r| r.kind != kind) {
                            prop_assert_eq!(code(&got.unwrap_err()), "GB-298");
                        } else {
                            let i = got.unwrap();
                            prop_assert!(i.retire && i.file.is_none() && i.id == id);
                            s = Some(ipsec_run(&opts(11), i, "again".into()).1);
                        }
                    }
                    Op::Carrier => {
                        let (_, run) = carrier_run(&opts(1), work).unwrap();
                        let id = run.rotate_carrier.as_ref().unwrap().id.clone();
                        match &m.carrier {
                            Some(k) => prop_assert_eq!(&id, k, "a resumed carrier rotation keeps its id"),
                            None => {
                                prop_assert_ne!(Some(&id), m.last_carrier.as_ref(), "a new carrier rotation took the last one's id");
                                m.carrier = Some(id.clone());
                                m.last_carrier = Some(id);
                            }
                        }
                        s = Some(run);
                    }
                    Op::Transport => {
                        let (_, run) = transport_run(&opts(1), work).unwrap();
                        let id = run.rotate_transport.as_ref().unwrap().id.clone();
                        match &m.transport {
                            Some(k) => prop_assert_eq!(&id, k, "a resumed transport rotation keeps its id"),
                            None => {
                                prop_assert_ne!(Some(&id), m.last_transport.as_ref(), "a new transport rotation took the last one's id");
                                m.transport = Some(id.clone());
                                m.last_transport = Some(id);
                            }
                        }
                        s = Some(run);
                    }
                    Op::Passes(n) => {
                        let mut run = s.take().unwrap_or_default();
                        let ipsec = run.rotate_ipsec.clone();
                        let (carrier_on, transport_on) = (run.rotate_carrier.is_some(), run.rotate_transport.is_some());
                        let warnings = after_phase(&mut run, n, work);
                        prop_assert!(warnings.is_empty(), "{:?}", warnings);
                        if n == 14 {
                            for r in m.rows.iter_mut().filter(|r| r.switched && !r.accepted) {
                                r.accepted = true;
                            }
                        }
                        if n == 11 {
                            prop_assert!(run.rotate_ipsec.is_none());
                            if let Some(i) = ipsec {
                                for r in m.rows.iter_mut().filter(|r| r.id == i.id) {
                                    if i.retire {
                                        r.retired = true;
                                    } else {
                                        r.switched = true;
                                    }
                                }
                                if i.file.is_some() {
                                    m.record = None;
                                }
                            }
                        }
                        if n == 2 {
                            if carrier_on {
                                m.carrier = None;
                            }
                            if transport_on {
                                m.transport = None;
                            }
                        }
                        s = Some(run);
                    }
                    Op::Stops => {
                        s = None;
                    }
                }
                if let Some(before) = before {
                    if std::fs::read(&ledger).ok().as_ref() != Some(&before) {
                        prop_assert_eq!(std::fs::read(&held).unwrap(), before, "the ledger was written in place, not by rename");
                    }
                }
                let _ = std::fs::remove_file(&held);
                agree(work, &m)?;
            }
        }
    }
}
