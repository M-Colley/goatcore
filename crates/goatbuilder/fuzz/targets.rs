//! The function each fuzz target calls, shared with the stable replay test
//! (`tests/fuzz_corpus_replay.rs`), so a corpus or regression input is replayed
//! through exactly the code the fuzzer ran it through. A refusal is the
//! expected answer to malformed input; a panic, or an accepted input that
//! breaks a rule asserted here, is the defect.

use goatbuilder::pins_table::{
    opted_out, parse_yaml, table_from_values, Table, OPTED_KEY, SCHEMA_REFUSED,
};
use goatbuilder::release_pin::{
    is_digest, is_release_ref, is_release_signer, pin_repository_is_signers, signer_repository, Pin,
};

/// The release pin and signer checks (`src/release_pin.rs`). The input is the
/// pin text, then 0xFF, then a signer's text; with no 0xFF the pin text is
/// also checked as a signer. Asserts what release_file.rs relies on before it
/// fetches anything:
///  - `Pin::parse` accepts only what `is_release_ref` accepts, and refuses an
///    accepted reference only for a `.` or `..` repository segment;
///  - a parsed pin has an `<owner>/<repository>` with no `.` or `..` segment
///    and no `@`, a non-empty tag with no `@`, and a digest of 64 lowercase
///    hex, and writes back as the input it came from;
///  - a signer `is_release_signer` accepts names a repository, and that
///    repository passes the signer check in any case.
pub fn release_pin(data: &[u8]) {
    let (pin_bytes, signer_bytes) = match data.iter().position(|&b| b == 0xFF) {
        Some(i) => (&data[..i], &data[i + 1..]),
        None => (data, data),
    };
    let text = String::from_utf8_lossy(pin_bytes);
    let signer = String::from_utf8_lossy(signer_bytes);
    let accepted = is_release_ref(&text);
    match Pin::parse(&text) {
        Some(pin) => {
            assert!(accepted, "Pin::parse accepted what is_release_ref refuses");
            assert!(is_digest(&text), "an accepted pin is not pinned by digest");
            let segments: Vec<&str> = pin.repo.split('/').collect();
            assert_eq!(
                segments.len(),
                2,
                "the repository is not <owner>/<repository>"
            );
            assert!(
                segments
                    .iter()
                    .all(|s| !s.is_empty() && *s != "." && *s != ".." && !s.contains('@')),
                "the repository part {:?} could step out of a mirror directory",
                pin.repo
            );
            assert!(
                !pin.tag.is_empty() && !pin.tag.contains('@'),
                "the tag {:?} is empty or holds @",
                pin.tag
            );
            assert!(
                pin.digest.len() == 64
                    && pin
                        .digest
                        .bytes()
                        .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)),
                "the digest {:?} is not 64 lowercase hex",
                pin.digest
            );
            assert_eq!(
                pin.text(),
                text,
                "a parsed pin does not write back as its input"
            );
            assert_eq!(
                Pin::parse(&pin.text()).as_ref(),
                Some(&pin),
                "a written pin does not parse back"
            );
            let _ = pin_repository_is_signers(&pin.repo, &signer);
        }
        None => {
            if accepted {
                let repo = text.split('@').next().unwrap_or_default();
                assert!(
                    repo.split('/').any(|s| s == "." || s == ".."),
                    "Pin::parse refused an accepted reference with no . or .. segment"
                );
            }
        }
    }
    let named = signer_repository(&signer);
    if is_release_signer(&signer) {
        let repo = named.expect("an accepted signer names no repository");
        assert!(
            pin_repository_is_signers(&repo, &signer),
            "a signer's own repository is refused"
        );
        assert!(
            pin_repository_is_signers(&repo.to_ascii_uppercase(), &signer),
            "the signer check depends on case"
        );
    }
}

/// The YAML read every pins file goes through (`parse_yaml`, then
/// `yaml_to_json`). A parse error is the expected refusal. A parse that
/// succeeds is a mapping, and survives a JSON round trip unchanged: what the
/// intent and the generated pins.yml are rendered from is plain JSON.
pub fn pins_yaml(data: &[u8]) {
    let text = String::from_utf8_lossy(data);
    let Ok(v) = parse_yaml(&text) else {
        return;
    };
    assert!(v.is_object(), "parse_yaml returned a non-mapping");
    let json = serde_json::to_string(&v).expect("a parsed pins file serialises as JSON");
    let back: serde_json::Value = serde_json::from_str(&json).expect("its JSON parses");
    assert!(
        same_json(&back, &v),
        "a parsed pins file changes in a JSON round trip: {back} vs {v}"
    );
}

