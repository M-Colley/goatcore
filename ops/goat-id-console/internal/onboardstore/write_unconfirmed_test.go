package onboardstore

import (
	"context"
	"errors"
	"io"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
)

func TestCommitError(t *testing.T) {
	if err := commitError(nil); err != nil {
		t.Fatalf("nil became %v", err)
	}
	for name, tc := range map[string]struct {
		err     error
		unknown bool
	}{
		"constraint":         {&pgconn.PgError{Code: "23505"}, false},
		"raised":             {&pgconn.PgError{Code: "P0001"}, false},
		"serialization":      {&pgconn.PgError{Code: "40001"}, false},
		"statement canceled": {&pgconn.PgError{Code: "57014"}, false},
		"completion unknown": {&pgconn.PgError{Code: "40003"}, true},
		"session ended":      {&pgconn.PgError{Code: "57P01"}, true},
		"connection failure": {&pgconn.PgError{Code: "08006"}, true},
		"reply lost":         {io.ErrUnexpectedEOF, true},
		"request canceled":   {context.Canceled, true},
	} {
		got := commitError(tc.err)
		if errors.Is(got, ErrWriteUnconfirmed) != tc.unknown || !errors.Is(got, tc.err) {
			t.Errorf("%s: %v, want unconfirmed=%v and the cause kept", name, got, tc.unknown)
		}
	}
}

// Each way an approval commits reports a session lost at the commit as
// unconfirmed, and a commit the database refused as it is.
func TestApprovalCommitLost(t *testing.T) {
	ctx := context.Background()
	for fault, tc := range map[string]struct {
		body    string
		unknown bool
	}{
		"lost":    {`PERFORM pg_terminate_backend(pg_backend_pid());`, true},
		"refused": {`RAISE EXCEPTION 'synthetic-store-fault';`, false},
	} {
		for door, approve := range map[string]func(s *Store, p *Proposal) error{
			"statement": func(s *Store, p *Proposal) error { return s.ApproveReviewedProposal(ctx, p, "admin", "", "") },
			"runner-queue check": func(s *Store, p *Proposal) error {
				s.SetRunnerQueueCheck7788(func(context.Context, *Proposal) error { return nil })
				defer s.SetRunnerQueueCheck7788(nil)
				return s.ApproveReviewedProposal(ctx, p, "admin", "", "")
			},
			"invitation": func(s *Store, p *Proposal) error { return s.ApproveReviewedProposal(ctx, p, "admin", "", "{}") },
		} {
			t.Run(fault+"/"+door, func(t *testing.T) {
				s := openTest(t)
				p := newProposalIn(t, s, ProposalSponsorApproved)
				for _, q := range []string{
					`CREATE FUNCTION commit_test_fault() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN ` + tc.body + ` RETURN NULL; END $$`,
					`CREATE CONSTRAINT TRIGGER commit_test_fault AFTER UPDATE ON onboard_proposals
					 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION commit_test_fault()`,
				} {
					if _, err := s.db.ExecContext(context.Background(), q); err != nil {
						t.Fatalf("%s: %v", q, err)
					}
				}
				err := approve(s, p)
				if err == nil || errors.Is(err, ErrWriteUnconfirmed) != tc.unknown {
					t.Fatalf("err = %v, want unconfirmed=%v", err, tc.unknown)
				}
			})
		}
	}
}
