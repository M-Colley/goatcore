//! The function each fuzz target calls, shared with the stable replay test
//! (`tests/fuzz_corpus_replay.rs`), so a corpus or regression input is replayed
//! through exactly the code the fuzzer ran it through. A refusal is the
//! expected answer to malformed input; a panic, or an accepted input that
//! breaks a rule asserted here, is the defect.

use goatbuilder::ini_inventory::{
    host_pattern_covers, in_ini_vars, ini_group_values, ini_groups, ini_host_values, ini_section,
};
use goatbuilder::intent::{
    canonical_json, content_hash, parse_committed, render_intent, self_consistent, HISTORY_DEPTH,
    UNHASHED,
};
use goatbuilder::pins_table::{
    opted_out, parse_yaml, table_from_values, Table, OPTED_KEY, SCHEMA_REFUSED,
};
use goatbuilder::provenance_claim::claims_provenance;
use goatbuilder::release_pin::{
    is_digest, is_release_ref, is_release_signer, pin_repository_is_signers, signer_repository, Pin,
};
use goatbuilder::signature::attestation::{self, Kind};
use goatbuilder::signature::sigstore_bundle::{self, Inclusion};
use goatbuilder::signature::Component;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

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

/// The clock the `intent` target renders with: the first render, then a later one.
const RENDERED_AT: &str = "2026-01-01T00:00:00Z";
const RENDERED_LATER: &str = "2026-01-02T00:00:00Z";

/// The intent artifact (`src/intent.rs`). The input is a committed
/// `intent.json`'s text. Asserts:
///  - the canonical bytes, the content hash and the self-consistency answer
///    agree with the second implementation, goat-consistency's `intent`
///    module, which every reader of the artifact uses;
///  - the input's body (without the generation identity and the history)
///    renders over the input as a document whose bytes are its canonical JSON,
///    whose content hash is its own, and whose serial is at least 1, or 0 when
///    the committed serial has no successor in an i64 (the schema refuses 0);
///  - when those bytes read back exactly, rendering the same body over them at
///    a later time gives the same bytes: serial and generated_at move only
///    when the body changes;
///  - a changed body moves the serial by one (to 0 from i64::MAX), takes the later time, carries
///    the previous generation's identity first in its history, and keeps at
///    most `HISTORY_DEPTH` predecessors.
pub fn intent(data: &[u8]) {
    let committed = parse_committed(&String::from_utf8_lossy(data));
    let input = Value::Object(committed.clone());
    let sorted = sorted_keys(&input);
    assert_eq!(
        canonical_json(&input),
        goat_consistency::intent::canonical_json(&sorted),
        "the two implementations write different canonical bytes"
    );
    assert_eq!(
        content_hash(&committed),
        goat_consistency::intent::content_hash(&sorted),
        "the two implementations compute different content hashes"
    );
    let (claimed, computed) = self_consistent(&committed);
    assert_eq!(
        claimed == computed,
        goat_consistency::intent::self_consistent(&sorted),
        "the two implementations disagree on whether the input is self-consistent"
    );

    let body: Map<String, Value> = committed
        .iter()
        .filter(|(k, _)| !UNHASHED.contains(&k.as_str()) && k.as_str() != "history")
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect();
    let (text, doc) = render_intent(&body, &committed, Some(RENDERED_AT));
    assert_eq!(
        text,
        canonical_json(&Value::Object(doc.clone())),
        "the rendered bytes are not the document's canonical JSON"
    );
    let (claimed, computed) = self_consistent(&doc);
    assert_eq!(
        claimed, computed,
        "a rendered intent is not self-consistent"
    );
    assert!(
        goat_consistency::intent::self_consistent(&sorted_keys(&Value::Object(doc.clone()))),
        "goat-consistency refuses a rendered intent"
    );
    let serial = doc
        .get("serial")
        .and_then(Value::as_i64)
        .expect("a rendered intent has an integer serial");
    if serial < 1 {
        assert_eq!(
            (serial, committed.get("serial")),
            (0, Some(&json!(i64::MAX))),
            "a rendered intent has serial {serial}"
        );
        return;
    }

    let back = parse_committed(&text);
    assert!(
        same_json(
            &Value::Object(back.clone()),
            &sorted_keys(&Value::Object(doc.clone()))
        ),
        "a rendered intent does not read back as itself"
    );
    if back != doc {
        return;
    }
    let (again, _) = render_intent(&body, &back, Some(RENDERED_LATER));
    assert_eq!(
        again, text,
        "rendering an unchanged body again changed the bytes"
    );

    let mut key = String::from("fuzz-changed");
    while body.contains_key(&key) {
        key.push('+');
    }
    let mut changed = body.clone();
    changed.insert(key, json!(true));
    let (_, next) = render_intent(&changed, &back, Some(RENDERED_LATER));
    assert_eq!(
        next.get("serial"),
        Some(&json!(serial.checked_add(1).unwrap_or(0))),
        "a changed body did not move the serial by one"
    );
    assert_eq!(
        next.get("generated_at"),
        Some(&json!(RENDERED_LATER)),
        "a changed body did not take the render time"
    );
    let history = next
        .get("history")
        .and_then(Value::as_array)
        .expect("a rendered intent has a history list");
    assert!(
        history.len() <= HISTORY_DEPTH,
        "a changed body keeps {} predecessors",
        history.len()
    );
    assert_eq!(
        history.first(),
        Some(&json!({
            "serial": doc["serial"],
            "content_hash": doc["content_hash"],
            "generated_at": doc["generated_at"],
        })),
        "the previous generation is not first in the history"
    );
}

