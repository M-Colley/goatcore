//! Line coverage of a program that a test starts with a cleared environment.
//! goat-cli's tests include this file too.

/// The variable that tells an instrumented program where to write its line
/// counts, when this test runs under cargo-llvm-cov. A child without it writes
/// `default_*.profraw` in its working directory instead, and the lines it ran
/// read as not covered: follow every `env_clear()` with
/// `.envs(coverage::profile())`.
pub fn profile() -> Option<(&'static str, std::ffi::OsString)> {
    const NAME: &str = "LLVM_PROFILE_FILE";
    Some((NAME, std::env::var_os(NAME)?))
}
