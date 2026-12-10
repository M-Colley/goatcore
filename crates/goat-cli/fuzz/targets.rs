//! The function each fuzz target calls, shared with the stable replay test
//! (`tests/fuzz_corpus_replay.rs`), so a corpus or regression input is replayed
//! through exactly the code the fuzzer ran it through. A refusal is the
//! expected answer to malformed input; a panic, or an answer that differs from
//! the reference checks written here, is the defect.
//!
//! The reference checks (`reference_*`) are written apart from
//! `src/bundle_wire.rs` on purpose: they sort map keys, strip the signature and
//! judge the lifecycle bounds with their own code, so a defect in the verifier
//! shows up as a disagreement instead of being repeated on both sides.

use ciborium::value::Value;
use goat_cli::bundle_wire::{verify_at, Bundle};
use p256::ecdsa::{
    signature::{Signer, Verifier},
    Signature, SigningKey,
};
use std::cmp::Ordering;

/// The clock every target run reads: 2027-01-15T08:00:00Z. Fixed, so a
/// corpus input means the same thing on every replay.
pub const NOW: i64 = 1_800_000_000;

/// Private halves of two test keys, published here and trusted nowhere.
/// Bundles are verified against the first; the second signs nothing the
/// verifier may accept.
const TEST_KEY: &[u8; 32] = b"goat-cli bundle fuzz test key!!!";
const OTHER_KEY: &[u8; 32] = b"goat-cli bundle fuzz other key!!";

pub fn test_key() -> SigningKey {
    SigningKey::from_slice(TEST_KEY).expect("the test key is a valid P-256 scalar")
}

fn other_key() -> SigningKey {
    SigningKey::from_slice(OTHER_KEY).expect("the other key is a valid P-256 scalar")
}

/// The enrolment bundle verifier (`src/bundle_wire.rs`, `verify_at`), the
/// check `goat profile init` runs on a bundle it was handed. The input is a
/// bundle as sent. Asserts:
///  - the verifier accepts the input only if the reference check finds its
///    signature valid over the canonical encoding without the signature, its
///    goat-cli extras complete and both lifecycle bounds not passed at `NOW`,
///    and returns the fields as the reference reads them;
///  - when the input is a CBOR map, the same map signed by the test key over
///    the reference canonical encoding, and sent in the input's own key
///    order, is accepted exactly when the reference says its fields and
///    bounds pass; the same bytes are refused under any other key.
pub fn bundle(data: &[u8]) {
    let vk = *test_key().verifying_key();
    if let Ok(got) = verify_at(data, &vk, NOW) {
        let mut entries = match ciborium::de::from_reader::<Value, _>(data) {
            Ok(Value::Map(m)) => m,
            _ => panic!("the verifier accepted input that is not a CBOR map"),
        };
        let pos = entries
            .iter()
            .position(|(k, _)| is_text(k, "signature"))
            .expect("the verifier accepted a bundle with no signature field");
        let sig = match entries.remove(pos).1 {
            Value::Bytes(b) => b,
            _ => panic!("the verifier accepted a signature that is not a byte string"),
        };
        let sig = Signature::from_der(&sig).expect("the verifier accepted a non-DER signature");
        assert!(
            vk.verify(&reference_canonical(&entries), &sig).is_ok(),
            "the verifier accepted a signature that does not cover the canonical encoding without the signature"
        );
        check_accepted(&got, &entries);
    }

    let Ok(Value::Map(mut entries)) = ciborium::de::from_reader::<Value, _>(data) else {
        return;
    };
    entries.retain(|(k, _)| !is_text(k, "signature"));
    // Sign what the verifier will decode: one encode and decode first, so a
    // value the decoder reads back differently is signed as it reads back.
    let Some(entries) = round_trip(entries) else {
        return;
    };
    let wire = signed_wire(&test_key(), &entries);
    let want = reference_accepts(&entries);
    match verify_at(&wire, &vk, NOW) {
        Ok(got) => {
            assert!(
                want,
                "the verifier accepted a bundle the reference refuses (bounds or extras)"
            );
            check_accepted(&got, &entries);
        }
        Err(e) => assert!(
            !want,
            "the verifier refused a bundle signed over the canonical encoding: {e}"
        ),
    }
    assert!(
        verify_at(&wire, other_key().verifying_key(), NOW).is_err(),
        "the verifier accepted a bundle under a key that did not sign it"
    );
}

