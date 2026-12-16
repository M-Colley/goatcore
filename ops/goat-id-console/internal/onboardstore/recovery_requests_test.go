package onboardstore

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// The check refuses the requester and the subject under any spelling and
// anyone it cannot compare; a routine subject needs an identity
// administrator, a privileged one a person on the rebuild approver list,
// and with no list configured no privileged approval passes.
func TestRecoveryApprovalCheck(t *testing.T) {
	routine := &RecoveryRequest{Subject: "11111111-2222-3333-4444-555555555555", SubjectEmail: "subject@example.org", Requester: "sponsor@example.org", RequesterID: "id-sponsor"}
	privileged := *routine
	privileged.Privileged = true
	admin := func(ids ...string) RecoveryApprover {
		return RecoveryApprover{IDs: ids, Groups: []string{"IAM-ADMIN"}, RebuildApprovers: []string{"rb@example.org"}, RebuildApproversSet: true}
	}
	legacy := *routine
	legacy.RequesterID = ""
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
		{"the requester by identity id under a new address", routine, RecoveryApprover{IDs: []string{"new@example.org"}, IdentityID: "id-sponsor", Groups: []string{"IAM-ADMIN"}}, ErrRecoveryApproverIsParty},
		{"a session with no identity id", routine, RecoveryApprover{IDs: []string{"iam@example.org"}, IdentityID: "-", Groups: []string{"IAM-ADMIN"}}, ErrRecoveryApproverUnknown},
		{"a request that records no requester identity id", &legacy, admin("iam@example.org"), ErrRecoveryApproverUnknown},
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
			// Every session here has an identity id of its own unless the
			// case says otherwise ("-" for none).
			switch tc.a.IdentityID {
			case "":
				tc.a.IdentityID = "id-approver"
			case "-":
				tc.a.IdentityID = ""
			}
			err := RecoveryApprovalCheck(tc.r, tc.a)
			if tc.want == nil && err != nil || tc.want != nil && !errors.Is(err, tc.want) {
				t.Fatalf("RecoveryApprovalCheck(%+v) = %v, want %v", tc.a, err, tc.want)
			}
		})
	}
}

