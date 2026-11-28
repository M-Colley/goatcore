//! `goat pub --sign` and `goat sub --provenance` (ADR 1251, design
//! docs/design/pod-carriage-and-provenance.md §3 and §7.2). The format,
//! signing and verification live in the `goat-provenance` crate; this module
//! connects them to the active profile.

use crate::profile::Profile;
use goat_provenance::{Grade, SignedGrade, Signer, TrustRoots, Verifier};

/// Sign `payload` for `key` with the profile's leaf key (device-signed), make
/// sure the profile's certificate is published on `<anchor>/_goat/prov/cert`,
/// and return the attachment bytes.
pub async fn sign_for_pub(
    profile: &Profile,
    session: &zenoh::Session,
    key: &str,
    payload: &[u8],
) -> anyhow::Result<Vec<u8>> {
    let signer = Signer::from_files(&profile.cert_path(), &profile.key_path()).map_err(|e| {
        anyhow::anyhow!("--sign: this profile's certificate cannot sign provenance: {e}")
    })?;
    let prov = goat_provenance::sign(
        &signer,
        SignedGrade::DeviceSigned,
        &signer.anchor,
        key,
        payload,
        None,
    )
    .map_err(|e| anyhow::anyhow!("--sign: {e}"))?;
    let attachment =
        goat_provenance::attach(None, &prov).map_err(|e| anyhow::anyhow!("--sign: {e}"))?;
    match goat_provenance::publish_cert(session, &signer).await {
        Ok(true) => eprintln!(
            "provenance: published your certificate on `{}`",
            goat_provenance::cert_key(&signer.anchor)
        ),
        Ok(false) => {}
        // The sample is still signed; until the certificate is readable,
        // subscribers grade it INVALID (signer certificate not found).
        Err(e) => eprintln!("provenance: ⚠ could not publish your certificate: {e}"),
    }
    eprintln!("provenance: device-signed by {}", signer.cn);
    Ok(attachment)
}

/// A verifier that trusts the profile's goatnet CA roots.
pub fn verifier_for(profile: &Profile, session: &zenoh::Session) -> anyhow::Result<Verifier> {
    let roots = TrustRoots::from_file(&profile.ca_roots_path())
        .map_err(|e| anyhow::anyhow!("--provenance: goatnet CA roots: {e}"))?;
    Ok(Verifier::new(session.clone(), roots))
}

/// The displayed key with its grade: `<key> [<grade>]`.
pub fn with_grade(shown_key: &str, grade: &Grade) -> String {
    format!("{shown_key} [{}]", grade.label())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_grade_follows_the_key() {
        assert_eq!(with_grade("acme/x", &Grade::Unsigned), "acme/x [unsigned]");
        assert_eq!(
            with_grade(
                "acme/x",
                &Grade::Invalid("signature does not verify".into())
            ),
            "acme/x [INVALID: signature does not verify]"
        );
    }
}