/// A bundle signed by `key` over the reference canonical encoding of
/// `entries`, sent in the order `entries` are in with the signature last.
pub fn signed_wire(key: &SigningKey, entries: &[(Value, Value)]) -> Vec<u8> {
    let sig: Signature = key.sign(&reference_canonical(entries));
    let mut sent = entries.to_vec();
    sent.push((
        Value::Text("signature".into()),
        Value::Bytes(sig.to_der().as_bytes().to_vec()),
    ));
    encode(&Value::Map(sent))
}

fn round_trip(entries: Vec<(Value, Value)>) -> Option<Vec<(Value, Value)>> {
    match ciborium::de::from_reader::<Value, _>(encode(&Value::Map(entries)).as_slice()) {
        Ok(Value::Map(m)) => Some(m),
        _ => None,
    }
}

fn encode(v: &Value) -> Vec<u8> {
    let mut out = Vec::new();
    ciborium::ser::into_writer(v, &mut out).expect("encoding a decoded CBOR value");
    out
}

/// The encoding the issuer signs (ops/enrollment/bundle/bundle.go,
/// `canonicalEnc`: fxamacker `SortBytewiseLexical`): every map, at every
/// depth, in bytewise order of each key's own encoding.
fn reference_canonical(entries: &[(Value, Value)]) -> Vec<u8> {
    encode(&reference_sorted(&Value::Map(entries.to_vec())))
}

fn reference_sorted(v: &Value) -> Value {
    match v {
        Value::Map(m) => {
            let mut keyed: Vec<(Vec<u8>, Value, Value)> = m
                .iter()
                .map(|(k, v)| (encode(k), reference_sorted(k), reference_sorted(v)))
                .collect();
            keyed.sort_by(|a, b| bytewise(&a.0, &b.0));
            Value::Map(keyed.into_iter().map(|(_, k, v)| (k, v)).collect())
        }
        Value::Array(a) => Value::Array(a.iter().map(reference_sorted).collect()),
        Value::Tag(t, inner) => Value::Tag(*t, Box::new(reference_sorted(inner))),
        other => other.clone(),
    }
}

fn bytewise(a: &[u8], b: &[u8]) -> Ordering {
    for (x, y) in a.iter().zip(b) {
        if x != y {
            return x.cmp(y);
        }
    }
    a.len().cmp(&b.len())
}

fn is_text(k: &Value, want: &str) -> bool {
    matches!(k, Value::Text(s) if s == want)
}

fn first<'a>(m: &'a [(Value, Value)], key: &str) -> Option<&'a Value> {
    m.iter().find(|(k, _)| is_text(k, key)).map(|(_, v)| v)
}

fn text(m: &[(Value, Value)], key: &str) -> Option<String> {
    match first(m, key) {
        Some(Value::Text(s)) => Some(s.clone()),
        _ => None,
    }
}

fn bytes(m: &[(Value, Value)], key: &str) -> Option<Vec<u8>> {
    match first(m, key) {
        Some(Value::Bytes(b)) => Some(b.clone()),
        _ => None,
    }
}

fn int(m: &[(Value, Value)], key: &str) -> Option<i64> {
    match first(m, key) {
        Some(Value::Integer(i)) => i64::try_from(i128::from(*i)).ok(),
        _ => None,
    }
}

fn extras(m: &[(Value, Value)]) -> Option<&[(Value, Value)]> {
    match first(m, "goat_cli_extras") {
        Some(Value::Map(x)) => Some(x),
        _ => None,
    }
}