/// `v` with every object's keys inserted in sorted order. goat-consistency
/// relies on serde_json's sorted map; this crate builds serde_json with
/// `preserve_order` (as goatbuilder does), which in one build applies to
/// goat-consistency too, so its input is handed over already sorted, as its
/// own build would hold it.
fn sorted_keys(v: &Value) -> Value {
    match v {
        Value::Object(m) => {
            let mut keys: Vec<&String> = m.keys().collect();
            keys.sort();
            Value::Object(
                keys.into_iter()
                    .map(|k| (k.clone(), sorted_keys(&m[k])))
                    .collect(),
            )
        }
        Value::Array(a) => Value::Array(a.iter().map(sorted_keys).collect()),
        other => other.clone(),
    }
}

/// The INI inventory readers (`src/ini_inventory.rs`). The input is the
/// inventory's text, then 0xFF and a node name, then 0xFF and a key (with
/// fewer parts the node is `node1` and the key `ansible_host`). Asserts:
///  - every group with a `[<group>:vars]` value for the key is a group the
///    inventory names (`ini_groups`);
///  - a group value comes back without the whitespace around it; a host
///    value and an `in_ini_vars` value without the quotes around them, and an
///    `in_ini_vars` value with no space or tab in it;
///  - a section header reads as a group and kind with no whitespace around.
pub fn inventory_ini(data: &[u8]) {
    let mut parts = data.splitn(3, |&b| b == 0xFF);
    let text = String::from_utf8_lossy(parts.next().unwrap_or_default()).into_owned();
    let node = parts
        .next()
        .map_or("node1".into(), |b| String::from_utf8_lossy(b).into_owned());
    let key = parts.next().map_or("ansible_host".into(), |b| {
        String::from_utf8_lossy(b).into_owned()
    });
    let texts = vec![("inventory.ini".to_string(), text.clone())];
    let quoted = |v: &str| v.starts_with(['"', '\'']) || v.ends_with(['"', '\'']);

    let groups = ini_groups(&texts);
    for (g, v, file) in ini_group_values(&texts, &key) {
        assert_eq!(file, "inventory.ini");
        assert!(
            groups.contains(&g),
            "group {g:?} has a vars value but is not among the inventory's groups"
        );
        assert!(
            v == v.trim(),
            "group value {v:?} kept the whitespace around it"
        );
        if let Some(w) = in_ini_vars(&text, &g, &key) {
            assert!(
                !quoted(&w) && !w.contains([' ', '\t']),
                "in_ini_vars value {w:?} kept quotes or a space"
            );
        }
    }
    for (v, file) in ini_host_values(&texts, &node, &key) {
        assert_eq!(file, "inventory.ini");
        assert!(!quoted(&v), "host value {v:?} kept its quotes");
    }
    for line in text.lines() {
        if let Some((g, kind)) = ini_section(line) {
            assert!(
                g == g.trim() && kind == kind.trim(),
                "section {line:?} read as {g:?}:{kind:?}"
            );
        }
    }
}