// iamAdmin approves routine requests.
var iamAdmin = RecoveryApprover{IdentityID: "id-iam", Groups: []string{"IAM-ADMIN"}}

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
		Requester: "sponsor@example.org", RequesterID: "id-sponsor", Reason: "re-bind", IdP: "tenant", RequestedAt: 100, ExpiresAt: 1000})
	if err != nil {
		t.Fatal(err)
	}
	sponsor := RecoveryRequester{Email: "sponsor@example.org", IdentityID: "id-sponsor"}
	if _, err := s.UseRecoveryRequest(ctx, id, sponsor, 200); !errors.Is(err, ErrRecoveryNotApproved) {
		t.Fatalf("use before approval: %v", err)
	}
	if err := s.ApproveRecoveryRequest(ctx, id, "sponsor@example.org", RecoveryApprover{IdentityID: "id-sponsor", Groups: []string{"IAM-ADMIN"}}, 200); !errors.Is(err, ErrRecoveryApproverIsParty) {
		t.Fatalf("requester approves own request: %v", err)
	}
	if err := s.ApproveRecoveryRequest(ctx, id, "iam@example.org", iamAdmin, 200); err != nil {
		t.Fatal(err)
	}
	if err := s.ApproveRecoveryRequest(ctx, id, "iam2@example.org", iamAdmin, 210); !errors.Is(err, ErrRecoveryAlreadyApproved) {
		t.Fatalf("second approval at the same site: %v", err)
	}
	if _, err := s.UseRecoveryRequest(ctx, id, RecoveryRequester{Email: "iam@example.org", IdentityID: "id-iam"}, 220); !errors.Is(err, ErrRecoveryNotRequester) {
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
	id, err := s.CreateRecoveryRequest(ctx, RecoveryRequest{Subject: "id-1", Requester: "sponsor@example.org", RequesterID: "id-sponsor",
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
	if _, err := s.CreateRecoveryRequest(ctx, RecoveryRequest{Subject: "id-1", Requester: "s@example.org", RequesterID: "id-s", Reason: "r", IdP: "tenant", RequestedAt: 5, ExpiresAt: 5}); err == nil {
		t.Fatal("a request that expires when it is made was written")
	}
	if _, err := s.CreateRecoveryRequest(ctx, RecoveryRequest{Subject: "id-1", Requester: "s@example.org", Reason: "r", IdP: "tenant", RequestedAt: 5, ExpiresAt: 50}); !errors.Is(err, ErrRecoveryRequesterUnknown) {
		t.Fatalf("a request from a session with no identity id: %v", err)
	}
}

// Release admits only the person who asked, by identity id: an address
// change keeps the requester, and a session with another id or none, under
// the requester's address or a near-identical one, is refused.
func TestRecoveryReleaseMatchesTheRequesterExactly(t *testing.T) {
	ctx := context.Background()
	s := openRecoveryRequestStore(t)
	id, err := s.CreateRecoveryRequest(ctx, RecoveryRequest{Subject: "id-1", SubjectEmail: "subject@example.org",
		Requester: "ops+one@example.org", RequesterID: "id-req", Reason: "re-bind", IdP: "tenant", RequestedAt: 100, ExpiresAt: 1000})
	if err != nil {
		t.Fatal(err)
	}
	if err := s.ApproveRecoveryRequest(ctx, id, "iam@example.org", iamAdmin, 200); err != nil {
		t.Fatal(err)
	}
	for _, c := range []RecoveryRequester{
		{Email: "ops+two@example.org", IdentityID: "id-other"},
		{Email: "ops+one@example.org", IdentityID: "id-other"},
		{Email: "ops+one@example.org"},
	} {
		if _, err := s.UseRecoveryRequest(ctx, id, c, 210); !errors.Is(err, ErrRecoveryNotRequester) {
			t.Fatalf("%+v released a request made by id-req: %v", c, err)
		}
	}
	if _, err := s.UseRecoveryRequest(ctx, id, RecoveryRequester{Email: "changed@example.org", IdentityID: "id-req"}, 220); err != nil {
		t.Fatalf("the requester, address changed: %v", err)
	}
}

// A requester whose address changed is still a party: the identity id the
// request recorded refuses their approval.
func TestRecoveryApprovalRefusesTheRequesterUnderANewAddress(t *testing.T) {
	ctx := context.Background()
	s := openRecoveryRequestStore(t)
	id, err := s.CreateRecoveryRequest(ctx, RecoveryRequest{Subject: "id-1", SubjectEmail: "subject@example.org",
		Requester: "alice@example.org", RequesterID: "id-alice", Reason: "re-bind", IdP: "tenant", RequestedAt: 100, ExpiresAt: 1000})
	if err != nil {
		t.Fatal(err)
	}
	a := RecoveryApprover{IDs: []string{"bob@example.org"}, IdentityID: "id-alice", Groups: []string{"IAM-ADMIN"}}
	if err := s.ApproveRecoveryRequest(ctx, id, "bob@example.org", a, 200); !errors.Is(err, ErrRecoveryApproverIsParty) {
		t.Fatalf("the requester under a new address approved: %v", err)
	}
}

// LockRecoverySubject holds one subject at a time and leaves others free.
func TestLockRecoverySubjectSerializes(t *testing.T) {
	ctx := context.Background()
	s := openRecoveryRequestStore(t)
	release, err := s.LockRecoverySubject(ctx, "id-1")
	if err != nil {
		t.Fatal(err)
	}
	other, err := s.LockRecoverySubject(ctx, "id-2")
	if err != nil {
		t.Fatal(err)
	}
	other()
	got := make(chan func(), 1)
	go func() {
		r, err := s.LockRecoverySubject(ctx, "id-1")
		if err != nil {
			t.Error(err)
			close(got)
			return
		}
		got <- r
	}()
	select {
	case <-got:
		t.Fatal("a second lock on id-1 was taken while the first was held")
	case <-time.After(300 * time.Millisecond):
	}
	release()
	select {
	case r, ok := <-got:
		if ok {
			r()
		}
	case <-time.After(10 * time.Second):
		t.Fatal("the second lock on id-1 was not taken after the first was released")
	}
}

// A store whose recovery_mint_requests was made before requester_id existed
// opens and gains the column. Its earlier rows record no requester, so they
// are neither approved nor released, under the requester's address or any
// other; new rows record the id.
func TestRecoveryRequestsUpgradeAddsRequesterID(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	db, err := pgstore.Open(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	for _, q := range []string{
		`CREATE TABLE recovery_mint_requests (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    subject        TEXT COLLATE "C" NOT NULL,
    subject_email  TEXT COLLATE "C" NOT NULL DEFAULT '',
    idp            TEXT COLLATE "C" NOT NULL DEFAULT '',
    requester      TEXT COLLATE "C" NOT NULL,
    reason         TEXT COLLATE "C" NOT NULL,
    privileged     BOOLEAN NOT NULL,
    requested_at   BIGINT NOT NULL,
    expires_at     BIGINT NOT NULL,
    site           TEXT COLLATE "C" NOT NULL DEFAULT ''
)`,
		`INSERT INTO recovery_mint_requests (id, subject, idp, requester, reason, privileged, requested_at, expires_at)
		 VALUES ('00000000-0000-4000-8000-000000000001', 'id-1', 'tenant', 'sponsor@example.org', 're-bind', false, 100, 1000)`,
	} {
		if _, err := db.ExecContext(ctx, q); err != nil {
			t.Fatal(err)
		}
	}
	_ = db.Close()
	s, err := Open(dsn)
	if err != nil {
		t.Fatalf("open a store made before requester_id: %v", err)
	}
	t.Cleanup(func() { _ = s.Close() })
	old, err := s.GetRecoveryRequest(ctx, "00000000-0000-4000-8000-000000000001")
	if err != nil || old.RequesterID != "" || old.Requester != "sponsor@example.org" {
		t.Fatalf("the earlier row: %+v %v", old, err)
	}
	if err := s.ApproveRecoveryRequest(ctx, old.ID, "iam@example.org", iamAdmin, 200); !errors.Is(err, ErrRecoveryApproverUnknown) {
		t.Fatalf("approval of the earlier row: %v", err)
	}
	if _, err := s.db.ExecContext(ctx, `INSERT INTO recovery_mint_approvals (request_id, site, approver, approved_at) VALUES ($1::uuid, '', 'iam@example.org', 200)`, old.ID); err != nil {
		t.Fatal(err)
	}
	if _, err := s.UseRecoveryRequest(ctx, old.ID, RecoveryRequester{Email: "sponsor@example.org", IdentityID: "id-sponsor"}, 210); !errors.Is(err, ErrRecoveryNotRequester) {
		t.Fatalf("release of the earlier row, approved before the upgrade, to its requester's address: %v", err)
	}
	id, err := s.CreateRecoveryRequest(ctx, RecoveryRequest{Subject: "id-2", Requester: "sponsor@example.org", RequesterID: "id-sponsor",
		Reason: "re-bind", IdP: "tenant", RequestedAt: 100, ExpiresAt: 1000})
	if err != nil {
		t.Fatalf("a new request after the upgrade: %v", err)
	}
	if r, err := s.GetRecoveryRequest(ctx, id); err != nil || r.RequesterID != "id-sponsor" {
		t.Fatalf("the new row: %+v %v", r, err)
	}
}
