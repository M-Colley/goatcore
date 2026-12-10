package api

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/config"
)

// A Config built without its key store compares the token against the env
// map. A value in the verifier form is never an env key, so it authenticates
// nothing there, not even the verifier string itself (review of the verifier
// lines).
func TestResolvePrincipal_VerifierShapedLiteralKeyAuthenticatesNothing(t *testing.T) {
	sum := sha256.Sum256([]byte("op_x"))
	v := "sha256=" + hex.EncodeToString(sum[:])
	s := authTestServer(t, &config.Config{OperatorAPIKeys: map[string]string{"bob": v}})
	for _, tok := range []string{v, "op_x"} {
		p, err := s.resolvePrincipal(context.Background(), tok)
		if err == nil && p != nil && p.Operator {
			t.Fatalf("token %q authenticated as %q", tok, p.Actor)
		}
	}
}
