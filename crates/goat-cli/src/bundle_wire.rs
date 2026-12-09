//! The bundle wire format and its verification, with no dependence on the
//! rest of the binary, so the cargo-fuzz crate beside goat-cli (`fuzz/`) can
//! link it through the library target (ADR 1314;
//! docs/design/fuzzing-and-property-tests.md). `src/bundle.rs` re-exports it
//! and adds the trust roots this machine holds, so callers name it as before.
//!
//! Bundle verifier — ADR 1019 Phase B Step 2D.
//!
//! Mirrors the Go side at ops/enrollment/bundle/bundle.go: CBOR map,
//! signature = ASN.1 DER ECDSA-Sig-Value over SHA-256(canonical CBOR
//! of the bundle with the "signature" field removed). CA root public keys
//! are supplied BY THE OPERATOR at runtime — nothing about any goatnet is
//! compiled into this binary.
//!
//! The Rust verifier deliberately ONLY parses the fields goat-cli
//! needs (the GoatCLIExtras nested map + lifecycle timestamps). All
//! other fields ride through opaque — they participate in the
//! signature but the Rust side never inspects them.
//!
//! Canonical re-encoding: walk the parsed CBOR Value tree, recursively
//! sort every map by bytewise-lexicographic order of encoded key
//! bytes (matches the Go side's fxamacker `SortBytewiseLexical` per
//! bundle.go's `canonicalEnc()`). For short text keys this is
//! equivalent to length-first-then-lex (since the CBOR type byte
//! 0x60+len carries the length).

use ciborium::value::Value;
use p256::ecdsa::{signature::Verifier, Signature, VerifyingKey};
use sha2::{Digest, Sha256};
use std::fmt;

/// CBOR field name carrying the id of the CA that signed the bundle.
/// Read for DIAGNOSTICS ONLY — never for authorization. It is inside the
/// signed payload, so a caller can name the signer of a bundle it cannot
/// verify, which is the difference between "wrong CA" and "you do not have
/// that goatnet's root; add it".
pub const CA_ID_KEY: &str = "ca_id";

/// Prefix on the raw signature-mismatch hint, so `bundle::parse_and_verify` can tell
/// a TRUST failure from a malformed/expired one and answer accordingly.
pub const SIG_FAIL_PREFIX: &str = "signature did not verify";

/// CBOR field name for the signature entry on EnrollmentBundle.
const SIGNATURE_KEY: &str = "signature";
/// CBOR field name for the nested GoatCLIExtras map.
const GOAT_CLI_EXTRAS_KEY: &str = "goat_cli_extras";

/// The subset of the bundle the Rust verifier needs to inspect.
/// Everything else round-trips opaque inside the canonical bytes the
/// signature covers.
#[derive(Debug, Clone)]
pub struct Bundle {
    pub device_id: String,
    pub issued_at_unix: i64,
    pub activation_deadline_unix: i64,
    pub expires_at_unix: i64,
    pub extras: GoatCliExtras,
}

/// Mirrors `bundle.GoatCLIExtras` on the Go side. All fields are
/// load-bearing for `goat profile init` — partial population is
/// rejected by `HasGoatCLIExtras` on the issuer side.
#[derive(Debug, Clone)]
pub struct GoatCliExtras {
    pub portal_endpoint: String,
    pub portal_token: Vec<u8>,
    pub router_endpoint: String,
    /// OPTIONAL onboarding-engine URL (goat-id-console). Present only on goatnets
    /// that stood up the onboard route; when absent the CLI falls back to
    /// `portal_endpoint` for `/api/onboard/*` (docs/design/onboarding-extraction-plan.md).
    pub onboard_endpoint: Option<String>,
    pub mtls_cert: Vec<u8>,
    pub mtls_key: Vec<u8>,
    pub ca_roots: Vec<u8>,
}

/// Why a bundle was refused: the text goat-cli shows as the hint of
/// `E_BUNDLE_INVALID` (`src/bundle.rs` turns it into that error).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BundleRejected {
    pub hint: String,
}

impl fmt::Display for BundleRejected {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.hint)
    }
}

impl std::error::Error for BundleRejected {}

/// Reject a file that is not a CBOR-map bundle at all, with the same wording
/// `verify_at` uses — the two must not disagree about what a
/// malformed file is. Says nothing about the signature: this runs before any
/// key is loaded, precisely so a structural fault is never dressed as a trust
/// problem.
pub fn decodes_as_a_bundle(bytes: &[u8]) -> Result<(), BundleRejected> {
    let val: Value = ciborium::de::from_reader(bytes).map_err(|e| BundleRejected {
        hint: format!("malformed CBOR: {e}"),
    })?;
    match val {
        Value::Map(_) => Ok(()),
        _ => Err(BundleRejected {
            hint: "bundle is not a CBOR map".into(),
        }),
    }
}

