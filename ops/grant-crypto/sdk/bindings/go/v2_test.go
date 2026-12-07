package grantcrypto_test

import (
	"encoding/base64"
	"encoding/json"
	"errors"
	"os"
	"testing"

	gc "github.com/usareur-af/goatcore/ops/grant-crypto/sdk/bindings/go"
)

// The suite v2 fixture the Go reference writes: one bundle with a v1 slot ("classic")
// and a v2 slot ("hybrid"), and an envelope of each suite label.
const v2FixturePath = "../../../envelope/testdata/v2-fixture.json"

type v2Fixture struct {
	HybridSeed   string          `json:"hybrid_seed"`
	ClassicP256  string          `json:"classic_p256_scalar"`
	Keyexpr      string          `json:"keyexpr"`
	Plaintext    string          `json:"plaintext"`
	Bundle       json.RawMessage `json:"bundle"`
	EnvelopeV1   json.RawMessage `json:"envelope_v1"`
	EnvelopeV2   json.RawMessage `json:"envelope_v2"`
	seed, scalar []byte
}

func loadV2Fixture(t *testing.T) *v2Fixture {
	t.Helper()
	b, err := os.ReadFile(v2FixturePath)
	if err != nil {
		t.Fatal(err)
	}
	var f v2Fixture
	if err := json.Unmarshal(b, &f); err != nil {
		t.Fatal(err)
	}
	if f.seed, err = base64.StdEncoding.DecodeString(f.HybridSeed); err != nil {
		t.Fatal(err)
	}
	if f.scalar, err = base64.StdEncoding.DecodeString(f.ClassicP256); err != nil {
		t.Fatal(err)
	}
	return &f
}

// The hybrid member has no P-256 key of its own in the fixture; the classic scalar
// stands in (a v2 slot never uses it).
func v2Identity(t *testing.T, f *v2Fixture, member string, hybrid bool) *gc.Identity {
	t.Helper()
	id, err := gc.NewIdentity(member, f.scalar)
	if err != nil {
		t.Fatal(err)
	}
	if hybrid {
		if err := id.SetHybrid(f.seed); err != nil {
			t.Fatal(err)
		}
	}
	return id
}

func TestV2MixedBundleBothMembersOpenBothEnvelopes(t *testing.T) {
	f := loadV2Fixture(t)
	for _, c := range []struct {
		member string
		hybrid bool
	}{{"classic", false}, {"hybrid", true}} {
		id := v2Identity(t, f, c.member, c.hybrid)
		ks, err := gc.NewKeyStore()
		if err != nil {
			t.Fatal(err)
		}
		had, err := ks.Admit(id, f.Bundle)
		if err != nil || !had {
			t.Fatalf("%s admit: had=%v err=%v", c.member, had, err)
		}
		for name, env := range map[string]json.RawMessage{"v1": f.EnvelopeV1, "v2": f.EnvelopeV2} {
			pt, err := ks.Open(f.Keyexpr, env)
			if err != nil || string(pt) != f.Plaintext {
				t.Fatalf("%s opens %s envelope: %q %v", c.member, name, pt, err)
			}
		}
		_ = ks.Close()
		_ = id.Close()
	}
}

func TestV2SlotWithoutHybridKeyDoesNotOpen(t *testing.T) {
	f := loadV2Fixture(t)
	id := v2Identity(t, f, "hybrid", false)
	defer func() { _ = id.Close() }()
	ks, err := gc.NewKeyStore()
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = ks.Close() }()
	if _, err := ks.Admit(id, f.Bundle); !errors.Is(err, gc.ErrUnwrap) {
		t.Fatalf("admit without the hybrid key: %v, want gc.ErrUnwrap", err)
	}
}

func TestV2HybridMemberAcquiresAndSeals(t *testing.T) {
	f := loadV2Fixture(t)
	id := v2Identity(t, f, "hybrid", true)
	defer func() { _ = id.Close() }()
	bundles := append(append([]byte("["), f.Bundle...), ']')
	sk, err := gc.AcquireStreamKey(bundles, "fixture-rs", id)
	if err != nil {
		t.Fatal(err)
	}
	env, err := sk.Seal(f.Keyexpr, []byte("sealed by a hybrid member"))
	_ = sk.Close()
	if err != nil {
		t.Fatal(err)
	}
	classic := v2Identity(t, f, "classic", false)
	defer func() { _ = classic.Close() }()
	ks, err := gc.NewKeyStore()
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = ks.Close() }()
	if _, err := ks.Admit(classic, f.Bundle); err != nil {
		t.Fatal(err)
	}
	pt, err := ks.Open(f.Keyexpr, env)
	if err != nil || string(pt) != "sealed by a hybrid member" {
		t.Fatalf("classic opens the hybrid member's seal: %q %v", pt, err)
	}
}

func TestV2SetHybridChecksLength(t *testing.T) {
	f := loadV2Fixture(t)
	id := v2Identity(t, f, "hybrid", false)
	defer func() { _ = id.Close() }()
	if err := id.SetHybrid(make([]byte, 31)); !errors.Is(err, gc.ErrBadSeed) || !errors.Is(err, gc.ErrMalformed) {
		t.Fatalf("31-byte seed: %v", err)
	}
}
