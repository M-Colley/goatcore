package onboardstore

import (
	"context"
	"errors"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// The check refuses the requester and the subject under any spelling and
// anyone it cannot compare; a routine subject needs an identity
// administrator, a privileged one a person on the rebuild approver list,
// and with no list configured no privileged approval passes.
func TestRecoveryApprovalCheck(t *testing.T) {
	routine := &RecoveryRequest{Subject: "11111111-2222-3333-4444-555555555555", SubjectEmail: "subject@example.org", Requester: "sponsor@example.org"}
	privileged := *routine
	privileged.Privileged = true
	admin := func(ids ...string) RecoveryApprover {
		return RecoveryApprover{IDs: ids, Groups: []string{"IAM-ADMIN"}, RebuildApprovers: []string{"rb@example.org"}, RebuildApproversSet: true}
	}
	for _, tc := range []struct {
		name string
		r    *RecoveryRequest
		a    RecoveryApprover
		want error
	}{
		{"routine: an identity administrator", routine, admin("iam@example.org"), nil},
		{"routine: a platform administrator", routine, RecoveryApprover{IDs: []string{"pa@example.org"}, Groups: []string{"PLATFORM-ADMIN"}}, nil},
		{"routine: no admin group", routine, RecoveryApprover{IDs: []string{"viewer@example.org"}, Groups: []string{"VIEWER"}}, ErrRecoveryApproverNotAdmin},
		{"the requester", routine, admin("sponsor@example.org"), ErrRecoveryApproverIsParty},
		{"the requester in capitals with a plus tag", routine, admin("Sponsor+x@Example.org"), ErrRecoveryApproverIsParty},
		{"the subject by address", routine, admin("iam@example.org", "subject@example.org"), ErrRecoveryApproverIsParty},
		{"the subject by identity id", routine, admin("iam@example.org", "11111111-2222-3333-4444-555555555555"), ErrRecoveryApproverIsParty},
		{"no identity", routine, admin(), ErrRecoveryApproverUnknown},
		{"known only by a handle", routine, admin("someone"), ErrRecoveryApproverUnknown},
		{"privileged: a rebuild approver", &privileged, admin("RB@example.org"), nil},
		{"privileged: an identity administrator not on the list", &privileged, admin("iam@example.org"), ErrRecoveryApproverNotOnList},
		{"privileged: a plus-tagged variant of a listed address", &privileged, admin("rb+x@example.org"), ErrRecoveryApproverNotOnList},
		{"privileged: a lookalike of a listed address (Cyrillic a in the domain)", &privileged, admin("rb@ex\u0430mple.org"), ErrRecoveryApproverNotOnList},
		{"privileged: the listed address in capitals", &privileged, admin("RB@EXAMPLE.ORG"), nil},
		{"privileged: a long s (U+017F), which Unicode case folding maps to s", &privileged, RecoveryApprover{IDs: []string{"ops@example.org"}, RebuildApprovers: []string{"op\u017f@example.org"}, RebuildApproversSet: true}, ErrRecoveryApproverNotOnList},
		{"privileged: a Kelvin sign (U+212A) for k", &privileged, RecoveryApprover{IDs: []string{"\u212aim@example.org"}, RebuildApprovers: []string{"kim@example.org"}, RebuildApproversSet: true}, ErrRecoveryApproverNotOnList},
		{"privileged: list not configured", &privileged, RecoveryApprover{IDs: []string{"rb@example.org"}, Groups: []string{"PLATFORM-ADMIN"}}, ErrRecoveryApproversUnset},
		{"privileged: the subject on the list", &privileged, RecoveryApprover{IDs: []string{"subject@example.org"}, RebuildApprovers: []string{"subject@example.org"}, RebuildApproversSet: true}, ErrRecoveryApproverIsParty},
	} {
		t.Run(tc.name, func(t *testing.T) {
			err := RecoveryApprovalCheck(tc.r, tc.a)
			if tc.want == nil && err != nil || tc.want != nil && !errors.Is(err, tc.want) {
				t.Fatalf("RecoveryApprovalCheck(%+v) = %v, want %v", tc.a, err, tc.want)
			}
		})
	}
}

// iamAdmin approves routine requests.
var iamAdmin = RecoveryApprover{Groups: []string{"IAM-ADMIN"}}

func openRecoveryRequestStore(t *testing.T) *Store {
	t.Helper()
	s, err := Open(pgtest.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = s.Close() })
	return s
}