/// Ansible host pattern matching (`host_pattern_covers`). The input is a
/// pattern, then 0xFF and a node name (with no 0xFF the node is the pattern).
/// Never panics, whatever the brackets, colons and bytes. A pattern with no
/// `[`, `]` or `:` names exactly itself. A pattern with one numeric range,
/// `<prefix>[<b>:<e>]<tail>` or `[<b>:<e>:<step>]` with b no greater than e,
/// names the node made from its start, `<prefix><b><tail>`.
pub fn host_pattern(data: &[u8]) {
    let (p, n) = match data.iter().position(|&b| b == 0xFF) {
        Some(i) => (&data[..i], &data[i + 1..]),
        None => (data, data),
    };
    let (pattern, node) = (String::from_utf8_lossy(p), String::from_utf8_lossy(n));
    let _ = host_pattern_covers(&pattern, &node);
    if !pattern.contains(['[', ']', ':']) {
        assert!(
            host_pattern_covers(&pattern, &pattern),
            "{pattern:?} does not name itself"
        );
    }
    let (Some(open), Some(close)) = (pattern.find('['), pattern.find(']')) else {
        return;
    };
    let (prefix, tail) = (
        &pattern[..open],
        &pattern.get(close + 1..).unwrap_or_default(),
    );
    if close < open || tail.contains(['[', ']', ':']) || prefix.contains(']') {
        return;
    }
    let inner: Vec<&str> = pattern[open + 1..close].split(':').collect();
    let digits = |s: &str| !s.is_empty() && s.len() < 19 && s.bytes().all(|c| c.is_ascii_digit());
    let step_ok = inner
        .get(2)
        .is_none_or(|s| digits(s) && s.parse::<u64>().is_ok_and(|v| v > 0));
    if !(2..=3).contains(&inner.len()) || !digits(inner[0]) || !digits(inner[1]) || !step_ok {
        return;
    }
    let (b, e) = (inner[0], inner[1]);
    if b.parse::<u64>().unwrap() > e.parse::<u64>().unwrap() {
        return;
    }
    let start = format!("{prefix}{b}{tail}");
    assert!(
        host_pattern_covers(&pattern, &start),
        "{pattern:?} does not name its first host {start:?}"
    );
}

// --- Release attestations: what a download serves, before any signature ---
//
// The reference checks below (`ref_*`) read the same text with serde_json's
// `Value` and code written from the format, not from src/update/.

/// Splits an input at 0xFF bytes into at most `n` parts; missing parts are empty.
fn split(data: &[u8], n: usize) -> Vec<&[u8]> {
    let mut out: Vec<&[u8]> = data.splitn(n, |b| *b == 0xFF).collect();
    out.resize(n, &[]);
    out
}

fn ref_b64(v: &Value) -> Option<Vec<u8>> {
    use base64::Engine as _;
    base64::engine::general_purpose::STANDARD
        .decode(v.as_str()?)
        .ok()
}

/// A protobuf JSON int64 as the bundle reader takes it: decimal digits, no
/// sign, no leading zero, at most i64::MAX.
fn ref_number(v: &Value) -> Option<u64> {
    let s = v.as_str()?;
    let digits = !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    let lead = s.len() > 1 && s.starts_with('0');
    let n: u64 = s.parse().ok()?;
    (digits && !lead && n <= i64::MAX as u64).then_some(n)
}