/// Equality for the JSON round trip. Strings, keys, order, integers and
/// structure must match exactly, and an integer must come back an integer. A
/// float that comes back a float may differ in its last bits:
/// serde_json's default parser (without its `float_roundtrip` feature, as
/// goatbuilder builds it) reads a shortest-form float up to a few ULP off, so
/// floats are equal within a relative 1e-15 (regression input
/// `float-parse-ulp`).
fn same_json(a: &serde_json::Value, b: &serde_json::Value) -> bool {
    use serde_json::Value::{Array, Number, Object};
    match (a, b) {
        (Number(x), Number(y)) if x.is_f64() && y.is_f64() => match (x.as_f64(), y.as_f64()) {
            (Some(x), Some(y)) => x == y || (x - y).abs() <= 1e-15 * x.abs().max(y.abs()),
            _ => false,
        },
        (Array(x), Array(y)) => x.len() == y.len() && x.iter().zip(y).all(|(x, y)| same_json(x, y)),
        (Object(x), Object(y)) => {
            x.len() == y.len()
                && x.iter()
                    .zip(y)
                    .all(|((kx, vx), (ky, vy))| kx == ky && same_json(vx, vy))
        }
        _ => a == b,
    }
}

/// The pin table load (`table_from_values`): the input is fleet-pins.yaml's
/// text, then 0xFF, then lite-pins.yaml's; with no 0xFF there is no sidecar.
/// A refusal of the table's shape carries the schema code
/// (`SCHEMA_REFUSED`). A table it accepts has a goatnet and a component; every
/// sidecar goatnet is in it and was not in the fleet table; and the goatnets
/// recorded as opted in to an opt-in component are exactly those whose own
/// `opt_in:` list names it, as `opted_out` answers.
pub fn pins_table(data: &[u8]) {
    let (fleet_bytes, lite_bytes) = match data.iter().position(|&b| b == 0xFF) {
        Some(i) => (&data[..i], Some(&data[i + 1..])),
        None => (data, None),
    };
    let Ok(fleet) = parse_yaml(&String::from_utf8_lossy(fleet_bytes)) else {
        return;
    };
    let lite = match lite_bytes.map(|b| parse_yaml(&String::from_utf8_lossy(b))) {
        None => None,
        Some(Ok(v)) => Some(v),
        Some(Err(_)) => return,
    };
    let fleet_goatnets: Vec<String> = fleet
        .get("goatnets")
        .and_then(|g| g.as_object())
        .map(|g| g.keys().cloned().collect())
        .unwrap_or_default();
    let t: Table = match table_from_values(fleet, || Ok(lite)) {
        Ok(t) => t,
        Err(e) => {
            let code = e
                .downcast_ref::<goat_errors::Coded>()
                .map(|c| c.code.as_str());
            assert_eq!(
                code,
                Some(SCHEMA_REFUSED),
                "a pin table refusal without the schema code: {e:#}"
            );
            return;
        }
    };
    assert!(
        !t.goatnets.is_empty(),
        "an accepted table declares no goatnet"
    );
    assert!(
        !t.components.is_empty(),
        "an accepted table declares no component"
    );
    for gn in &t.lite {
        assert!(
            t.goatnets.contains_key(gn),
            "sidecar goatnet {gn:?} is missing from the merged table"
        );
        assert!(
            !fleet_goatnets.contains(gn),
            "goatnet {gn:?} is declared in both tables"
        );
    }
    for (cname, spec) in &t.components {
        let opt_in = spec.get("opt_in") == Some(&serde_json::Value::Bool(true));
        let recorded = spec.get(OPTED_KEY);
        if !opt_in {
            assert!(
                recorded.is_none(),
                "component {cname:?} is not opt-in but carries {OPTED_KEY}"
            );
            continue;
        }
        for (gn, gspec) in &t.goatnets {
            let names = gspec
                .get("opt_in")
                .and_then(|l| l.as_array())
                .is_some_and(|a| a.iter().any(|v| v.as_str() == Some(cname.as_str())));
            assert_eq!(
                !opted_out(spec, gn),
                names,
                "goatnet {gn:?} and opt-in component {cname:?}: opted in is not the goatnet naming it"
            );
        }
    }
}

/// A target's entry point: the bytes libFuzzer generated.
pub type Target = fn(&[u8]);

/// Every target in `fuzz_targets/`, by binary name.
pub const TARGETS: &[(&str, Target)] = &[
    ("pins_table", pins_table),
    ("pins_yaml", pins_yaml),
    ("release_pin", release_pin),
];
