package kratos

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

// A mint sends the recovery lifespan as expires_in, in a form Kratos parses.
func TestMintRecoveryLinkSendsExpiresIn(t *testing.T) {
	var got map[string]interface{}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewDecoder(r.Body).Decode(&got)
		_, _ = w.Write([]byte(`{"recovery_link":"l","recovery_code":"c","expires_at":"2030-01-01T00:00:00Z"}`))
	}))
	defer srv.Close()
	if _, err := NewClient(srv.URL).MintRecoveryLink(context.Background(), "id-1", 24*time.Hour); err != nil {
		t.Fatal(err)
	}
	s, _ := got["expires_in"].(string)
	d, err := time.ParseDuration(s)
	if err != nil || d != 24*time.Hour || got["identity_id"] != "id-1" {
		t.Fatalf("body %v (expires_in %q parses to %v, %v)", got, s, d, err)
	}
}