/// The fields an accepted bundle's one log entry and proof must hold, read
/// with `Value`: exactly one entry of `kind` 0.0.1, plain numbers, base64
/// throughout, and the proof the reader returned.
fn ref_entry(v: &Value, kind: &str, proof: &Inclusion) {
    let entries = v["verificationMaterial"]["tlogEntries"]
        .as_array()
        .expect("an accepted bundle has a tlogEntries list");
    assert_eq!(entries.len(), 1, "an accepted bundle has one log entry");
    let e = &entries[0];
    assert_eq!(e["kindVersion"]["kind"], kind, "the entry's kind");
    assert_eq!(e["kindVersion"]["version"], "0.0.1", "the entry's version");
    for (f, what) in [
        (&e["integratedTime"], "integratedTime"),
        (&e["logIndex"], "logIndex"),
    ] {
        assert!(
            ref_number(f).is_some(),
            "accepted {what} {f} is not a plain whole number"
        );
    }
    let p = &e["inclusionProof"];
    assert_eq!(
        Some(proof.index),
        ref_number(&p["logIndex"]),
        "the proof's index"
    );
    assert_eq!(
        Some(proof.size),
        ref_number(&p["treeSize"]),
        "the proof's tree size"
    );
    assert_eq!(
        Some(proof.root.to_vec()),
        ref_b64(&p["rootHash"]),
        "the proof's root"
    );
    let hashes = p["hashes"]
        .as_array()
        .map(|a| a.iter().map(ref_b64).collect::<Option<Vec<_>>>());
    let hashes = hashes
        .flatten()
        .expect("an accepted proof's hashes are base64");
    assert!(
        hashes.len() <= 64,
        "an accepted proof has {} hashes",
        hashes.len()
    );
    assert_eq!(
        hashes,
        proof.hashes.iter().map(|h| h.to_vec()).collect::<Vec<_>>(),
        "the proof's hashes"
    );
    assert_eq!(
        p["checkpoint"]["envelope"],
        proof.checkpoint.as_str(),
        "the proof's checkpoint"
    );
    for f in [
        &v["verificationMaterial"]["certificate"]["rawBytes"],
        &e["canonicalizedBody"],
        &e["logId"]["keyId"],
        &e["inclusionPromise"]["signedEntryTimestamp"],
    ] {
        assert!(
            ref_b64(f).is_some(),
            "an accepted bundle's field {f} is not base64"
        );
    }
}

