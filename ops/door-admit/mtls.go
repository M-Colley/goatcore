// SPDX-License-Identifier: Apache-2.0

package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"net"
	"os"
	"slices"
)

// Key-exchange groups (ADR 1305 decision 1): a mutual-TLS hop that claims FIPS
// neither offers nor accepts X25519MLKEM768 or X25519, which the Go Cryptographic
// Module does not approve. The listener accepts SecP256r1MLKEM768 (ECDH P-256
// with ML-KEM-768), then P-256 and P-384; a client that offers X25519MLKEM768
// first is asked again (HelloRetryRequest) for one of these. The client side
// offers SecP256r1MLKEM768, then P-256.
var (
	serverGroups = []tls.CurveID{tls.SecP256r1MLKEM768, tls.CurveP256, tls.CurveP384}
	clientGroups = []tls.CurveID{tls.SecP256r1MLKEM768, tls.CurveP256}
)

// svid names the files spiffe-helper writes and rotates in place: this workload's
// X.509-SVID, its key, and the SPIRE trust bundle. They are read again for every
// handshake, because an SVID lives about an hour.
type svid struct {
	cert, key, bundle string
}

func (s svid) load() (tls.Certificate, *x509.CertPool, error) {
	cert, err := tls.LoadX509KeyPair(s.cert, s.key)
	if err != nil {
		return tls.Certificate{}, nil, fmt.Errorf("load SVID %s: %w", s.cert, err)
	}
	pem, err := os.ReadFile(s.bundle)
	if err != nil {
		return tls.Certificate{}, nil, fmt.Errorf("read trust bundle: %w", err)
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(pem) {
		return tls.Certificate{}, nil, fmt.Errorf("trust bundle %s holds no certificate", s.bundle)
	}
	return cert, pool, nil
}

// peerIDIn checks that the verified peer certificate carries one of the SPIFFE IDs.
func peerIDIn(allowed []string) func(tls.ConnectionState) error {
	return func(cs tls.ConnectionState) error {
		if len(cs.VerifiedChains) == 0 || len(cs.VerifiedChains[0]) == 0 {
			return errors.New("peer certificate not verified")
		}
		var got []string
		for _, u := range cs.VerifiedChains[0][0].URIs {
			if slices.Contains(allowed, u.String()) {
				return nil
			}
			got = append(got, u.String())
		}
		return fmt.Errorf("peer SPIFFE ID %v is not one of %v", got, allowed)
	}
}

// serverTLS is the listener's configuration: TLS 1.3, this workload's SVID, and a
// client certificate that chains to the SPIRE bundle and names an allowed SPIFFE ID.
func serverTLS(s svid, allowedClients []string) (*tls.Config, error) {
	if len(allowedClients) == 0 {
		return nil, errors.New("no client SPIFFE ID is allowed: set --allow-client-id")
	}
	build := func() (*tls.Config, error) {
		cert, pool, err := s.load()
		if err != nil {
			return nil, err
		}
		return &tls.Config{
			MinVersion:       tls.VersionTLS13,
			Certificates:     []tls.Certificate{cert},
			ClientAuth:       tls.RequireAndVerifyClientCert,
			ClientCAs:        pool,
			CurvePreferences: serverGroups,
			VerifyConnection: peerIDIn(allowedClients),
		}, nil
	}
	base, err := build()
	if err != nil {
		return nil, err
	}
	base.GetConfigForClient = func(*tls.ClientHelloInfo) (*tls.Config, error) { return build() }
	return base, nil
}

// upstreamDialTLS dials the upstream over TLS 1.3 with this workload's SVID as the
// client certificate. The upstream's certificate must chain to the SPIRE bundle,
// carry serverName as a DNS name (SPIRE writes an entry's DNS names into its SVID),
// and name upstreamID as its SPIFFE ID.
func upstreamDialTLS(s svid, serverName, upstreamID string, dialer *net.Dialer) (func(ctx context.Context, network, addr string) (net.Conn, error), error) {
	if serverName == "" || upstreamID == "" {
		return nil, errors.New("an https upstream needs --upstream-server-name and --upstream-spiffe-id")
	}
	if _, _, err := s.load(); err != nil {
		return nil, err
	}
	return func(ctx context.Context, network, addr string) (net.Conn, error) {
		cert, pool, err := s.load()
		if err != nil {
			return nil, err
		}
		d := tls.Dialer{NetDialer: dialer, Config: &tls.Config{
			MinVersion:       tls.VersionTLS13,
			Certificates:     []tls.Certificate{cert},
			RootCAs:          pool,
			ServerName:       serverName,
			CurvePreferences: clientGroups,
			VerifyConnection: peerIDIn([]string{upstreamID}),
		}}
		return d.DialContext(ctx, network, addr)
	}, nil
}
