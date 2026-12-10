//! Two drivers for one peering (docs/design/federation-two-drivers.md): an
//! edge driver that reaches only the edge host and holds no CA key, and a
//! controller that reaches the core and holds the CA key, the plan, the
//! approvals and the journal. A peering opts in with `drivers: two` on its
//! `peerings:` entry; absent, or `one`, one machine drives every phase.
//!
//! Built here: each phase's side, and the controller's stop at phases 1, 2,
//! 3, 11, 12, 13 and 14, with the hand-off object in the run's `-o json`
//! report (member `handoff`) and the same argvs in its text. Phase 3's result
//! is the edge half (`handoff/3/edge-half.json`, `init --over-ssh --side
//! edge`).
//!
//! Built for phase 12, the edge router: the controller's stop carries what
//! phase 9 rendered for the edge group, the agreement, the two edge
//! certificates phase 8 signed, our CA's certificate and the partner's CA,
//! never a key ([`phase_12_carry`]); the edge driver runs the edge router play
//! alone with the keys on the edge ([`phase_12_half`]), which writes, per edge
//! host, what its router runs with; `import` checks every edge host presents
//! and holds what was carried ([`phase_12_edge_result`]) and journals it per
//! host; `--from 12` runs the republisher on our core alone; and a later stop
//! that would hand a running edge other certificates is refused
//! ([`phase_12_changed_on_a_running_edge`], GB-549).
//!
//! Built for phase 13, the SPIRE forwards: the controller's stop carries what
//! phase 9 rendered for the edge group ([`phase_13_carry`]), never a bundle
//! file; the edge driver runs `peering-spire.yml` with
//! `peering_spire_half=edge` ([`phase_13_half`]), the forwards alone, which
//! writes where the edge listens for our SPIRE server; `import` checks both
//! forwards are active and that address ([`phase_13_edge_result`]); and
//! `--from 13` runs `peering_spire_half=core` with that address, the tasks on
//! our SPIRE server host alone.
//!
//! Built for phase 14, which binds by id, not by time: the controller's half
//! runs first, acceptance.sh with FED_ACCEPTANCE_TRACE=deferred, which fires
//! every probe, reads no edge log and writes `<work>/acceptance/ids.json`;
//! the stop then carries that file by sha256 ([`phase_14_carry`]). The edge
//! driver runs `edge-trace.sh` ([`phase_14_half`]), which returns only the
//! edge log's lines that carry those ids, in the window; `import` checks them
//! against ids.json (`edge_trace_filter.py --verify`); the controller's
//! `--from 14` hashes the file again and decides from it
//! (FED_EDGE_TRACE_FILE), firing nothing, only while phase 14 is still that
//! stop: at its commit, with its ids file, and with no earlier phase ended
//! after it ([`phase_14_current`]).
//!
//! Built for phase 11, the transport, which has no core half: the
//! controller's stop carries every file the transport play reads from its
//! `<work>` (what phase 9 rendered for the edge group, and the partner's
//! package) by sha256 ([`phase_11_carry`]); the edge driver runs
//! `peering-wg.yml` with `peering_transport_result` ([`phase_11_half`]),
//! which writes what the interface holds; `import` checks it holds exactly
//! one peer, the key the partner's package offers, and journals phase 11
//! passed, bound to the result's sha256; the controller goes on with
//! `--from 12`. Over ipsec-fips the stop carries the agreement alone
//! (`peering-edge.yml` reads the checkout), the edge driver runs
//! `peering-edge.yml` with `peering_transport_result`, and `import` checks
//! the result against the agreement's identities and link and the edge
//! group's declared interface ([`phase_11_ipsec_result`]).
//!
//! Built for phase 1: `import` ([`import`]) checks the edge result against
//! the confirm code the edge driver printed, places it under
//! `<work>/handoff/1/` and journals its sha256 as an `operator-step` on phase
//! 1; the controller's `--from 1` then hashes it again ([`check_imported`]),
//! runs phase 1's core half (preflight `--side core`) and joins the two sides'
//! results ([`join_phase_1`]). The edge driver's run of phase 1 (`--side edge
//! --from 1 --to 1 --expect-commit <commit>`, [`edge_run`]) refuses a
//! checkout at another commit or with changes, and a carried file
//! (`--expect <file>=<sha256>`) that is missing or differs (GB-278); it runs
//! preflight's edge checks into `<work>/handoff/1/edge.json` and prints the
//! way back ([`way_back`]) with the confirm code.
//!
//! Built for phase 3: the edge driver's run measures the edge half alone
//! (`init --over-ssh <peering> --side edge --half-out
//! <work>/handoff/3/edge-half.json`) and prints the way back; `import` runs
//! the core half's file checks on it (GB-114, [`import_edge_half`]), places
//! it and journals its sha256; the controller's `--from 3` hashes it again
//! and runs the core half against it (`--side core --edge-half <file>
//! --edge-half-sha256 <journaled sha256>`).
//!
//! Built for phase 2: phase 2 is one `peering-prepare.yml` run, and its halves
//! name `peering_prepare_half` on it ([`phase_2_half`]). The edge driver's
//! run makes the federation interface on the edge and writes its public key
//! to `<work>/handoff/2/edge.json` ([`PHASE_2_SCHEMA`]); `import` checks it
//! is this peering's interface and key, or no interface at all; the
//! controller's `--from 2` hashes it again and runs the core half, the SPIRE
//! bundle export on the SPIRE server host, which never reaches the edge. A
//! phase 2 with a forwarder's steps spliced around it is refused as not
//! built.

use crate::Check;
use std::path::{Path, PathBuf};

/// The run is waiting on the other driver: one code for every hand-off.
pub const WAITING: &str = "GB-265";
/// The controller's checkout has changes, so no hand-off can pin it.
pub const DIRTY: &str = "GB-266";
/// This part of a two-driver peering is not built yet.
pub const NOT_BUILT: &str = "GB-267";

/// Whether the controller's stop at phase `n` gives the contract's object:
/// phases 1, 2 and 3, where nothing is carried and the result is the edge's
/// file ([`result_of`]), phase 11, which carries what its play reads
/// ([`phase_11_carry`]), phase 12, which carries the edge router's
/// certificates and never a key ([`phase_12_carry`]), phase 13, which carries what the SPIRE play's edge
/// half reads ([`phase_13_carry`]), and phase 14, which carries the ids its
/// own half fired ([`phase_14_carry`]).
pub fn hands_off(n: u32) -> bool {
    matches!(n, 1..=3 | 11..=14)
}

const ONE_DRIVER: &str = "run the peering with one driver for now: remove drivers: two from its peerings: entry, from a machine that reaches both the edge host and the core host";

/// The first phase of a run (`runs(n)` says whether the run holds phase n)
/// that needs the edge.
pub fn first_edge_phase(runs: impl Fn(u32) -> bool) -> Option<u32> {
    (1..=14).find(|&n| runs(n) && matches!(side_of(n), Side::Edge | Side::Both))
}

/// A two-driver run whose first phase that needs the edge is after 3 is
/// refused before it acts: before a deploy's live recheck, its approval or
/// phase 10's admission on our core, which would otherwise run and leave the
/// admission half done when the run reached 11. A run whose first such phase
/// is 1, 2 or 3 stops there with the hand-off object instead, so it never
/// reaches a later one.
pub fn refused_before_running(runs: impl Fn(u32) -> bool) -> Option<anyhow::Error> {
    let n = first_edge_phase(runs).filter(|&n| !hands_off(n))?;
    Some(
        goat_errors::coded(
            NOT_BUILT,
            format!("phase {n} needs the edge, and its hand-off is not built yet: a two-driver peering (drivers: two) hands off only at phases 1, 2, 3, 11, 12, 13 and 14 (docs/design/federation-two-drivers.md). Refused before this run acted: nothing of phase {n} ran, and no phase before it in this run. {ONE_DRIVER}"),
        )
        .into(),
    )
}

/// The refusal of a later phase that needs the edge, met inside a run. Not
/// reached while `refused_before_running` gates the run; if it is, the
/// phases before it in this run did run, and its rows above say which.
/// Phase 3 of a two-driver peering, met with FED_MEASURE=here: measured on
/// one machine, it has no halves to hand off.
pub const MEASURED_HERE: &str = "phase 3 of a two-driver peering (drivers: two) measures in two halves over SSH, the edge half on the edge driver and the core half on the controller, and FED_MEASURE=here measures this one machine, which has no halves: that is not built";
pub const MEASURED_HERE_FIX: &str =
    "unset FED_MEASURE (or set it to ssh), then run the same command again";

/// The refusal of phase 3 measured here, met inside a run.
pub fn measured_here() -> Check {
    Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{NOT_BUILT}: {MEASURED_HERE}. Nothing of phase 3 ran; the phases of this run before it did (the rows above)"),
        fix: Some(MEASURED_HERE_FIX.into()),
    }
}

pub fn later_phase_not_built(n: u32) -> Check {
    Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{NOT_BUILT}: phase {n} needs the edge, and its hand-off is not built yet: a two-driver peering (drivers: two) hands off only at phases 1, 2, 3, 11, 12, 13 and 14 (docs/design/federation-two-drivers.md). Nothing of phase {n} ran; the phases of this run before it did (the rows above)"),
        fix: Some(ONE_DRIVER.into()),
    }
}

/// The side of the peering a phase needs (the contract's table, "Where each
/// phase needs to run, today").
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Side {
    /// Only the edge host.
    Edge,
    /// The core host or the CA key.
    Core,
    /// Both: its edge half runs on the edge driver, its core half on the controller.
    Both,
    /// Neither host: local work, on whichever machine runs it.
    Either,
}

/// The side phase `n` needs.
pub fn side_of(n: u32) -> Side {
    match n {
        1 | 2 | 3 | 12 | 13 | 14 => Side::Both,
        11 => Side::Edge,
        8 | 10 => Side::Core,
        _ => Side::Either,
    }
}

/// Whether a peering's `drivers:` declares two drivers. Absent is one.
pub fn two(drivers: Option<&str>) -> bool {
    drivers == Some("two")
}

/// The flags the hand-off object's edge `command` carries beside `--side
/// edge`: the edge driver's run ([`edge_run`]).
#[derive(clap::Args, Debug, Default, Clone)]
pub struct EdgeRunArgs {
    /// With --side edge: the commit the edge driver's checkout must be at,
    /// as a hand-off object names it. The run refuses a checkout at another
    /// commit or with changes (GB-278).
    #[arg(long, value_name = "COMMIT")]
    pub expect_commit: Option<String>,
    /// With --side edge: a file the controller produced, under the edge
    /// driver's <work> or its checkout, and the sha256 the hand-off names.
    /// The run refuses a file that is not there or has another digest (GB-278).
    #[arg(long, value_name = "FILE=SHA256")]
    pub expect: Vec<String>,
    /// With --side edge at phase 11 or 13: the stop's own value, as the
    /// hand-off's command names it. The edge's result carries it, and the
    /// controller imports only a result for the stop that waits.
    #[arg(long, value_name = "STOP")]
    pub stop: Option<String>,
}

/// The edge driver's checkout or carried files are not the controller's.
pub const NOT_THE_CONTROLLERS: &str = "GB-278";

/// The phases whose edge driver's run is built.
pub fn edge_half_built(n: u32) -> bool {
    matches!(n, 1..=3 | 11..=14)
}

/// What the edge driver's run carries into the phase loop: the commit its
/// checkout was checked at, and the result file its phase writes.
#[derive(Clone, Debug)]
pub struct EdgeRun {
    pub commit: String,
    pub result: std::path::PathBuf,
    /// The sha256 of the sorted `<file>=<sha256>` lines of what it was
    /// carried (`--expect`), stamped into phase 11's result.
    pub carried: String,
    /// The stop's own value (`--stop`), stamped into phase 11's and 13's result.
    pub stop: Option<String>,
    /// `--edge-group <group>` (and `--env <env>`) for the commands the way
    /// back prints, so the controller imports and goes on on the same group.
    pub scope: Vec<String>,
}

/// The `--edge-group <group>` pair of a scope: what `import` takes of it.
fn group_only(scope: &[String]) -> Vec<String> {
    scope
        .windows(2)
        .find(|p| p[0] == "--edge-group")
        .map(|p| p.to_vec())
        .unwrap_or_default()
}

/// The digest of a carried set: the sha256 of its sorted `<file>=<sha256>`
/// lines, each sha256 lower-case hex.
pub fn carried_digest(pairs: &[(String, String)]) -> String {
    let mut lines: Vec<String> = pairs
        .iter()
        .map(|(f, h)| {
            format!(
                "{f}={}\n",
                h.trim().trim_start_matches("sha256:").to_lowercase()
            )
        })
        .collect();
    lines.sort();
    hex_sha256(lines.concat().as_bytes())
}

/// The folder phase 11's and phase 13's plays read whole on the edge (their
/// pre-task loads every file there, tasks/peering-applied-vars.yml).
fn phase_11_folder(edge_group: &str) -> String {
    format!("applied/ops/ansible/group_vars/{edge_group}")
}

fn not_the_controllers(why: String) -> anyhow::Error {
    goat_errors::coded(
        NOT_THE_CONTROLLERS,
        format!("{why}; nothing ran on the edge"),
    )
    .into()
}

/// The checks before the edge driver runs phase `from` (= `to`) of a
/// two-driver peering: one phase, built, with the controller's commit
/// checked out clean and every carried file as the hand-off names it. A
/// carried file is read under `work` when it is there, else in the checkout.
pub fn edge_run(
    repo: &Path,
    a: &EdgeRunArgs,
    from: u32,
    to: u32,
    work: &Path,
    edge_group: &str,
    scope: Vec<String>,
) -> anyhow::Result<EdgeRun> {
    if from != to {
        return Err(goat_errors::coded("GB-189", format!("--side edge runs one phase, as a hand-off names it: --from N --to N (given --from {from} --to {to})")).into());
    }
    if !edge_half_built(from) {
        return Err(goat_errors::coded(NOT_BUILT, format!("--side edge: the edge driver's run of phase {from} is not built yet; only phases 1, 2, 3, 11, 12, 13 and 14's are (docs/design/federation-two-drivers.md); run the peering with one driver for now")).into());
    }
    let Some(expect) = a.expect_commit.as_deref() else {
        return Err(not_the_controllers("--side edge needs --expect-commit <commit>, the commit the controller's hand-off names: without it the edge driver cannot know its checkout is the controller's".into()));
    };
    let commit = match checkout(repo) {
        Ok(c) => c,
        Err(Checkout::NotGit) => return Err(not_the_controllers(format!("{} is not a git checkout, so it cannot be shown to be the controller's commit {expect}", repo.display()))),
        Err(Checkout::NoCommit) => return Err(not_the_controllers(format!("{} has no commit yet; the controller's hand-off names {expect}", repo.display()))),
        Err(Checkout::Changed(files)) => return Err(not_the_controllers(format!("the edge driver's checkout has changes, so it is not the controller's commit {expect}: {}", files.join(", ")))),
    };
    if !commit.eq_ignore_ascii_case(expect.trim()) {
        return Err(not_the_controllers(format!("the edge driver's checkout is at {commit}, and the controller's hand-off names {expect}: check out that commit, then run the same command again")));
    }
    let mut pairs: Vec<(String, String)> = Vec::new();
    // Phases 11 to 14 read what they carry from <work>: every carried file
    // must be named, and checked there.
    let from_work = matches!(from, 11..=14);
    if from_work && a.expect.is_empty() {
        return Err(not_the_controllers(format!("--side edge --from {from} needs every carried file named with --expect <file>=<sha256>, as the hand-off's command names them")));
    }
    let stop = match (matches!(from, 11..=13), a.stop.as_deref()) {
        (true, Some(s)) if is_stop_value(s) => Some(s.to_string()),
        (true, Some(s)) => return Err(not_the_controllers(format!("--stop {s}: a stop's value is 32 lowercase hex digits, as the hand-off's command names it"))),
        (true, None) => return Err(not_the_controllers(format!("--side edge --from {from} needs --stop <value>, the stop's own value the hand-off's command names: the controller imports only a result for the stop that waits"))),
        (false, Some(_)) => return Err(not_the_controllers(format!("--stop belongs to the edge driver's run of phase 11, 12 or 13, and this is phase {from}: run the hand-off's command as printed"))),
        (false, None) => None,
    };
    if from == 14
        && !a
            .expect
            .iter()
            .any(|e| e.split_once('=').is_some_and(|(f, _)| f == PHASE_14_IDS))
    {
        return Err(not_the_controllers(format!("--side edge --from 14 needs --expect {PHASE_14_IDS}=<sha256>, the ids file the hand-off's command names: the edge's lines are kept for those ids alone")));
    }
    for e in &a.expect {
        let Some((file, want)) = e.split_once('=') else {
            return Err(goat_errors::coded(
                "GB-189",
                format!("--expect takes <file>=<sha256>, as a hand-off names it, not '{e}'"),
            )
            .into());
        };
        let rel = Path::new(file);
        if file.is_empty()
            || rel.is_absolute()
            || rel
                .components()
                .any(|c| matches!(c, std::path::Component::ParentDir))
        {
            return Err(not_the_controllers(format!("--expect {file}: a carried file is a path under <work> or the checkout, as the hand-off names it")));
        }
        let want = want.trim().trim_start_matches("sha256:").to_lowercase();
        // Phase 11's and 13's plays and phase 14's edge-trace.sh read their carried
        // files from <work> alone, so a copy in the checkout does not stand in for one
        // missing there.
        let places = if from_work {
            vec![work.join(rel)]
        } else {
            vec![work.join(rel), repo.join(rel)]
        };
        let at = places.into_iter().find(|p| p.is_file());
        let Some(at) = at else {
            return Err(not_the_controllers(format!("the carried file {file} is neither under {} nor in the checkout: copy it from the controller's <work> to the same path here", work.display())));
        };
        let bytes = std::fs::read(&at).map_err(|e| {
            not_the_controllers(format!(
                "the carried file {} cannot be read ({e})",
                at.display()
            ))
        })?;
        let got = hex_sha256(&bytes);
        if got != want {
            return Err(not_the_controllers(format!("the carried file {} has sha256 {got}, and the hand-off names {want}: copy it from the controller again", at.display())));
        }
        pairs.push((file.to_string(), want));
    }
    // Phase 11 over ipsec-fips: peering-edge.yml reads nothing from <work>, and
    // the edge driver's plan reads the carried agreement to choose it, so the
    // agreement is the whole carried set.
    let ipsec = from == 11
        && pairs.iter().any(|(f, _)| f == "agreement.json")
        && std::fs::read(work.join("agreement.json"))
            .ok()
            .and_then(|b| agreement_transport(&b))
            .as_deref()
            == Some(IPSEC);
    if ipsec {
        if let Some((f, _)) = pairs.iter().find(|(f, _)| f != "agreement.json") {
            return Err(not_the_controllers(format!("--expect {f}: phase 11 over ipsec-fips (peering-edge.yml) reads nothing from <work>, and its hand-off carries agreement.json alone: run the hand-off's command as printed")));
        }
    }
    // Phase 11's wireguard play and phase 13's play load every file in the folder
    // of their edge group's rendered values (fed_edge_group is this run's edge
    // group), so that folder holds exactly what was carried, both ways: every
    // carried file there is in it, it holds nothing else (no other file, folder,
    // link or dot-file), and no carried group_vars file is for another group.
    if (from == 11 && !ipsec) || from == 12 || from == 13 {
        let folder = phase_11_folder(edge_group);
        let carried: std::collections::BTreeSet<&str> =
            pairs.iter().map(|(f, _)| f.as_str()).collect();
        if let Some((f, _)) = pairs.iter().find(|(f, _)| {
            f.starts_with("applied/ops/ansible/group_vars/")
                && Path::new(f).parent() != Some(Path::new(&folder))
        }) {
            return Err(not_the_controllers(format!("--expect {f} is not in {folder}, the folder this run's edge group ({edge_group}) reads: run the hand-off's command as printed, with its --edge-group")));
        }
        if !carried.iter().any(|f| f.starts_with(&format!("{folder}/"))) {
            return Err(not_the_controllers(format!("--side edge --from {from} carries no file of {folder}, what phase 9 rendered for this run's edge group ({edge_group}), and phase {from}'s play reads it")));
        }
        let dir = work.join(&folder);
        let entries = std::fs::read_dir(&dir)
            .map_err(|e| not_the_controllers(format!("{} cannot be read ({e})", dir.display())))?;
        for entry in entries {
            let entry = entry.map_err(|e| {
                not_the_controllers(format!("{} cannot be read ({e})", dir.display()))
            })?;
            let name = entry.file_name().to_string_lossy().to_string();
            let rel = format!("{folder}/{name}");
            let plain = entry.file_type().map(|t| t.is_file()).unwrap_or(false);
            if !plain || !carried.contains(rel.as_str()) {
                return Err(not_the_controllers(format!("{} holds {name}, which the hand-off did not carry, and phase {from}'s play reads every file there: remove it (the folder must hold exactly the carried files), then run the same command again", dir.display())));
            }
        }
    }
    Ok(EdgeRun {
        commit,
        result: work.join(result_of(from)),
        carried: carried_digest(&pairs),
        stop,
        scope,
    })
}

/// Whether the edge's result carries the stop's own value the journal holds
/// for phase `n`: a result made for an earlier stop names another.
fn stop_holds(doc: &serde_json::Value, journaled: &str, n: u32) -> Result<(), String> {
    if journaled.is_empty() {
        return Err(format!("phase {n}'s stop journaled no value of its own to hold the result to: run goatbuilder federate <peering> --from {n} again for a new hand-off"));
    }
    if doc["stop"].as_str() != Some(journaled) {
        return Err(format!("it was made for stop {}, and phase {n}'s stop that waits is {journaled}: it is another stop's result; run the edge driver's command of the stop that waits", doc["stop"]));
    }
    Ok(())
}