/// The Sigstore bundle readers (`read` and `read_dsse` in
/// `src/update/sigstore_bundle.rs`) and the provenance pre-check
/// (`claims_provenance`, `src/provenance_claim.rs`). The input is a checksums
/// file, then 0xFF, then the bundle's text. Asserts:
///  - every refusal names a check of the verifier's list, and a bundle over
///    `MAX_BUNDLE` is refused as a bundle by both;
///  - no bundle is read both as a checksums file's and as an attestation's;
///  - what either accepts is one JSON document of the media type, with one
///    log entry of its kind whose numbers, base64 and proof agree with the
///    reference; `read` accepts only a SHA2_256 digest of the checksums
///    given, and `read_dsse` only one signature, returning the envelope's
///    payload and type as they are written;
///  - a bundle `read_dsse` accepts as SLSA provenance in an in-toto envelope is
///    one `claims_provenance` says is worth the cryptography.
pub fn sigstore_bundle(data: &[u8]) {
    let p = split(data, 2);
    let (sums, bundle) = (p[0], String::from_utf8_lossy(p[1]));
    let r = sigstore_bundle::read(sums, &bundle);
    let d = sigstore_bundle::read_dsse(&bundle);
    for e in [r.as_ref().err(), d.as_ref().err()].into_iter().flatten() {
        assert!(
            ["bundle", "signature", "entry", "inclusion"].contains(&e.check),
            "refusal check {:?} is not one of the bundle reader's",
            e.check
        );
    }
    let _ = claims_provenance(&bundle);
    if bundle.len() > sigstore_bundle::MAX_BUNDLE {
        assert_eq!(
            r.as_ref().err().map(|e| e.check),
            Some("bundle"),
            "an oversized bundle was not refused as a bundle"
        );
        assert_eq!(
            d.as_ref().err().map(|e| e.check),
            Some("bundle"),
            "an oversized bundle was not refused as a bundle"
        );
        return;
    }
    assert!(
        !(r.is_ok() && d.is_ok()),
        "one bundle read both as a message signature and as an envelope"
    );
    if r.is_err() && d.is_err() {
        return;
    }
    let v: Value = serde_json::from_str(&bundle).expect("an accepted bundle is one JSON document");
    assert_eq!(
        v["mediaType"],
        sigstore_bundle::MEDIA_TYPE,
        "an accepted bundle's media type"
    );
    if let Ok((_, proof)) = &r {
        assert!(
            v.get("dsseEnvelope").is_none(),
            "read accepted a bundle with an envelope"
        );
        let m = &v["messageSignature"];
        assert_eq!(
            m["messageDigest"]["algorithm"], "SHA2_256",
            "read accepted another digest"
        );
        assert_eq!(
            ref_b64(&m["messageDigest"]["digest"]),
            Some(Sha256::digest(sums).to_vec()),
            "read accepted a bundle over another file"
        );
        assert!(
            ref_b64(&m["signature"]).is_some(),
            "read accepted a signature that is not base64"
        );
        ref_entry(&v, "hashedrekord", proof);
    }
    if let Ok((_, proof, dsse)) = &d {
        assert!(
            v.get("messageSignature").is_none(),
            "read_dsse accepted a bundle with a message signature"
        );
        let env = &v["dsseEnvelope"];
        let sigs = env["signatures"]
            .as_array()
            .expect("an accepted envelope has a signatures list");
        assert_eq!(
            sigs.len(),
            1,
            "read_dsse accepted {} signatures",
            sigs.len()
        );
        assert!(
            ref_b64(&sigs[0]["sig"]).is_some(),
            "read_dsse accepted a signature that is not base64"
        );
        assert_eq!(
            env["payloadType"],
            dsse.payload_type.as_str(),
            "the envelope's payload type"
        );
        assert_eq!(
            ref_b64(&env["payload"]).as_deref(),
            Some(&dsse.payload[..]),
            "the envelope's payload"
        );
        ref_entry(&v, "dsse", proof);
        let provenance = dsse.payload_type == attestation::PAYLOAD_TYPE
            && serde_json::from_slice::<Value>(&dsse.payload)
                .is_ok_and(|st| st["predicateType"] == attestation::PREDICATE_TYPE);
        if provenance {
            assert!(
                claims_provenance(&bundle),
                "claims_provenance passed over provenance read_dsse reads"
            );
        }
    }
}

/// RFC 9162 section 2.1.1: the Merkle tree hash of `leaves`.
fn ref_mth(leaves: &[Vec<u8>]) -> [u8; 32] {
    let mut h = Sha256::new();
    match leaves.len() {
        0 => {}
        1 => {
            h.update([0u8]);
            h.update(&leaves[0]);
        }
        n => {
            let k = 1usize << (usize::BITS - 1 - (n - 1).leading_zeros());
            h.update([1u8]);
            h.update(ref_mth(&leaves[..k]));
            h.update(ref_mth(&leaves[k..]));
        }
    }
    h.finalize().into()
}

/// RFC 9162 section 2.1.3.1: the inclusion proof of leaf `m`.
fn ref_path(m: usize, leaves: &[Vec<u8>]) -> Vec<[u8; 32]> {
    let n = leaves.len();
    if n <= 1 {
        return Vec::new();
    }
    let k = 1usize << (usize::BITS - 1 - (n - 1).leading_zeros());
    if m < k {
        let mut p = ref_path(m, &leaves[..k]);
        p.push(ref_mth(&leaves[k..]));
        p
    } else {
        let mut p = ref_path(m - k, &leaves[k..]);
        p.push(ref_mth(&leaves[..k]));
        p
    }
}

