//! The run graph `goatbuilder standup --dry-run` draws for the zagros founder
//! fixture (ops/goatbuilder/fixtures/goatnet-from-scratch/01-founder, site
//! alpha, internet profile), byte for byte, in both modes, both views and both
//! charsets, against tests/fixtures/run-graph/founder-*.txt
//! (docs/design/goatbuilder-run-graph.md, "The drawing at the start of a run").
//! `--graph-charset auto` picks ASCII off a UTF-8 locale, under NO_COLOR and
//! on a dumb terminal. Regenerate after an intended change:
//! `GOATBUILDER_GOLDEN=overwrite cargo test -p goatbuilder --test run_graph_drawing`.

use std::path::{Path, PathBuf};
use std::process::Command;

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .expect("repo root")
}

/// A checkout holding the founder fixture's config and the repository's graph file.
fn checkout() -> tempfile::TempDir {
    let t = tempfile::Builder::new()
        .prefix("goatbuilder-run-graph-")
        .tempdir()
        .unwrap();
    std::fs::create_dir_all(t.path().join("checkout/ops/goatbuilder")).unwrap();
    std::fs::copy(
        repo().join("ops/goatbuilder/fixtures/goatnet-from-scratch/01-founder/goatbuilder.yaml"),
        t.path().join("checkout/ops/goatbuilder/goatbuilder.yaml"),
    )
    .unwrap();
    std::fs::copy(
        repo().join("ops/goatbuilder/standup-dag.yaml"),
        t.path().join("checkout/ops/goatbuilder/standup-dag.yaml"),
    )
    .unwrap();
    t
}

/// The drawing's lines: the `graph` rows of `-o json`, under exactly `env`.
fn drawing(t: &Path, args: &[&str], env: &[(&str, &str)]) -> String {
    let co = t.join("checkout").display().to_string();
    let mut a = vec![
        "-C",
        &co,
        "-o",
        "json",
        "standup",
        "zagros",
        "--site",
        "alpha",
        "--profile",
        "internet",
        "--dry-run",
    ];
    a.extend_from_slice(args);
    let mut c = Command::new(env!("CARGO_BIN_EXE_goatbuilder"));
    c.args(&a)
        .env("HOME", t)
        .env("GOAT_MESH_PROBE", "0")
        .env("GOAT_LANG", "en");
    for k in ["LC_ALL", "LC_CTYPE", "LANG", "NO_COLOR", "TERM"] {
        c.env_remove(k);
    }
    for (k, v) in env {
        c.env(k, v);
    }
    let o = c.output().unwrap();
    let doc: serde_json::Value = serde_json::from_slice(&o.stdout)
        .unwrap_or_else(|e| panic!("{a:?}: {e}\n{}", String::from_utf8_lossy(&o.stderr)));
    doc["checks"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["name"] == "graph")
        .map(|c| format!("{}\n", c["detail"].as_str().unwrap()))
        .collect()
}

#[test]
fn the_founder_fixtures_drawing_in_each_mode_view_and_charset() {
    let t = checkout();
    let dir = repo().join("crates/goatbuilder/tests/fixtures/run-graph");
    for mode in ["max-speed", "sequential"] {
        for view in ["main", "detailed"] {
            for (suffix, cs) in [("", "unicode"), ("-ascii", "ascii")] {
                let drawn = drawing(
                    t.path(),
                    &["--mode", mode, "--graph", view, "--graph-charset", cs],
                    &[],
                );
                let file = dir.join(format!("founder-{mode}-{view}{suffix}.txt"));
                if std::env::var("GOATBUILDER_GOLDEN").as_deref() == Ok("overwrite") {
                    std::fs::write(&file, &drawn).unwrap();
                }
                let want = std::fs::read_to_string(&file)
                    .unwrap_or_else(|e| panic!("{}: {e}", file.display()));
                assert_eq!(drawn, want, "{}", file.display());
                assert!(
                    drawn.lines().all(|l| l.chars().count() <= 100),
                    "{}: a line over 100 columns",
                    file.display()
                );
                assert!(
                    cs == "unicode" || drawn.is_ascii(),
                    "{}: not ASCII",
                    file.display()
                );
            }
        }
    }
}

/// `auto`, the default: box drawing on a UTF-8 locale; ASCII off one, under
/// NO_COLOR, and on a dumb terminal.
#[test]
fn auto_draws_ascii_where_box_drawing_may_not_show() {
    let t = checkout();
    let dir = repo().join("crates/goatbuilder/tests/fixtures/run-graph");
    let golden = |name: &str| std::fs::read_to_string(dir.join(name)).unwrap();
    let main = ["--mode", "max-speed", "--graph", "main"];
    assert_eq!(
        drawing(t.path(), &main, &[("LANG", "C.UTF-8")]),
        golden("founder-max-speed-main.txt")
    );
    for env in [
        vec![("LANG", "C")],
        vec![],
        vec![("LANG", "C.UTF-8"), ("NO_COLOR", "1")],
        vec![("LANG", "C.UTF-8"), ("TERM", "dumb")],
    ] {
        assert_eq!(
            drawing(t.path(), &main, &env),
            golden("founder-max-speed-main-ascii.txt"),
            "{env:?}"
        );
    }
}
