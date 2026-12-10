//! `goatbuilder lock`: one holder changes a goatnet at a time.
//!
//! The lock itself is `ops/scripts/goatnet-lock.py` (ADR 1294): one record per
//! goatbuilder environment on the `goatnet-locks` branch of the overlay
//! checkout's origin, written by a fast-forward-only push so that of two
//! takers exactly one wins. This verb runs that script from the tree it is
//! pointed at, so join-node's and standup's phase 0, deploy's preflight,
//! ansible-preflight and a person at a terminal all read the same record the
//! same way. The script's exit code is the verb's: 0 done or free, 1 usage,
//! 3 held by another holder (GB-510), 4 the lock could not be read or written
//! (GB-517).

use crate::runner::Cmd;
use std::path::Path;

/// The script, relative to a repository root or an assembled tree.
pub const SCRIPT: &str = "ops/scripts/goatnet-lock.py";

/// Exit code: the lock is held by another holder (GB-510).
pub const HELD: i32 = 3;
/// Exit code: the lock could not be read or written (GB-517).
pub const UNREADABLE: i32 = 4;

/// The command that runs the script against `repo` with `args`.
pub fn command(repo: &Path, args: &[String]) -> Cmd {
    let mut c = Cmd::new("python3");
    c.arg(repo.join(SCRIPT)).arg("--repo").arg(repo).args(args);
    c
}

/// Run `goatbuilder lock <args>`; the exit code is the script's.
pub fn run(repo: &Path, args: &[String]) -> i32 {
    if !repo.join(SCRIPT).is_file() {
        eprintln!(
            "GB-517: this tree has no {SCRIPT}, so the goatnet lock cannot be read; run goatbuilder from a checkout or assembled tree at a goatcore that has it"
        );
        return UNREADABLE;
    }
    match command(repo, args).status() {
        Ok(s) => s.code().unwrap_or(UNREADABLE),
        Err(e) => {
            eprintln!("GB-517: could not run {SCRIPT}: {e}");
            UNREADABLE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_command_points_the_script_at_the_tree() {
        let c = command(Path::new("/t"), &["status".into()]);
        let args: Vec<String> = c
            .get_args()
            .map(|a| a.to_string_lossy().into_owned())
            .collect();
        assert_eq!(
            args,
            vec!["/t/ops/scripts/goatnet-lock.py", "--repo", "/t", "status"]
        );
        assert_eq!(c.get_program(), "python3");
    }

    #[test]
    fn a_tree_without_the_script_fails_closed() {
        let d = std::env::temp_dir().join(format!("goatnet-lock-none-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        assert_eq!(run(&d, &["check".into(), "x".into()]), UNREADABLE);
        let _ = std::fs::remove_dir_all(&d);
    }
}