/// The transparency log's inclusion proof (`root_of`,
/// `src/update/sigstore_bundle.rs`), which `Inclusion::check` compares with
/// the root the log signed. Asserts:
///  - any index, size and hashes read from the input give an answer without a
///    panic, and a root only for an index inside the tree;
///  - for a tree of 1 to 64 leaves made from the input, the proof RFC 9162
///    defines for one leaf leads to the tree's hash, and the same proof with
///    a hash added or the last one dropped does not.
pub fn inclusion_proof(data: &[u8]) {
    let word = |i: usize| {
        u64::from_le_bytes(std::array::from_fn(|j| {
            data.get(i + j).copied().unwrap_or(0)
        }))
    };
    let (index, size) = (word(0), word(8));
    let rest = data.get(16..).unwrap_or_default();
    let hashes: Vec<[u8; 32]> = rest.as_chunks::<32>().0.iter().take(70).copied().collect();
    let body = &rest[hashes.len() * 32..];
    let raw = Inclusion {
        index,
        size,
        root: [0; 32],
        hashes,
        checkpoint: String::new(),
    };
    if sigstore_bundle::root_of(body, &raw).is_some() {
        assert!(index < size, "a root for index {index} of a tree of {size}");
    }

    let n = 1 + usize::from(data.first().copied().unwrap_or(0)) % 64;
    let m = usize::from(data.get(1).copied().unwrap_or(0)) % n;
    let material = data.get(2..).unwrap_or_default();
    let leaves: Vec<Vec<u8>> = (0..n)
        .map(|i| {
            let mut l = (i as u32).to_le_bytes().to_vec();
            l.extend(material.iter().skip(i).step_by(n).take(8));
            l
        })
        .collect();
    let root = ref_mth(&leaves);
    let proof = Inclusion {
        index: m as u64,
        size: n as u64,
        root,
        hashes: ref_path(m, &leaves),
        checkpoint: String::new(),
    };
    assert_eq!(
        sigstore_bundle::root_of(&leaves[m], &proof),
        Some(root),
        "the RFC 9162 proof of leaf {m} of {n} does not lead to the tree's root"
    );
    let with = |hashes: Vec<[u8; 32]>| Inclusion {
        index: m as u64,
        size: n as u64,
        root,
        hashes,
        checkpoint: String::new(),
    };
    let mut longer = proof.hashes.clone();
    longer.push(root);
    assert_ne!(
        sigstore_bundle::root_of(&leaves[m], &with(longer)),
        Some(root),
        "a proof with a hash added still leads to the root"
    );
    if let Some((_, shorter)) = proof.hashes.split_last() {
        assert_ne!(
            sigstore_bundle::root_of(&leaves[m], &with(shorter.to_vec())),
            Some(root),
            "a proof without its last hash still leads to the root"
        );
    }
}

/// The component the statement target checks against.
const ATTEST_C: Component = Component {
    repo: "example-org/example-tool",
    tag: "tool/v1.2.0",
    signer: "https://github.com/example-org/example-tool/.github/workflows/release.yml",
};

/// What an accepted statement of either kind must hold, read with `Value`
/// from the in-toto format: its type, the kind's predicate, only the
/// statement's four keys, and exactly one subject of the file's name with the
/// file's sha256 in any case. Returns the statement.
fn ref_envelope(payload: &[u8], kind: Kind, name: &str, sha256: &str) -> Value {
    let text = std::str::from_utf8(payload).expect("an accepted statement is UTF-8");
    let v: Value = serde_json::from_str(text).expect("an accepted statement is one JSON document");
    assert_eq!(
        v["_type"],
        attestation::STATEMENT_TYPE,
        "an accepted statement's type"
    );
    assert_eq!(
        v["predicateType"],
        kind.predicate_type(),
        "an accepted {kind} statement's predicate"
    );
    let keys = v.as_object().expect("an accepted statement is an object");
    assert!(
        keys.keys()
            .all(|k| ["_type", "subject", "predicateType", "predicate"].contains(&k.as_str())),
        "an accepted statement has a key in-toto does not define: {:?}",
        keys.keys().collect::<Vec<_>>()
    );
    let subjects = v["subject"]
        .as_array()
        .expect("an accepted statement has a subject list");
    let named: Vec<&Value> = subjects.iter().filter(|s| s["name"] == name).collect();
    assert_eq!(
        named.len(),
        1,
        "an accepted statement names the file {} times",
        named.len()
    );
    let digest = named[0]["digest"]["sha256"]
        .as_str()
        .expect("the subject's sha256 is text");
    assert_eq!(
        digest.to_ascii_lowercase(),
        sha256.to_ascii_lowercase(),
        "the subject's digest"
    );
    v
}