/// Whether `s` is a stop's own value: 32 lowercase hex digits.
fn is_stop_value(s: &str) -> bool {
    s.len() == 32
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

/// A new stop's own value: 16 random bytes as 32 lowercase hex digits.
pub fn new_stop_value() -> Result<String, Check> {
    use ring::rand::SecureRandom as _;
    let mut b = [0u8; 16];
    ring::rand::SystemRandom::new().fill(&mut b).map_err(|_| Check {
        name: "handoff".into(),
        ok: false,
        detail: "the stop's own value could not be drawn from the system's random source, so no hand-off is given".into(),
        fix: Some("run the same command again".into()),
    })?;
    Ok(b.iter().map(|x| format!("{x:02x}")).collect())
}

/// The edge driver's way back from phase `n`: the object (`run_on`
/// `controller`, no `command`) with the result it wrote, its sha256 and the
/// confirm code, which `import` carries filled in; and the text, which names
/// the same argvs.
pub fn way_back(with: &str, n: u32, e: &EdgeRun) -> anyhow::Result<Stop> {
    if matches!(n, 11..=13) {
        stamp_bound(e)?;
    }
    let bytes = std::fs::read(&e.result).map_err(|err| {
        goat_errors::coded(
            "GB-321",
            format!(
                "the edge result {} was not written ({err})",
                e.result.display()
            ),
        )
    })?;
    let sha = hex_sha256(&bytes);
    let code = sha.as_bytes()[..CODE_DIGITS]
        .chunks(4)
        .map(|c| String::from_utf8_lossy(c).to_string())
        .collect::<Vec<_>>()
        .join(" ");
    let words = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
    let phase = n.to_string();
    let result = result_of(n);
    let mut import = words(&[
        "goatbuilder",
        "federate",
        "import",
        with,
        &phase,
        "{result}",
        "--sha256",
        &code,
    ]);
    // An edge phase has no core half: the controller goes on to the next.
    let next = if side_of(n) == Side::Edge {
        (n + 1).to_string()
    } else {
        phase.clone()
    };
    let mut then = words(&["goatbuilder", "federate", with, "--from", &next]);
    import.extend(group_only(&e.scope));
    then.extend(e.scope.iter().cloned());
    let object = serde_json::json!({
        "phase": n,
        "code": WAITING,
        "run_on": "controller",
        "command": null,
        "commit": e.commit,
        "carry": [],
        "result": result,
        "result_path": e.result.display().to_string(),
        "result_sha256": format!("sha256:{sha}"),
        "confirm_code": code,
        "import": import,
        "then": then,
    });
    let text = format!(
        "{WAITING}: phase {n}'s edge half is done: the run is waiting on the controller.\nThe confirm code: {code}\nBring {} to the controller; never send this code with the file. There, run:\n  {}\nthen:\n  {}",
        e.result.display(),
        shell_line(&import),
        shell_line(&then),
    );
    Ok(Stop {
        object,
        rows: vec![Check {
            name: "handoff".into(),
            ok: true,
            detail: text,
            fix: None,
        }],
        stop: None,
    })
}

/// `goatbuilder federate import <partner> <phase> <result> --sha256 <code>`:
/// the hand-off object's `import`. Built for phases 1, 2, 3, 11, 12, 13 and 14 ([`import`]);
/// another phase's import is refused as not built (GB-267).
#[derive(clap::Args, Debug, Clone)]
pub struct ImportArgs {
    /// The peering name (the counterparty, as declared).
    pub with: String,
    /// The phase whose edge result this is.
    pub phase: u32,
    /// The result file the edge driver wrote.
    pub result: std::path::PathBuf,
    /// The confirm code the edge driver printed (the result's sha256, or its
    /// first digits).
    #[arg(long, value_name = "CODE")]
    pub sha256: String,
    /// The working directory (default `$FED_WORK`, else /var/lib/goat-federation/<peering>).
    #[arg(long)]
    pub work: Option<String>,
    /// Phase 3: the edge's inventory group whose host the edge half must have
    /// been measured on (default <peering>_edge).
    #[arg(long, value_name = "GROUP")]
    pub edge_group: Option<String>,
    /// Phase 11 over ipsec-fips: our per-peering IPsec CA certificate (PEM), to
    /// check it issued the leaf the edge's result carries. Without it the import
    /// says the leaf's chain was not checked
    #[arg(long, value_name = "FILE")]
    pub ipsec_ca: Option<std::path::PathBuf>,
}

/// The edge result cannot be imported (gate row B10).
pub const UNIMPORTABLE: &str = "GB-277";

/// The phases whose import and core half are built.
pub fn core_half_built(n: u32) -> bool {
    matches!(n, 1..=3 | 12..=14)
}

/// The phases whose import is built: those with a core half, and phase 11,
/// which has none (its import is the controller's whole part of it).
pub fn import_built(n: u32) -> bool {
    core_half_built(n) || n == 11
}

/// A two-driver hand-off has nothing to carry: the controller lacks a file
/// the edge step reads.
pub const NOTHING_TO_CARRY: &str = "GB-344";

/// The ids phase 14's controller half fired, under `<work>`: acceptance.sh
/// with FED_ACCEPTANCE_TRACE=deferred writes them beside the agreement.
pub const PHASE_14_IDS: &str = "acceptance/ids.json";

/// Removes an ids file an earlier run left, before phase 14 fires: what the stop
/// carries is then only ever what this run wrote.
pub fn clear_phase_14_ids(work: &Path) -> Result<(), Check> {
    let path = work.join(PHASE_14_IDS);
    match std::fs::remove_file(&path) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(Check {
            name: "handoff".into(),
            ok: false,
            detail: format!("phase 14 cannot remove the ids file an earlier run left at {} ({e}), so it fires nothing: the stop would carry that run's ids", path.display()),
            fix: Some(format!("remove {}, then run the same command again", path.display())),
        }),
    }
}

/// Phase 14's carry: the ids file the controller's half wrote. Missing, the
/// half fired nothing the edge can answer: GB-344, and no object.
pub fn phase_14_carry(work: &Path) -> Result<Vec<Carry>, Check> {
    let path = work.join(PHASE_14_IDS);
    let bytes = std::fs::read(&path).map_err(|e| Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{NOTHING_TO_CARRY}: phase 14's edge half answers the ids this machine's half fired, and {} cannot be read ({e}), so no hand-off is given", path.display()),
        fix: Some("run phase 14 again on this machine; its half writes the ids file when it fires the probes".into()),
    })?;
    Ok(vec![Carry {
        file: PHASE_14_IDS.into(),
        r#in: "work",
        sha256: hex_sha256(&bytes),
    }])
}

/// Phase 14's command on the edge driver: `edge-trace.sh` over our edge
/// router's log, for the ids carried under the edge driver's `<work>`,
/// writing `result`.
pub fn phase_14_half(
    repo: &Path,
    with: &str,
    edge_group: &str,
    work: &Path,
    result: &Path,
) -> String {
    format!(
        "{} --peering {} --edge-group {} --ids-file {} --out {}",
        shell_quote(
            &repo
                .join("ops/federation/standup/edge-trace.sh")
                .display()
                .to_string()
        ),
        shell_quote(with),
        shell_quote(edge_group),
        shell_quote(&work.join(PHASE_14_IDS).display().to_string()),
        shell_quote(&result.display().to_string()),
    )
}

/// Phase 14's controller half: deferred, before the hand-off; or deciding
/// from the edge's imported file, after it.
pub fn phase_14_core(cmd: &str, edge_file: Option<&Path>) -> String {
    match edge_file {
        None => format!("export FED_ACCEPTANCE_TRACE=deferred\n{cmd}"),
        Some(f) => format!(
            "export FED_EDGE_TRACE_FILE={}\n{cmd}",
            shell_quote(&f.display().to_string())
        ),
    }
}

/// Whether phase 14's imported file is for the stop that waits now: phase
/// 14 is still that stop, the checkout is at its commit, the ids file is the
/// one it carried, and the file still answers those ids. Otherwise the core
/// half does not decide from it, and a new stop is made.
pub fn phase_14_current(
    file: &str,
    bound: &str,
    state: &super::state::State,
    work: &Path,
    repo: &Path,
) -> Result<(), String> {
    let rec = state
        .phases
        .get(&14)
        .ok_or("no phase 14 is journaled here")?;
    if rec.outcome != super::state::Outcome::Stopped || !rec.detail.starts_with(WAITING) {
        return Err(
            "phase 14 is no longer the stop it was imported for (it ran or passed since)".into(),
        );
    }
    // The lines answer probes fired at the stop: an earlier phase that ended
    // after it (passed, failed or stopped) changed what they would see.
    let ended = |e: &str| matches!(e, "passed" | "failed" | "stopped");
    if let Some(i) = state
        .attempts
        .iter()
        .rposition(|a| a.phase == 14 && a.event == "stopped")
    {
        if let Some(a) = state.attempts[i + 1..]
            .iter()
            .find(|a| (1..14).contains(&a.phase) && ended(&a.event))
        {
            return Err(format!("phase {} ran after phase 14's stop, so the edge's lines answer probes fired before it", a.phase));
        }
    }
    if rec.handoff_commit.is_empty() || rec.handoff_carried.is_empty() {
        return Err(
            "phase 14's stop journaled no commit and carried ids file to hold the lines to".into(),
        );
    }
    let commit = clean_commit(repo).map_err(|c| c.detail)?;
    if commit != rec.handoff_commit {
        return Err(format!(
            "the checkout here is at commit {commit}, and phase 14's stop names {}",
            rec.handoff_commit
        ));
    }
    let carry = phase_14_carry(work).map_err(|c| c.detail)?;
    let pairs: Vec<(String, String)> = carry
        .iter()
        .map(|c| (c.file.clone(), c.sha256.clone()))
        .collect();
    if carried_digest(&pairs) != rec.handoff_carried {
        return Err(format!(
            "{PHASE_14_IDS} is not the ids file phase 14's stop carried: it changed here since"
        ));
    }
    let bytes =
        std::fs::read(work.join(file)).map_err(|e| format!("{file} cannot be read ({e})"))?;
    let sha = format!("sha256:{}", hex_sha256(&bytes));
    if sha != bound {
        return Err(format!(
            "{file} has changed since it was imported (it is {sha}, and {bound} was imported)"
        ));
    }
    phase_14_edge_result(&bytes, work, repo)
}

/// acceptance.sh's exit when its deferred half left rows pending.
pub const PHASE_14_PENDING: i32 = 3;

/// An edge file for phase 14 holds only lines for the ids the controller
/// fired, in its window (edge_trace_filter.py `--verify`). The bytes checked
/// are the bytes the confirm code bound and that are placed, given on stdin,
/// not the file read again.
fn phase_14_edge_result(bytes: &[u8], work: &Path, repo: &Path) -> Result<(), String> {
    use std::io::Write as _;
    let ids = work.join(PHASE_14_IDS);
    if !ids.is_file() {
        return Err(format!(
            "this machine's phase 14 fired no ids to answer ({} is not there)",
            ids.display()
        ));
    }
    let mut child = super::runenv::command("python3")
        .arg(repo.join("ops/federation/standup/edge_trace_filter.py"))
        .args(["--verify", "-", "--against"])
        .arg(&ids)
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn()
        .map_err(|e| format!("edge_trace_filter.py could not be started ({e})"))?;
    // A write the filter cut short shows in its exit, read below.
    let _ = child.stdin.take().map(|mut i| i.write_all(bytes));
    let out = child
        .wait_with_output()
        .map_err(|e| format!("edge_trace_filter.py did not finish ({e})"))?;
    if out.status.success() {
        Ok(())
    } else {
        Err(String::from_utf8_lossy(&out.stderr)
            .trim()
            .trim_start_matches("edge trace filter: ")
            .to_string())
    }
}

/// Phase 11's edge result: what the federation interface holds once the
/// transport play converged (`peering-wg.yml` with `peering_transport_result`).
pub const PHASE_11_SCHEMA: &str = "goatbuilder.phase11-edge/v1";

/// A file the edge step reads that the controller produced, carried by its
/// sha256 (the object's `carry`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Carry {
    /// The path under `<work>` (or the checkout, for `in: checkout`).
    pub file: String,
    /// `work` or `checkout`.
    pub r#in: &'static str,
    /// Its sha256, 64 hex digits.
    pub sha256: String,
}

/// The partner's package the plan's plays read (`fed_counterparty`):
/// `$FED_COUNTERPARTY`, else `<work>/theirs.canonical.json`.
pub fn counterparty(work: &Path) -> PathBuf {
    super::runenv::var("FED_COUNTERPARTY")
        .ok()
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| work.join("theirs.canonical.json"))
}

/// Phase 11's or 13's result, as the play wrote it, with what binds it to this
/// hand-off: the commit the edge ran at and the digest of what it was carried.
fn stamp_bound(e: &EdgeRun) -> anyhow::Result<()> {
    let unwritten = |why: String| {
        goat_errors::coded(
            "GB-321",
            format!("the edge result {} {why}", e.result.display()),
        )
    };
    let text =
        std::fs::read(&e.result).map_err(|err| unwritten(format!("was not written ({err})")))?;
    let mut doc: serde_json::Value =
        serde_json::from_slice(&text).map_err(|err| unwritten_json(&e.result, err))?;
    let Some(obj) = doc.as_object_mut() else {
        return Err(unwritten("is not a JSON object".into()).into());
    };
    obj.insert("commit".into(), serde_json::Value::String(e.commit.clone()));
    obj.insert(
        "carried".into(),
        serde_json::Value::String(e.carried.clone()),
    );
    if let Some(s) = &e.stop {
        obj.insert("stop".into(), serde_json::Value::String(s.clone()));
    }
    let tmp = e.result.with_extension("json.tmp");
    let out = serde_json::to_vec_pretty(&doc)
        .map_err(|err| unwritten(format!("cannot be written as JSON ({err})")))?;
    std::fs::write(&tmp, out).map_err(|err| unwritten(format!("cannot be rewritten ({err})")))?;
    std::fs::rename(&tmp, &e.result)
        .map_err(|err| unwritten(format!("cannot be rewritten ({err})")))?;
    Ok(())
}

fn unwritten_json(path: &Path, err: serde_json::Error) -> anyhow::Error {
    goat_errors::coded(
        "GB-321",
        format!("the edge result {} is not JSON ({err})", path.display()),
    )
    .into()
}

/// What phase 11's import holds a result to, read on the controller: its
/// checkout's commit (the hand-off's), the digest of what the hand-off
/// carries now, our and the partner's link addresses, and the interface the
/// edge group declares; for ipsec-fips also the two peering identities the
/// agreement names, ours and the partner's (`ipsec`).
pub struct Phase11Expect {
    pub commit: String,
    pub carried: String,
    pub stop: String,
    pub local: String,
    pub remote: String,
    pub interface: String,
    pub ipsec: Option<(String, String)>,
}

/// `key` in the YAML mapping at `p`, as text (a string, number or boolean), or none
/// when the file is missing or does not set it.
fn yaml_value(p: &Path, key: &str) -> Result<Option<String>, String> {
    let Ok(text) = std::fs::read_to_string(p) else {
        return Ok(None);
    };
    let v: serde_yaml::Value =
        serde_yaml::from_str(&text).map_err(|e| format!("{} is not YAML ({e})", p.display()))?;
    Ok(match v.get(key) {
        Some(serde_yaml::Value::String(s)) => Some(s.clone()),
        Some(serde_yaml::Value::Number(n)) => Some(n.to_string()),
        Some(serde_yaml::Value::Bool(b)) => Some(b.to_string()),
        _ => None,
    })
}

/// `key` as the edge group declares it in its group_vars in the checkout
/// (the edge ran at the stop's commit), or none. A value set twice
/// differently is refused.
fn declared(repo: &Path, edge_group: &str, key: &str) -> Result<Option<String>, String> {
    let ansible = repo.join("ops/ansible");
    let mut files: Vec<PathBuf> = std::fs::read_dir(ansible.join("group_vars").join(edge_group))
        .map(|it| {
            it.filter_map(|e| e.ok())
                .map(|e| e.path())
                .filter(|p| p.is_file())
                .collect()
        })
        .unwrap_or_default();
    files.push(ansible.join(format!("group_vars/{edge_group}.yml")));
    files.sort();
    let mut found: Option<(PathBuf, String)> = None;
    for f in &files {
        if let Some(i) = yaml_value(f, key)? {
            match &found {
                Some((at, before)) if before != &i => {
                    return Err(format!(
                        "{key} is {before} in {} and {i} in {}",
                        at.display(),
                        f.display()
                    ))
                }
                _ => found = Some((f.clone(), i)),
            }
        }
    }
    Ok(found.map(|(_, i)| i))
}

/// The value of `key` the edge group declares ([`declared`]), else `role`'s
/// default; none when neither sets it.
fn declared_or_default(
    repo: &Path,
    edge_group: &str,
    key: &str,
    role: &str,
) -> Result<Option<String>, String> {
    match declared(repo, edge_group, key)? {
        Some(v) => Ok(Some(v)),
        None => yaml_value(
            &repo.join(format!("ops/ansible/roles/{role}/defaults/main.yml")),
            key,
        ),
    }
}

/// The WireGuard interface the edge group declares: `peering_wg_interface`,
/// else the goat-peering-wg role's default. A templated value, or none at
/// all, is refused.
pub(crate) fn declared_interface(repo: &Path, edge_group: &str) -> Result<String, String> {
    let value =
        declared_or_default(repo, edge_group, "peering_wg_interface", "goat-peering-wg")?
            .ok_or("the edge group declares no peering_wg_interface and the role has no default")?;
    if value.contains("{{") {
        return Err(format!("the edge group's peering_wg_interface is the template {value}, which the import cannot resolve"));
    }
    Ok(value)
}

/// The IPsec link interface the edge group declares: `peering_edge_link_ifname`,
/// else the goat-peering-edge role's default, `ipsec-<peering_edge_name>`,
/// with the declared `peering_edge_name`. Any other templated value, or a
/// name the role would refuse, is refused.
fn declared_ipsec_interface(repo: &Path, edge_group: &str) -> Result<String, String> {
    const DEFAULT: &str = "ipsec-{{ peering_edge_name }}";
    let value = declared_or_default(
        repo,
        edge_group,
        "peering_edge_link_ifname",
        "goat-peering-edge",
    )?
    .ok_or("the edge group declares no peering_edge_link_ifname and the role has no default")?;
    if value.trim() == DEFAULT {
        let name = declared_or_default(repo, edge_group, "peering_edge_name", "goat-peering-edge")?
            .unwrap_or_default();
        if name.is_empty()
            || name.len() > 11
            || !name
                .chars()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
        {
            return Err(format!("the edge group's peering_edge_name is {name:?}, which is not a peering name (a-z, 0-9 and -, at most 11)"));
        }
        return Ok(format!("ipsec-{name}"));
    }
    if value.contains("{{") {
        return Err(format!("the edge group's peering_edge_link_ifname is the template {value}, which the import cannot resolve"));
    }
    Ok(value)
}

/// The two peering identities and link addresses an ipsec-fips agreement
/// names for us, the party that is not the partner whose package is at
/// `partner`: (our identity, theirs, our link address, theirs). The
/// agreement names exactly two parties, one of them the partner, each with
/// its `peering_cn`.
fn ipsec_identities(
    agreement: &[u8],
    partner: &Path,
) -> Result<(String, String, String, String), String> {
    let ag: serde_json::Value = serde_json::from_slice(agreement)
        .map_err(|e| format!("the agreement is not JSON ({e})"))?;
    let text = std::fs::read(partner).map_err(|e| {
        format!(
            "the partner's package {} cannot be read ({e})",
            partner.display()
        )
    })?;
    let pkg: serde_json::Value = serde_json::from_slice(&text).map_err(|e| {
        format!(
            "the partner's package {} is not JSON ({e})",
            partner.display()
        )
    })?;
    let them = pkg["sovereign_id"].as_str().ok_or_else(|| {
        format!(
            "the partner's package {} names no sovereign_id",
            partner.display()
        )
    })?;
    let parties = ag["parties"].as_array().cloned().unwrap_or_default();
    if parties.len() != 2 {
        return Err(format!(
            "the agreement names {} parties, and a peering has two",
            parties.len()
        ));
    }
    let Some(theirs) = parties.iter().position(|p| p["sovereign_id"] == them) else {
        return Err(format!(
            "the agreement does not name {them}, the partner whose package is at {}",
            partner.display()
        ));
    };
    let ours = 1 - theirs;
    let cn = |i: usize| {
        parties[i]["peering_cn"]
            .as_str()
            .filter(|c| !c.is_empty())
            .map(String::from)
            .ok_or_else(|| {
                format!(
                    "the agreement names no peering_cn for {}",
                    parties[i]["sovereign_id"]
                )
            })
    };
    let subnet = ag["transport"]["link_subnet"].as_str().unwrap_or_default();
    let (first, second, _) = goat_federation::render::link_addresses(subnet)
        .ok_or_else(|| format!("the agreement's link subnet {subnet:?} is not one link"))?;
    let (local, remote) = if ours == 0 {
        (first, second)
    } else {
        (second, first)
    };
    Ok((cn(ours)?, cn(theirs)?, local, remote))
}

fn phase_11_expect(
    state: &super::state::State,
    work: &Path,
    repo: &Path,
    edge_group: &str,
) -> Result<Phase11Expect, String> {
    let rec = state
        .phases
        .get(&11)
        .ok_or("no phase 11 is journaled here")?;
    if rec.handoff_commit.is_empty() || rec.handoff_carried.is_empty() {
        return Err("phase 11's stop journaled no commit and carried set to hold the result to: run goatbuilder federate <peering> --from 11 again for a new hand-off".into());
    }
    let carry = phase_11_carry(work, edge_group, &counterparty(work)).map_err(|c| c.detail)?;
    let pairs: Vec<(String, String)> = carry
        .iter()
        .map(|c| (c.file.clone(), c.sha256.clone()))
        .collect();
    if carried_digest(&pairs) != rec.handoff_carried {
        return Err("what phase 9 rendered for the edge group, the agreement or the partner's package changed here since phase 11's stop: run --from 11 again for a new hand-off".into());
    }
    let agreement = std::fs::read(work.join("agreement.json"))
        .map_err(|e| format!("the agreement cannot be read here ({e})"))?;
    if agreement_transport(&agreement).as_deref() == Some(IPSEC) {
        let (local_id, remote_id, local, remote) =
            ipsec_identities(&agreement, &counterparty(work))?;
        let interface = declared_ipsec_interface(repo, edge_group)?;
        return Ok(Phase11Expect {
            commit: rec.handoff_commit.clone(),
            carried: rec.handoff_carried.clone(),
            stop: rec.handoff_stop.clone(),
            local,
            remote,
            interface,
            ipsec: Some((local_id, remote_id)),
        });
    }
    let folder = phase_11_folder(edge_group);
    let files: Vec<(String, String)> = carry
        .iter()
        .filter(|c| c.file.starts_with(&format!("{folder}/")))
        .map(|c| {
            (
                c.file.clone(),
                std::fs::read_to_string(work.join(&c.file)).unwrap_or_default(),
            )
        })
        .collect();
    let (local, remote) = rendered_link(&files)?;
    let interface = declared_interface(repo, edge_group)?;
    Ok(Phase11Expect {
        commit: rec.handoff_commit.clone(),
        carried: rec.handoff_carried.clone(),
        stop: rec.handoff_stop.clone(),
        local,
        remote,
        interface,
        ipsec: None,
    })
}