/// Whether a bundle's fields pass, the signature aside: both lifecycle bounds
/// present as integers and not passed at `NOW`, and every required goat-cli
/// extra present with its type.
fn reference_accepts(m: &[(Value, Value)]) -> bool {
    let bounds = matches!(
        (int(m, "activation_deadline"), int(m, "expires_at")),
        (Some(a), Some(e)) if NOW <= a && NOW <= e
    );
    let extras_complete = extras(m).is_some_and(|x| {
        text(x, "portal_endpoint").is_some()
            && bytes(x, "portal_token").is_some()
            && text(x, "router_endpoint").is_some()
            && bytes(x, "mtls_cert").is_some()
            && bytes(x, "mtls_key").is_some()
            && bytes(x, "ca_roots").is_some()
    });
    bounds && extras_complete
}

fn check_accepted(got: &Bundle, m: &[(Value, Value)]) {
    assert!(
        reference_accepts(m),
        "the verifier accepted a bundle the reference refuses (bounds or extras)"
    );
    let x = extras(m).expect("checked by reference_accepts");
    assert_eq!(got.device_id, text(m, "device_id").unwrap_or_default());
    assert_eq!(got.issued_at_unix, int(m, "issued_at").unwrap_or(0));
    assert_eq!(
        Some(got.activation_deadline_unix),
        int(m, "activation_deadline")
    );
    assert_eq!(Some(got.expires_at_unix), int(m, "expires_at"));
    assert_eq!(
        Some(&got.extras.portal_endpoint),
        text(x, "portal_endpoint").as_ref()
    );
    assert_eq!(
        Some(&got.extras.portal_token),
        bytes(x, "portal_token").as_ref()
    );
    assert_eq!(
        Some(&got.extras.router_endpoint),
        text(x, "router_endpoint").as_ref()
    );
    assert_eq!(got.extras.onboard_endpoint, text(x, "onboard_endpoint"));
    assert_eq!(Some(&got.extras.mtls_cert), bytes(x, "mtls_cert").as_ref());
    assert_eq!(Some(&got.extras.mtls_key), bytes(x, "mtls_key").as_ref());
    assert_eq!(Some(&got.extras.ca_roots), bytes(x, "ca_roots").as_ref());
}

