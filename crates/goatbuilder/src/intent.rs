//! The intent artifact as text (IntentV1, intent.py): its canonical JSON, its
//! content hash, the read of a committed generation, and the render that
//! attaches the generation identity and history. pins.rs reads and writes the
//! files and re-exports these. Fuzzed by `fuzz/` target `intent`, beside the
//! second implementation in ops/consistency/rust/goat-consistency.

use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

use crate::pins_table::py_str;

/// The fields the content hash is computed without.
pub const UNHASHED: [&str; 3] = ["serial", "generated_at", "content_hash"];
/// How many predecessor generations the artifact carries identity for.
pub const HISTORY_DEPTH: usize = 10;

/// THE serialization contract: keys sorted, two-space indent, UTF-8, one
/// trailing newline — CF-5 signs SHA-256 over these exact bytes.
pub fn canonical_json(v: &Value) -> String {
    let mut out = String::new();
    write_canonical(v, 0, &mut out);
    out.push('\n');
    out
}

fn write_canonical(v: &Value, depth: usize, out: &mut String) {
    let pad = |n: usize| "  ".repeat(n);
    match v {
        Value::Object(m) if !m.is_empty() => {
            let mut keys: Vec<&String> = m.keys().collect();
            keys.sort();
            out.push_str("{\n");
            for (i, k) in keys.iter().enumerate() {
                out.push_str(&pad(depth + 1));
                out.push_str(&serde_json::to_string(k).unwrap_or_default());
                out.push_str(": ");
                write_canonical(&m[*k], depth + 1, out);
                if i + 1 < keys.len() {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&pad(depth));
            out.push('}');
        }
        Value::Object(_) => out.push_str("{}"),
        Value::Array(a) if !a.is_empty() => {
            out.push_str("[\n");
            for (i, x) in a.iter().enumerate() {
                out.push_str(&pad(depth + 1));
                write_canonical(x, depth + 1, out);
                if i + 1 < a.len() {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&pad(depth));
            out.push(']');
        }
        Value::Array(_) => out.push_str("[]"),
        other => out.push_str(&serde_json::to_string(other).unwrap_or_default()),
    }
}

pub fn sha256_of(data: &[u8]) -> String {
    let mut h = Sha256::new();
    h.update(data);
    format!("sha256:{:x}", h.finalize())
}

pub fn content_hash(body: &Map<String, Value>) -> String {
    let trimmed: Map<String, Value> = body
        .iter()
        .filter(|(k, _)| !UNHASHED.contains(&k.as_str()))
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect();
    sha256_of(canonical_json(&Value::Object(trimmed)).as_bytes())
}

/// A committed artifact's text as a JSON object, or {} when it is not one.
pub fn parse_committed(text: &str) -> Map<String, Value> {
    serde_json::from_str::<Value>(text)
        .ok()
        .and_then(|v| v.as_object().cloned())
        .unwrap_or_default()
}

fn has_identity(doc: &Map<String, Value>) -> bool {
    doc.get("serial")
        .and_then(|s| s.as_i64())
        .map(|s| s >= 1)
        .unwrap_or(false)
        && doc
            .get("content_hash")
            .and_then(|c| c.as_str())
            .map(|c| !c.is_empty())
            .unwrap_or(false)
        && doc
            .get("generated_at")
            .and_then(|c| c.as_str())
            .map(|c| !c.is_empty())
            .unwrap_or(false)
}

fn identity(doc: &Map<String, Value>) -> Value {
    json!({"serial": doc["serial"], "content_hash": doc["content_hash"], "generated_at": doc["generated_at"]})
}

fn history_of(doc: &Map<String, Value>) -> Vec<Value> {
    doc.get("history")
        .and_then(|h| h.as_array())
        .map(|a| a.iter().filter(|x| x.is_object()).cloned().collect())
        .unwrap_or_default()
}

fn succeed(committed: &Map<String, Value>) -> Vec<Value> {
    let mut tail = history_of(committed);
    if has_identity(committed) {
        tail.insert(0, identity(committed));
    }
    tail.truncate(HISTORY_DEPTH);
    tail
}

/// Attach the history tail and the generation identity. `serial` and
/// `generated_at` move ONLY when the body changes.
pub fn render_intent(
    body: &Map<String, Value>,
    committed: &Map<String, Value>,
    now: Option<&str>,
) -> (String, Map<String, Value>) {
    let mut keep = body.clone();
    keep.insert("history".into(), Value::Array(history_of(committed)));
    let mut digest = content_hash(&keep);
    let serial = committed
        .get("serial")
        .and_then(|s| s.as_i64())
        .filter(|s| *s >= 1);
    let generated_at = committed
        .get("generated_at")
        .and_then(|s| s.as_str())
        .filter(|s| !s.is_empty())
        .map(String::from);
    let unchanged = committed.get("content_hash").and_then(|c| c.as_str()) == Some(digest.as_str())
        && serial.is_some()
        && generated_at.is_some();
    let (mut doc, serial, generated_at) = if unchanged {
        (keep, serial.unwrap(), generated_at.unwrap())
    } else {
        let mut doc = body.clone();
        doc.insert("history".into(), Value::Array(succeed(committed)));
        digest = content_hash(&doc);
        // A serial with no successor in an i64 renders as 0, which the
        // schema's minimum of 1 refuses, in debug and release builds alike.
        let serial = serial.map(|s| s.checked_add(1).unwrap_or(0)).unwrap_or(1);
        let stamp = now
            .map(String::from)
            .unwrap_or_else(|| chrono::Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string());
        (doc, serial, stamp)
    };
    doc.insert("serial".into(), json!(serial));
    doc.insert("generated_at".into(), Value::String(generated_at));
    doc.insert("content_hash".into(), Value::String(digest.clone()));
    (canonical_json(&Value::Object(doc.clone())), doc)
}

pub fn self_consistent(doc: &Map<String, Value>) -> (String, String) {
    (
        doc.get("content_hash")
            .map(py_str)
            .unwrap_or_else(|| "None".into()),
        content_hash(doc),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn doc(v: Value) -> Map<String, Value> {
        v.as_object().unwrap().clone()
    }

    #[test]
    fn identity_needs_a_positive_serial_a_hash_and_a_time() {
        assert!(has_identity(&doc(
            json!({"serial": 1, "content_hash": "h", "generated_at": "t"})
        )));
        assert!(!has_identity(&doc(
            json!({"serial": 0, "content_hash": "h", "generated_at": "t"})
        )));
        assert!(!has_identity(&doc(
            json!({"serial": 1, "content_hash": "", "generated_at": "t"})
        )));
        assert!(!has_identity(&doc(
            json!({"serial": 1, "content_hash": "h", "generated_at": ""})
        )));
    }

    #[test]
    fn history_keeps_only_objects() {
        assert_eq!(
            history_of(&doc(json!({"history": [{"serial": 1}, 5]}))),
            vec![json!({"serial": 1})]
        );
    }
}
