//! A `fips` build reports the AWS-LC FIPS module active at startup: the gate
//! `grant-keyd` runs before it signs or wraps anything passes and names the module.
#![cfg(feature = "fips")]

#[test]
fn fips_build_reports_the_module_active() {
    let line = grant_keyd::fips_gate()
        .expect("the module must be in FIPS mode")
        .expect("a fips build has a gate");
    assert_eq!(
        line,
        "grant-keyd: cryptography runs in AWS-LC FIPS 3.1.0, FIPS mode active"
    );
    let s = grant_crypto::fips_status();
    assert!(s.active, "{s:?}");
}