/// What an accepted SBOM must hold besides its statement: an SPDX 2.3
/// document as its predicate.
fn ref_sbom(payload: &[u8], name: &str, sha256: &str) {
    let v = ref_envelope(payload, Kind::Sbom, name, sha256);
    assert_eq!(
        v["predicate"]["spdxVersion"],
        attestation::SPDX_VERSION,
        "an accepted SBOM's document version"
    );
}

/// What an accepted provenance must hold besides its statement, read from
/// the SLSA format and the certificate's Build Config URI.
fn ref_statement(payload: &[u8], name: &str, sha256: &str, build_config: &str) {
    let v = ref_envelope(payload, Kind::Provenance, name, sha256);
    let b = &v["predicate"]["buildDefinition"];
    assert_eq!(
        b["buildType"],
        attestation::BUILD_TYPE,
        "an accepted statement's build type"
    );
    let w = &b["externalParameters"]["workflow"];
    let repository = format!("https://github.com/{}", ATTEST_C.repo);
    let tag = format!("refs/tags/{}", ATTEST_C.tag);
    let named_repo = w["repository"]
        .as_str()
        .expect("the workflow's repository is text");
    assert!(
        named_repo.eq_ignore_ascii_case(&repository),
        "the workflow's repository {named_repo:?}"
    );
    assert_eq!(w["ref"], tag.as_str(), "the workflow's ref");
    let path = w["path"].as_str().expect("the workflow's path is text");
    assert!(
        path.starts_with(".github/workflows/"),
        "the workflow's path {path:?} is not a workflow file"
    );
    let ran = build_config.as_bytes();
    let want = format!("{repository}/{path}@{tag}");
    assert!(
        ran.len() == want.len()
            && ran[..repository.len()].eq_ignore_ascii_case(repository.as_bytes())
            && ran[repository.len()..] == want.as_bytes()[repository.len()..],
        "the certificate's workflow {build_config:?} is not {want:?}"
    );
}

/// Swaps the case of every ASCII letter.
fn swap_case(s: &str) -> String {
    s.chars()
        .map(|c| {
            if c.is_ascii_lowercase() {
                c.to_ascii_uppercase()
            } else {
                c.to_ascii_lowercase()
            }
        })
        .collect()
}