/// The seed corpus of `bundle`, by file name: bundles signed by the test key
/// and sent in issuer order, not canonical order. `tests/fuzz_corpus_replay.rs`
/// checks `fuzz/corpus/bundle/` holds exactly these (set
/// `GOAT_FUZZ_WRITE_SEEDS=1` to write them). Each refused one names the rule
/// it breaks; a verifier that stops enforcing that rule fails the replay.
pub fn bundle_seeds() -> Vec<(&'static str, Vec<u8>)> {
    let t = |s: &str| Value::Text(s.into());
    let b = |s: &[u8]| Value::Bytes(s.to_vec());
    let i = |n: i64| Value::Integer(n.into());
    let extras = |skip: &str| {
        let all = [
            ("portal_endpoint", t("https://portal.zagros.example.org")),
            ("portal_token", b(b"opaque-portal-token")),
            ("router_endpoint", t("tls/router.zagros.example.org:7447")),
            ("onboard_endpoint", t("https://onboard.zagros.example.org")),
            ("mtls_cert", b(b"FIXTURE-MTLS-CERT-BYTES")),
            ("mtls_key", b(b"FIXTURE-MTLS-KEY-BYTES")),
            ("ca_roots", b(b"FIXTURE-CA-ROOTS-BYTES")),
        ];
        Value::Map(
            all.into_iter()
                .filter(|(k, _)| *k != skip)
                .map(|(k, v)| (t(k), v))
                .collect(),
        )
    };
    // Issuer order: "activation_deadline" sorts after "ca_id" canonically
    // (shorter key first) but before it alphabetically.
    let bundle = |activation: Option<Value>, expires: Option<Value>, x: Option<Value>| {
        let mut m = vec![
            (t("version"), i(1)),
            (t("device_id"), t("operator-zagros-1")),
            (t("site"), t("zagros")),
            (t("acl_groups"), Value::Array(vec![t("OPERATORS")])),
            (t("issued_at"), i(NOW - 600)),
        ];
        if let Some(a) = activation {
            m.push((t("activation_deadline"), a));
        }
        if let Some(e) = expires {
            m.push((t("expires_at"), e));
        }
        m.push((t("nonce"), b(&[0xab; 16])));
        m.push((t("ca_id"), t("zagros-ca")));
        if let Some(x) = x {
            m.push((t("goat_cli_extras"), x));
        }
        m
    };
    let ok = || bundle(Some(i(NOW + 3600)), Some(i(NOW + 86_400)), Some(extras("")));
    let key = test_key();
    let mut canonical_order = ok();
    canonical_order.sort_by(|a, b| bytewise(&encode(&a.0), &encode(&b.0)));
    vec![
        ("accepted", signed_wire(&key, &ok())),
        (
            "accepted-canonical-order",
            signed_wire(&key, &canonical_order),
        ),
        (
            "accepted-no-onboard-endpoint",
            signed_wire(
                &key,
                &bundle(
                    Some(i(NOW + 3600)),
                    Some(i(NOW + 86_400)),
                    Some(extras("onboard_endpoint")),
                ),
            ),
        ),
        (
            "accepted-bounds-at-now",
            signed_wire(&key, &bundle(Some(i(NOW)), Some(i(NOW)), Some(extras("")))),
        ),
        (
            // Only the expiry has passed, so the expiry check alone refuses it.
            "expired",
            signed_wire(
                &key,
                &bundle(Some(i(NOW + 3600)), Some(i(NOW - 1)), Some(extras(""))),
            ),
        ),
        (
            "activation-passed",
            signed_wire(
                &key,
                &bundle(Some(i(NOW - 1)), Some(i(NOW + 86_400)), Some(extras(""))),
            ),
        ),
        (
            "no-expires-at",
            signed_wire(&key, &bundle(Some(i(NOW + 3600)), None, Some(extras("")))),
        ),
        (
            "text-expires-at",
            signed_wire(
                &key,
                &bundle(Some(i(NOW + 3600)), Some(t("2027-01-16")), Some(extras(""))),
            ),
        ),
        (
            "no-activation-deadline",
            signed_wire(&key, &bundle(None, Some(i(NOW + 86_400)), Some(extras("")))),
        ),
        (
            "no-extras",
            signed_wire(
                &key,
                &bundle(Some(i(NOW + 3600)), Some(i(NOW + 86_400)), None),
            ),
        ),
        (
            "extras-no-ca-roots",
            signed_wire(
                &key,
                &bundle(
                    Some(i(NOW + 3600)),
                    Some(i(NOW + 86_400)),
                    Some(extras("ca_roots")),
                ),
            ),
        ),
        ("signed-by-other-key", signed_wire(&other_key(), &ok())),
        ("not-a-map", encode(&Value::Array(vec![t("signature")]))),
    ]
}

// --- `goat update`: what a download surface serves, before any verify ---
//
// The reference checks below (`ref_*`) read the same text with their own
// code, written from the contract at the top of src/cmd/update.rs, not from
// src/update_wire.rs.

/// Splits a target's input at 0xFF bytes into at most `n` text parts (lossy
/// UTF-8); missing parts are empty.
fn parts(data: &[u8], n: usize) -> Vec<String> {
    let mut out: Vec<String> = data
        .splitn(n, |b| *b == 0xFF)
        .map(|p| String::from_utf8_lossy(p).into_owned())
        .collect();
    out.resize(n, String::new());
    out
}

/// The whitespace-separated words of a line, by hand.
fn ref_words(line: &str) -> Vec<&str> {
    let mut words = Vec::new();
    let mut start = None;
    for (i, c) in line.char_indices() {
        match (c.is_whitespace(), start) {
            (true, Some(s)) => {
                words.push(&line[s..i]);
                start = None;
            }
            (false, None) => start = Some(i),
            _ => {}
        }
    }
    if let Some(s) = start {
        words.push(&line[s..]);
    }
    words
}

