// Embeds the error catalog's per-code files (ops/errors/catalog.d/<CODE>.yaml)
// beside ops/errors/catalog.yaml, so both binaries carry the whole catalog
// (ADR 1199 as amended by ADR 1281). Writes $OUT_DIR/catalog_d.rs: a list of
// (file name, contents) in name order.

use std::env;
use std::fs;
use std::path::PathBuf;

fn main() {
    let manifest = PathBuf::from(env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR"));
    let dir = manifest.join("../../ops/errors/catalog.d");
    // A new or removed file changes the directory; an edited one is listed below.
    println!("cargo:rerun-if-changed={}", dir.display());
    let mut names: Vec<String> = match fs::read_dir(&dir) {
        Ok(rd) => rd
            .filter_map(|e| e.ok())
            .map(|e| e.file_name().to_string_lossy().into_owned())
            .filter(|n| n.ends_with(".yaml"))
            .collect(),
        Err(_) => Vec::new(),
    };
    names.sort();
    let mut out = String::from("/// The catalog's per-code files: (file name, YAML of one entry).\npub const CATALOG_D: &[(&str, &str)] = &[\n");
    for n in &names {
        let path = dir.join(n);
        println!("cargo:rerun-if-changed={}", path.display());
        let abs = fs::canonicalize(&path).expect("a catalog.d file is readable");
        out.push_str(&format!(
            "    ({n:?}, include_str!({:?})),\n",
            abs.display().to_string()
        ));
    }
    out.push_str("];\n");
    let dest = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR")).join("catalog_d.rs");
    fs::write(dest, out).expect("write catalog_d.rs");
}