/// The in-toto statement reader (`check_statement`,
/// `src/update/attestation.rs`), which reads the kind of attestation its
/// caller asks for: SLSA provenance v1, or an SBOM as an SPDX 2.3 document.
/// The input is a statement, then 0xFF and the file's name, its sha256, the
/// certificate's Build Config URI and a workflow path (an SPDX version for
/// the SBOM), each after a 0xFF. Asserts, for each kind:
///  - every refusal is the statement check's, another payload type is
///    refused, and no statement is read as both kinds;
///  - an accepted statement agrees with the reference;
///  - a provenance statement made from the name, digest (in the other case)
///    and path, naming the component's repository (in another case) at its
///    tag, with the Build Config URI of that path, is accepted exactly when
///    the path is under `.github/workflows/`;
///  - an SBOM statement made from the name and digest (in the other case) is
///    accepted, whatever Build Config URI is given, exactly when its
///    document's version is SPDX 2.3; and each made statement is refused as
///    the other kind.
pub fn attestation_statement(data: &[u8]) {
    let p = split(data, 5);
    let payload = p[0];
    let [name, sha, ran, path] =
        [p[1], p[2], p[3], p[4]].map(|b| String::from_utf8_lossy(b).into_owned());
    let check = |kind: Kind, ptype: &str, payload: &[u8], ran: &str| {
        attestation::check_statement(ptype, payload, kind, &name, &sha, &ATTEST_C, ran)
    };

    let provenance = check(Kind::Provenance, attestation::PAYLOAD_TYPE, payload, &ran);
    let sbom = check(Kind::Sbom, attestation::PAYLOAD_TYPE, payload, &ran);
    for answer in [&provenance, &sbom] {
        if let Err(e) = answer {
            assert_eq!(e.check, "statement", "refusal check {:?}", e.check);
        }
    }
    assert!(
        provenance.is_err() || sbom.is_err(),
        "a statement was read as both provenance and an SBOM"
    );
    if provenance.is_ok() {
        ref_statement(payload, &name, &sha, &ran);
    }
    if sbom.is_ok() {
        ref_sbom(payload, &name, &sha);
    }
    for kind in [Kind::Provenance, Kind::Sbom] {
        assert!(
            check(kind, "application/json", payload, &ran).is_err(),
            "a payload that is not an in-toto statement was read as {kind}"
        );
    }

    let repository = format!("https://github.com/{}", ATTEST_C.repo);
    let tag = format!("refs/tags/{}", ATTEST_C.tag);
    let built_by = format!("{repository}/{path}@{tag}");
    let st = serde_json::json!({
        "_type": attestation::STATEMENT_TYPE,
        "subject": [{"name": name, "digest": {"sha256": swap_case(&sha)}}],
        "predicateType": attestation::PREDICATE_TYPE,
        "predicate": {"buildDefinition": {"buildType": attestation::BUILD_TYPE,
            "externalParameters": {"workflow": {"ref": tag, "repository": swap_case(&repository), "path": path}}}},
    })
    .to_string();
    let made = check(
        Kind::Provenance,
        attestation::PAYLOAD_TYPE,
        st.as_bytes(),
        &built_by,
    );
    assert_eq!(
        made.is_ok(),
        path.starts_with(".github/workflows/"),
        "a statement of this file by the workflow {path:?} at the tag: {made:?}"
    );
    assert!(
        check(
            Kind::Sbom,
            attestation::PAYLOAD_TYPE,
            st.as_bytes(),
            &built_by
        )
        .is_err(),
        "a provenance statement was read as an SBOM"
    );

    let spdx = |version: &str| {
        serde_json::json!({
            "_type": attestation::STATEMENT_TYPE,
            "subject": [{"name": name, "digest": {"sha256": swap_case(&sha)}}],
            "predicateType": attestation::SBOM_PREDICATE_TYPE,
            "predicate": {"spdxVersion": version, "SPDXID": "SPDXRef-DOCUMENT", "name": name},
        })
        .to_string()
    };
    for (version, read) in [
        (attestation::SPDX_VERSION, true),
        (path.as_str(), path == attestation::SPDX_VERSION),
    ] {
        let st = spdx(version);
        let made = check(Kind::Sbom, attestation::PAYLOAD_TYPE, st.as_bytes(), &ran);
        assert_eq!(
            made.is_ok(),
            read,
            "an SBOM of this file whose document is {version:?}: {made:?}"
        );
        assert!(
            check(
                Kind::Provenance,
                attestation::PAYLOAD_TYPE,
                st.as_bytes(),
                &built_by
            )
            .is_err(),
            "an SBOM was read as provenance"
        );
    }
}

/// A target's entry point: the bytes libFuzzer generated.
pub type Target = fn(&[u8]);

/// Every target in `fuzz_targets/`, by binary name.
pub const TARGETS: &[(&str, Target)] = &[
    ("attestation_statement", attestation_statement),
    ("host_pattern", host_pattern),
    ("inclusion_proof", inclusion_proof),
    ("intent", intent),
    ("inventory_ini", inventory_ini),
    ("pins_table", pins_table),
    ("pins_yaml", pins_yaml),
    ("release_pin", release_pin),
    ("sigstore_bundle", sigstore_bundle),
];
