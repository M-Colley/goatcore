// Native Go fuzz target for the enrolment bundle reader (ADR 1314). Whoever
// hands a machine a bundle controls these bytes, and Unmarshal reads them
// before any signature is checked.
//
// `go test` runs the target on its seeds in testdata/fuzz/FuzzBundle/, where a
// crash input is committed with its fix. Long runs:
// `go test -run '^$' -fuzz=FuzzBundle -fuzztime=60s ./bundle/` on a build host.

package bundle

import (
	"bytes"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"errors"
	"testing"
	"time"
)

// FuzzBundle parses the input with Unmarshal and, for every bundle it
// accepts, checks:
//   - Verify rejects it under a CA key the input cannot have signed with;
//   - its canonical encoding is stable: Marshal, Unmarshal, Marshal gives
//     the same bytes, so a signed bundle still verifies after transport;
//   - signed by that CA, it verifies, and still verifies after a
//     Marshal/Unmarshal round trip;
//   - CheckExpiry, CheckActivationDeadline and CheckCPDeviceKeypair return
//     their own error, and only when the rule they state is broken; the two
//     deadline checks are tried at a fixed now and on either side of the
//     bundle's own deadline.
func FuzzBundle(f *testing.F) {
	priv, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		f.Fatalf("generate ecdsa P-256: %v", err)
	}
	pub := &priv.PublicKey
	sign := func(msg []byte) ([]byte, error) {
		digest := sha256.Sum256(msg)
		return ecdsa.SignASN1(rand.Reader, priv, digest[:])
	}
	now := time.Date(2026, 5, 1, 0, 0, 0, 0, time.UTC)

	f.Fuzz(func(t *testing.T, data []byte) {
		b, err := Unmarshal(data)
		if err != nil {
			return
		}
		if err := b.Verify(pub); err == nil {
			t.Fatalf("Verify accepted a bundle this run's CA key never signed")
		}

		enc, err := b.Marshal()
		if err != nil {
			t.Fatalf("Marshal of a bundle Unmarshal accepted: %v", err)
		}
		again, err := Unmarshal(enc)
		if err != nil {
			t.Fatalf("Unmarshal of Marshal's output failed: %v", err)
		}
		enc2, err := again.Marshal()
		if err != nil {
			t.Fatalf("second Marshal failed: %v", err)
		}
		if !bytes.Equal(enc, enc2) {
			t.Fatalf("canonical encoding not stable across a round trip:\n%x\n%x", enc, enc2)
		}

		if err := again.Sign(sign); err != nil {
			t.Fatalf("Sign: %v", err)
		}
		if err := again.Verify(pub); err != nil {
			t.Fatalf("Verify of a bundle just signed: %v", err)
		}
		signed, err := again.Marshal()
		if err != nil {
			t.Fatalf("Marshal of a signed bundle: %v", err)
		}
		received, err := Unmarshal(signed)
		if err != nil {
			t.Fatalf("Unmarshal of a signed bundle: %v", err)
		}
		if err := received.Verify(pub); err != nil {
			t.Fatalf("signed bundle no longer verifies after a round trip: %v", err)
		}

		for _, at := range around(now, b.ExpiresAt) {
			if err := b.CheckExpiry(at); (err != nil) != at.After(b.ExpiresAt) || (err != nil && !errors.Is(err, ErrExpired)) {
				t.Fatalf("CheckExpiry(%s) with expires_at %s: %v", at.Format(time.RFC3339Nano), b.ExpiresAt.Format(time.RFC3339Nano), err)
			}
		}
		for _, at := range around(now, b.ActivationDeadline) {
			if err := b.CheckActivationDeadline(at); (err != nil) != at.After(b.ActivationDeadline) || (err != nil && !errors.Is(err, ErrActivationDeadlinePassed)) {
				t.Fatalf("CheckActivationDeadline(%s) with activation_deadline %s: %v", at.Format(time.RFC3339Nano), b.ActivationDeadline.Format(time.RFC3339Nano), err)
			}
		}
		unpaired := (len(b.CPDevicePubkey) > 0) != (len(b.CPDevicePrivkey) > 0)
		if err := b.CheckCPDeviceKeypair(); (err != nil) != unpaired || (err != nil && !errors.Is(err, ErrCPDeviceKeypairUnpaired)) {
			t.Fatalf("CheckCPDeviceKeypair with pub %d bytes, priv %d bytes: %v", len(b.CPDevicePubkey), len(b.CPDevicePrivkey), err)
		}
	})
}

// around returns the instants a deadline check is tried at: a fixed now, and
// one nanosecond before, at and after the bundle's own deadline, so a check
// that moves the boundary in either direction fails on every accepted input.
func around(now, deadline time.Time) []time.Time {
	return []time.Time{now, deadline.Add(-time.Nanosecond), deadline, deadline.Add(time.Nanosecond)}
}
