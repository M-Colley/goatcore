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

/// A target's entry point: the bytes libFuzzer generated.
pub type Target = fn(&[u8]);

/// Every target in `fuzz_targets/`, by binary name.
pub const TARGETS: &[(&str, Target)] = &[("bundle", bundle)];
