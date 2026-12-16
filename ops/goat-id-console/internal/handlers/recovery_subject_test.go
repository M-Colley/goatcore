package handlers

import (
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/kratos"
)

func TestClassifyRecoverySubject(t *testing.T) {
	now := time.Date(2026, 12, 10, 12, 0, 0, 0, time.UTC)
	day := 24 * time.Hour
	fresh := func(groups ...string) *kratos.Identity {
		gs := make([]interface{}, len(groups))
		for i, g := range groups {
			gs[i] = g
		}
		mp := map[string]interface{}{"groups": gs}
		return &kratos.Identity{ID: "id-1", CreatedAt: now.Add(-time.Hour), MetadataPublic: mp,
			Credentials: map[string]kratos.Credential{"webauthn": {}}}
	}
	read := func(id *kratos.Identity) recoverySubjectFacts {
		return recoverySubjectFacts{Identity: id, MintsRead: true, NetBirdRead: true, HandleRead: true}
	}
	withPassword := fresh()
	withPassword.Credentials = map[string]kratos.Credential{"password": {}}
	withKey := fresh()
	withKey.Credentials = map[string]kratos.Credential{"webauthn": {EnrolledKeys: 1}}
	withTOTP := fresh()
	withTOTP.Credentials = map[string]kratos.Credential{"totp": {}, "webauthn": {}}
	withLookup := fresh()
	withLookup.Credentials = map[string]kratos.Credential{"lookup_secret": {}}
	withUnknown := fresh()
	withUnknown.Credentials = map[string]kratos.Credential{"saml": {}}
	withCode := fresh()
	withCode.Credentials = map[string]kratos.Credential{"code": {}, "webauthn": {}}
	old := fresh()
	old.CreatedAt = now.Add(-25 * time.Hour)
	for _, tc := range []struct {
		name          string
		facts         recoverySubjectFacts
		first, priv   bool
		needsApproval bool
	}{
		{"a new identity with only the webauthn placeholder", read(fresh()), true, false, false},
		{"a password", read(withPassword), false, false, true},
		{"an enrolled passkey", read(withKey), false, false, true},
		{"TOTP left after the first factor was removed", read(withTOTP), false, false, true},
		{"lookup secrets", read(withLookup), false, false, true},
		{"a credential type the console does not know", read(withUnknown), false, false, true},
		{"only the code identifier and the webauthn placeholder", read(withCode), true, false, false},
		{"older than the lifespan, credentials removed", read(old), false, false, true},
		{"an earlier mint, credentials removed", func() recoverySubjectFacts { f := read(fresh()); f.PriorMints = 1; return f }(), false, false, true},
		{"mints unread", func() recoverySubjectFacts { f := read(fresh()); f.MintsRead = false; return f }(), false, false, true},
		{"a new administrator", read(fresh("PLATFORM-ADMIN")), true, true, true},
		{"IAM-ADMIN re-bind", read(func() *kratos.Identity { i := fresh("IAM-ADMIN"); i.Credentials = withPassword.Credentials; return i }()), false, true, true},
		{"NetBird owner", func() recoverySubjectFacts { f := read(fresh()); f.NetBirdRole = "owner"; return f }(), true, true, true},
		{"NetBird network_admin", func() recoverySubjectFacts { f := read(fresh()); f.NetBirdRole = "network_admin"; return f }(), true, true, true},
		{"NetBird auditor", func() recoverySubjectFacts { f := read(fresh()); f.NetBirdRole = "auditor"; return f }(), true, false, false},
		{"groups missing from metadata_public", func() recoverySubjectFacts { f := read(fresh()); delete(f.Identity.MetadataPublic, "groups"); return f }(), true, true, true},
		{"credentials missing from the answer", func() recoverySubjectFacts { f := read(fresh()); f.Identity.Credentials = nil; return f }(), true, true, true},
		{"groups not an array", func() recoverySubjectFacts {
			f := read(fresh())
			f.Identity.MetadataPublic["groups"] = "PLATFORM-ADMIN"
			return f
		}(), true, true, true},
		{"NetBird unread", func() recoverySubjectFacts { f := read(fresh()); f.NetBirdRead = false; return f }(), true, true, true},
		{"a rebuild approver", func() recoverySubjectFacts { f := read(fresh()); f.RebuildApprover = true; return f }(), true, true, true},
		{"an operator key", func() recoverySubjectFacts { f := read(fresh()); f.OperatorKey = true; return f }(), true, true, true},
		{"Kratos did not answer", recoverySubjectFacts{MintsRead: true, NetBirdRead: true, HandleRead: true}, false, true, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got := classifyRecoverySubject(tc.facts, now, day)
			if got.FirstEnrolment != tc.first || got.Privileged != tc.priv || got.NeedsApproval() != tc.needsApproval {
				t.Fatalf("got %+v needsApproval=%v, want first=%v privileged=%v needsApproval=%v",
					got, got.NeedsApproval(), tc.first, tc.priv, tc.needsApproval)
			}
		})
	}
}
