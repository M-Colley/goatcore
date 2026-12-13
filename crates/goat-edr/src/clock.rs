//! Time and identifiers without a date library: RFC 3339 UTC text from a Unix
//! time, and ULIDs from the clock and `/dev/urandom`.

use std::fs::File;
use std::io::Read;
use std::time::{SystemTime, UNIX_EPOCH};

/// Seconds and nanoseconds since the Unix epoch, now.
pub fn now() -> (i64, u32) {
    match SystemTime::now().duration_since(UNIX_EPOCH) {
        Ok(d) => (d.as_secs() as i64, d.subsec_nanos()),
        Err(_) => (0, 0),
    }
}

/// Year, month, day from days since 1970-01-01 (H. Hinnant's civil_from_days).
fn civil_from_days(days: i64) -> (i64, u32, u32) {
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let month = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    let year = yoe + era * 400 + i64::from(month <= 2);
    (year, month, day)
}

/// `YYYY-MM-DDTHH:MM:SS.nnnnnnnnnZ` for a Unix time.
pub fn rfc3339(secs: i64, nanos: u32) -> String {
    let (y, mo, d) = civil_from_days(secs.div_euclid(86_400));
    let sod = secs.rem_euclid(86_400);
    format!(
        "{y:04}-{mo:02}-{d:02}T{:02}:{:02}:{:02}.{nanos:09}Z",
        sod / 3600,
        (sod % 3600) / 60,
        sod % 60
    )
}

/// True when `s` is RFC 3339 in UTC as the schema's `time` pattern reads it.
pub fn is_rfc3339_utc(s: &str) -> bool {
    let b = s.as_bytes();
    if b.len() < 20 || b[b.len() - 1] != b'Z' {
        return false;
    }
    let digits = |r: std::ops::Range<usize>| b[r].iter().all(u8::is_ascii_digit);
    let shape = digits(0..4)
        && b[4] == b'-'
        && digits(5..7)
        && b[7] == b'-'
        && digits(8..10)
        && b[10] == b'T'
        && digits(11..13)
        && b[13] == b':'
        && digits(14..16)
        && b[16] == b':'
        && digits(17..19);
    if !shape {
        return false;
    }
    let frac = &b[19..b.len() - 1];
    frac.is_empty()
        || (frac[0] == b'.'
            && (2..=10).contains(&frac.len())
            && frac[1..].iter().all(u8::is_ascii_digit))
}

const CROCKFORD: &[u8; 32] = b"0123456789ABCDEFGHJKMNPQRSTVWXYZ";

/// A ULID: 48 bits of milliseconds since the epoch, 80 random bits.
pub fn ulid(millis: u64, random: [u8; 10]) -> String {
    let mut n: u128 = u128::from(millis & 0xFFFF_FFFF_FFFF) << 80;
    for (i, b) in random.iter().enumerate() {
        n |= u128::from(*b) << (8 * (9 - i));
    }
    (0..26)
        .rev()
        .map(|i| CROCKFORD[((n >> (5 * i)) & 0x1F) as usize] as char)
        .collect()
}

/// Random bytes for identifiers, read from `/dev/urandom`.
pub struct Ids {
    urandom: Option<File>,
    fallback: u64,
}

impl Ids {
    pub fn new() -> Self {
        Ids {
            urandom: File::open("/dev/urandom").ok(),
            fallback: 0,
        }
    }

    /// A new ULID for now.
    pub fn new_id(&mut self) -> String {
        let (s, ns) = now();
        let millis = (s.max(0) as u64) * 1000 + u64::from(ns / 1_000_000);
        let mut r = [0u8; 10];
        let read = self
            .urandom
            .as_mut()
            .map(|f| f.read_exact(&mut r).is_ok())
            .unwrap_or(false);
        if !read {
            // No urandom: still unique within this process, from a counter and the clock.
            self.fallback += 1;
            r[..8].copy_from_slice(&(self.fallback ^ u64::from(ns)).to_be_bytes());
        }
        ulid(millis, r)
    }
}

impl Default for Ids {
    fn default() -> Self {
        Self::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats_known_instants() {
        assert_eq!(rfc3339(0, 0), "1970-01-01T00:00:00.000000000Z");
        assert_eq!(rfc3339(1_767_225_600, 5), "2026-01-01T00:00:00.000000005Z");
        assert_eq!(rfc3339(951_782_400, 0), "2000-02-29T00:00:00.000000000Z");
        assert_eq!(rfc3339(4_107_542_399, 0), "2100-02-28T23:59:59.000000000Z");
        assert_eq!(rfc3339(-1, 0), "1969-12-31T23:59:59.000000000Z");
    }

    #[test]
    fn reads_the_schema_time_shape() {
        assert!(is_rfc3339_utc("2026-01-01T00:00:00Z"));
        assert!(is_rfc3339_utc("2026-01-01T00:00:00.123456789Z"));
        assert!(!is_rfc3339_utc("2026-01-01T00:00:00.1234567890Z"));
        assert!(!is_rfc3339_utc("2026-01-01T00:00:00+00:00"));
        assert!(!is_rfc3339_utc("2026-01-01 00:00:00Z"));
        assert!(!is_rfc3339_utc("2026-01-01T00:00:00.Z"));
    }

    #[test]
    fn ulid_is_crockford_and_time_ordered() {
        let a = ulid(0, [0; 10]);
        assert_eq!(a, "0".repeat(26));
        let b = ulid(1_767_225_600_000, [0xFF; 10]);
        assert_eq!(b.len(), 26);
        assert!(b.ends_with("ZZZZZZZZZZZZZZZZ"));
        assert!(b.chars().all(|c| CROCKFORD.contains(&(c as u8))));
        assert!(ulid(1, [0; 10]) > ulid(0, [0xFF; 10]));
        let mut ids = Ids::new();
        assert_ne!(ids.new_id(), ids.new_id());
    }
}