/// The two link addresses phase 9 rendered (`goat_peering_local_link_ip`,
/// `goat_peering_remote_link_ip`, crates/goat-federation/src/render.rs), from
/// the rendered files `(path, text)`. A value that is not an IPv4 address, a
/// key two files set differently, or a key no file sets is refused.
pub fn rendered_link(files: &[(String, String)]) -> Result<(String, String), String> {
    let mut found: [Option<(String, String)>; 2] = [None, None];
    let keys = ["goat_peering_local_link_ip", "goat_peering_remote_link_ip"];
    for (path, text) in files {
        let Ok(v) = serde_yaml::from_str::<serde_yaml::Value>(text) else {
            return Err(format!("{path} is not YAML"));
        };
        if !v.is_mapping() && !v.is_null() {
            return Err(format!(
                "{path} is not a mapping of values, as phase 9 renders"
            ));
        }
        for (i, key) in keys.iter().enumerate() {
            let Some(val) = v.get(*key) else { continue };
            let Some(addr) = val
                .as_str()
                .filter(|a| a.parse::<std::net::Ipv4Addr>().is_ok())
            else {
                return Err(format!(
                    "{path} sets {key} to {val:?}, which is not an IPv4 address"
                ));
            };
            match &found[i] {
                Some((at, before)) if before != addr => {
                    return Err(format!("{key} is {before} in {at} and {addr} in {path}: the rendered link is not one value"));
                }
                _ => found[i] = Some((path.clone(), addr.to_string())),
            }
        }
    }
    match (&found[0], &found[1]) {
        (Some((_, l)), Some((_, r))) => Ok((l.clone(), r.clone())),
        _ => Err(format!(
            "what phase 9 rendered names no {} and {} to hold the result's addresses to",
            keys[0], keys[1]
        )),
    }
}

/// The transport the agreement `bytes` chose (`transport.kind`), if it reads.
pub fn agreement_transport(bytes: &[u8]) -> Option<String> {
    serde_json::from_slice::<serde_json::Value>(bytes)
        .ok()
        .and_then(|v| v["transport"]["kind"].as_str().map(String::from))
}

/// The IPsec transport (`peering-edge.yml`).
pub const IPSEC: &str = "ipsec-fips";

/// Every file phase 11 reads from the controller's `<work>`. Always the
/// agreement: the edge driver's plan reads its transport to choose phase
/// 11's play. For wireguard (`peering-wg.yml`), also each file phase 9
/// rendered for the edge group (the play's pre-task reads the whole folder,
/// tasks/peering-applied-vars.yml) and the partner's package
/// (`fed_counterparty`), carried as `theirs.canonical.json`, the path the
/// edge driver's play is given. For ipsec-fips (`peering-edge.yml`), the
/// agreement alone: that play reads its values from the checkout, at the
/// stop's commit, and nothing from `<work>`. Missing any is GB-344, and no
/// object.
pub fn phase_11_carry(work: &Path, edge_group: &str, partner: &Path) -> Result<Vec<Carry>, Check> {
    let refuse = |why: String| {
        Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{NOTHING_TO_CARRY}: phase 11's play on the edge driver reads {why}, so no hand-off is given; nothing of phase 11 ran"),
        fix: Some("run phase 9 (apply) again on this machine, or put the partner's package back, then run the same command again".into()),
    }
    };
    let agreement = std::fs::read(work.join("agreement.json"));
    if let Ok(bytes) = &agreement {
        if agreement_transport(bytes).as_deref() == Some(IPSEC) {
            return Ok(vec![Carry {
                file: "agreement.json".into(),
                r#in: "work",
                sha256: hex_sha256(bytes),
            }]);
        }
    }
    let mut out = applied_carry(work, edge_group, refuse)?;
    let bytes = agreement.map_err(|e| {
        refuse(format!(
            "the agreement, to choose phase 11's play, and {} cannot be read ({e})",
            work.join("agreement.json").display()
        ))
    })?;
    out.push(Carry {
        file: "agreement.json".into(),
        r#in: "work",
        sha256: hex_sha256(&bytes),
    });
    let bytes = std::fs::read(partner).map_err(|e| {
        refuse(format!(
            "the partner's package, and {} cannot be read ({e})",
            partner.display()
        ))
    })?;
    out.push(Carry {
        file: "theirs.canonical.json".into(),
        r#in: "work",
        sha256: hex_sha256(&bytes),
    });
    Ok(out)
}

/// Each file phase 9 rendered for the edge group under `<work>`, by sha256, in
/// name order; none, or one that cannot be read, is `refuse`d.
fn applied_carry(
    work: &Path,
    edge_group: &str,
    refuse: impl Fn(String) -> Check,
) -> Result<Vec<Carry>, Check> {
    let rel = format!("applied/ops/ansible/group_vars/{edge_group}");
    let dir = work.join(&rel);
    let mut names: Vec<String> = std::fs::read_dir(&dir)
        .map(|it| {
            it.filter_map(|e| e.ok())
                .filter(|e| e.file_type().map(|t| t.is_file()).unwrap_or(false))
                .filter_map(|e| e.file_name().to_str().map(String::from))
                .filter(|n| !n.starts_with('.'))
                .collect()
        })
        .unwrap_or_default();
    names.sort();
    if names.is_empty() {
        return Err(refuse(format!(
            "what phase 9 rendered for the edge group, and {} holds no file ({rel} under <work>)",
            dir.display()
        )));
    }
    let mut out = Vec::new();
    for n in names {
        let file = format!("{rel}/{n}");
        let bytes = std::fs::read(work.join(&file))
            .map_err(|e| refuse(format!("{file}, which cannot be read here ({e})")))?;
        out.push(Carry {
            file,
            r#in: "work",
            sha256: hex_sha256(&bytes),
        });
    }
    Ok(out)
}

/// Phase 13's edge result: what the SPIRE play's edge half left on each edge
/// host, one entry per host under `hosts` (`peering-spire.yml` with
/// `peering_spire_half=edge` and `peering_spire_result`).
pub const PHASE_13_SCHEMA: &str = "goatbuilder.phase13-edge/v2";

/// Every file phase 13's edge half reads from the controller's `<work>`: what
/// phase 9 rendered for the edge group, which names the partner, its trust
/// domain and the link addresses the forwards use. The bundle files are not
/// carried: only the tasks on our SPIRE server host read them, and those are
/// the core half, which runs here. A missing file is GB-344, and no object.
pub fn phase_13_carry(work: &Path, edge_group: &str) -> Result<Vec<Carry>, Check> {
    applied_carry(work, edge_group, |why: String| {
        Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{NOTHING_TO_CARRY}: phase 13's play on the edge driver reads {why}, so no hand-off is given; nothing of phase 13 ran"),
        fix: Some("run phase 9 (apply) again on this machine, then run the same command again".into()),
    }
    })
}

/// Which half of phase 13 a command runs.
pub enum Half13<'a> {
    /// The forwards on the edge alone, on the edge driver, writing its result
    /// to the path for the peering.
    Edge(&'a Path, &'a str),
    /// The tasks on our SPIRE server host alone, from the controller, told
    /// where the edge listens for our server; none when SPIRE is off on the
    /// edge, so this side's own setting decides.
    Core(Option<std::net::IpAddr>),
    /// This controller's read-only answer to what the edge half reads, at
    /// phase 13's stop, written to the path given: no facts, and
    /// `ansible_connection=local`, so it reaches no host.
    Values(&'a Path),
}

/// One half of phase 13's command, its one `peering-spire.yml` run with the
/// half named. None when phase 13 is not that one play as `plan_verbs`
/// writes it.
pub fn phase_13_half(cmd: &str, half: Half13) -> Option<String> {
    const PLAY: &str = " peering-spire.yml";
    if !cmd.ends_with(PLAY) || cmd.contains(") && (") {
        return None;
    }
    let sq = |s: &str| format!("'{}'", s.replace('\'', "'\\''"));
    let vars = match half {
        Half13::Edge(result, with) => format!(
            " -e peering_spire_half=edge -e peering_spire_result={} -e peering_spire_peering={}",
            sq(&result.display().to_string()),
            sq(with)
        ),
        Half13::Core(Some(listen)) => format!(" -e peering_spire_half=core -e peering_spire_outbound_listen={}", sq(&listen.to_string())),
        Half13::Core(None) => " -e peering_spire_half=core".to_string(),
        Half13::Values(answer) => format!(
            " -e peering_spire_half=values -e peering_spire_values_result={} -e ansible_connection=local",
            sq(&answer.display().to_string())
        ),
    };
    Some(format!("{}{vars}{PLAY}", &cmd[..cmd.len() - PLAY.len()]))
}

/// The refusal of a two-driver phase 13 whose command is not its one play.
pub fn phase_13_not_built() -> Check {
    Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{NOT_BUILT}: phase 13 of a two-driver peering (drivers: two) is built for its one play as the plan writes it, peering-spire.yml, and this run's phase 13 is not that play (docs/design/federation-two-drivers.md). Nothing of phase 13 ran; the phases of this run before it did (the rows above)"),
        fix: Some(ONE_DRIVER.into()),
    }
}

/// Phase 13's result held to its stop, read on the controller under the
/// peering's lock: the commit and carried digest the stop journaled, and what
/// phase 9 rendered for the edge group still that carried set. Anything else
/// is the reason it is not this hand-off's result.
fn phase_13_bound(
    doc: &serde_json::Value,
    state: &super::state::State,
    work: &Path,
    repo: &Path,
    edge_group: &str,
) -> Result<(), String> {
    let rec = state
        .phases
        .get(&13)
        .ok_or("no phase 13 is journaled here")?;
    if rec.handoff_commit.is_empty() || rec.handoff_carried.is_empty() {
        return Err("phase 13's stop journaled no commit and carried set to hold the result to: run goatbuilder federate <peering> --from 13 again for a new hand-off".into());
    }
    // What the edge's play read from the checkout is read here at the same
    // commit: the checkout is still the stop's.
    let commit = clean_commit(repo).map_err(|c| c.detail)?;
    if commit != rec.handoff_commit {
        return Err(format!("the checkout here is at commit {commit}, and phase 13's stop names {}: what the edge ran on is not what is here", rec.handoff_commit));
    }
    let carry = phase_13_carry(work, edge_group).map_err(|c| c.detail)?;
    let pairs: Vec<(String, String)> = carry
        .iter()
        .map(|c| (c.file.clone(), c.sha256.clone()))
        .collect();
    if carried_digest(&pairs) != rec.handoff_carried {
        return Err(format!("what phase 9 rendered for the edge group {edge_group} is not what phase 13's stop carried: it changed here since, or the stop named another group (give the --edge-group the stop printed); run --from 13 again for a new hand-off"));
    }
    if doc["commit"].as_str() != Some(rec.handoff_commit.as_str()) {
        return Err(format!("it was made at commit {}, and phase 13's stop names {}: it is not this hand-off's result", doc["commit"], rec.handoff_commit));
    }
    if doc["carried"].as_str() != Some(rec.handoff_carried.as_str()) {
        return Err(format!("it was made from a carried set with digest {}, and phase 13's stop carried {}: it is another hand-off's result", doc["carried"], rec.handoff_carried));
    }
    stop_holds(doc, &rec.handoff_stop, 13)?;
    Ok(())
}

/// Phase 13's values answer: what this controller's own Ansible reads for
/// each edge host at the stop's commit, written by `peering-spire.yml` with
/// `peering_spire_half=values` ([`Half13::Values`]).
pub const PHASE_13_VALUES_SCHEMA: &str = "goatbuilder.phase13-values/v1";

/// Where phase 13's stop places this controller's answer, under `<work>`.
pub const PHASE_13_VALUES: &str = "handoff/13/values.json";

/// Phase 13's stop asks this controller's Ansible what the edge half will
/// read: `cmd` (phase 13's play) with `peering_spire_half=values`, run here
/// at the stop's commit with `ansible_connection=local` and no facts, so it
/// reaches no host and changes nothing. Its answer is placed at
/// [`PHASE_13_VALUES`] and its sha256 returned for the stop to journal. A
/// play that fails or leaves no answer, or a checkout that is no longer clean
/// at `commit` after it, is GB-277 and no hand-off.
pub fn phase_13_values(repo: &Path, work: &Path, cmd: &str, commit: &str) -> Result<String, Check> {
    let refuse = |why: String| {
        Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{UNIMPORTABLE}: phase 13's stop asks this controller's Ansible what the edge half will read on each edge host (peering-spire.yml with peering_spire_half=values, which reaches no host), and {why}; no hand-off is given, and nothing of phase 13 ran"),
        fix: Some("read the play's output above, correct what it names, then run the same command again".into()),
    }
    };
    let answer = work.join(PHASE_13_VALUES);
    match std::fs::remove_file(&answer) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => {
            return Err(refuse(format!(
                "the earlier answer {} cannot be removed ({e})",
                answer.display()
            )))
        }
        _ => {}
    }
    let run = phase_13_half(cmd, Half13::Values(&answer)).ok_or_else(phase_13_not_built)?;
    let status = super::runenv::command("bash")
        .args(["-euo", "pipefail", "-c", &run])
        .current_dir(repo)
        .stdout(std::process::Stdio::from(std::io::stderr()))
        .status()
        .map_err(|e| refuse(format!("bash could not start ({e})")))?;
    if !status.success() {
        return Err(refuse(format!(
            "the play failed (exit {})",
            status
                .code()
                .map(|c| c.to_string())
                .unwrap_or_else(|| "by signal".into())
        )));
    }
    let bytes = std::fs::read(&answer).map_err(|e| {
        refuse(format!(
            "the play left no answer at {} ({e})",
            answer.display()
        ))
    })?;
    // The answer is the stop's commit's only if the checkout did not move
    // or change while the play ran.
    match clean_commit(repo) {
        Ok(now) if now == commit => Ok(hex_sha256(&bytes)),
        Ok(now) => Err(refuse(format!("the checkout moved from commit {commit} to {now} while the play ran, so its answer is not the stop's commit's"))),
        Err(c) => Err(refuse(format!("the checkout is no longer clean at commit {commit} after the play ran ({})", c.detail))),
    }
}

/// The key a field of the values answer comes from.
fn values_key(field: &str) -> &'static str {
    match field {
        "enabled" => "peering_spire_enabled",
        "partner" => "peering_spire_partner_id",
        "outbound_listen" => "peering_spire_outbound_listen",
        "outbound_port" => "peering_spire_outbound_port",
        "in_target" => "peering_spire_server_addr and peering_spire_server_bundle_port",
        "out_target" => "peering_spire_remote_link_ip and peering_spire_bundle_port",
        _ => "peering_spire_local_link_ip and peering_spire_bundle_port",
    }
}

/// The keys behind two inbound listen values that differ: the link address,
/// the bundle port, or both.
fn in_listen_keys(a: &str, b: &str) -> String {
    let split = |s: &str| {
        s.rsplit_once(':')
            .map(|(h, p)| (h.to_string(), p.to_string()))
            .unwrap_or((s.to_string(), String::new()))
    };
    let ((ha, pa), (hb, pb)) = (split(a), split(b));
    match (ha != hb, pa != pb) {
        (true, false) => "peering_spire_local_link_ip".into(),
        (false, true) => "peering_spire_bundle_port".into(),
        _ => "peering_spire_local_link_ip and peering_spire_bundle_port".into(),
    }
}

/// The keys behind two forward targets that differ: the address (`host`,
/// the SPIRE server address inbound or the remote link address outbound),
/// the port (`port`: the SPIRE server's bundle port inbound, the link's bundle
/// port outbound), or both.
fn target_keys(host: &str, port: &str, a: &str, b: &str) -> String {
    let split = |s: &str| {
        s.rsplit_once(':')
            .map(|(h, p)| (h.to_string(), p.to_string()))
            .unwrap_or((s.to_string(), String::new()))
    };
    let ((ha, pa), (hb, pb)) = (split(a), split(b));
    match (ha != hb, pa != pb) {
        (true, false) => host.into(),
        (false, true) => port.into(),
        _ => format!("{host} and {port}"),
    }
}

/// The key behind a field of the values answer that differs between two
/// edge hosts, or between the answer and the edge result.
fn values_field_key(f: &str, a: &str, b: &str) -> String {
    match f {
        "in_listen" => in_listen_keys(a, b),
        "in_target" => target_keys(
            "peering_spire_server_addr",
            "peering_spire_server_bundle_port",
            a,
            b,
        ),
        "out_target" => target_keys(
            "peering_spire_remote_link_ip",
            "peering_spire_bundle_port",
            a,
            b,
        ),
        _ => values_key(f).to_string(),
    }
}

/// One edge host's entry in the values answer, every field present and of
/// its kind, each port a decimal port number.
fn values_entry(
    host: &str,
    e: &serde_json::Value,
) -> Result<serde_json::Map<String, serde_json::Value>, String> {
    let e = e
        .as_object()
        .ok_or_else(|| format!("its entry for {host} is not an object"))?;
    let enabled = e.get("enabled").and_then(|v| v.as_bool()).ok_or_else(|| {
        format!("it does not say whether peering_spire_enabled is true for {host}")
    })?;
    if !enabled {
        return Ok(e.clone());
    }
    for f in [
        "partner",
        "in_listen",
        "outbound_listen",
        "outbound_port",
        "in_target",
        "out_target",
    ] {
        if !e.get(f).is_some_and(|v| v.is_string()) {
            return Err(format!("it holds no {} for {host}", values_key(f)));
        }
    }
    let decimal = |s: &str| {
        !s.is_empty()
            && s.bytes().all(|b| b.is_ascii_digit())
            && s.parse::<u16>().is_ok_and(|n| n > 0)
    };
    let in_listen = e["in_listen"].as_str().unwrap_or_default();
    match in_listen.rsplit_once(':') {
        Some((ip, port)) if decimal(port) => {
            if ip.is_empty() {
                return Err(format!("peering_spire_local_link_ip is empty for {host}"));
            }
        }
        _ => return Err(format!("peering_spire_bundle_port for {host} is not a decimal port number (the inbound forward reads {in_listen})")),
    }
    if !decimal(e["outbound_port"].as_str().unwrap_or_default()) {
        return Err(format!(
            "peering_spire_outbound_port for {host} is not a decimal port number ({})",
            e["outbound_port"]
        ));
    }
    for (f, host_key, port_key) in [
        (
            "in_target",
            "peering_spire_server_addr",
            "peering_spire_server_bundle_port",
        ),
        (
            "out_target",
            "peering_spire_remote_link_ip",
            "peering_spire_bundle_port",
        ),
    ] {
        let t = e[f].as_str().unwrap_or_default();
        match t.rsplit_once(':') {
            Some((h, port)) if decimal(port) => {
                if h.is_empty() {
                    return Err(format!("{host_key} is empty for {host}"));
                }
            }
            _ => return Err(format!("{port_key} for {host} is not a decimal port number (the forward to {host_key} reads {t})")),
        }
    }
    if e["partner"].as_str().unwrap_or_default().is_empty() {
        return Err(format!("peering_spire_partner_id is empty for {host}"));
    }
    Ok(e.clone())
}

/// The key behind a field of an edge host's entry in phase 13's edge result.
fn edge_entry_key(path: &str, a: &serde_json::Value, b: &serde_json::Value) -> String {
    let (a, b) = (
        a.as_str().unwrap_or_default(),
        b.as_str().unwrap_or_default(),
    );
    match path {
        "enabled" => "peering_spire_enabled".into(),
        "partner" | "forwards.in.unit" | "forwards.out.unit" => "peering_spire_partner_id".into(),
        "outbound_listen" => "peering_spire_outbound_listen".into(),
        "forwards.in.listen" => in_listen_keys(a, b),
        "forwards.in.target" => target_keys(
            "peering_spire_server_addr",
            "peering_spire_server_bundle_port",
            a,
            b,
        ),
        "forwards.out.target" => target_keys(
            "peering_spire_remote_link_ip",
            "peering_spire_bundle_port",
            a,
            b,
        ),
        "forwards.out.listen" => match (a.rsplit_once(':'), b.rsplit_once(':')) {
            (Some((ha, _)), Some((hb, _))) if ha == hb => "peering_spire_outbound_port".into(),
            _ => "peering_spire_outbound_listen and peering_spire_outbound_port".into(),
        },
        other => format!("{other} (whether that forward socket is active)"),
    }
}

/// The entry every edge host holds in phase 13's edge result: the result
/// names at least one edge host, and each host's entry is the same, since
/// the core half is told one address and the partner one bundle endpoint.
/// Edge hosts whose entries differ are the reason, naming both hosts and
/// the key.
fn phase_13_edge_entry(doc: &serde_json::Value) -> Result<serde_json::Value, String> {
    let hosts = doc["hosts"]
        .as_object()
        .filter(|h| !h.is_empty())
        .ok_or("it names no edge host (hosts)")?;
    let mut hosts = hosts.iter();
    let (h0, e0) = hosts.next().expect("hosts is not empty");
    if !e0.is_object() {
        return Err(format!("its entry for the edge host {h0} is not an object"));
    }
    let paths = [
        "enabled",
        "partner",
        "outbound_listen",
        "forwards.in.unit",
        "forwards.in.listen",
        "forwards.in.target",
        "forwards.in.active",
        "forwards.out.unit",
        "forwards.out.listen",
        "forwards.out.target",
        "forwards.out.active",
    ];
    let at =
        |e: &serde_json::Value, path: &str| path.split('.').fold(e.clone(), |v, k| v[k].clone());
    for (h, e) in hosts {
        if e == e0 {
            continue;
        }
        let path = paths.iter().find(|p| at(e0, p) != at(e, p));
        let (key, a, b) = match path {
            Some(p) => (
                edge_entry_key(p, &at(e0, p), &at(e, p)),
                at(e0, p),
                at(e, p),
            ),
            None => ("an entry field".to_string(), e0.clone(), e.clone()),
        };
        return Err(format!("the edge hosts {h0} and {h} hold different values for {key} ({a} and {b}), and phase 13 has one edge result for the peering"));
    }
    Ok(e0.clone())
}