// A request is approved by a second person, then released once by its
// requester; every other order or person is refused, and no row changes.
func TestRecoveryRequestApproveThenUseOnce(t *testing.T) {
	ctx := context.Background()
	s := openRecoveryRequestStore(t)
	id, err := s.CreateRecoveryRequest(ctx, RecoveryRequest{Subject: "id-1", SubjectEmail: "subject@example.org",
		Requester: "sponsor@example.org", Reason: "re-bind", IdP: "tenant", RequestedAt: 100, ExpiresAt: 1000})
	if err != nil {
		t.Fatal(err)
	}
	sponsor := []string{"sponsor@example.org"}
	if _, err := s.UseRecoveryRequest(ctx, id, sponsor, 200); !errors.Is(err, ErrRecoveryNotApproved) {
		t.Fatalf("use before approval: %v", err)
	}
	if err := s.ApproveRecoveryRequest(ctx, id, "sponsor@example.org", iamAdmin, 200); !errors.Is(err, ErrRecoveryApproverIsParty) {
		t.Fatalf("requester approves own request: %v", err)
	}
	if err := s.ApproveRecoveryRequest(ctx, id, "iam@example.org", iamAdmin, 200); err != nil {
		t.Fatal(err)
	}
	if err := s.ApproveRecoveryRequest(ctx, id, "iam2@example.org", iamAdmin, 210); !errors.Is(err, ErrRecoveryAlreadyApproved) {
		t.Fatalf("second approval at the same site: %v", err)
	}
	if _, err := s.UseRecoveryRequest(ctx, id, []string{"iam@example.org"}, 220); !errors.Is(err, ErrRecoveryNotRequester) {
		t.Fatalf("approver releases: %v", err)
	}
	r, err := s.UseRecoveryRequest(ctx, id, sponsor, 230)
	if err != nil {
		t.Fatal(err)
	}
	if r.Approver != "iam@example.org" || !r.UsedHere {
		t.Fatalf("released request: %+v", r)
	}
	if _, err := s.UseRecoveryRequest(ctx, id, sponsor, 240); !errors.Is(err, ErrRecoveryAlreadyUsed) {
		t.Fatalf("second release: %v", err)
	}
	for _, tb := range RecoveryRequestTables {
		_, err := s.db.ExecContext(ctx, `DELETE FROM `+tb)
		if err == nil || !strings.Contains(err.Error(), "insert-only") {
			t.Fatalf("DELETE FROM %s: want the insert-only refusal, got %v", tb, err)
		}
	}
}

// An expired request is neither approved nor released, and drops out of the
// pending list.
func TestRecoveryRequestExpires(t *testing.T) {
	ctx := context.Background()
	s := openRecoveryRequestStore(t)
	id, err := s.CreateRecoveryRequest(ctx, RecoveryRequest{Subject: "id-1", Requester: "sponsor@example.org",
		Reason: "re-bind", IdP: "tenant", RequestedAt: 100, ExpiresAt: 200})
	if err != nil {
		t.Fatal(err)
	}
	if err := s.ApproveRecoveryRequest(ctx, id, "iam@example.org", iamAdmin, 200); !errors.Is(err, ErrRecoveryRequestExpired) {
		t.Fatalf("approve at expiry: %v", err)
	}
	pending, err := s.PendingRecoveryRequests(ctx, 150)
	if err != nil || len(pending) != 1 {
		t.Fatalf("pending before expiry: %v %v", pending, err)
	}
	if pending, _ := s.PendingRecoveryRequests(ctx, 200); len(pending) != 0 {
		t.Fatalf("pending at expiry: %v", pending)
	}
	if _, err := s.CreateRecoveryRequest(ctx, RecoveryRequest{Subject: "id-1", Requester: "s@example.org", Reason: "r", IdP: "tenant", RequestedAt: 5, ExpiresAt: 5}); err == nil {
		t.Fatal("a request that expires when it is made was written")
	}
}
