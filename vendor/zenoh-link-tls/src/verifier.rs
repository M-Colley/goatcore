//
// Copyright (c) 2023 ZettaScale Technology
//
// This program and the accompanying materials are made available under the
// terms of the Eclipse Public License 2.0 which is available at
// http://www.eclipse.org/legal/epl-2.0, or the Apache License, Version 2.0
// which is available at https://www.apache.org/licenses/LICENSE-2.0.
//
// SPDX-License-Identifier: EPL-2.0 OR Apache-2.0
//
// Contributors:
//   ZettaScale Zenoh Team, <zenoh@zettascale.tech>
//
//! A server certificate verifier that checks the chain to a trusted root and the
//! handshake signatures, and accepts any server name. It replaces
//! `zenoh_link_commons::tls::WebPkiVerifierAnyServerName`, which verifies with
//! `ring` whatever provider the process installed. This one takes its signature
//! algorithms from the process-default `CryptoProvider`, so a process that
//! installs a FIPS provider verifies in that module. With no provider installed it
//! refuses, so it never falls back to `ring` unseen; the link code installs `ring`
//! as the default before it builds a client, so a process that installs nothing
//! verifies with `ring`, as upstream does.
use std::sync::Arc;

use rustls::{
    client::{
        danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier},
        verify_server_cert_signed_by_trust_anchor,
    },
    crypto::{verify_tls12_signature, verify_tls13_signature, CryptoProvider},
    pki_types::{CertificateDer, ServerName, UnixTime},
    server::ParsedCertificate,
    DigitallySignedStruct, RootCertStore, SignatureScheme,
};

/// Verifies that the server certificate chains to a trusted root and is valid
/// now, with any server name; signatures use the process-default provider.
#[derive(Debug)]
pub struct AnyServerNameVerifier {
    roots: RootCertStore,
    provider: Arc<CryptoProvider>,
}

impl AnyServerNameVerifier {
    /// A verifier for `roots` that uses the process-default `CryptoProvider` as
    /// installed when it is built; `Err` when no provider is installed.
    pub fn new(roots: RootCertStore) -> Result<Self, NoDefaultProvider> {
        let provider = CryptoProvider::get_default()
            .cloned()
            .ok_or(NoDefaultProvider)?;
        Ok(Self { roots, provider })
    }
}

/// No process-default `CryptoProvider` was installed when the verifier was built.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct NoDefaultProvider;

impl std::fmt::Display for NoDefaultProvider {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("no process-default rustls CryptoProvider is installed")
    }
}

impl ServerCertVerifier for AnyServerNameVerifier {
    fn verify_server_cert(
        &self,
        end_entity: &CertificateDer<'_>,
        intermediates: &[CertificateDer<'_>],
        _server_name: &ServerName<'_>,
        _ocsp_response: &[u8],
        now: UnixTime,
    ) -> Result<ServerCertVerified, rustls::Error> {
        let cert = ParsedCertificate::try_from(end_entity)?;
        verify_server_cert_signed_by_trust_anchor(
            &cert,
            &self.roots,
            intermediates,
            now,
            self.provider.signature_verification_algorithms.all,
        )?;
        Ok(ServerCertVerified::assertion())
    }

    fn verify_tls12_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        verify_tls12_signature(
            message,
            cert,
            dss,
            &self.provider.signature_verification_algorithms,
        )
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        verify_tls13_signature(
            message,
            cert,
            dss,
            &self.provider.signature_verification_algorithms,
        )
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.provider
            .signature_verification_algorithms
            .supported_schemes()
    }
}