/// The digest `SHA256SUMS` lists for `asset`: the first line whose second
/// word names it (a leading `*`, binary mode, ignored), lowercased.
fn ref_listed_digest(sums: &str, asset: &str) -> Option<String> {
    for line in sums.lines() {
        let w = ref_words(line);
        if w.len() >= 2 && w[1].trim_start_matches('*') == asset {
            return Some(w[0].to_lowercase());
        }
    }
    None
}

/// The SHA256SUMS and checksum readers (`listed_digest`, and
/// `goat_selfupdate::parse_checksum`, which reads `<asset>.sha256`). The input
/// is `SHA256SUMS` 0xFF asset name 0xFF `<asset>.sha256`. Asserts:
///  - `listed_digest` returns what the reference reads: the first line naming
///    the asset, its digest lowercased; nothing for an asset name holding
///    whitespace;
///  - `parse_checksum` returns the checksum file's first word, lowercased, when
///    it is 64 hex digits, and nothing otherwise.
pub fn update_sums(data: &[u8]) {
    let p = parts(data, 3);
    let (sums, asset, sha) = (&p[0], &p[1], &p[2]);
    let got = goat_cli::update_wire::listed_digest(sums, asset);
    assert_eq!(
        got,
        ref_listed_digest(sums, asset),
        "listed_digest disagrees with the reference for asset {asset:?}"
    );
    if let Some(d) = &got {
        assert_eq!(
            *d,
            d.to_lowercase(),
            "a listed digest came back not lowercased"
        );
        assert!(
            !d.contains(char::is_whitespace),
            "a listed digest holds whitespace"
        );
    }
    if asset.contains(char::is_whitespace) {
        assert_eq!(
            got, None,
            "an asset name with whitespace was found in SHA256SUMS"
        );
    }
    // The checksum file's first word, across lines (a leading blank line is
    // whitespace like any other).
    let want = ref_words(sha)
        .first()
        .map(|w| w.to_lowercase())
        .filter(|w| w.len() == 64 && w.bytes().all(|b| b.is_ascii_hexdigit()));
    assert_eq!(
        goat_selfupdate::parse_checksum(sha),
        want,
        "parse_checksum disagrees with the reference"
    );
}

/// A release version: exactly three dot-separated parts, each one to nine
/// ASCII digits.
fn ref_strict_semver(v: &str) -> Option<(u64, u64, u64)> {
    let p: Vec<&str> = v.split('.').collect();
    let ok = |s: &str| (1..=9).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
    if p.len() != 3 || !p.iter().all(|s| ok(s)) {
        return None;
    }
    Some((p[0].parse().ok()?, p[1].parse().ok()?, p[2].parse().ok()?))
}

/// `<owner>/<repo>`: one slash, both sides non-empty, letters, digits, `-`,
/// `_` and `.` only.
fn ref_valid_repo(s: &str) -> bool {
    let ok = |p: &str| {
        !p.is_empty()
            && p.chars()
                .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_' || c == '.')
    };
    let halves: Vec<&str> = s.split('/').collect();
    halves.len() == 2 && ok(halves[0]) && ok(halves[1])
}