/// The `ca_id` a bundle names, if it carries one. Diagnostics only.
pub fn bundle_ca_id(bytes: &[u8]) -> Option<String> {
    let val: Value = ciborium::de::from_reader(bytes).ok()?;
    let entries = match val {
        Value::Map(m) => m,
        _ => return None,
    };
    match find_text_keyed(&entries, CA_ID_KEY) {
        Some(Value::Text(t)) if !t.trim().is_empty() => Some(t.trim().to_string()),
        _ => None,
    }
}

/// Verify `bytes` as a bundle signed by `verifying_key`, with its lifecycle
/// bounds checked against `now_unix`, and return the subset goat-cli
/// consumes. `bundle::parse_and_verify_with` calls this with the clock's time;
/// the fuzz target calls it with a fixed one.
pub fn verify_at(
    bytes: &[u8],
    verifying_key: &VerifyingKey,
    now_unix: i64,
) -> Result<Bundle, BundleRejected> {
    let val: Value = ciborium::de::from_reader(bytes).map_err(|e| BundleRejected {
        hint: format!("malformed CBOR: {e}"),
    })?;
    let mut entries = match val {
        Value::Map(m) => m,
        _ => {
            return Err(BundleRejected {
                hint: "bundle is not a CBOR map".into(),
            })
        }
    };

    let signature_bytes =
        take_text_keyed_bytes(&mut entries, SIGNATURE_KEY).ok_or_else(|| BundleRejected {
            hint: "bundle has no signature field".into(),
        })?;

    // Recursively sort every map in the remaining tree so the
    // re-encoded bytes match the Go side's canonical CBOR (which is
    // what the CA signed).
    sort_canonical_in_place(&mut entries);
    let mut signable = Vec::new();
    ciborium::ser::into_writer(&Value::Map(entries.clone()), &mut signable).map_err(|e| {
        BundleRejected {
            hint: format!("re-encode for verify failed: {e}"),
        }
    })?;

    let digest = Sha256::digest(&signable);
    let sig = Signature::from_der(&signature_bytes).map_err(|e| BundleRejected {
        hint: format!("signature not ASN.1 DER: {e}"),
    })?;
    verifying_key
        .verify(&signable, &sig)
        // Defensive: verify hashes msg internally; fall back to verify_prehash if needed.
        .or_else(|_| {
            use p256::ecdsa::signature::hazmat::PrehashVerifier;
            verifying_key.verify_prehash(&digest, &sig)
        })
        .map_err(|_| BundleRejected {
            // Deliberately terse and PREFIXED: parse_and_verify replaces this
            // with a message naming the signing CA once every root has been
            // tried. Reaching a user unchanged only happens via
            // bundle::parse_and_verify_with, which tests call directly.
            hint: format!("{SIG_FAIL_PREFIX} against this key"),
        })?;

    // Pull the lifecycle timestamps + goat-cli extras out of the
    // signable map. These are the only fields the verifier needs.
    let device_id = string_field(&entries, "device_id").unwrap_or_default();
    let issued_at = int_field(&entries, "issued_at").unwrap_or(0);
    // Lifecycle bounds are MANDATORY and fail-closed. Every legitimately
    // minted bundle carries a positive activation_deadline + expires_at:
    // the issuer's validateArgs enforces ttl-days>0, activation-days>0,
    // activation<=ttl (ops/enrollment/cmd/bundle-create/main.go), and the
    // Go verifier's CheckExpiry/CheckActivationDeadline have no zero
    // sentinel — a zero-value time is simply "in the past" = expired.
    // So there is NO "no expiry" bundle class. A MISSING or non-integer
    // field must therefore be REJECTED, not read as "no bound": the old
    // `unwrap_or(0)` collapsed absent/mistyped into the same 0 that the
    // gates below treated as "unbounded", installing a never-expiring
    // credential.
    // Mirror the ok_or_else fail-closed idiom the extras fields use above.
    let activation_deadline =
        int_field(&entries, "activation_deadline").ok_or_else(|| BundleRejected {
            hint: "bundle has no valid activation_deadline (field absent or non-integer)".into(),
        })?;
    let expires_at = int_field(&entries, "expires_at").ok_or_else(|| BundleRejected {
        hint: "bundle has no valid expiry (expires_at absent or non-integer)".into(),
    })?;

    let extras_map = find_text_keyed(&entries, GOAT_CLI_EXTRAS_KEY).and_then(|v| match v {
        Value::Map(m) => Some(m),
        _ => None,
    });
    let extras_map = extras_map.ok_or_else(|| BundleRejected {
        hint: "no goat-cli extras in bundle — issuer must pass --goat-cli-* flags to bundle-create"
            .into(),
    })?;

    let extras = GoatCliExtras {
        portal_endpoint: string_field(extras_map, "portal_endpoint").ok_or_else(|| {
            BundleRejected {
                hint: "goat-cli extras missing portal_endpoint".into(),
            }
        })?,
        portal_token: bytes_field(extras_map, "portal_token").ok_or_else(|| BundleRejected {
            hint: "goat-cli extras missing portal_token".into(),
        })?,
        router_endpoint: string_field(extras_map, "router_endpoint").ok_or_else(|| {
            BundleRejected {
                hint: "goat-cli extras missing router_endpoint".into(),
            }
        })?,
        // OPTIONAL — absent on goatnets without the onboard route (back-compat).
        onboard_endpoint: string_field(extras_map, "onboard_endpoint"),
        mtls_cert: bytes_field(extras_map, "mtls_cert").ok_or_else(|| BundleRejected {
            hint: "goat-cli extras missing mtls_cert".into(),
        })?,
        mtls_key: bytes_field(extras_map, "mtls_key").ok_or_else(|| BundleRejected {
            hint: "goat-cli extras missing mtls_key".into(),
        })?,
        ca_roots: bytes_field(extras_map, "ca_roots").ok_or_else(|| BundleRejected {
            hint: "goat-cli extras missing ca_roots".into(),
        })?,
    };

    // Lifecycle gates. Issuer-side `validateArgs` enforces
    // activation_days <= ttl_days so the inequalities are total. Both
    // bounds are already known-present (fail-closed parse above), so the
    // comparisons are unconditional — no `!= 0` escape hatch that would
    // let a zero/absent bound read as "never expires".
    if now_unix > expires_at {
        return Err(BundleRejected {
            hint: format!(
                "bundle expired at unix={expires_at}, now={now_unix} — re-onboard or refresh"
            ),
        });
    }
    // activation_deadline only bounds first-use; an already-installed
    // profile keeps working past it. `goat profile init` is by
    // definition first-use, so enforce here.
    if now_unix > activation_deadline {
        return Err(BundleRejected {
            hint: format!(
                "bundle activation deadline (unix={activation_deadline}) passed at now={now_unix} — operator must reissue"
            ),
        });
    }

    Ok(Bundle {
        device_id,
        issued_at_unix: issued_at,
        activation_deadline_unix: activation_deadline,
        expires_at_unix: expires_at,
        extras,
    })
}