/// Phase 13's edge result held to this controller's own answer at the stop
/// ([`phase_13_values`]): the answer is the one the stop journaled, every
/// edge host's entry is whole and the same as the others', and the result
/// agrees with it on whether SPIRE is on, the partner, the inbound forward's
/// address and port, the outbound port, and, when one is declared, the
/// outbound listen address. Both sides are read by Ansible, so nothing here
/// predicts how Ansible reads a variable. Anything else is the reason, naming
/// the key.
fn phase_13_agrees(
    doc: &serde_json::Value,
    state: &super::state::State,
    work: &Path,
) -> Result<(), String> {
    let rec = state
        .phases
        .get(&13)
        .ok_or("no phase 13 is journaled here")?;
    if rec.handoff_values.is_empty() {
        return Err("phase 13's stop journaled no answer of this controller's Ansible to hold the result to: run goatbuilder federate <peering> --from 13 again for a new hand-off".into());
    }
    let path = work.join(PHASE_13_VALUES);
    let shown = path.display();
    let bytes = std::fs::read(&path).map_err(|e| format!("this controller's answer at phase 13's stop, {shown}, cannot be read ({e}): run --from 13 again for a new hand-off"))?;
    if hex_sha256(&bytes) != rec.handoff_values {
        return Err(format!("this controller's answer, {shown}, changed since phase 13's stop: run --from 13 again for a new hand-off"));
    }
    let answer: serde_json::Value = serde_json::from_slice(&bytes)
        .map_err(|e| format!("this controller's answer, {shown}, is not JSON ({e})"))?;
    if answer["schema"] != PHASE_13_VALUES_SCHEMA {
        return Err(format!(
            "this controller's answer, {shown}, is not {PHASE_13_VALUES_SCHEMA} (schema {})",
            answer["schema"]
        ));
    }
    let hosts = answer["hosts"]
        .as_object()
        .filter(|h| !h.is_empty())
        .ok_or_else(|| format!("this controller's answer, {shown}, names no edge host"))?;
    let mut first: Option<(&String, serde_json::Map<String, serde_json::Value>)> = None;
    for (host, e) in hosts {
        let e = values_entry(host, e)
            .map_err(|why| format!("this controller's answer, {shown}: {why}"))?;
        match &first {
            None => first = Some((host, e)),
            Some((h0, e0)) => {
                let mut fields: Vec<&String> = e0.keys().chain(e.keys()).collect();
                fields.sort();
                fields.dedup();
                for f in fields {
                    let (a, b) = (
                        e0.get(f).cloned().unwrap_or_default(),
                        e.get(f).cloned().unwrap_or_default(),
                    );
                    if a != b {
                        let key = values_field_key(
                            f,
                            a.as_str().unwrap_or_default(),
                            b.as_str().unwrap_or_default(),
                        );
                        return Err(format!("the edge hosts {h0} and {host} read different values for {key} ({a} and {b}), and the edge driver's result is one answer for them all"));
                    }
                }
            }
        }
    }
    let (_, want) = first.expect("hosts is not empty");
    let theirs: std::collections::BTreeSet<&String> = doc["hosts"]
        .as_object()
        .map(|h| h.keys().collect())
        .unwrap_or_default();
    let ours: std::collections::BTreeSet<&String> = hosts.keys().collect();
    let missing: Vec<&str> = ours.difference(&theirs).map(|h| h.as_str()).collect();
    if !missing.is_empty() {
        return Err(format!("the edge hosts {} are in this controller's answer and not in the edge driver's result: the edge half did not run on them", missing.join(", ")));
    }
    let extra: Vec<&str> = theirs.difference(&ours).map(|h| h.as_str()).collect();
    if !extra.is_empty() {
        return Err(format!("the edge hosts {} are in the edge driver's result and not in this controller's answer: the two drivers' inventories name different edge hosts", extra.join(", ")));
    }
    let doc = &phase_13_edge_entry(doc)?;
    let on = want["enabled"] == true;
    match doc["enabled"].as_bool() {
        Some(e) if e == on => {}
        Some(e) => {
            let said = |b: bool| if b { "on" } else { "off" };
            return Err(format!("peering_spire_enabled: it says SPIRE is {} at the edge, and this controller's Ansible reads it {} for the edge at the stop's commit", said(e), said(on)));
        }
        None => return Err(format!("peering_spire_enabled: it does not say whether SPIRE is on at the edge (enabled is {})", doc["enabled"])),
    }
    if !on {
        return Ok(());
    }
    if doc["partner"] != want["partner"] {
        return Err(format!(
            "peering_spire_partner_id: it names partner {}, and this controller's Ansible reads {}",
            doc["partner"], want["partner"]
        ));
    }
    let got = doc["forwards"]["in"]["listen"].as_str().unwrap_or_default();
    let wanted = want["in_listen"].as_str().unwrap_or_default();
    if got != wanted {
        return Err(format!("{}: the edge's inbound forward listens on {}, and this controller's Ansible reads {wanted}", in_listen_keys(got, wanted), doc["forwards"]["in"]["listen"]));
    }
    for (dir, f) in [("in", "in_target"), ("out", "out_target")] {
        let got = doc["forwards"][dir]["target"].as_str().unwrap_or_default();
        let wanted = want[f].as_str().unwrap_or_default();
        if got != wanted {
            return Err(format!("{}: the edge's {dir} forward sends to {}, and this controller's Ansible reads {wanted}", values_field_key(f, got, wanted), doc["forwards"][dir]["target"]));
        }
    }
    let declared = want["outbound_listen"].as_str().unwrap_or_default();
    if !declared.is_empty() && doc["outbound_listen"].as_str() != Some(declared) {
        return Err(format!("peering_spire_outbound_listen: the edge listens for our SPIRE server on {}, and this controller's Ansible reads {declared}", doc["outbound_listen"]));
    }
    let out = doc["forwards"]["out"]["listen"]
        .as_str()
        .unwrap_or_default();
    let port = want["outbound_port"].as_str().unwrap_or_default();
    if out.rsplit_once(':').map(|(_, p)| p) != Some(port) {
        return Err(format!("peering_spire_outbound_port: the edge's outbound forward listens on {}, and this controller's Ansible reads port {port}", doc["forwards"]["out"]["listen"]));
    }
    Ok(())
}

/// Whether phase 13's imported result `doc` may be used by this run's
/// `--from 13`: phase 13 is still the stop it was imported for (waiting on
/// the edge driver), the checkout is still at that stop's commit, and the
/// result is still bound to it ([`phase_13_bound`]). Anything else is the
/// reason a new hand-off is made instead.
pub fn phase_13_current(
    doc: &serde_json::Value,
    state: &super::state::State,
    work: &Path,
    repo: &Path,
    edge_group: &str,
) -> Result<(), String> {
    let rec = state
        .phases
        .get(&13)
        .ok_or("no phase 13 is journaled here")?;
    if rec.outcome != super::state::Outcome::Stopped || !rec.detail.starts_with(WAITING) {
        return Err(
            "phase 13 is no longer the stop it was imported for (it ran or passed since)".into(),
        );
    }
    phase_13_bound(doc, state, work, repo, edge_group)
        .and_then(|_| phase_13_agrees(doc, state, work))
}

/// Whether `doc` is phase 13's edge result for `with`, and where the edge
/// listens for our SPIRE server: an IP address, since it is passed to the
/// core half's play, or none when SPIRE is off on the edge. With SPIRE on,
/// both forward sockets are active, and the outbound one listens on that
/// address.
pub fn phase_13_edge_result(
    doc: &serde_json::Value,
    with: &str,
) -> Result<Option<std::net::IpAddr>, String> {
    if doc["schema"] != PHASE_13_SCHEMA {
        return Err(format!(
            "it is not a phase 13 result (schema {}, not {PHASE_13_SCHEMA})",
            doc["schema"]
        ));
    }
    if doc["peering"] != with {
        return Err(format!(
            "it is peering {}'s result, not {with}'s",
            doc["peering"]
        ));
    }
    if doc["side"] != "edge" {
        return Err(format!(
            "it is the {} side's result, not the edge's",
            doc["side"]
        ));
    }
    let doc = &phase_13_edge_entry(doc)?;
    match doc["enabled"].as_bool() {
        Some(false) => return Ok(None),
        Some(true) => {}
        None => {
            return Err(format!(
                "it does not say whether SPIRE is on at the edge (enabled is {})",
                doc["enabled"]
            ))
        }
    }
    let shown = doc["outbound_listen"].as_str().unwrap_or_default();
    let listen: std::net::IpAddr = shown.parse().map_err(|_| {
        format!(
            "the address the edge listens on for our SPIRE server, {}, is not an IP address",
            doc["outbound_listen"]
        )
    })?;
    // The role joins address and port as `<address>:<port>` in the forward
    // units and the core half's bundle endpoint URL, unbracketed.
    if listen.is_ipv6() {
        return Err(format!("the edge listens for our SPIRE server on the IPv6 address {shown}, and the SPIRE role writes its forwards and our bundle endpoint URL for an IPv4 address only"));
    }
    for dir in ["in", "out"] {
        let f = &doc["forwards"][dir];
        if f["active"] != true {
            return Err(format!(
                "the edge's {dir} forward ({}) is not active",
                f["unit"]
            ));
        }
        if f["listen"].as_str().unwrap_or_default().is_empty() {
            return Err(format!("the edge's {dir} forward names no listen address"));
        }
    }
    let out = doc["forwards"]["out"]["listen"]
        .as_str()
        .unwrap_or_default();
    if !out.starts_with(&format!("{shown}:")) {
        return Err(format!("the edge's outbound forward listens on {out}, not on {shown}, the address it names for our SPIRE server"));
    }
    Ok(Some(listen))
}

/// Phase 12's edge result: the edge router as each edge host runs it once
/// its play converged (`peering-zenoh-edge.yml` with
/// `peering_edge_router_result`, tasks/peering-edge-router-result.yml), one
/// entry per edge host under `hosts`.
pub const PHASE_12_SCHEMA: &str = "goatbuilder.phase12-edge/v2";

/// The certificates phase 12 carries beside what phase 9 rendered and the
/// agreement, by their path under `<work>`: the two edge certificates phase 8
/// signed from the requests phase 2 imported, our CA's certificate, and the
/// partner's CA (phase 5). The edge router role reads each there, under the
/// edge driver's `<work>` (`goat_zenoh_edge_cert_src_dir`,
/// `goat_zenoh_edge_our_ca_src`, `goat_zenoh_edge_partner_ca_src`).
pub const PHASE_12_CERTIFICATES: [&str; 4] = [
    "pki/peering-outward.pem",
    "pki/peering-inward.pem",
    "pki/our-ca.pem",
    "theirs-ca.pem",
];

/// A running edge router would be handed other certificates than it runs
/// with ([`phase_12_changed_on_a_running_edge`]).
pub const CHANGED_ON_A_RUNNING_EDGE: &str = "GB-549";

/// The refusal of phase 12's hand-off with a file missing to carry.
fn phase_12_carry_refused(why: String) -> Check {
    Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{NOTHING_TO_CARRY}: phase 12's play on the edge driver reads {why}, so no hand-off is given; nothing of phase 12 ran"),
        fix: Some("run phases 8 (the edge's certificates, our CA's) and 9 (apply) again on this machine, or put the partner's CA back (theirs-ca.pem, from phase 5), then run the same command again".into()),
    }
}

/// Every file phase 12's edge router play reads from the controller's
/// `<work>`: what phase 9 rendered for the edge group, the agreement (the
/// role checks the leaves against the identities it derives), and
/// [`PHASE_12_CERTIFICATES`]. Never a key: the edge made its own two keys in
/// phase 2 and holds them, and `<work>/pki` also holds our core's leaf key,
/// which stays here. A file that is missing, or holds a private key, is
/// GB-344, and no object.
pub fn phase_12_carry(work: &Path, edge_group: &str) -> Result<Vec<Carry>, Check> {
    let mut out = applied_carry(work, edge_group, phase_12_carry_refused)?;
    let agreement = work.join("agreement.json");
    let bytes = std::fs::read(&agreement).map_err(|e| {
        phase_12_carry_refused(format!(
            "the agreement, to check the edge's certificates against, and {} cannot be read ({e})",
            agreement.display()
        ))
    })?;
    out.push(Carry {
        file: "agreement.json".into(),
        r#in: "work",
        sha256: hex_sha256(&bytes),
    });
    for file in PHASE_12_CERTIFICATES {
        let at = work.join(file);
        let bytes = std::fs::read(&at).map_err(|e| {
            phase_12_carry_refused(format!("{file}, and {} cannot be read ({e})", at.display()))
        })?;
        if bytes
            .windows(b"PRIVATE KEY".len())
            .any(|w| w == b"PRIVATE KEY")
        {
            return Err(phase_12_carry_refused(format!(
                "{file} as a certificate, and {} holds a private key: a key is never carried",
                at.display()
            )));
        }
        // The outward leaf is what the edge's listener presents, journaled at
        // the first stop by its DER: it must be exactly one certificate.
        if file == "pki/peering-outward.pem" {
            one_certificate(&bytes).map_err(|why| phase_12_carry_refused(format!("{file} as the one certificate the edge's listener presents, and {} is not: {why}", at.display())))?;
        }
        out.push(Carry {
            file: file.into(),
            r#in: "work",
            sha256: hex_sha256(&bytes),
        });
    }
    Ok(out)
}

/// Phase 12's core checks' record, under `<work>`: the controller's run of
/// `peering-zenoh-core-checks.yml` on our core writes it before the stop, and
/// the stop carries it, so the edge play is told the grant they checked.
pub const PHASE_12_CORE_CHECKS: &str = "handoff/12/core-checks.json";

/// Where `--from 12` writes the core checks it runs again, beside the record
/// the stop carried, to compare the two.
pub const PHASE_12_CORE_CHECKS_AGAIN: &str = "handoff/12/core-checks.again.json";

const PHASE_12_CORE_CHECKS_SCHEMA: &str = "goatbuilder.phase12-core-checks/v1";

/// `--from 12`'s exit when the core checks run again record another grant or
/// core configuration than the stop carried: the import is set aside.
pub const PHASE_12_CORE_CHANGED: i32 = 75;

/// Phase 12's core checks, `peering-zenoh-core-checks.yml`, from the
/// controller on our core alone (the republisher's `--limit` and values),
/// writing their record to `out` under `work`. None when phase 12 is not its
/// two plays.
pub fn phase_12_core_checks(cmd: &str, work: &Path, out: &str) -> Option<String> {
    let core = phase_12_half(cmd, Half12::Core)?;
    let base = core.strip_suffix(" peering-republisher.yml")?;
    let at = work.join(out).display().to_string();
    Some(format!(
        "{base} -e goat_zenoh_edge_core_checks_out='{}' peering-zenoh-core-checks.yml",
        at.replace('\'', "'\\''")
    ))
}

/// `--from 12`'s core half: the core checks again, compared with the record
/// the stop carried (both written by the same task, so the same grant and
/// core configuration are the same bytes), then the republisher. A record
/// that differs exits [`PHASE_12_CORE_CHANGED`] before the republisher runs.
pub fn phase_12_core_again(cmd: &str, work: &Path) -> Option<String> {
    let checks = phase_12_core_checks(cmd, work, PHASE_12_CORE_CHECKS_AGAIN)?;
    let republisher = phase_12_half(cmd, Half12::Core)?;
    let q = |rel: &str| {
        format!(
            "'{}'",
            work.join(rel).display().to_string().replace('\'', "'\\''")
        )
    };
    Some(format!(
        "rm -f -- {again} && {checks} && {{ cmp -s {carried} {again} || {{ echo 'phase 12: our core no longer holds what the stop checked ({carried} and {again} differ)' >&2; exit {PHASE_12_CORE_CHANGED}; }}; }} && {republisher}",
        again = q(PHASE_12_CORE_CHECKS_AGAIN),
        carried = q(PHASE_12_CORE_CHECKS),
    ))
}

/// Removes a core checks record an earlier run left, before the checks run:
/// what the stop carries is then only ever what this run's checks wrote.
pub fn clear_phase_12_core_checks(work: &Path) -> Result<(), Check> {
    let path = work.join(PHASE_12_CORE_CHECKS);
    match std::fs::remove_file(&path) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(Check {
            name: "handoff".into(),
            ok: false,
            detail: format!("phase 12 cannot remove the core checks record an earlier run left at {} ({e}), so its checks do not run: the stop would carry that run's record", path.display()),
            fix: Some(format!("remove {}, then run the same command again", path.display())),
        }),
    }
}

/// The grant phase 12's core checks recorded under `work`, a
/// `sha256:<64 hex>`; their core configuration digest is the same or empty.
pub fn phase_12_core_checked(work: &Path) -> Result<String, String> {
    let at = work.join(PHASE_12_CORE_CHECKS);
    let bytes = std::fs::read(&at).map_err(|e| format!("{} cannot be read ({e})", at.display()))?;
    let doc: serde_json::Value = serde_json::from_slice(&bytes)
        .map_err(|e| format!("{} is not JSON ({e})", at.display()))?;
    if doc["schema"] != PHASE_12_CORE_CHECKS_SCHEMA {
        return Err(format!(
            "{} is not a {PHASE_12_CORE_CHECKS_SCHEMA} record (schema {})",
            at.display(),
            doc["schema"]
        ));
    }
    let digest = |v: &serde_json::Value| {
        v.as_str()
            .and_then(|s| s.strip_prefix("sha256:"))
            .is_some_and(|h| {
                h.len() == 64
                    && h.bytes()
                        .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
            })
    };
    if !digest(&doc["grant"]) {
        return Err(format!(
            "{} names no grant as sha256:<64 lowercase hex> ({})",
            at.display(),
            doc["grant"]
        ));
    }
    if !(doc["core_config"] == "" || digest(&doc["core_config"])) {
        return Err(format!(
            "{}'s core_config is neither empty nor sha256:<64 lowercase hex> ({})",
            at.display(),
            doc["core_config"]
        ));
    }
    Ok(doc["grant"].as_str().unwrap_or_default().to_string())
}

/// Phase 12's core checks failed, or wrote no record that holds: phase 12
/// failed, and no hand-off is given.
pub fn phase_12_core_checks_failed(why: String, with: &str) -> Check {
    Check {
        name: "failed".into(),
        ok: false,
        detail: format!("GB-183: phase 12's checks against our core (peering-zenoh-core-checks.yml on {with}_core, from this controller) {why}; no hand-off was given, so the edge does not run on an unchecked core (docs/design/federation-two-drivers.md)"),
        fix: Some(format!("read the play's output above, fix what it names on our core or in what phase 9 rendered for the edge group, then goatbuilder federate {with} --from 12")),
    }
}

/// Phase 12's carry as the stop gives it: [`phase_12_carry`] and the core
/// checks' record, which must hold.
pub fn phase_12_carry_checked(work: &Path, edge_group: &str) -> Result<Vec<Carry>, Check> {
    let mut out = phase_12_carry(work, edge_group)?;
    phase_12_core_checked(work)
        .map_err(|why| phase_12_carry_refused(format!("the core checks' record, and {why}")))?;
    let bytes = std::fs::read(work.join(PHASE_12_CORE_CHECKS)).map_err(|e| {
        phase_12_carry_refused(format!(
            "the core checks' record, and it cannot be read ({e})"
        ))
    })?;
    out.push(Carry {
        file: PHASE_12_CORE_CHECKS.into(),
        r#in: "work",
        sha256: hex_sha256(&bytes),
    });
    Ok(out)
}

/// Which half of phase 12 a command runs.
pub enum Half12<'a> {
    /// The edge router play alone, on the edge driver, told the edge holds
    /// its own keys and the grant the controller's core checks checked,
    /// writing its result to the path for the peering.
    Edge(&'a Path, &'a str, &'a str),
    /// The republisher play alone, on our core, from the controller.
    Core,
}

/// One half of phase 12's command, `<edge router play> && <republisher
/// play>` as `plan_verbs` writes it. None when phase 12 is not those two
/// plays.
pub fn phase_12_half(cmd: &str, half: Half12) -> Option<String> {
    const EDGE: &str = " peering-zenoh-edge.yml";
    const JOIN: &str = " peering-zenoh-edge.yml && ";
    if cmd.matches(JOIN).count() != 1
        || cmd.contains(") && (")
        || !cmd.ends_with(" peering-republisher.yml")
    {
        return None;
    }
    let at = cmd.find(JOIN)?;
    let sq = |s: &str| format!("'{}'", s.replace('\'', "'\\''"));
    Some(match half {
        Half12::Edge(result, with, checked) => format!(
            "{} -e goat_zenoh_edge_keys_on_edge=true -e peering_edge_router_result={} -e peering_edge_router_peering={} -e goat_zenoh_edge_core_checked={}{ALONE}{EDGE}",
            &cmd[..at],
            sq(&result.display().to_string()),
            sq(with),
            sq(checked)
        ),
        Half12::Core => core_alone(&cmd[at + JOIN.len()..]),
    })
}

/// Each half of a two-driver phase 12 restarts its own stack in its own play:
/// the edge driver's play is the only one on the edge.
const ALONE: &str = " -e goat_peering_restart_together=false";

/// The republisher's play as the controller runs it with two drivers: on our
/// core alone (the one-driver limit `<edge>:<core>` becomes `<core>`), its
/// restart in its own play.
fn core_alone(core: &str) -> String {
    let core = match core.split_once("--limit '").and_then(|(before, rest)| {
        rest.split_once('\'')
            .map(|(limit, after)| (before, limit, after))
    }) {
        Some((before, limit, after)) => format!(
            "{before}--limit '{}'{after}",
            limit.rsplit(':').next().unwrap_or(limit)
        ),
        None => core.to_string(),
    };
    match core.strip_suffix(" peering-republisher.yml") {
        Some(base) => format!("{base}{ALONE} peering-republisher.yml"),
        None => core,
    }
}

/// The refusal of a two-driver phase 12 whose command is not its two plays.
pub fn phase_12_not_built() -> Check {
    Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{NOT_BUILT}: phase 12 of a two-driver peering (drivers: two) is built for its two plays as the plan writes them, the edge router (peering-zenoh-edge.yml) then the republisher (peering-republisher.yml), and this run's phase 12 is not those two (docs/design/federation-two-drivers.md). Nothing of phase 12 ran; the phases of this run before it did (the rows above)"),
        fix: Some(ONE_DRIVER.into()),
    }
}

/// What an edge router running phase 12's carried certificates holds, from
/// this `<work>`: the sha256 of the outward leaf's DER (what its
/// partner-facing listener presents in a TLS handshake), and of the inward
/// leaf and partner CA files as carried (the role installs them as they are).
fn phase_12_here(work: &Path) -> Result<std::collections::BTreeMap<String, String>, String> {
    let read = |f: &str| {
        std::fs::read(work.join(f))
            .map_err(|e| format!("{} cannot be read here ({e})", work.join(f).display()))
    };
    let outward = one_certificate(&read("pki/peering-outward.pem")?)
        .map_err(|why| format!("pki/peering-outward.pem here: {why}"))?;
    let mut m = std::collections::BTreeMap::new();
    m.insert("presented".to_string(), hex_sha256(&outward));
    m.insert(
        "peering-inward".to_string(),
        hex_sha256(&read("pki/peering-inward.pem")?),
    );
    m.insert(
        "partner-ca".to_string(),
        hex_sha256(&read("theirs-ca.pem")?),
    );
    Ok(m)
}