/// The version and identity readers: `advertised_version` (the `version`
/// field of `version.json`), `strict_semver`, `valid_repo` and
/// `release_identity`. The input is `version.json` 0xFF signer. Asserts:
///  - the advertised version is the `version` string trimmed, and none when it
///    is missing, not a string or blank;
///  - `strict_semver` agrees with the reference on the advertised version and
///    on the whole input text, and when it accepts, `parse_semver` (which
///    reads the running version) reads the same three numbers;
///  - `valid_repo` agrees with the reference on the signer, and for a valid
///    signer and release version the identity is the release workflow at the
///    version's tag, with one `@`.
pub fn update_version(data: &[u8]) {
    let p = parts(data, 2);
    let (vj, signer) = (&p[0], &p[1]);
    let mut versions = vec![vj.clone()];
    if let Ok(v) = serde_json::from_str::<serde_json::Value>(vj) {
        let want = match v.get("version") {
            Some(serde_json::Value::String(s)) if !s.trim().is_empty() => Some(s.trim()),
            _ => None,
        };
        let got = goat_cli::update_wire::advertised_version(&v);
        assert_eq!(got, want, "advertised_version disagrees with the reference");
        if let Some(s) = got {
            versions.push(s.to_string());
        }
    }
    let valid = goat_cli::update_wire::valid_repo(signer);
    assert_eq!(
        valid,
        ref_valid_repo(signer),
        "valid_repo disagrees on {signer:?}"
    );
    for s in &versions {
        let got = goat_cli::update_wire::strict_semver(s);
        assert_eq!(
            got,
            ref_strict_semver(s),
            "strict_semver disagrees on {s:?}"
        );
        let Some(t) = got else { continue };
        assert_eq!(
            goat_selfupdate::parse_semver(s),
            Some(t),
            "parse_semver reads release version {s:?} differently"
        );
        if valid {
            let id = goat_cli::update_wire::release_identity(signer, s);
            assert_eq!(
                id,
                format!(
                    "https://github.com/{signer}/.github/workflows/_release-binary.yml@refs/tags/goat-cli-v{s}"
                )
            );
            assert_eq!(
                id.matches('@').count(),
                1,
                "identity {id:?} holds more than one @"
            );
        }
    }
}

/// Words in cosign's errors that can quote certificate content.
const REF_CERT_WORDS: &[&str] = &["identit", "subject", "certificate", "signature", "issuer"];

/// The cosign error classifiers (`trust_root_unavailable`,
/// `pinned_root_refused`, `cosign_lacks_bundle_format`). Certificate content
/// is chosen by whoever got the certificate issued, so text that names an
/// identity, subject, certificate, signature or issuer is always a refused
/// signature. The input is cosign's stderr. Asserts:
///  - with any of those words, all three answer no;
///  - a trust-root failure is also a refused pinned root;
///  - without them, adding cosign's own TUF failure line makes the answer a
///    trust-root failure, and adding its old-cosign line makes it "this cosign
///    lacks the bundle format";
///  - a yes from each is backed by its cosign wording in the text.
pub fn update_cosign(data: &[u8]) {
    use goat_cli::update_wire::{
        cosign_lacks_bundle_format, pinned_root_refused, trust_root_unavailable,
    };
    let err = String::from_utf8_lossy(data);
    let low = err.to_ascii_lowercase();
    let (lacks, tuf, pinned) = (
        cosign_lacks_bundle_format(&err),
        trust_root_unavailable(&err),
        pinned_root_refused(&err),
    );
    if REF_CERT_WORDS.iter().any(|w| low.contains(w)) {
        assert!(
            !lacks && !tuf && !pinned,
            "certificate text classified as a cosign or trust-root failure"
        );
        return;
    }
    if tuf {
        assert!(pinned, "a trust-root failure was not a refused pinned root");
        assert!(
            [
                "trusted root",
                "tuf",
                "failed to download ",
                "updating local metadata"
            ]
            .iter()
            .any(|m| low.contains(m)),
            "a trust-root failure with no TUF wording"
        );
    }
    if lacks {
        assert!(
            low.contains("--new-bundle-format") || low.contains("--trusted-root"),
            "an old-cosign answer with no flag wording"
        );
    }
    let with_tuf = format!("{err}\nError: getting trusted root: dial tcp: i/o timeout");
    assert!(
        trust_root_unavailable(&with_tuf),
        "cosign's TUF line was not read as a trust-root failure"
    );
    let with_old = format!("{err}\nError: unknown flag: --new-bundle-format");
    assert!(
        cosign_lacks_bundle_format(&with_old),
        "cosign's unknown-flag line was not read"
    );
}

/// A target's entry point: the bytes libFuzzer generated.
pub type Target = fn(&[u8]);

/// Every target in `fuzz_targets/`, by binary name.
pub const TARGETS: &[(&str, Target)] = &[
    ("bundle", bundle),
    ("update_sums", update_sums),
    ("update_version", update_version),
    ("update_cosign", update_cosign),
];