/// Find a text-keyed entry and return a reference to its value.
fn find_text_keyed<'a>(map: &'a [(Value, Value)], key: &str) -> Option<&'a Value> {
    for (k, v) in map {
        if matches_text_key(k, key) {
            return Some(v);
        }
    }
    None
}

/// Find + remove a text-keyed byte-string entry. Returns the bytes.
fn take_text_keyed_bytes(map: &mut Vec<(Value, Value)>, key: &str) -> Option<Vec<u8>> {
    let pos = map.iter().position(|(k, _)| matches_text_key(k, key))?;
    let (_, v) = map.remove(pos);
    match v {
        Value::Bytes(b) => Some(b),
        _ => None,
    }
}

fn matches_text_key(k: &Value, want: &str) -> bool {
    matches!(k, Value::Text(s) if s == want)
}

/// Extract a text-string field from a map.
fn string_field(map: &[(Value, Value)], key: &str) -> Option<String> {
    find_text_keyed(map, key).and_then(|v| match v {
        Value::Text(s) => Some(s.clone()),
        _ => None,
    })
}

/// Extract a byte-string field from a map.
fn bytes_field(map: &[(Value, Value)], key: &str) -> Option<Vec<u8>> {
    find_text_keyed(map, key).and_then(|v| match v {
        Value::Bytes(b) => Some(b.clone()),
        _ => None,
    })
}

/// Extract a positive integer field from a map. CBOR integers can
/// arrive as Integer or as Tag(0,_)/Tag(1,_) for time values; the
/// Go side encodes time.Time as bare integer Unix seconds (see
/// wire-probe at ops/enrollment + the comment in bundle.go)
/// so we only need the Integer arm here.
fn int_field(map: &[(Value, Value)], key: &str) -> Option<i64> {
    find_text_keyed(map, key).and_then(|v| match v {
        Value::Integer(i) => i64::try_from(*i).ok(),
        _ => None,
    })
}

/// Recursively sort every CBOR Map in the value tree by bytewise-
/// lexicographic order of encoded key bytes. Matches the Go side's
/// `cbor.CanonicalEncOptions()` (`SortBytewiseLexical`).
pub fn sort_canonical_in_place(map: &mut [(Value, Value)]) {
    for (_, v) in map.iter_mut() {
        sort_value_in_place(v);
    }
    map.sort_by_cached_key(|(k, _)| encoded_key_bytes(k));
}

fn sort_value_in_place(v: &mut Value) {
    match v {
        Value::Map(m) => sort_canonical_in_place(m),
        Value::Array(arr) => {
            for item in arr.iter_mut() {
                sort_value_in_place(item);
            }
        }
        _ => {}
    }
}

/// Encode a single CBOR key into its byte form for the sort key.
/// `into_writer` is infallible for primitive Value kinds; we panic
/// on serialization failure because that'd be a ciborium bug.
fn encoded_key_bytes(k: &Value) -> Vec<u8> {
    let mut out = Vec::new();
    ciborium::ser::into_writer(k, &mut out).expect("encoding a CBOR key is infallible");
    out
}
