// SPDX-License-Identifier: Apache-2.0
//! The key-exchange groups the consistency console and health meter offer on
//! their TLS links to the Zenoh router: SecP256r1MLKEM768 first,
//! X25519MLKEM768 second, then the aws-lc-rs provider's classical defaults
//! (ADR 1305 decision 5 step 2). The vendored zenoh-link-tls installs the ring
//! provider, which offers classical groups only, but ignores the error when a
//! provider is already installed and builds every client configuration from
//! the installed one. So each binary installs this provider before its first
//! `zenoh::open` on a `tls/` endpoint, and zenoh's TLS links use it.

use rustls::crypto::{aws_lc_rs, CryptoProvider};

/// The provider the router links use: aws-lc-rs, SecP256r1MLKEM768 first,
/// X25519MLKEM768 second, then the provider's classical groups. Both hybrids
/// are placed explicitly: without rustls's `prefer-post-quantum` feature the
/// default list puts X25519MLKEM768 last, and a TLS 1.3 server picks the first
/// group in the client's order that it supports.
pub fn router_link_provider() -> CryptoProvider {
    let hybrids = [
        aws_lc_rs::kx_group::SECP256R1MLKEM768,
        aws_lc_rs::kx_group::X25519MLKEM768,
    ];
    let mut provider = aws_lc_rs::default_provider();
    let classical = std::mem::take(&mut provider.kx_groups)
        .into_iter()
        .filter(|g| hybrids.iter().all(|h| h.name() != g.name()));
    provider.kx_groups = hybrids.into_iter().chain(classical).collect();
    provider
}

/// Installs [`router_link_provider`] as the process's default. Refused when
/// another provider was installed first, since zenoh's links would then offer
/// that provider's groups.
pub fn install_router_link_provider() -> Result<(), String> {
    if router_link_provider().install_default().is_ok() {
        return Ok(());
    }
    let first = CryptoProvider::get_default()
        .and_then(|p| p.kx_groups.first())
        .map(|g| g.name());
    if first == Some(aws_lc_rs::kx_group::SECP256R1MLKEM768.name()) {
        return Ok(());
    }
    Err(format!(
        "another TLS provider was installed before the router-link one (its first key-exchange group is {first:?}); the router links would not offer SecP256r1MLKEM768 first"
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use rustls::crypto::aws_lc_rs::kx_group;

    fn group_names(p: &CryptoProvider) -> Vec<String> {
        p.kx_groups
            .iter()
            .map(|g| format!("{:?}", g.name()))
            .collect()
    }

    #[test]
    fn the_hybrids_come_first_then_the_classical_groups_once_each() {
        let names = group_names(&router_link_provider());
        assert_eq!(
            names[..2],
            [
                format!("{:?}", kx_group::SECP256R1MLKEM768.name()),
                format!("{:?}", kx_group::X25519MLKEM768.name())
            ]
        );
        let mut deduped = names.clone();
        deduped.sort();
        deduped.dedup();
        assert_eq!(
            deduped.len(),
            names.len(),
            "a group is offered twice: {names:?}"
        );
        assert!(names.len() > 2, "the classical groups are kept: {names:?}");
    }

    #[test]
    fn installing_is_idempotent_and_leaves_secp256r1mlkem768_first() {
        install_router_link_provider().unwrap();
        install_router_link_provider().unwrap();
        let first = CryptoProvider::get_default()
            .and_then(|p| p.kx_groups.first())
            .map(|g| g.name());
        assert_eq!(first, Some(kx_group::SECP256R1MLKEM768.name()));
    }
}