/// What phase 12's stop hands out from this `<work>`, journaled at the
/// first stop ([`State::edge_handed`](super::state::State)).
pub fn phase_12_handed(work: &Path) -> Result<std::collections::BTreeMap<String, String>, String> {
    phase_12_here(work)
}

/// The words for each thing an edge router holds, for a refusal.
fn phase_12_what(key: &str) -> &'static str {
    match key {
        "presented" => "the leaf its partner-facing listener presents (the outward leaf, pki/peering-outward.pem)",
        "peering-inward" => "the inward leaf (pki/peering-inward.pem)",
        _ => "the partner CA (theirs-ca.pem)",
    }
}

/// Whether `doc` is phase 12's edge result for `with`, held to what this
/// `<work>` carried: every edge host's router runs, with a configuration,
/// its partner-facing listener presents the outward leaf phase 8 signed
/// here, and it holds the inward leaf and the partner CA carried. Read at the
/// import and again before the core half. Gives, by edge host, what it
/// presents and holds ([`State::edge_presented`](super::state::State)).
pub fn phase_12_edge_result(
    doc: &serde_json::Value,
    with: &str,
    work: &Path,
) -> Result<std::collections::BTreeMap<String, std::collections::BTreeMap<String, String>>, String>
{
    if doc["schema"] != PHASE_12_SCHEMA {
        return Err(format!(
            "it is not a phase 12 result (schema {}, not {PHASE_12_SCHEMA})",
            doc["schema"]
        ));
    }
    if doc["peering"] != with {
        return Err(format!(
            "it is peering {}'s result, not {with}'s",
            doc["peering"]
        ));
    }
    if doc["side"] != "edge" {
        return Err(format!(
            "it is the {} side's result, not the edge's",
            doc["side"]
        ));
    }
    let hosts = doc["hosts"]
        .as_object()
        .filter(|h| !h.is_empty())
        .ok_or("it names no edge host (hosts)")?;
    let want = phase_12_here(work)?;
    let hex64 = |v: &serde_json::Value| {
        v.as_str()
            .is_some_and(|s| s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit()))
    };
    let mut out = std::collections::BTreeMap::new();
    for (host, e) in hosts {
        if e["running"] != true {
            return Err(format!(
                "the edge router {} is not running on the edge host {host}",
                e["stack"]
            ));
        }
        if !hex64(&e["config_sha256"]) {
            return Err(format!(
                "the edge host {host}'s configuration digest {} is not a sha256",
                e["config_sha256"]
            ));
        }
        let mut held = std::collections::BTreeMap::new();
        for (key, wanted) in &want {
            let got = if key == "presented" {
                &e["presented"]
            } else {
                &e["certificates"][key.as_str()]
            };
            let got = got.as_str().unwrap_or_default().to_lowercase();
            if got != *wanted {
                let shown = if got.is_empty() {
                    "nothing".to_string()
                } else {
                    format!("sha256 {got}")
                };
                return Err(format!("the edge host {host} holds {shown} for {}, and this machine's is {wanted}: the edge does not run the certificate carried from here", phase_12_what(key)));
            }
            held.insert(key.clone(), got);
        }
        out.insert(host.clone(), held);
    }
    Ok(out)
}

/// Phase 12's result held to its stop, read on the controller under the
/// peering's lock: the commit, the carried set and the stop's own value it
/// journaled, and what this `<work>` carries now still that set.
fn phase_12_bound(
    doc: &serde_json::Value,
    state: &super::state::State,
    work: &Path,
    repo: &Path,
    edge_group: &str,
) -> Result<(), String> {
    let rec = state
        .phases
        .get(&12)
        .ok_or("no phase 12 is journaled here")?;
    if rec.handoff_commit.is_empty() || rec.handoff_carried.is_empty() {
        return Err("phase 12's stop journaled no commit and carried set to hold the result to: run goatbuilder federate <peering> --from 12 again for a new hand-off".into());
    }
    let commit = clean_commit(repo).map_err(|c| c.detail)?;
    if commit != rec.handoff_commit {
        return Err(format!("the checkout here is at commit {commit}, and phase 12's stop names {}: what the edge ran on is not what is here", rec.handoff_commit));
    }
    let carry = phase_12_carry_checked(work, edge_group).map_err(|c| c.detail)?;
    let pairs: Vec<(String, String)> = carry
        .iter()
        .map(|c| (c.file.clone(), c.sha256.clone()))
        .collect();
    if carried_digest(&pairs) != rec.handoff_carried {
        return Err(format!("what phase 12 carries from here (what phase 9 rendered for {edge_group}, the agreement, the certificates and the core checks' record) is not what its stop carried: it changed here since; run --from 12 again for a new hand-off"));
    }
    if doc["commit"].as_str() != Some(rec.handoff_commit.as_str()) {
        return Err(format!("it was made at commit {}, and phase 12's stop names {}: it is not this hand-off's result", doc["commit"], rec.handoff_commit));
    }
    if doc["carried"].as_str() != Some(rec.handoff_carried.as_str()) {
        return Err(format!("it was made from a carried set with digest {}, and phase 12's stop carried {}: it is another hand-off's result", doc["carried"], rec.handoff_carried));
    }
    stop_holds(doc, &rec.handoff_stop, 12)
}

/// Whether phase 12's imported result `doc` may be used by this run's
/// `--from 12`: phase 12 is still the stop it was imported for, bound to it
/// ([`phase_12_bound`]), and it still holds ([`phase_12_edge_result`]).
/// Anything else is the reason a new hand-off is made instead.
pub fn phase_12_current(
    doc: &serde_json::Value,
    state: &super::state::State,
    work: &Path,
    repo: &Path,
    edge_group: &str,
) -> Result<(), String> {
    let rec = state
        .phases
        .get(&12)
        .ok_or("no phase 12 is journaled here")?;
    if rec.outcome != super::state::Outcome::Stopped || !rec.detail.starts_with(WAITING) {
        return Err(
            "phase 12 is no longer the stop it was imported for (it ran or passed since)".into(),
        );
    }
    phase_12_bound(doc, state, work, repo, edge_group)?;
    phase_12_edge_result(doc, &state.peering, work).map(|_| ())
}

/// The refusal of a phase 12 stop that would carry other certificates than
/// an edge router already runs with (the journal's
/// [`edge_presented`](super::state::State)): a re-run that changes the
/// partner CA or a leaf on a running two-driver edge is not handed off, so
/// the edge keeps the trust it runs with. None when nothing is journaled, or
/// every edge host runs with what is here.
pub fn phase_12_changed_on_a_running_edge(
    state: &super::state::State,
    work: &Path,
) -> Option<Check> {
    if state.edge_presented.is_empty() && state.edge_handed.is_empty() {
        return None;
    }
    let refuse = |why: String| {
        Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{CHANGED_ON_A_RUNNING_EDGE}: {why}. A running two-driver edge router is not handed other certificates by a re-run of phase 12 (docs/design/federation-two-drivers.md); no hand-off is given, and nothing of phase 12 ran"),
        fix: Some("put back the certificates the edge was handed (pki/peering-outward.pem, pki/peering-inward.pem, theirs-ca.pem as the first phase 12 stop carried them), then run the same command again; changing a two-driver edge's certificates is a rotation, which is refused on two drivers (GB-267)".into()),
    }
    };
    let here = match phase_12_here(work) {
        Ok(h) => h,
        Err(why) => {
            return Some(refuse(format!(
            "what the edge runs with cannot be compared with this machine's certificates: {why}"
        )))
        }
    };
    if state.edge_presented.is_empty() {
        for (key, wanted) in &here {
            if state.edge_handed.get(key) != Some(wanted) {
                return Some(refuse(format!("the first phase 12 stop handed the edge {} at sha256 {}, and this machine would carry {wanted}; no import has said what the edge runs with, so it may run that one already", phase_12_what(key), state.edge_handed.get(key).map(String::as_str).unwrap_or("(none)"))));
            }
        }
        return None;
    }
    for (host, held) in &state.edge_presented {
        for (key, wanted) in &here {
            if held.get(key) != Some(wanted) {
                return Some(refuse(format!("the edge host {host} runs with {} at sha256 {}, and this machine would carry {wanted}", phase_12_what(key), held.get(key).map(String::as_str).unwrap_or("(none)"))));
            }
        }
    }
    None
}

/// Phase 11's command on the edge driver: its one transport play run, with
/// the result the play writes on the driver and the peering it names; for
/// `peering-wg.yml` also the partner's package as carried under the edge
/// driver's `<work>` (`peering-edge.yml`, ipsec-fips, reads no package). None
/// when phase 11 is not one of those plays: the refusal of a transport no
/// play stands up, or a command changed around it.
pub fn phase_11_half(cmd: &str, with: &str, edge: Option<(&Path, &Path)>) -> Option<String> {
    const WG: &str = " peering-wg.yml";
    const IPSEC_PLAY: &str = " peering-edge.yml";
    let play = [WG, IPSEC_PLAY].into_iter().find(|p| cmd.ends_with(p))?;
    if cmd.contains(") && (") {
        return None;
    }
    let sq = |s: &str| format!("'{}'", s.replace('\'', "'\\''"));
    // One JSON -e: Ansible reads it as data, so a path with a space or a
    // template expression is passed as it is.
    let vars = match edge {
        Some((result, partner)) => {
            let mut v = serde_json::json!({
                "peering_transport_result": result.display().to_string(),
                "peering_transport_peering": with,
            });
            if play == WG {
                v["fed_counterparty"] = serde_json::Value::String(partner.display().to_string());
            }
            format!(" -e {}", sq(&v.to_string()))
        }
        None => String::new(),
    };
    Some(format!("{}{vars}{play}", &cmd[..cmd.len() - play.len()]))
}

/// The refusal of a two-driver phase 11 that is not one transport play.
pub fn phase_11_not_built(cmd: &str) -> Check {
    let play = cmd.split_whitespace().last().unwrap_or("");
    let runs = if play.ends_with(".yml") {
        format!("this run's phase 11 is {play} with other steps around it, and its hand-off is not built")
    } else {
        "this machine's plan has no play for the agreement's transport (on the edge driver, the agreement is carried as <work>/agreement.json; the plan reads its transport there)".to_string()
    };
    Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{NOT_BUILT}: phase 11 of a two-driver peering (drivers: two) is built for its one transport play as the plan writes it, peering-wg.yml for wireguard and peering-edge.yml for ipsec-fips; {runs} (docs/design/federation-two-drivers.md). Nothing of phase 11 ran; the phases of this run before it did (the rows above)"),
        fix: Some(ONE_DRIVER.into()),
    }
}

/// Whether `doc` is phase 11's edge result for `with`: the edge side's
/// WireGuard interface holding exactly one peer, the key `partner_key` the
/// partner's package offers, with allowed addresses.
fn phase_11_edge_result(
    doc: &serde_json::Value,
    with: &str,
    partner_key: &str,
    want: &Phase11Expect,
) -> Result<(), String> {
    if doc["schema"] != PHASE_11_SCHEMA {
        return Err(format!(
            "it is not a phase 11 result (schema {}, not {PHASE_11_SCHEMA})",
            doc["schema"]
        ));
    }
    if doc["peering"] != with {
        return Err(format!(
            "it is peering {}'s result, not {with}'s",
            doc["peering"]
        ));
    }
    if doc["side"] != "edge" {
        return Err(format!(
            "it holds the {} side's interface, not the edge's",
            doc["side"]
        ));
    }
    if doc["transport"] != "wireguard" {
        return Err(format!(
            "it is a {} transport's result, and the agreement chose wireguard",
            doc["transport"]
        ));
    }
    let iface = doc["interface"].as_str().unwrap_or_default();
    if iface.is_empty()
        || iface.len() > 15
        || !iface
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "-_.".contains(c))
    {
        return Err(format!(
            "its interface {} is not an interface name",
            doc["interface"]
        ));
    }
    if iface != want.interface {
        return Err(format!(
            "it holds interface {iface}, and the edge group declares {} (peering_wg_interface)",
            want.interface
        ));
    }
    let peers = doc["peers"].as_array().cloned().unwrap_or_default();
    if peers.len() != 1 {
        return Err(format!(
            "{iface} holds {} peers, and a peering's interface holds exactly one, the partner",
            peers.len()
        ));
    }
    let key = peers[0]["public_key"].as_str().unwrap_or_default();
    if key != partner_key {
        return Err(format!("{iface}'s one peer is {key}, and the partner's package offers {partner_key}: the interface does not hold the agreed peer"));
    }
    let allowed = peers[0]["allowed_ips"]
        .as_array()
        .cloned()
        .unwrap_or_default();
    let partner_link = format!("{}/32", want.remote);
    if allowed.len() != 1 || allowed[0].as_str() != Some(partner_link.as_str()) {
        return Err(format!("{iface}'s peer allows {}, and the rendered transport allows the partner's one link address, {partner_link}", peers[0]["allowed_ips"]));
    }
    let addrs = doc["addresses"].as_array().cloned().unwrap_or_default();
    if !addrs.iter().any(|a| {
        a.as_str()
            .is_some_and(|a| a.split('/').next() == Some(want.local.as_str()))
    }) {
        return Err(format!(
            "{iface} holds the addresses {}, and the rendered transport gives our side {}",
            doc["addresses"], want.local
        ));
    }
    // Bound to this hand-off: the edge ran at the controller's commit, with
    // exactly what this hand-off carries now.
    if doc["commit"].as_str() != Some(want.commit.as_str()) {
        return Err(format!("it was made at commit {}, and this controller's checkout is at {}: it is not this hand-off's result", doc["commit"], want.commit));
    }
    if doc["carried"].as_str() != Some(want.carried.as_str()) {
        return Err(format!("it was made from a carried set with digest {}, and what this hand-off carries now has {}: what phase 9 rendered or the partner's package changed since the stop, or it is another hand-off's result", doc["carried"], want.carried));
    }
    stop_holds(doc, &want.stop, 11)?;
    Ok(())
}

/// What an ipsec-fips phase 11 result gave that the import reports: the
/// partner CA's sha256, which the controller has nothing to hold to (the
/// partner gave it for this peering, outside their package), and our leaf
/// certificate (DER), checked against the sha256 the edge read and our
/// peering identity.
struct IpsecResult {
    partner_ca: String,
    leaf_sha256: String,
    leaf: Vec<u8>,
}

/// The one certificate a PEM text holds, as DER: refused when it holds no
/// PEM block, a block that is not a certificate, or more than one block.
fn one_certificate(pem: &[u8]) -> Result<Vec<u8>, String> {
    let blocks = x509_parser::pem::Pem::iter_from_buffer(pem)
        .collect::<Result<Vec<_>, _>>()
        .map_err(|e| format!("it is not PEM ({e})"))?;
    match blocks.as_slice() {
        [b] if b.label == "CERTIFICATE" => Ok(b.contents.clone()),
        [b] => Err(format!("it holds a {} block, not a CERTIFICATE", b.label)),
        [] => Err("it holds no PEM block".into()),
        _ => Err(format!(
            "it holds {} PEM blocks, not one certificate",
            blocks.len()
        )),
    }
}

/// Whether our IPsec CA (`ca`, a PEM file) issued our leaf (DER): the CA is
/// a CA, the leaf's issuer is its subject, and its key signed the leaf. Gives
/// the CA's sha256 (of its DER).
fn issued_by_our_ipsec_ca(leaf: &[u8], ca: &Path) -> Result<String, String> {
    use x509_parser::prelude::*;
    let text = std::fs::read(ca)
        .map_err(|e| format!("--ipsec-ca {} cannot be read ({e})", ca.display()))?;
    let der =
        one_certificate(&text).map_err(|why| format!("--ipsec-ca {}: {why}", ca.display()))?;
    let (_, authority) = X509Certificate::from_der(&der).map_err(|e| {
        format!(
            "--ipsec-ca {}: its certificate does not parse ({e})",
            ca.display()
        )
    })?;
    let (_, cert) = X509Certificate::from_der(leaf)
        .map_err(|e| format!("our leaf certificate does not parse ({e})"))?;
    if !matches!(authority.basic_constraints(), Ok(Some(bc)) if bc.value.ca) {
        return Err(format!(
            "--ipsec-ca {} ({}) is not a CA certificate",
            ca.display(),
            authority.subject()
        ));
    }
    if cert.issuer().as_raw() != authority.subject().as_raw()
        || cert.verify_signature(Some(authority.public_key())).is_err()
    {
        return Err(format!(
            "our leaf (issuer {}) was not issued by our IPsec CA in --ipsec-ca {} ({})",
            cert.issuer(),
            ca.display(),
            authority.subject()
        ));
    }
    Ok(hex_sha256(&der))
}

/// Whether `doc` is phase 11's ipsec-fips edge result for `with`: the link
/// interface the edge group declares holding our link address with its
/// service active, the two peering identities the agreement names (`ids`:
/// ours, the partner's), and our leaf issued to ours: the certificate it
/// carries is the one whose sha256 the edge read, and its subject is ours.
fn phase_11_ipsec_result(
    doc: &serde_json::Value,
    with: &str,
    want: &Phase11Expect,
    ids: &(String, String),
) -> Result<IpsecResult, String> {
    if doc["schema"] != PHASE_11_SCHEMA {
        return Err(format!(
            "it is not a phase 11 result (schema {}, not {PHASE_11_SCHEMA})",
            doc["schema"]
        ));
    }
    if doc["peering"] != with {
        return Err(format!(
            "it is peering {}'s result, not {with}'s",
            doc["peering"]
        ));
    }
    if doc["side"] != "edge" {
        return Err(format!(
            "it holds the {} side's link, not the edge's",
            doc["side"]
        ));
    }
    if doc["transport"] != IPSEC {
        return Err(format!(
            "it is a {} transport's result, and the agreement chose {IPSEC}",
            doc["transport"]
        ));
    }
    let iface = doc["interface"].as_str().unwrap_or_default();
    if iface.is_empty()
        || iface.len() > 15
        || !iface
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "-_.".contains(c))
    {
        return Err(format!(
            "its interface {} is not an interface name",
            doc["interface"]
        ));
    }
    if iface != want.interface {
        return Err(format!(
            "it holds interface {iface}, and the edge group declares {} (peering_edge_link_ifname)",
            want.interface
        ));
    }
    if doc["link_service"]["active"] != true {
        return Err(format!(
            "the link's service {} is not active",
            doc["link_service"]["unit"]
        ));
    }
    let (ours, theirs) = ids;
    if doc["local_id"].as_str() != Some(ours.as_str()) {
        return Err(format!(
            "our peering identity on the edge is {}, and the agreement names {ours}",
            doc["local_id"]
        ));
    }
    if doc["remote_id"].as_str() != Some(theirs.as_str()) {
        return Err(format!(
            "the partner's peering identity on the edge is {}, and the agreement names {theirs}",
            doc["remote_id"]
        ));
    }
    if doc["leaf"]["subject_cn"].as_str() != Some(ours.as_str()) {
        return Err(format!(
            "our leaf on the edge is issued to {}, not to our peering identity {ours}",
            doc["leaf"]["subject_cn"]
        ));
    }
    let hex64 = |v: &serde_json::Value| {
        v.as_str()
            .filter(|h| {
                h.len() == 64
                    && h.chars()
                        .all(|c| c.is_ascii_digit() || ('a'..='f').contains(&c))
            })
            .map(String::from)
    };
    let Some(leaf_sha256) = hex64(&doc["leaf"]["sha256"]) else {
        return Err(format!(
            "our leaf's sha256 {} is not 64 lower-case hex digits",
            doc["leaf"]["sha256"]
        ));
    };
    let Some(pem) = doc["leaf"]["pem"].as_str() else {
        return Err("it carries no certificate for our leaf (leaf.pem): it was written by a peering-edge.yml older than this goatbuilder".into());
    };
    let leaf = one_certificate(pem.as_bytes())
        .map_err(|why| format!("our leaf certificate (leaf.pem): {why}"))?;
    if hex_sha256(&leaf) != leaf_sha256 {
        return Err(format!("the leaf certificate it carries has sha256 {}, and the edge read {leaf_sha256} from our leaf", hex_sha256(&leaf)));
    }
    {
        use x509_parser::prelude::*;
        let (_, cert) = X509Certificate::from_der(&leaf)
            .map_err(|e| format!("our leaf certificate does not parse ({e})"))?;
        let cns: Vec<&str> = cert
            .subject()
            .iter_common_name()
            .filter_map(|a| a.as_str().ok())
            .collect();
        if cns != [ours.as_str()] {
            return Err(format!("the leaf certificate it carries is issued to {}, not to our peering identity {ours}", cert.subject()));
        }
    }
    let Some(partner_ca) = hex64(&doc["partner_ca"]["sha256"]) else {
        return Err(format!(
            "the partner CA's sha256 {} is not 64 lower-case hex digits",
            doc["partner_ca"]["sha256"]
        ));
    };
    let addrs = doc["addresses"].as_array().cloned().unwrap_or_default();
    if !addrs.iter().any(|a| {
        a.as_str()
            .is_some_and(|a| a.split('/').next() == Some(want.local.as_str()))
    }) {
        return Err(format!(
            "{iface} holds the addresses {}, and the agreement gives our side {}",
            doc["addresses"], want.local
        ));
    }
    if doc["commit"].as_str() != Some(want.commit.as_str()) {
        return Err(format!("it was made at commit {}, and this controller's checkout is at {}: it is not this hand-off's result", doc["commit"], want.commit));
    }
    if doc["carried"].as_str() != Some(want.carried.as_str()) {
        return Err(format!("it was made from a carried set with digest {}, and what this hand-off carries now has {}: the agreement changed since the stop, or it is another hand-off's result", doc["carried"], want.carried));
    }
    stop_holds(doc, &want.stop, 11)?;
    Ok(IpsecResult {
        partner_ca,
        leaf_sha256,
        leaf,
    })
}

/// The WireGuard key the partner's package offers (`transport_offer.public_key`).
fn partner_transport_key(partner: &Path) -> Result<String, String> {
    let text = std::fs::read(partner).map_err(|e| {
        format!(
            "the partner's package {} cannot be read ({e})",
            partner.display()
        )
    })?;
    let doc: serde_json::Value = serde_json::from_slice(&text).map_err(|e| {
        format!(
            "the partner's package {} is not JSON ({e})",
            partner.display()
        )
    })?;
    doc["transport_offer"]["public_key"]
        .as_str()
        .map(String::from)
        .ok_or_else(|| {
            format!(
                "the partner's package {} offers no WireGuard key",
                partner.display()
            )
        })
}

