package kratos

import (
	"encoding/json"
	"testing"
	"time"
)

// The reduced credential keeps when each passwordless key was added, and
// nothing of a second-factor key.
func TestCredentialKeepsPasswordlessAddedAt(t *testing.T) {
	var c Credential
	if err := json.Unmarshal([]byte(`{"config":{"credentials":[
		{"id":"a","is_passwordless":true,"added_at":"2026-12-10T10:00:00Z","public_key":"x"},
		{"id":"b","is_passwordless":false,"added_at":"2026-12-10T11:00:00Z"}]}}`), &c); err != nil {
		t.Fatal(err)
	}
	if c.EnrolledKeys != 2 || len(c.PasswordlessAddedAt) != 1 || !c.PasswordlessAddedAt[0].Equal(time.Date(2026, 12, 10, 10, 0, 0, 0, time.UTC)) {
		t.Fatalf("%+v", c)
	}
}
