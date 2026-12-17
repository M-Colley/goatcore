package handlers

import (
	"strings"
	"testing"
	"time"
)

// The notice names the account, who made the code, who approved it and when
// it expires, and carries nothing that could be the code.
func TestRecoveryMintNoticeEmail(t *testing.T) {
	at := time.Date(2026, 12, 10, 14, 5, 0, 0, time.UTC)
	subject, body := recoveryMintNoticeEmail("u@example.org", "pa@example.org", "pa2@example.org", mintReasonAdmin, at, at.Add(24*time.Hour))
	if subject == "" {
		t.Fatal("no subject")
	}
	for _, want := range []string{"u@example.org", "by pa@example.org", "pa2@example.org approved it", "did not ask for a new code", "2026-12-10 14:05 UTC", "2026-12-11 14:05 UTC", "does not carry the code"} {
		if !strings.Contains(body, want) {
			t.Fatalf("body lacks %q:\n%s", want, body)
		}
	}
	_, body = recoveryMintNoticeEmail("u@example.org", "pa@example.org", "", mintReasonAdmin, at, at.Add(time.Hour))
	if strings.Contains(body, "approved it") {
		t.Fatalf("an unapproved mint names an approver:\n%s", body)
	}
}

// A first sign-in reads as one, and a process minter is named in words, never
// by its placeholder.
func TestRecoveryMintNoticeEmailFirstSignIn(t *testing.T) {
	at := time.Date(2026, 12, 10, 14, 5, 0, 0, time.UTC)
	for _, tc := range []struct{ minter, reason, want string }{
		{"<invite-redemption>", mintReasonInvite, "when the invitation was accepted"},
		{"<onboarding-welcome>", mintReasonWelcome, "for the onboarding welcome package"},
		{"iam@example.org", mintReasonCreated, "by iam@example.org"},
	} {
		subject, body := recoveryMintNoticeEmail("u@example.org", tc.minter, "", tc.reason, at, at.Add(time.Hour))
		if !strings.Contains(subject, "first sign-in") || !strings.Contains(body, tc.want) || !strings.Contains(body, "not expecting to join") {
			t.Fatalf("%s: %q\n%s", tc.minter, subject, body)
		}
		if strings.Contains(body, "<") || strings.Contains(body, "did not ask for a new code") {
			t.Fatalf("%s: placeholder or re-bind wording:\n%s", tc.minter, body)
		}
	}
}
