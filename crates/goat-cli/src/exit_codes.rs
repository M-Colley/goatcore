// Documented, stable exit codes per docs/design/goat-cli.md
// "Error UX — informative, structural, ZTOL-aware" §Exit codes.
// CI scripts grep on these; changing a value is a breaking change.

pub const EXIT_SUCCESS: i32 = 0;
pub const EXIT_GENERIC: i32 = 1;
pub const EXIT_USAGE: i32 = 2;
pub const EXIT_PROFILE: i32 = 3;
pub const EXIT_PORTAL: i32 = 4;
pub const EXIT_OFF_MESH: i32 = 5;
pub const EXIT_CERT: i32 = 6;
/// The portal answered HTTP 404: the thing named is not registered (#2087).
pub const EXIT_PORTAL_NOT_FOUND: i32 = 7;
/// The portal answered HTTP 429: rate-limited; retrying later can succeed.
pub const EXIT_PORTAL_RATE_LIMITED: i32 = 8;
/// The portal answered HTTP 5xx: it is up and failed on its own side.
pub const EXIT_PORTAL_SERVER_ERROR: i32 = 9;

// `goat federate` exits with goat-federation's own codes 20 to 24
// (`goat_federation::verbs::EXIT_FED_*`, docs/design/federation-package-spec.md).

/// Listed in docs/design/goat-cli-error-codes.md; no goat command exits with it yet.
#[allow(dead_code)]
pub const EXIT_TIMEOUT: i32 = 124;
pub const EXIT_SIGINT: i32 = 130;