/// Phase 2's edge result: the federation interface the edge driver's half
/// made on the edge and its public key, and the certificate request for each
/// of the edge's two leaf keys, which it made there (`peering-prepare.yml`
/// with `peering_prepare_half=edge` and `peering_prepare_edge_keys`). No
/// private key leaves the edge.
pub const PHASE_2_SCHEMA: &str = "goatbuilder.phase2-edge/v2";

/// The edge leaves whose keys the edge makes, and whose requests phase 8 signs.
pub const EDGE_LEAVES: [&str; 2] = ["peering-outward", "peering-inward"];

/// The common names of the edge's two leaves, as phase 8 derives them from the
/// agreement (mint-peering-leaves.sh): outward `fed.<us>.<them>.01`, inward
/// `fed.<them>.<us>.01`.
pub fn edge_leaf_cns(us: &str, them: &str) -> (String, String) {
    (format!("fed.{us}.{them}.01"), format!("fed.{them}.{us}.01"))
}

/// Why phase 2's command has no halves.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum NoHalves {
    /// A forwarder's steps are spliced around the play: they reach the
    /// forwarder host, whose hand-off is not designed.
    Spliced,
    /// The command is not the one `peering-prepare.yml` run its halves are
    /// made from.
    NotThePlay,
}

/// Phase 2's command for one half: its one `peering-prepare.yml` run with
/// `peering_prepare_half` named, and for the edge half the peering and the
/// result file the play writes on the driver with the edge's two leaf common
/// names; or why it has no halves.
pub fn phase_2_half(
    cmd: &str,
    with: &str,
    half: &str,
    result: Option<(&Path, &str, &str)>,
) -> Result<String, NoHalves> {
    const PLAY: &str = " peering-prepare.yml";
    if cmd.contains(") && (") {
        return Err(NoHalves::Spliced);
    }
    if !cmd.ends_with(PLAY) {
        return Err(NoHalves::NotThePlay);
    }
    let sq = |s: &str| format!("'{}'", s.replace('\'', "'\\''"));
    let mut vars = format!(" -e peering_prepare_half={half}");
    if let Some((r, outward, inward)) = result {
        vars.push_str(&format!(
            " -e peering_prepare_peering={} -e peering_prepare_result={} -e peering_prepare_edge_keys=true -e peering_prepare_outward_cn={} -e peering_prepare_inward_cn={}",
            sq(with),
            sq(&r.display().to_string()),
            sq(outward),
            sq(inward)
        ));
    }
    Ok(format!("{}{vars}{PLAY}", &cmd[..cmd.len() - PLAY.len()]))
}

/// The refusal of a two-driver phase 2 that has no halves, naming why.
pub fn phase_2_no_halves(why: NoHalves, cmd: &str) -> Check {
    let detail = match why {
        NoHalves::Spliced => format!("{NOT_BUILT}: phase 2 of this peering also runs its forwarder's steps (forwarder: on its peerings: entry), which reach the forwarder host, and a two-driver phase 2 with a forwarder is not built (docs/design/federation-two-drivers.md). Nothing of phase 2 ran"),
        NoHalves::NotThePlay => format!(
            "{NOT_BUILT}: phase 2's command is not the shape its two halves are made from, one `peering-prepare.yml` run (it ends `{}`), so it cannot be split between the edge driver and the controller (docs/design/federation-two-drivers.md). Nothing of phase 2 ran",
            cmd.split_whitespace().last().unwrap_or("")
        ),
    };
    Check {
        name: "handoff".into(),
        ok: false,
        detail,
        fix: Some(ONE_DRIVER.into()),
    }
}

/// Whether `doc` is phase 2's edge result for `with`.
fn phase_2_edge_result(doc: &serde_json::Value, with: &str) -> Result<(), String> {
    if doc["schema"] == "goatbuilder.phase2-edge/v1" {
        return Err("it was made before the edge made its own leaf keys (goatbuilder.phase2-edge/v1, with no certificate requests); run phase 2's edge half again with this goatbuilder".into());
    }
    if doc["schema"] != PHASE_2_SCHEMA {
        return Err(format!(
            "it is not a phase 2 result (schema {}, not {PHASE_2_SCHEMA})",
            doc["schema"]
        ));
    }
    if doc["peering"] != with {
        return Err(format!(
            "it is peering {}'s result, not {with}'s",
            doc["peering"]
        ));
    }
    if doc["side"] != "edge" {
        return Err(format!(
            "it holds the {} side's half, not the edge's",
            doc["side"]
        ));
    }
    // Exactly the fields the edge half writes: anything beside them could carry what
    // must not leave the edge, so a result with one is refused.
    const FIELDS: [&str; 6] = [
        "schema",
        "peering",
        "side",
        "interface",
        "public_key",
        "requests",
    ];
    if let Some(extra) = doc
        .as_object()
        .and_then(|o| o.keys().find(|k| !FIELDS.contains(&k.as_str())))
    {
        return Err(format!(
            "it holds the field {extra}, which a phase 2 edge result never carries"
        ));
    }
    match (&doc["interface"], &doc["public_key"]) {
        (serde_json::Value::Null, serde_json::Value::Null) => Ok::<(), String>(()),
        (serde_json::Value::String(i), serde_json::Value::String(k)) => {
            let name_ok = !i.is_empty()
                && i.len() <= 15
                && i.chars()
                    .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.'))
                && !i.starts_with('.');
            if !name_ok {
                return Err(format!("its interface '{i}' is not an interface name"));
            }
            let key_ok = k.len() == 44
                && k.ends_with('=')
                && k[..43]
                    .chars()
                    .all(|c| c.is_ascii_alphanumeric() || c == '+' || c == '/');
            if !key_ok {
                return Err(format!(
                    "its public key '{k}' is not a WireGuard public key (44 base64 characters)"
                ));
            }
            Ok(())
        }
        _ => {
            return Err(
                "it names an interface with no public key, or a public key with no interface"
                    .into(),
            )
        }
    }?;
    // Only the two requests: never a key, and nothing else.
    if doc.to_string().contains("PRIVATE KEY") {
        return Err(
            "it holds a PRIVATE KEY block; only the edge's certificate requests leave the edge"
                .into(),
        );
    }
    let Some(requests) = doc["requests"].as_object() else {
        return Err("it carries no certificate requests for the edge's leaf keys".into());
    };
    let mut names: Vec<&str> = requests.keys().map(String::as_str).collect();
    names.sort_unstable();
    let mut want = EDGE_LEAVES.to_vec();
    want.sort_unstable();
    if names != want {
        return Err(format!(
            "its requests are for {names:?}; phase 8 signs exactly {want:?}"
        ));
    }
    for (leaf, body) in requests {
        if !one_request_block(body.as_str().unwrap_or_default()) {
            return Err(format!(
                "its request for {leaf} is not exactly one CERTIFICATE REQUEST block"
            ));
        }
    }
    Ok(())
}

/// The edge's two requests from phase 2's imported result, written beside it
/// (`<work>/handoff/2/<leaf>.csr`), and phase 8's flags that sign them: one
/// `--request <leaf>=<file>` each, and `--key-record <record>`. The result is
/// hashed again against the sha256 its import journaled before it is read; a
/// missing or changed import is the stop.
pub fn phase_8_requests(
    work: &Path,
    state: &super::state::State,
    record: &Path,
) -> Result<String, Check> {
    let stop = |why: String| {
        Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{UNIMPORTABLE}: phase 8 of a two-driver peering signs the edge's certificate requests from phase 2's imported result, and {why}; phase 8 did not run"),
        fix: Some("run the edge driver's phase 2 again, import its result (goatbuilder federate import <peering> 2 <file> --sha256 <code>), run --from 2, then phase 8".into()),
    }
    };
    let Some((file, bound)) = imported(state, 2) else {
        return Err(stop("no phase 2 edge result is imported here".into()));
    };
    let doc = check_imported(work, 2, &file, &bound).map_err(|c| stop(c.detail))?;
    let mut flags = String::new();
    for leaf in EDGE_LEAVES {
        let Some(pem) = doc["requests"][leaf].as_str() else {
            return Err(stop(format!(
                "the imported result has no request for {leaf}"
            )));
        };
        let path = work.join(format!("handoff/2/{leaf}.csr"));
        std::fs::write(&path, pem)
            .map_err(|e| stop(format!("{} cannot be written ({e})", path.display())))?;
        flags.push_str(&format!(
            " --request {}",
            shell_quote(&format!("{leaf}={}", path.display()))
        ));
    }
    flags.push_str(&key_record_flag(record));
    Ok(flags)
}

/// Exactly one PEM CERTIFICATE REQUEST block and nothing else: base64 lines
/// between the two armour lines, a final newline allowed.
fn one_request_block(text: &str) -> bool {
    let body = text.strip_suffix('\n').unwrap_or(text);
    let mut lines = body.split('\n');
    if lines.next() != Some("-----BEGIN CERTIFICATE REQUEST-----") {
        return false;
    }
    let rest: Vec<&str> = lines.collect();
    match rest.split_last() {
        Some((&"-----END CERTIFICATE REQUEST-----", inner)) if !inner.is_empty() => {
            inner.iter().all(|l| {
                !l.is_empty()
                    && l.len() <= 76
                    && l.bytes()
                        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'+' | b'/' | b'='))
            })
        }
        _ => false,
    }
}

/// `s` as one shell word.
fn shell_quote(s: &str) -> String {
    format!("'{}'", s.replace('\'', "'\\''"))
}

/// Phase 8's `--key-record` flag for `record`, quoted as one word.
pub fn key_record_flag(record: &Path) -> String {
    format!(
        " --key-record {}",
        shell_quote(&record.display().to_string())
    )
}

/// The refusal of a two-driver phase 8 whose edge key record is missing or in
/// the wrong place.
pub const KEY_RECORD: &str = "GB-340";

/// `p` with every link in it followed: the deepest part that exists,
/// canonicalized, with the rest after it.
fn resolved(p: &Path) -> PathBuf {
    let mut rest = Vec::new();
    let mut at = p;
    loop {
        if let Ok(real) = at.canonicalize() {
            return rest
                .iter()
                .rev()
                .fold(real, |acc: PathBuf, part| acc.join(part));
        }
        match (at.parent(), at.file_name()) {
            (Some(parent), Some(name)) => {
                rest.push(name.to_os_string());
                at = parent;
            }
            _ => return p.to_path_buf(),
        }
    }
}

/// Where a two-driver phase 8 keeps the record of the edge keys it signed for
/// this peering: the peering's `edge_key_record:` when it declares one, else
/// `default` (beside our CA's state). A declared one must be absolute (`~`
/// allowed) and must not resolve inside `<work>`, links followed: phase 8's
/// output folder is `<work>/pki`, and the record has to outlive both.
pub fn key_record(declared: Option<&str>, default: PathBuf, work: &Path) -> Result<PathBuf, Check> {
    let refuse = |why: String| {
        Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{KEY_RECORD}: {why}; phase 8 did not run"),
        fix: Some("set edge_key_record: on this peering's entry to an absolute path outside the working folder, or remove it to keep the record beside our CA's state".into()),
    }
    };
    let Some(declared) = declared else {
        return Ok(default);
    };
    let path = PathBuf::from(crate::settings::expand(declared));
    if !path.is_absolute() {
        return Err(refuse(format!("the peering's edge_key_record: {declared} is not an absolute path, so where the record lives would depend on where goatbuilder runs")));
    }
    if path
        .components()
        .any(|c| matches!(c, std::path::Component::ParentDir))
    {
        return Err(refuse(format!(
            "the peering's edge_key_record: {declared} holds a '..' step; name the folder directly"
        )));
    }
    let real = resolved(&path);
    let real_work = resolved(work);
    if real.starts_with(&real_work) {
        return Err(refuse(format!(
            "the peering's edge_key_record: {declared} resolves to {}, inside the working folder {} (phase 8's output folder is {}/pki), which a clean-up removes with the record of every edge key signed before",
            real.display(),
            work.display(),
            work.display()
        )));
    }
    Ok(path)
}

/// The marker phase 8 leaves beside our CA's state once it has signed edge
/// keys for a peering, naming the record: `<peering>-edge-leaf-keys.expected`
/// beside the default record, wherever `edge_key_record:` puts the record.
/// It outlives `<work>` and its journal, so a fresh working folder is not
/// taken for a first signing.
pub fn key_record_marker(default: &Path) -> PathBuf {
    default.with_extension("expected")
}

const MARKER_SCHEMA: &str = "goatbuilder.edge-key-record-expected/v1";

/// What a marker says: the record phase 8 signed into, and that record's length
/// and sha256 when phase 8 last finished. The helper only appends to a record, so
/// the record must still begin with exactly those bytes.
#[derive(Debug, Clone, PartialEq)]
pub struct Marked {
    pub record: String,
    pub len: Option<u64>,
    pub sha256: Option<String>,
}

/// The record the marker names, or None when there is no marker. A marker
/// that cannot be read is the refusal: it says a record should exist.
pub fn marked_record(marker: &Path) -> Result<Option<Marked>, Check> {
    let text = match std::fs::read_to_string(marker) {
        Ok(t) => t,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(marker_unreadable(marker, &e.to_string())),
    };
    let doc: serde_json::Value =
        serde_json::from_str(&text).map_err(|e| marker_unreadable(marker, &e.to_string()))?;
    match (doc["schema"].as_str(), doc["record"].as_str()) {
        (Some(MARKER_SCHEMA), Some(r)) if !r.is_empty() => Ok(Some(Marked {
            record: r.to_string(),
            len: doc["len"].as_u64(),
            sha256: doc["sha256"].as_str().map(str::to_string),
        })),
        _ => Err(marker_unreadable(
            marker,
            &format!("it is not a {MARKER_SCHEMA} document naming a record"),
        )),
    }
}

fn marker_unreadable(marker: &Path, why: &str) -> Check {
    Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{KEY_RECORD}: phase 8 has signed the edge's keys for this peering before (its marker {} is there), and the marker cannot be read: {why}; phase 8 did not run", marker.display()),
        fix: Some(format!("restore {} from a backup of the state folder, then run phase 8 again", marker.display())),
    }
}

/// Write the marker for `record`: a temporary file beside it, then a rename.
/// The error says what failed; the caller refuses with it (GB-340).
pub fn record_digest(record: &Path) -> Result<(u64, String), String> {
    let bytes = std::fs::read(record)
        .map_err(|e| format!("the record {} cannot be read ({e})", record.display()))?;
    Ok((bytes.len() as u64, hex_sha256(&bytes)))
}

/// Write the marker for `record`, with the record's length and sha256 now.
pub fn mark_record(marker: &Path, peering: &str, record: &Path) -> Result<(), String> {
    let dir = marker.parent().unwrap_or(Path::new("."));
    std::fs::create_dir_all(dir).map_err(|e| format!("{} cannot be made ({e})", dir.display()))?;
    let (len, sum) = record_digest(record)?;
    let doc = serde_json::json!({"schema": MARKER_SCHEMA, "peering": peering, "record": record.display().to_string(),
        "len": len, "sha256": sum, "at": super::state::now()});
    let tmp = dir.join(format!(
        ".{}.{}.tmp",
        marker
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("marker"),
        std::process::id()
    ));
    std::fs::write(&tmp, format!("{doc:#}\n"))
        .map_err(|e| format!("{} cannot be written ({e})", tmp.display()))?;
    std::fs::rename(&tmp, marker).map_err(|e| {
        format!(
            "{} cannot be renamed to {} ({e})",
            tmp.display(),
            marker.display()
        )
    })
}

/// A missing, emptied or replaced key record is refused once phase 8 has signed:
/// `journaled` is the record the journal names (empty before the first signing),
/// `marked` what the marker beside our CA's state says, and `record` the one this
/// run would use. The record must begin with exactly the bytes the marker hashed
/// (the helper only appends), wherever it now lives, so a record emptied, edited or
/// swapped for another is never taken for the one that lists the keys signed before.
pub fn key_record_expected(
    journaled: Option<&Marked>,
    marked: Option<&Marked>,
    record: &Path,
) -> Result<(), Check> {
    // A record that is a link could be pointed anywhere between runs: refused, first signing included.
    if std::fs::symlink_metadata(record)
        .map(|m| m.file_type().is_symlink())
        .unwrap_or(false)
    {
        return Err(Check {
            name: "handoff".into(),
            ok: false,
            detail: format!("{KEY_RECORD}: the edge key record {} is a symbolic link; phase 8 keeps the record as a plain file, so phase 8 did not run", record.display()),
            fix: Some(format!("replace {} with the file it points to, then run phase 8 again", record.display())),
        });
    }
    let expected: Vec<&str> = [journaled, marked]
        .into_iter()
        .flatten()
        .map(|m| m.record.as_str())
        .collect();
    if expected.is_empty() {
        return Ok(());
    }
    let refuse = |why: String, fix: String| {
        Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{KEY_RECORD}: phase 8 has signed the edge's keys for this peering before, and {why}; a record that does not list every key signed before would let a reused key be signed, so phase 8 did not run"),
        fix: Some(fix),
    }
    };
    let put_back = format!("put the record back at {} from a backup of the state folder (it holds only public-key fingerprints), then run phase 8 again", record.display());
    let bytes = match std::fs::read(record) {
        Ok(b) => b,
        Err(_) => {
            let elsewhere: Vec<&str> = expected
                .iter()
                .copied()
                .filter(|e| Path::new(e) != record)
                .collect();
            let moved = if elsewhere.is_empty() {
                String::new()
            } else {
                format!(" (phase 8 signed into {}; a moved edge_key_record: needs the file moved with it)", elsewhere.join(" and "))
            };
            return Err(refuse(
                format!("its key record {} is missing{moved}", record.display()),
                put_back,
            ));
        }
    };
    if bytes.iter().all(u8::is_ascii_whitespace) {
        return Err(refuse(
            format!("its key record {} is empty", record.display()),
            put_back,
        ));
    }
    for m in [journaled, marked].into_iter().flatten() {
        match (m.len, m.sha256.as_deref()) {
            (Some(len), Some(sum)) => {
                let len = usize::try_from(len).unwrap_or(usize::MAX);
                if bytes.len() < len || hex_sha256(&bytes[..len]) != sum {
                    return Err(refuse(format!("its key record {} is not the one phase 8 last wrote (it was emptied, edited or replaced since)", record.display()), put_back));
                }
            }
            _ => return Err(refuse(format!("the journal or the marker names {} without the length and digest phase 8 writes", m.record), put_back)),
        }
    }
    Ok(())
}

/// The result a phase-`n` hand-off names, under the writer's `<work>`:
/// phase 3's is the edge half (`goatbuilder.phase3-edge-half/v1`), every
/// other phase's the edge's `edge.json`.
pub fn result_of(n: u32) -> String {
    if n == 3 {
        "handoff/3/edge-half.json".into()
    } else {
        format!("handoff/{n}/edge.json")
    }
}

/// The fewest hex digits of the sha256 a confirm code must give: the edge
/// driver prints 32.
const CODE_DIGITS: usize = 32;

fn hex_sha256(b: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    Sha256::digest(b)
        .iter()
        .map(|x| format!("{x:02x}"))
        .collect()
}

fn unimportable(why: String) -> anyhow::Error {
    goat_errors::coded(
        UNIMPORTABLE,
        format!("{why}; nothing was placed or recorded"),
    )
    .into()
}

/// A confirm code as typed: its hex digits, lowercased, spaces and dashes
/// between groups dropped. None when it holds anything else.
fn code_digits(code: &str) -> Option<String> {
    let d: String = code
        .chars()
        .filter(|c| !c.is_whitespace() && *c != '-')
        .collect::<String>()
        .to_lowercase();
    (!d.is_empty() && d.chars().all(|c| c.is_ascii_hexdigit())).then_some(d)
}

/// Whether `doc` is phase 1's edge result for `with`: preflight's result
/// (`goat-federation-preflight/v1`) for the edge side's checks.
fn phase_1_edge_result(doc: &serde_json::Value, with: &str) -> Result<(), String> {
    if doc["schema"] != "goat-federation-preflight/v1" {
        return Err(format!(
            "it is not a phase 1 result (schema {}, not goat-federation-preflight/v1)",
            doc["schema"]
        ));
    }
    if doc["peering"] != with {
        return Err(format!(
            "it is peering {}'s result, not {with}'s",
            doc["peering"]
        ));
    }
    if doc["side"] != "edge" {
        return Err(format!(
            "it holds the {} side's checks, not the edge's",
            doc["side"]
        ));
    }
    if doc["ready"].as_bool().is_none() || !doc["results"].is_array() {
        return Err("it has no ready flag or no results".into());
    }
    Ok(())
}

/// `goatbuilder federate import <with> <phase> <result> --sha256 <code>`: the
/// controller takes in an edge result. The code is the one the edge driver
/// printed: at least the first 32 hex digits of the file's sha256. The file
/// must be this phase's edge result for this peering, and this peering's
/// journal must be waiting on phase `phase` for the edge. Then the file is
/// placed at `<work>/handoff/<phase>/edge.json` and its whole sha256 is
/// journaled as an `operator-step` confirmation on the phase, which the
/// phase's core half reads (`--from <phase>`). Anything else is GB-277, and
/// nothing is placed or recorded.
pub fn import(a: &ImportArgs, work: &Path, repo: &Path) -> anyhow::Result<crate::Report> {
    if !import_built(a.phase) {
        return Err(import_not_built(a));
    }
    if a.phase == 3 {
        return import_edge_half(a, work, repo);
    }
    let bytes = std::fs::read(&a.result).map_err(|e| {
        unimportable(format!(
            "import: {} cannot be read ({e})",
            a.result.display()
        ))
    })?;
    let sha = hex_sha256(&bytes);
    let code = code_digits(&a.sha256).ok_or_else(|| {
        unimportable(format!(
            "import: the confirm code '{}' is not hex digits",
            a.sha256
        ))
    })?;
    if code.len() < CODE_DIGITS {
        return Err(unimportable(format!("import: the confirm code gives {} hex digits; the edge driver prints {CODE_DIGITS}, and fewer do not bind the file", code.len())));
    }
    if !sha.starts_with(&code) {
        return Err(unimportable(format!("import: {} is not the file the edge driver confirmed: its sha256 begins {}, and the code given is {}", a.result.display(), &sha[..CODE_DIGITS], &code[..CODE_DIGITS.min(code.len())])));
    }
    let doc: serde_json::Value = serde_json::from_slice(&bytes)
        .map_err(|e| unimportable(format!("import: {} is not JSON ({e})", a.result.display())))?;
    let holds = match a.phase {
        2 => phase_2_edge_result(&doc, &a.with),
        // Phase 11's checks read the journal the stop bound, so they run in
        // place(), under the peering's lock, on the journal it reads there.
        11 => Ok(()),
        12 => phase_12_edge_result(&doc, &a.with, work).map(|_| ()),
        13 => phase_13_edge_result(&doc, &a.with).map(|_| ()),
        14 => phase_14_edge_result(&bytes, work, repo),
        _ => phase_1_edge_result(&doc, &a.with),
    };
    holds.map_err(|why| {
        unimportable(format!(
            "import: {} is not phase {}'s edge result for {}: {why}",
            a.result.display(),
            a.phase,
            a.with
        ))
    })?;
    place(a, work, repo, &bytes, &sha, Vec::new())
}

/// Phase 3's import: the core half's file checks on the edge half, each
/// failure GB-114 (measure.rs `read_edge_half`: the confirm code, the schema
/// and peering, measured no more than 24 hours ago and no more than 5
/// minutes ahead), and its edge host against the one this checkout's
/// inventory names, checked only when the inventory names exactly one; then
/// the journal check and the placing, as every import.
fn import_edge_half(a: &ImportArgs, work: &Path, repo: &Path) -> anyhow::Result<crate::Report> {
    let half = super::measure::read_edge_half(&a.result, &a.with, &a.sha256)?;
    let group = a
        .edge_group
        .clone()
        .unwrap_or_else(|| format!("{}_edge", a.with));
    let host = match super::measure::peering_inventory(repo, &group)
        .and_then(|inv| super::measure::target_in(&inv, &group, None, "--edge-group"))
    {
        Ok(t) if t.name != half.edge_host => {
            return Err(goat_errors::coded(
                "GB-114",
                format!(
                    "the edge half {} cannot be used for peering {} (GB-114): it was measured on {}, and this checkout's inventory names {} as the edge of {group}; nothing was placed or recorded",
                    a.result.display(),
                    a.with,
                    half.edge_host,
                    t.name
                ),
            )
            .into());
        }
        Ok(t) => format!("measured on {}, the edge of {group} in this checkout's inventory", t.name),
        Err(e) => format!(
            "measured on {}; not checked against the inventory, which does not name one edge host of {group} here ({e:#})",
            half.edge_host
        ),
    };
    let bytes = std::fs::read(&a.result).map_err(|e| {
        unimportable(format!(
            "import: {} cannot be read ({e})",
            a.result.display()
        ))
    })?;
    let sha = hex_sha256(&bytes);
    anyhow::ensure!(
        sha == half.sha256,
        goat_errors::coded(
            "GB-277",
            format!("import: {} changed while it was read", a.result.display())
        )
    );
    let mut checked = vec![Check {
        name: "edge-half".into(),
        ok: true,
        detail: format!(
            "phase 3's edge half for {}: measured at {} for interface {}, {host}",
            a.with,
            half.measured_at,
            half.interface.as_deref().unwrap_or("(none)")
        ),
        fix: None,
    }];
    checked.push(Check {
        name: "edge-half".into(),
        ok: true,
        detail: handed_key_agrees(work, a, &half)?,
        fix: None,
    });
    place(a, work, repo, &bytes, &sha, checked)
}

/// Phase 3's edge half against phase 2's edge result, when phase 2 ran with
/// two drivers: the interface phase 3 measured on and its public key must be
/// the ones phase 2 handed over. Either differing means the interface changed
/// between the phases (phase 2 run again on the edge and not imported, or
/// another interface), and the package would offer a key the agreement's
/// tunnel does not hold: GB-114, nothing placed. The row it returns says
/// what was compared, or, when there is nothing to compare, that the binding
/// was NOT checked and why (it reads "not checked", so `-o json` marks it
/// skipped): no phase 2 result imported here, one that names no interface,
/// or a key phase 3 could not measure. Never silent.
fn handed_key_agrees(
    work: &Path,
    a: &ImportArgs,
    half: &super::measure::ImportedEdgeHalf,
) -> anyhow::Result<String> {
    let unchecked = |why: String| {
        format!("not checked: the key binding between phase 2 and phase 3 was NOT checked: {why}")
    };
    let Some(state) = super::state::State::read(work)? else {
        return Ok(unchecked(format!("{} has no run journal", work.display())));
    };
    let Some((file, bound)) = imported(&state, 2) else {
        return Ok(unchecked(
            "no phase 2 edge result was imported here, so there is no key it handed over".into(),
        ));
    };
    let refuse = |why: String| -> anyhow::Error {
        goat_errors::coded(
            "GB-114",
            format!(
                "the edge half {} cannot be used for peering {} (GB-114): {why}; nothing was placed or recorded. Run the edge driver's phase 2 again, import its result, then measure phase 3's edge half again",
                a.result.display(),
                a.with
            ),
        )
        .into()
    };
    let doc = check_imported(work, 2, &file, &bound).map_err(|c| refuse(c.detail))?;
    let (Some(iface), Some(handed)) = (doc["interface"].as_str(), doc["public_key"].as_str())
    else {
        return Ok(unchecked(format!("phase 2's edge result names no interface (imported at {bound}), so it handed over no key")));
    };
    if half.interface.as_deref() != Some(iface) {
        return Err(refuse(format!(
            "phase 3 measured interface {}, and phase 2's edge result, imported at {bound}, handed over {iface}",
            half.interface.as_deref().unwrap_or("(none)")
        )));
    }
    let measured = match half.half.public_key.as_ref().map(|k| k.outcome.as_ref()) {
        Some(Ok(k)) => k,
        Some(Err(e)) => return Ok(unchecked(format!("phase 3's edge half could not measure the public key on {iface} ({e}); the package refuses a key it does not have"))),
        None => return Ok(unchecked(format!("phase 3's edge half could not measure the public key on {iface}: it measured no interface"))),
    };
    if measured != handed {
        return Err(refuse(format!(
            "phase 3 measured the public key {measured} on {iface}, and phase 2's edge result, imported at {bound}, handed over {handed}: the interface's key changed between phase 2 and phase 3"
        )));
    }
    Ok(format!(
        "phase 3's edge half measured on {iface} the public key phase 2's edge result handed over (imported at {bound})"
    ))
}

/// The import's last part, for every phase: this peering's journal must be
/// waiting on the edge driver at the phase; then the file is placed under
/// `<work>` ([`result_of`]) and its whole sha256 journaled as an
/// `operator-step` on the phase.
fn place(
    a: &ImportArgs,
    work: &Path,
    repo: &Path,
    bytes: &[u8],
    sha: &str,
    checked: Vec<Check>,
) -> anyhow::Result<crate::Report> {
    let _lock = super::lock::PeeringLock::take(work, &a.with)?;
    let Some(mut state) = super::state::State::read(work)? else {
        return Err(unimportable(format!("import: no run of {} is waiting on the edge driver here ({} has no run journal): run goatbuilder federate {} --from {} first", a.with, work.display(), a.with, a.phase)));
    };
    if state.peering != a.with {
        return Err(unimportable(format!(
            "import: {} holds peering {}'s journal, not {}'s",
            work.display(),
            state.peering,
            a.with
        )));
    }
    let waiting = state.phases.get(&a.phase).is_some_and(|p| {
        p.outcome == super::state::Outcome::Stopped && p.detail.starts_with(WAITING)
    });
    if !waiting {
        return Err(unimportable(format!("import: peering {} is not waiting on the edge driver at phase {}: run goatbuilder federate {} --from {} to reach its hand-off first", a.with, a.phase, a.with, a.phase)));
    }
    if a.ipsec_ca.is_some() && a.phase != 11 {
        return Err(unimportable(format!("import: --ipsec-ca is for phase 11 over ipsec-fips, and this is phase {}'s result: run the import without it", a.phase)));
    }
    // Under the peering's lock, before anything is placed: phase 11 under a
    // deploy holds that plan to phase 10's baseline (GB-188 refuses).
    let mut checked = checked;
    if a.phase == 11 {
        let doc: serde_json::Value = serde_json::from_slice(bytes).map_err(|e| {
            unimportable(format!("import: {} is not JSON ({e})", a.result.display()))
        })?;
        let edge_group = a
            .edge_group
            .clone()
            .unwrap_or_else(|| format!("{}_edge", a.with));
        let ipsec = phase_11_expect(&state, work, repo, &edge_group)
            .and_then(|want| match &want.ipsec {
                Some(ids) => phase_11_ipsec_result(&doc, &a.with, &want, ids).map(Some),
                None => partner_transport_key(&counterparty(work))
                    .and_then(|k| phase_11_edge_result(&doc, &a.with, &k, &want))
                    .map(|()| None),
            })
            .map_err(|why| {
                unimportable(format!(
                    "import: {} is not phase 11's edge result for {}: {why}",
                    a.result.display(),
                    a.with
                ))
            })?;
        if ipsec.is_none() && a.ipsec_ca.is_some() {
            return Err(unimportable(format!("import: --ipsec-ca is for phase 11 over ipsec-fips, and peering {}'s agreement chose wireguard: run the import without it", a.with)));
        }
        if let Some(r) = ipsec {
            checked.push(Check { name: "our-leaf".into(), ok: true, detail: format!("the leaf certificate the result carries is the one the edge holds (sha256 {}), issued to our peering identity", r.leaf_sha256), fix: None });
            match &a.ipsec_ca {
                Some(ca) => {
                    let ca_sha = issued_by_our_ipsec_ca(&r.leaf, ca)
                        .map_err(|why| unimportable(format!("import: {} is not phase 11's edge result for {}: {why}", a.result.display(), a.with)))?;
                    checked.push(Check { name: "our-ipsec-ca".into(), ok: true, detail: format!("our leaf was issued by our IPsec CA in {} (sha256 {ca_sha})", ca.display()), fix: None });
                }
                None => checked.push(Check { name: "our-ipsec-ca".into(), ok: true, detail: "not checked: our leaf's chain to our IPsec CA: pass --ipsec-ca <file> with our per-peering IPsec CA certificate to check it".into(), fix: None }),
            }
            let fp = r.partner_ca;
            // Nothing here holds the partner's per-peering IPsec CA (it comes from the
            // partner outside their package), so the row says it was not checked,
            // which `-o json` reads as skipped, never as passed.
            checked.push(Check { name: "partner-ca".into(), ok: true, detail: format!("not checked: the partner CA this edge trusts for the peering was NOT compared with anything here: its sha256 is {fp}; read it against the fingerprint the partner gave for it, which is not in their package"), fix: None });
        }
        if let Some(row) = phase_11_plan_holds(&state, work, repo, &a.with)? {
            checked.push(row);
        }
    }
    // Phase 12's result is held to the commit, carried set and value its
    // stop journaled, under the same lock; what each edge host runs with is
    // journaled with the import (State::edge_presented), the first time.
    if a.phase == 12 {
        let doc: serde_json::Value = serde_json::from_slice(bytes).map_err(|e| {
            unimportable(format!("import: {} is not JSON ({e})", a.result.display()))
        })?;
        let edge_group = a
            .edge_group
            .clone()
            .unwrap_or_else(|| format!("{}_edge", a.with));
        let held = phase_12_bound(&doc, &state, work, repo, &edge_group)
            .and_then(|_| phase_12_edge_result(&doc, &a.with, work))
            .map_err(|why| {
                unimportable(format!(
                    "import: {} is not phase 12's edge result for {}: {why}",
                    a.result.display(),
                    a.with
                ))
            })?;
        for (host, h) in held {
            match state.edge_presented.get(&host) {
                Some(was) if *was != h => {
                    return Err(unimportable(format!("import: {} is not phase 12's edge result for {}: the edge host {host} runs with other certificates than the journal holds for it from an earlier import; a running edge is not handed new trust by a re-run", a.result.display(), a.with)));
                }
                Some(_) => {}
                None => {
                    state.edge_presented.insert(host, h);
                }
            }
        }
    }
    // Phase 13's result is held to the commit and carried set its stop
    // journaled, under the same lock.
    if a.phase == 13 {
        let doc: serde_json::Value = serde_json::from_slice(bytes).map_err(|e| {
            unimportable(format!("import: {} is not JSON ({e})", a.result.display()))
        })?;
        let edge_group = a
            .edge_group
            .clone()
            .unwrap_or_else(|| format!("{}_edge", a.with));
        phase_13_bound(&doc, &state, work, repo, &edge_group)
            .and_then(|_| phase_13_agrees(&doc, &state, work))
            .map_err(|why| {
                unimportable(format!(
                    "import: {} is not phase 13's edge result for {}: {why}",
                    a.result.display(),
                    a.with
                ))
            })?;
    }
    let rel = result_of(a.phase);
    let dest = work.join(&rel);
    let dir = dest.parent().expect("a hand-off result has a folder");
    std::fs::create_dir_all(dir)
        .map_err(|e| super::lock::io_error(format!("cannot create {}", dir.display()), e))?;
    let tmp = dir.join(format!(".import.{}", std::process::id()));
    std::fs::write(&tmp, bytes)
        .map_err(|e| super::lock::io_error(format!("cannot write {}", tmp.display()), e))?;
    std::fs::rename(&tmp, &dest)
        .map_err(|e| super::lock::io_error(format!("cannot place {}", dest.display()), e))?;
    let run = state.open_run("import", a.phase, a.phase, false, "");
    let bound = format!("sha256:{sha}");
    let mut values = std::collections::BTreeMap::new();
    values.insert("edge_result".to_string(), rel.clone());
    state.confirm(&run, a.phase, "operator-step", "flag", &bound, values);
    // An edge phase has no core half: its import is the controller's whole
    // part of it, so the phase passes here, bound to the result.
    let edge_only = side_of(a.phase) == Side::Edge;
    if edge_only {
        let inputs = state
            .phases
            .get(&a.phase)
            .map(|p| p.inputs.clone())
            .unwrap_or_default();
        state.record(
            &run,
            a.phase,
            super::state::Outcome::Passed,
            inputs,
            bound.clone(),
            format!(
                "the edge driver's result imported at {bound}; phase {} has no core half",
                a.phase
            ),
        );
    }
    state.close_run(&run, "passed");
    state.save(work)?;
    let next = if edge_only { a.phase + 1 } else { a.phase };
    let mut rows = checked;
    rows.extend([
        Check { name: "import".into(), ok: true, detail: format!("phase {}'s edge result for {} is the file the edge driver confirmed ({bound}); placed at {}", a.phase, a.with, dest.display()), fix: None },
        Check { name: "next".into(), ok: true, detail: format!("carry on here: goatbuilder federate {} --from {next}", a.with), fix: None },
    ]);
    Ok(crate::Report::new(
        "federate-import",
        rows,
        crate::EXIT_REFUSED,
    ))
}

/// Phase 11 ran on the edge and changes nothing on the controller, so when
/// the run waiting here is a deploy of an approved plan, nothing that plan
/// was made from may have changed since phase 10's baseline (deploy's own
/// check before a phase, GB-188); otherwise the import is refused before
/// anything is placed or recorded. A plain run executed no plan.
fn phase_11_plan_holds(
    state: &super::state::State,
    work: &Path,
    repo: &Path,
    with: &str,
) -> anyhow::Result<Option<Check>> {
    let deployed = state
        .phases
        .get(&11)
        .and_then(|p| state.runs.iter().find(|r| r.id == p.run))
        .map(|r| r.plan.clone())
        .filter(|h| !h.is_empty());
    let Some(hash) = deployed else {
        return Ok(None);
    };
    let path = work.join("plan.json");
    Ok(Some(
        if super::deploy::holds_at_import(repo, &path, with, &hash)? {
            Check { name: "plan".into(), ok: true, detail: format!("nothing the approved plan {hash} was made from changed since phase 10's baseline"), fix: None }
        } else {
            Check { name: "plan".into(), ok: true, detail: format!("not checked: the plan at {} is gone, does not read, or is no longer {hash}, the one the deploy waiting here approved; a deploy of it refuses before it runs a phase", path.display()), fix: None }
        },
    ))
}

/// The edge result imported for phase `n` and the sha256 it was imported at,
/// from the journal's newest `operator-step` on `n` that names one.
pub fn imported(state: &super::state::State, n: u32) -> Option<(String, String)> {
    state
        .confirmations
        .iter()
        .rev()
        .find(|c| c.kind == "operator-step" && c.phase == n)
        .and_then(|c| {
            c.values
                .get("edge_result")
                .map(|f| (f.clone(), c.bound_to.clone()))
        })
}

/// The imported edge result for phase `n`, hashed again before it is read:
/// its document when its sha256 is the one journaled, else the stop.
pub fn check_imported(
    work: &Path,
    n: u32,
    file: &str,
    bound: &str,
) -> Result<serde_json::Value, Check> {
    let path = work.join(file);
    let stop = |why: String| {
        Check {
        name: "handoff".into(),
        ok: false,
        detail: format!("{WAITING}: phase {n}'s imported edge result {why}, so phase {n}'s core half did not run"),
        fix: Some(format!("bring the edge driver's file again and import it: goatbuilder federate import <peering> {n} <file> --sha256 <code>")),
    }
    };
    let bytes = std::fs::read(&path)
        .map_err(|e| stop(format!("{} cannot be read ({e})", path.display())))?;
    let sha = format!("sha256:{}", hex_sha256(&bytes));
    if sha != bound {
        return Err(stop(format!(
            "{} has changed since it was imported (it is {sha}, and {bound} was imported)",
            path.display()
        )));
    }
    serde_json::from_slice(&bytes)
        .map_err(|e| stop(format!("{} is not JSON ({e})", path.display())))
}

/// The edge checks that do not pass in a phase 1 edge result, as `check
/// outcome code` words, or nothing when it is ready.
pub fn phase_1_edge_problems(edge: &serde_json::Value) -> Vec<String> {
    let bad = |o: &str| o == "FAIL" || o == "BLOCKED";
    let mut out: Vec<String> = edge["results"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|r| bad(r["outcome"].as_str().unwrap_or_default()))
        .map(|r| {
            format!(
                "{} {} {}",
                r["check"].as_str().unwrap_or("?"),
                r["outcome"].as_str().unwrap_or("?"),
                r["code"].as_str().unwrap_or("")
            )
            .trim()
            .to_string()
        })
        .collect();
    if out.is_empty() && edge["ready"] != true {
        out.push("the edge result says it is not ready".into());
    }
    out
}

/// Phase 1's two sides joined into `<work>/preflight/result.json`: the core
/// half's result there and the imported edge result, written as one result
/// for both sides, ready only when both are.
pub fn join_phase_1(work: &Path, edge: &serde_json::Value) -> anyhow::Result<bool> {
    let path = work.join("preflight/result.json");
    let core: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&path).map_err(|e| {
            goat_errors::coded(
                "GB-321",
                format!(
                    "phase 1's core half left no result at {} ({e})",
                    path.display()
                ),
            )
        })?)
        .map_err(|e| {
            goat_errors::coded("GB-321", format!("{} is not JSON ({e})", path.display()))
        })?;
    anyhow::ensure!(
        core["side"] == "core",
        goat_errors::coded(
            "GB-321",
            format!(
                "{} holds the {} side's result, not the core half's",
                path.display(),
                core["side"]
            )
        )
    );
    let ready = core["ready"] == true && edge["ready"] == true;
    let tag = |side: &'static str, v: &serde_json::Value| -> Vec<serde_json::Value> {
        v["results"]
            .as_array()
            .cloned()
            .unwrap_or_default()
            .into_iter()
            .map(|mut r| {
                r["side"] = serde_json::Value::from(side);
                r
            })
            .collect()
    };
    let mut results = tag("edge", edge);
    results.extend(tag("core", &core));
    let joined = serde_json::json!({
        "schema": core["schema"],
        "peering": core["peering"],
        "only": [],
        "side": "both",
        "ready": ready,
        "results": results,
        "joined": {"edge": "imported (handoff/1/edge.json)", "core": "this run"},
    });
    let tmp = path.with_extension("json.joining");
    std::fs::write(
        &tmp,
        serde_json::to_string_pretty(&joined)
            .map_err(|e| goat_errors::coded("GB-322", format!("could not serialize: {e}")))?
            + "\n",
    )
    .map_err(|e| {
        goat_errors::coded(
            "GB-254",
            format!("{}: {e}", std::path::Path::new(&(&tmp)).display()),
        )
    })?;
    std::fs::rename(&tmp, &path).map_err(|e| {
        goat_errors::coded(
            "GB-254",
            format!("{}: {e}", std::path::Path::new(&(&tmp)).display()),
        )
    })?;
    Ok(ready)
}

/// The refusal of `import` while it is not built.
pub fn import_not_built(a: &ImportArgs) -> anyhow::Error {
    goat_errors::coded(
        NOT_BUILT,
        format!(
            "import: the controller's import of an edge result is not built yet (docs/design/federation-two-drivers.md); nothing was read or recorded for phase {} of peering {}; run the peering with one driver for now",
            a.phase, a.with
        ),
    )
    .into()
}

/// What the controller prints at a hand-off stop: the object, and the rows
/// of the text a person reads.
pub struct Stop {
    pub object: serde_json::Value,
    pub rows: Vec<Check>,
    /// Phase 11's and 13's stop: its own value, journaled with the stop.
    pub stop: Option<String>,
}

/// The checkout's commit, when it is a git checkout with nothing uncommitted;
/// otherwise the refusal, naming each file with changes.
pub fn clean_commit(repo: &Path) -> Result<String, Check> {
    let refuse = |detail: String| {
        Check {
        name: "handoff".into(),
        ok: false,
        detail,
        fix: Some("commit every file named, then run the same command again: the hand-off pins the edge driver's checkout to the controller's commit".into()),
    }
    };
    match checkout(repo) {
        Ok(c) => Ok(c),
        Err(Checkout::NotGit) => Err(refuse(format!("{DIRTY}: {} is not a git checkout, so no hand-off can name the commit the edge driver must be at", repo.display()))),
        Err(Checkout::Changed(files)) => Err(refuse(format!("{DIRTY}: the controller's checkout has changes, so no hand-off is given: the edge driver could not be pinned to them. Commit each: {}", files.join(", ")))),
        Err(Checkout::NoCommit) => Err(refuse(format!("{DIRTY}: {} has no commit yet", repo.display()))),
    }
}

/// Why a checkout is not one clean commit.
enum Checkout {
    NotGit,
    Changed(Vec<String>),
    NoCommit,
}

/// The checkout's commit, when it is a git checkout with nothing uncommitted.
fn checkout(repo: &Path) -> Result<String, Checkout> {
    let git = |args: &[&str]| {
        crate::runner::Cmd::new("git")
            .arg("-C")
            .arg(repo)
            .args(args)
            .output()
            .ok()
            .filter(|o| o.status.success())
            .map(|o| String::from_utf8_lossy(&o.stdout).to_string())
    };
    let Some(status) = git(&["status", "--porcelain", "--untracked-files=all"]) else {
        return Err(Checkout::NotGit);
    };
    let files: Vec<String> = status
        .lines()
        .filter_map(|l| l.get(3..))
        .map(String::from)
        .collect();
    if !files.is_empty() {
        return Err(Checkout::Changed(files));
    }
    match git(&["rev-parse", "HEAD"]) {
        Some(c) if !c.trim().is_empty() => Ok(c.trim().to_string()),
        _ => Err(Checkout::NoCommit),
    }
}

/// The controller's stop at phase `n` of peering `with`, pinned to `commit`:
/// the object of "The hand-off object", for a phase whose edge half (or the
/// whole of an edge phase) runs on the edge driver.
///
/// `carry` holds the files the edge step reads that the controller produced:
/// each is in the object's `carry`, and named on `command` with `--expect
/// <file>=<sha256>`.
/// `own` is the stop's own value (phases 11 and 13, [`new_stop_value`]):
/// its command names it with `--stop`, and the object carries it as `stop`.
pub fn stop(
    with: &str,
    n: u32,
    commit: &str,
    us: Option<&str>,
    own: Option<&str>,
    carry: &[Carry],
    scope: &[String],
) -> Stop {
    let words = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
    let phase = n.to_string();
    // Phase 2's edge half names the edge's key requests with our sovereign id.
    let as_us: Vec<&str> = match us {
        Some(u) if n == 2 => vec!["--as", u],
        _ => vec![],
    };
    let command = words(
        &[
            &["goatbuilder", "federate", with][..],
            &as_us,
            &[
                "--side",
                "edge",
                "--from",
                &phase,
                "--to",
                &phase,
                "--expect-commit",
                commit,
            ][..],
        ]
        .concat(),
    );
    let mut command = command;
    if let Some(v) = own {
        command.extend(["--stop".to_string(), v.to_string()]);
    }
    // The edge runs on the same edge group and environment as the controller.
    command.extend(scope.iter().cloned());
    for c in carry {
        command.extend(["--expect".to_string(), format!("{}={}", c.file, c.sha256)]);
    }
    let carried: Vec<serde_json::Value> = carry
        .iter()
        .map(|c| serde_json::json!({"file": c.file, "in": c.r#in, "sha256": c.sha256}))
        .collect();
    let result = result_of(n);
    let mut import = words(&[
        "goatbuilder",
        "federate",
        "import",
        with,
        &phase,
        "{result}",
        "--sha256",
        "{code}",
    ]);
    // A both phase's core half runs at N against the imported result; an edge
    // phase has none, so the controller goes on to the next phase.
    let next = if side_of(n) == Side::Edge {
        (n + 1).to_string()
    } else {
        phase.clone()
    };
    let mut then = words(&["goatbuilder", "federate", with, "--from", &next]);
    // The controller imports and goes on on the same edge group (import takes no --env).
    import.extend(group_only(scope));
    then.extend(scope.iter().cloned());
    let mut object = serde_json::json!({
        "phase": n,
        "code": WAITING,
        "run_on": "edge",
        "command": command,
        "commit": commit,
        "carry": carried,
        "result": result,
        "import": import,
        "then": then,
    });
    if let Some(v) = own {
        object["stop"] = serde_json::Value::String(v.to_string());
    }
    let copy = if carry.is_empty() {
        String::new()
    } else {
        format!(
            "First copy each of these from this machine's <work> to the same path under the edge driver's <work>:\n{}\n",
            carry.iter().map(|c| format!("  {} (sha256 {})", c.file, c.sha256)).collect::<Vec<_>>().join("\n")
        )
    };
    let text = format!(
        "{WAITING}: phase {n} needs the edge: the run is waiting on the edge driver.\n{copy}On the edge driver, with its checkout at {commit}, run:\n  {}\nbring the file it writes ({result}, under its <work>) here, then import it, with the confirm code it prints:\n  {}\nthen carry on here:\n  {}",
        shell_line(&command),
        shell_line(&import),
        shell_line(&then),
    );
    let rows = vec![
        Check { name: "handoff".into(), ok: true, detail: text, fix: None },
        Check {
            name: "note".into(),
            ok: true,
            detail: "every phase that needs the edge (1, 2, 3, 11, 12, 13 and 14) has its edge driver's run and import, and each but 11 its core half here (docs/design/federation-two-drivers.md)".into(),
            fix: None,
        },
    ];
    Stop {
        object,
        rows,
        stop: own.map(String::from),
    }
}

/// An argv as one line for a POSIX shell: a word of only safe characters as
/// it is, any other in single quotes.
pub fn shell_line(argv: &[String]) -> String {
    argv.iter()
        .map(|a| {
            if !a.is_empty()
                && a.chars()
                    .all(|c| c.is_ascii_alphanumeric() || "-_./=:@%+,".contains(c))
            {
                a.clone()
            } else {
                format!("'{}'", a.replace('\'', "'\\''"))
            }
        })
        .collect::<Vec<_>>()
        .join(" ")
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Phase 2's halves are its one play with the half named: the edge
    /// driver's with the result it writes, the controller's alone. A phase 2
    /// that is not one peering-prepare.yml run has no halves, and the caller's
    /// refusal says which case: a forwarder's spliced steps (which reach the
    /// forwarder host), or a command not of the shape expected.
    #[test]
    fn phase_2_halves_name_the_half_on_its_one_play() {
        let cmd =
            "cd '/r/ops/ansible' && x -i i --limit 'xab_edge' -e fed_work='/w' peering-prepare.yml";
        assert_eq!(
            phase_2_half(cmd, "xab", "edge", Some((Path::new("/e/handoff/2/edge.json"), "fed.xaa.xab.01", "fed.xab.xaa.01"))).as_deref(),
            Ok("cd '/r/ops/ansible' && x -i i --limit 'xab_edge' -e fed_work='/w' -e peering_prepare_half=edge -e peering_prepare_peering='xab' -e peering_prepare_result='/e/handoff/2/edge.json' -e peering_prepare_edge_keys=true -e peering_prepare_outward_cn='fed.xaa.xab.01' -e peering_prepare_inward_cn='fed.xab.xaa.01' peering-prepare.yml")
        );
        assert_eq!(
            phase_2_half(cmd, "xab", "core", None).as_deref(),
            Ok("cd '/r/ops/ansible' && x -i i --limit 'xab_edge' -e fed_work='/w' -e peering_prepare_half=core peering-prepare.yml")
        );
        let spliced = format!(
            "({cmd}) && (x peering-carrier-keys.yml) && (x peering-forwarder.yml) && ({cmd})"
        );
        assert_eq!(
            phase_2_half(&spliced, "xab", "edge", None),
            Err(NoHalves::Spliced)
        );
        assert_eq!(
            phase_2_half("x peering-wg.yml", "xab", "core", None),
            Err(NoHalves::NotThePlay)
        );
        let s = phase_2_no_halves(NoHalves::Spliced, &spliced).detail;
        assert!(
            s.contains("forwarder") && s.contains("Nothing of phase 2 ran"),
            "{s}"
        );
        let n = phase_2_no_halves(NoHalves::NotThePlay, "x peering-wg.yml").detail;
        assert!(
            n.contains("not the shape") && n.contains("peering-wg.yml") && !n.contains("forwarder"),
            "{n}"
        );
        assert!(n.contains("Nothing of phase 2 ran"), "{n}");
    }

    /// Phase 2's edge result: the edge side's interface and public key for
    /// this peering, or no interface at all.
    #[test]
    fn a_phase_2_edge_result_is_this_peerings_interface_and_key() {
        let key = "QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUE=";
        let req = "-----BEGIN CERTIFICATE REQUEST-----\nQUFB\n-----END CERTIFICATE REQUEST-----\n";
        let requests = serde_json::json!({"peering-outward": req, "peering-inward": req});
        let ok = serde_json::json!({"schema": PHASE_2_SCHEMA, "peering": "xab", "side": "edge", "interface": "wg-fed0", "public_key": key, "requests": requests});
        assert_eq!(phase_2_edge_result(&ok, "xab"), Ok(()));
        let none = serde_json::json!({"schema": PHASE_2_SCHEMA, "peering": "xab", "side": "edge", "interface": null, "public_key": null, "requests": requests});
        assert_eq!(phase_2_edge_result(&none, "xab"), Ok(()));
        for bad in [
            serde_json::json!({"schema": "goat-federation-preflight/v1", "peering": "xab", "side": "edge"}),
            serde_json::json!({"schema": PHASE_2_SCHEMA, "peering": "xac", "side": "edge", "interface": "wg-fed0", "public_key": key}),
            serde_json::json!({"schema": PHASE_2_SCHEMA, "peering": "xab", "side": "core", "interface": "wg-fed0", "public_key": key}),
            serde_json::json!({"schema": PHASE_2_SCHEMA, "peering": "xab", "side": "edge", "interface": "../x", "public_key": key}),
            serde_json::json!({"schema": PHASE_2_SCHEMA, "peering": "xab", "side": "edge", "interface": "wg-fed0", "public_key": "short"}),
            serde_json::json!({"schema": PHASE_2_SCHEMA, "peering": "xab", "side": "edge", "interface": "wg-fed0", "public_key": null}),
            serde_json::json!({"schema": PHASE_2_SCHEMA, "peering": "xab", "side": "edge", "interface": null, "public_key": key}),
        ] {
            assert!(phase_2_edge_result(&bad, "xab").is_err(), "{bad}");
        }
    }

    #[test]
    fn each_phase_has_the_side_the_contract_gives_it() {
        let sides: Vec<(u32, Side)> = (1..=14).map(|n| (n, side_of(n))).collect();
        for (n, s) in sides {
            let want = match n {
                1 | 2 | 3 | 12 | 13 | 14 => Side::Both,
                11 => Side::Edge,
                8 | 10 => Side::Core,
                _ => Side::Either,
            };
            assert_eq!(s, want, "phase {n}");
        }
    }

    #[test]
    fn an_edge_phase_hands_on_to_the_next_phase() {
        let s = stop("xab", 11, "c0ffee", None, None, &[], &[]);
        assert_eq!(
            s.object["then"],
            serde_json::json!(["goatbuilder", "federate", "xab", "--from", "12"])
        );
        let s = stop("xab", 3, "c0ffee", None, None, &[], &[]);
        assert_eq!(
            s.object["then"],
            serde_json::json!(["goatbuilder", "federate", "xab", "--from", "3"])
        );
    }

    #[test]
    fn the_marker_names_its_record_and_an_unreadable_one_is_refused() {
        let d = tempfile::tempdir().unwrap();
        let marker = key_record_marker(&d.path().join("alpha-ca/xab-edge-leaf-keys.json"));
        assert!(marker.ends_with("alpha-ca/xab-edge-leaf-keys.expected"));
        assert_eq!(marked_record(&marker).unwrap(), None);
        let rec = d.path().join("xab.json");
        std::fs::write(&rec, "{}\n").unwrap();
        mark_record(&marker, "xab", &rec).unwrap();
        assert_eq!(
            marked_record(&marker).unwrap().map(|m| m.record),
            Some(rec.display().to_string())
        );
        assert!(
            mark_record(&marker, "xab", &d.path().join("absent.json")).is_err(),
            "a record that cannot be read is not marked"
        );
        std::fs::write(&marker, "not json").unwrap();
        assert!(marked_record(&marker)
            .unwrap_err()
            .detail
            .starts_with(KEY_RECORD));
        std::fs::write(
            &marker,
            r#"{"schema": "other/v1", "record": "/r/xab.json"}"#,
        )
        .unwrap();
        assert!(marked_record(&marker).is_err());
    }

    #[test]
    fn a_missing_record_is_refused_when_the_journal_or_the_marker_expects_it() {
        let d = tempfile::tempdir().unwrap();
        let record = d.path().join("r.json");
        assert!(
            key_record_expected(None, None, &record).is_ok(),
            "a first signing"
        );
        let r = record.display().to_string();
        assert!(
            key_record_expected(
                Some(&Marked {
                    record: r.clone(),
                    len: None,
                    sha256: None
                }),
                None,
                &record
            )
            .is_err(),
            "a journal without the digest"
        );
        let marked = |at: &str| Marked {
            record: at.to_string(),
            len: Some(0),
            sha256: Some(hex_sha256(b"")),
        };
        assert!(key_record_expected(None, Some(&marked(&r)), &record).is_err());
        let moved =
            key_record_expected(None, Some(&marked("/before/r.json")), &record).unwrap_err();
        assert!(
            moved.detail.contains("/before/r.json") && moved.detail.contains(&r),
            "{}",
            moved.detail
        );
        std::fs::write(&record, "{}\n").unwrap();
        assert!(key_record_expected(Some(&marked(&r)), Some(&marked(&r)), &record).is_ok());
    }

    #[test]
    fn the_record_must_be_the_one_phase_8_last_marked_or_that_one_with_lines_added() {
        let d = tempfile::tempdir().unwrap();
        let record = d.path().join("r.json");
        let marker = d.path().join("r.expected");
        let line = "{\"leaf\": \"peering-outward\", \"public_key_sha256\": \"aa\"}\n";
        std::fs::write(&record, line).unwrap();
        mark_record(&marker, "xab", &record).unwrap();
        let marked = marked_record(&marker).unwrap().unwrap();
        assert_eq!(marked.record, record.display().to_string());
        assert!(
            key_record_expected(None, Some(&marked), &record).is_ok(),
            "as marked"
        );
        // phase 8 appends; a record with lines added after the marked ones is the same record
        std::fs::write(
            &record,
            format!("{line}{{\"leaf\": \"peering-inward\", \"public_key_sha256\": \"bb\"}}\n"),
        )
        .unwrap();
        assert!(
            key_record_expected(None, Some(&marked), &record).is_ok(),
            "appended to"
        );
        for (what, body) in [
            ("emptied", ""),
            (
                "replaced",
                "{\"leaf\": \"x\", \"public_key_sha256\": \"cc\"}\n",
            ),
        ] {
            std::fs::write(&record, body).unwrap();
            let e = key_record_expected(None, Some(&marked), &record).unwrap_err();
            assert!(e.detail.starts_with(KEY_RECORD), "{what}: {}", e.detail);
        }
        // moved intact: accepted; moved and changed: refused
        let moved = d.path().join("elsewhere.json");
        std::fs::write(&moved, line).unwrap();
        assert!(
            key_record_expected(None, Some(&marked), &moved).is_ok(),
            "moved intact"
        );
        std::fs::write(&moved, "").unwrap();
        assert!(
            key_record_expected(None, Some(&marked), &moved).is_err(),
            "moved and emptied"
        );
    }

    #[test]
    fn an_empty_record_is_refused_once_one_is_expected() {
        let d = tempfile::tempdir().unwrap();
        let record = d.path().join("r.json");
        std::fs::write(&record, "").unwrap();
        let r = record.display().to_string();
        assert!(
            key_record_expected(
                Some(&Marked {
                    record: r.clone(),
                    len: Some(0),
                    sha256: Some(hex_sha256(b""))
                }),
                None,
                &record
            )
            .is_err(),
            "the journal expects it"
        );
        assert!(
            key_record_expected(None, None, &record).is_ok(),
            "a first signing"
        );
    }

    #[test]
    fn a_declared_record_with_a_parent_step_is_refused() {
        let d = tempfile::tempdir().unwrap();
        let work = d.path().join("work");
        std::fs::create_dir_all(&work).unwrap();
        let sneaky = format!("{}/nope/../../work/rec.json", d.path().join("x").display());
        assert!(key_record(Some(&sneaky), d.path().join("default.json"), &work).is_err());
        let fine = d.path().join("state/rec.json").display().to_string();
        assert!(key_record(Some(&fine), d.path().join("default.json"), &work).is_ok());
    }

    #[test]
    fn phase_8_flags_quote_their_paths() {
        let d = tempfile::tempdir().unwrap();
        let record = d.path().join("it's/rec.json");
        let flags = key_record_flag(&record);
        assert_eq!(
            flags,
            format!(
                " --key-record '{}'",
                record.display().to_string().replace('\'', "'\\''")
            )
        );
    }

    #[test]
    fn a_phase_2_result_with_a_field_beside_its_own_is_refused() {
        let req = "-----BEGIN CERTIFICATE REQUEST-----\nAA==\n-----END CERTIFICATE REQUEST-----\n";
        let mut doc = serde_json::json!({"schema": PHASE_2_SCHEMA, "peering": "xab", "side": "edge",
            "interface": null, "public_key": null,
            "requests": {"peering-outward": req, "peering-inward": req}});
        assert_eq!(phase_2_edge_result(&doc, "xab"), Ok(()));
        doc["extra"] = serde_json::json!("MHcCAQEEIA==");
        assert!(phase_2_edge_result(&doc, "xab")
            .unwrap_err()
            .contains("extra"));
    }

    #[test]
    fn with_the_marker_gone_the_journal_still_holds_the_record_to_its_digest() {
        let d = tempfile::tempdir().unwrap();
        let record = d.path().join("r.json");
        let line = b"{\"leaf\": \"peering-outward\", \"public_key_sha256\": \"aa\"}\n";
        std::fs::write(&record, line).unwrap();
        let journal = Marked {
            record: record.display().to_string(),
            len: Some(line.len() as u64),
            sha256: Some(hex_sha256(line)),
        };
        assert!(key_record_expected(Some(&journal), None, &record).is_ok());
        std::fs::write(
            &record,
            b"{\"leaf\": \"dummy\", \"public_key_sha256\": \"zz\"}\n",
        )
        .unwrap();
        assert!(
            key_record_expected(Some(&journal), None, &record)
                .unwrap_err()
                .detail
                .starts_with(KEY_RECORD),
            "a dummy record"
        );
    }

    #[test]
    fn a_symlinked_record_is_refused() {
        let d = tempfile::tempdir().unwrap();
        let real = d.path().join("real.json");
        std::fs::write(&real, "{}\n").unwrap();
        let link = d.path().join("r.json");
        std::os::unix::fs::symlink(&real, &link).unwrap();
        assert!(
            key_record_expected(None, None, &link)
                .unwrap_err()
                .detail
                .contains("link"),
            "even at a first signing"
        );
    }

    #[test]
    fn a_request_is_exactly_one_pem_block() {
        let req = "-----BEGIN CERTIFICATE REQUEST-----\nQUFB\n-----END CERTIFICATE REQUEST-----\n";
        let doc = |r: &str| {
            serde_json::json!({"schema": PHASE_2_SCHEMA, "peering": "xab", "side": "edge",
            "interface": null, "public_key": null, "requests": {"peering-outward": r, "peering-inward": req}})
        };
        assert_eq!(phase_2_edge_result(&doc(req), "xab"), Ok(()));
        for bad in [
            format!("{req}MHcCAQEEIA=="),
            format!("junk\n{req}"),
            req.replace("QUFB", "QU!B"),
        ] {
            assert!(phase_2_edge_result(&doc(&bad), "xab").is_err(), "{bad}");
        }
    }

    #[test]
    fn the_rendered_link_is_read_from_the_renderers_names_and_a_conflict_is_refused() {
        let t = |s: &str| ("f.yml".to_string(), s.to_string());
        let ok = [t("goat_peering_local_link_ip: \"169.254.10.0\"\ngoat_peering_remote_link_ip: \"169.254.10.1\"\n"), t("other: 1\n")];
        assert_eq!(
            rendered_link(&ok),
            Ok(("169.254.10.0".to_string(), "169.254.10.1".to_string()))
        );
        assert!(
            rendered_link(&[t(
                "peering_wg_local_link_ip: 169.254.10.0\npeering_wg_remote_link_ip: 169.254.10.1\n"
            )])
            .is_err(),
            "the role's names are not the rendered ones"
        );
        let conflict = [t("goat_peering_local_link_ip: \"169.254.10.0\"\ngoat_peering_remote_link_ip: \"169.254.10.1\"\n"), t("goat_peering_remote_link_ip: \"169.254.99.1\"\n")];
        assert!(rendered_link(&conflict)
            .unwrap_err()
            .contains("169.254.99.1"));
        assert!(
            rendered_link(&[t(
                "goat_peering_local_link_ip: 5\ngoat_peering_remote_link_ip: \"169.254.10.1\"\n"
            )])
            .is_err(),
            "a value that is not an address"
        );
        assert!(
            rendered_link(&[
                t("- goat_peering_local_link_ip: \"169.254.10.0\"\n"),
                ok[0].clone()
            ])
            .unwrap_err()
            .contains("mapping"),
            "a file that is not a mapping"
        );
    }

    #[test]
    fn two_drivers_only_when_declared_two() {
        assert!(two(Some("two")));
        assert!(!two(Some("one")));
        assert!(!two(None));
    }

    #[test]
    fn a_word_with_a_token_is_quoted() {
        let line = shell_line(&["import".into(), "{result}".into(), "it's".into()]);
        assert_eq!(line, "import '{result}' 'it'\\''s'");
    }

    #[test]
    fn a_run_is_refused_up_front_when_its_first_edge_phase_is_after_3() {
        let range = |from: u32, to: u32| move |n: u32| n >= from && n <= to;
        // From 1, 2 or 3: the stop hands it off before any later phase.
        assert!(refused_before_running(range(1, 14)).is_none());
        assert!(refused_before_running(range(2, 13)).is_none());
        assert!(refused_before_running(range(3, 3)).is_none());
        assert!(refused_before_running(range(3, 10)).is_none());
        // 4 to 10 needs no edge (8 and 10 are core): nothing to refuse.
        assert!(refused_before_running(range(4, 10)).is_none());
        // Deploy (10 to 13), its --from 11, and a run from 4 stop at 11's hand-off.
        assert!(refused_before_running(range(10, 13)).is_none());
        assert!(refused_before_running(range(11, 13)).is_none());
        assert!(refused_before_running(range(4, 14)).is_none());
        // Phase 14 alone hands off after its controller half fires.
        assert!(refused_before_running(range(14, 14)).is_none());
        // From 13, the run stops at 13's hand-off.
        assert!(refused_before_running(range(13, 13)).is_none());
        assert!(refused_before_running(range(13, 14)).is_none());
        // From 12, the run stops at 12's hand-off: every phase that needs
        // the edge hands off, so no run is refused up front.
        for (from, to) in [(12, 12), (12, 13), (12, 14)] {
            assert!(
                refused_before_running(range(from, to)).is_none(),
                "{from}..{to}"
            );
        }
    }
}
