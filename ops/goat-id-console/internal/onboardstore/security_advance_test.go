package onboardstore

import (
	"context"
	"encoding/json"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

func TestSecurityAdvanceRecordingFailureStaysUnresolvedWithoutRetry(t *testing.T) {
	s := openTest(t)
	ctx := t.Context()
	p := newProposalIn(t, s, ProposalOnboarded)
	const intent = `{"state":"queued","github_id":42,"repository":"example-org/notice"}`
	if err := s.QueueSecurityAdvance(ctx, p, intent); err != nil {
		t.Fatal(err)
	}
	// Fail the result write after the simulated upstream invitation succeeds.
	if _, err := s.db.ExecContext(ctx, `ALTER TABLE onboard_security_advance ADD CONSTRAINT fixture_recording_failure
		CHECK (history NOT LIKE '%"state":"invited"%')`); err != nil {
		t.Fatal(err)
	}
	writes := 0
	deliver := func(context.Context, *Proposal, []json.RawMessage) (json.RawMessage, error) {
		writes++
		return json.RawMessage(`{"state":"invited","github_id":42,"repository":"example-org/notice"}`), nil
	}
	if _, err := s.ProcessSecurityAdvance(ctx, p.ID, deliver); err == nil || !strings.Contains(err.Error(), "fixture_recording_failure") || writes != 1 {
		t.Fatalf("result write was not interrupted after delivery: writes=%d, error=%v", writes, err)
	}
	if _, err := s.db.ExecContext(ctx, `ALTER TABLE onboard_security_advance DROP CONSTRAINT fixture_recording_failure`); err != nil {
		t.Fatal(err)
	}
	if next, err := s.ProcessSecurityAdvance(ctx, "", deliver); next != nil || err != nil || writes != 1 {
		t.Fatalf("worker retried an unresolved result: writes=%d, proposal=%+v, error=%v", writes, next, err)
	}
	if err := s.QueueSecurityAdvance(ctx, p, intent); err == nil {
		t.Fatal("an approval prepared before the unresolved result could queue another invitation")
	}
	if ok, err := s.MarkOffboardedFrom(ctx, p.ID, "admin@example.org", "manual cut"); !ok || err != nil {
		t.Fatalf("mark offboarded: %v, %v", ok, err)
	}
	departed, err := s.GetProposal(ctx, p.ID)
	if err != nil || departed.SecurityAdvancePending != "" ||
		!strings.Contains(departed.SecurityAdvanceHistory, `"state":"unresolved"`) ||
		!strings.Contains(departed.SecurityAdvanceHistory, `"github_id":42`) {
		t.Fatalf("departure lost its verified binding: %+v, %v", departed, err)
	}
}

func TestRestorePreservesTheBindingFromAnInterruptedInvitation(t *testing.T) {
	s := openTest(t)
	ctx := t.Context()
	p := &Proposal{Handle: "legacy", Email: "legacy@example.test", Env: "zagros",
		Status: ProposalOnboarded, ManifestJSON: validRestoreManifest}
	if err := s.CreateProposal(ctx, p); err != nil {
		t.Fatal(err)
	}
	if err := s.QueueSecurityAdvance(ctx, p, `{"state":"queued","github_id":42,"repository":"example-org/notice"}`); err != nil {
		t.Fatal(err)
	}
	if ok, err := s.ArchiveProposal(ctx, p.ID, "left"); !ok || err != nil {
		t.Fatalf("archive: %v, %v", ok, err)
	}
	if ok, err := s.RestoreProposal(ctx, p.ID, "admin@example.org"); !ok || err != nil {
		t.Fatalf("restore: %v, %v", ok, err)
	}
	got, err := s.GetProposal(ctx, p.ID)
	var records []struct {
		State string `json:"state"`
		ID    int64  `json:"github_id"`
	}
	if err != nil || got.SecurityAdvancePending != "" ||
		json.Unmarshal([]byte(got.SecurityAdvanceHistory), &records) != nil || len(records) != 1 ||
		records[0].State != "unresolved" || records[0].ID != 42 {
		t.Fatalf("restore lost the binding or left the delivery queued: %+v, %v", got, err)
	}
}

func TestSecurityAdvanceHistoryAppendsAndInactiveRowsRefuseBeforeCallback(t *testing.T) {
	s := openTest(t)
	p := &Proposal{Sponsor: "admin", Env: "zagros", Handle: "example-person", Email: "person@example.org",
		Status: ProposalOnboarded, ManifestJSON: `{"identity":{"github":"historical"}}`}
	if err := s.CreateProposal(t.Context(), p); err != nil {
		t.Fatal(err)
	}
	historical := `{"Owner":"example-org","Repo":"former-repository","custom_history":"keep"}`
	if _, err := s.db.ExecContext(t.Context(), `UPDATE onboard_proposals SET repo_grants=$1 WHERE id=$2`, "["+historical+"]", p.ID); err != nil {
		t.Fatal(err)
	}
	p.RepoGrantsJSON = "[" + historical + "]"
	if err := s.QueueSecurityAdvance(t.Context(), p, `{"state":"queued"}`); err != nil {
		t.Fatal(err)
	}
	if _, err := s.ProcessSecurityAdvance(t.Context(), p.ID, func(_ context.Context, _ *Proposal, history []json.RawMessage) (json.RawMessage, error) {
		if len(history) != 1 || string(history[0]) != historical {
			t.Fatalf("historical record changed: %s", history)
		}
		return json.RawMessage(`{"source":"security-advance-explicit","github_id":42,"state":"invited"}`), nil
	}); err != nil {
		t.Fatal(err)
	}
	got, err := s.GetProposal(t.Context(), p.ID)
	if err != nil || got.ManifestJSON != p.ManifestJSON {
		t.Fatalf("manifest changed: %+v %v", got, err)
	}
	var records []json.RawMessage
	if err := json.Unmarshal([]byte(got.SecurityAdvanceHistory), &records); err != nil || len(records) != 1 ||
		got.RepoGrantsJSON != "["+historical+"]" {
		t.Fatalf("history was not preserved: %s / %s, %v", got.RepoGrantsJSON, got.SecurityAdvanceHistory, err)
	}
	if err := s.SetProposalStatus(t.Context(), p.ID, ProposalOffboarded); err != nil {
		t.Fatal(err)
	}
	next, err := s.ProcessSecurityAdvance(t.Context(), p.ID, func(context.Context, *Proposal, []json.RawMessage) (json.RawMessage, error) {
		t.Fatal("inactive row reached the grant callback")
		return nil, nil
	})
	if next != nil || err != nil {
		t.Fatalf("inactive row: %+v, %v", next, err)
	}
}

func TestProcessSecurityAdvanceUsesProposalOwner(t *testing.T) {
	ctx := t.Context()
	dsn := pgtest.DSN(t)
	hub := openAt(t, dsn, siteHub)
	owner := openAt(t, dsn, siteOther)
	p := newProposalIn(t, owner, ProposalSponsorApproved)
	if err := owner.ApproveReviewedProposal(ctx, p, "admin", "", "{}"); err != nil {
		t.Fatal(err)
	}
	if err := owner.SetProposalStatus(ctx, p.ID, ProposalOnboarded); err != nil {
		t.Fatal(err)
	}
	unexpected := func(context.Context, *Proposal, []json.RawMessage) (json.RawMessage, error) {
		t.Fatal("the hub tried to send an invitation for a record owned by another site")
		return nil, nil
	}
	if got, err := hub.ProcessSecurityAdvance(ctx, "", unexpected); got != nil || err != nil {
		t.Fatalf("hub processed a record owned elsewhere: %+v, %v", got, err)
	}
	got, err := owner.ProcessSecurityAdvance(ctx, "", func(context.Context, *Proposal, []json.RawMessage) (json.RawMessage, error) {
		return json.RawMessage("{}"), nil
	})
	if got == nil || got.ID != p.ID || err != nil {
		t.Fatalf("owner did not process its queued invitation: %+v, %v", got, err)
	}
}

func TestDeparturePreventsDeliveryOfQueuedSecurityAdvance(t *testing.T) {
	s := openTest(t)
	ctx := t.Context()
	p := newProposalIn(t, s, ProposalOnboarded)
	const intent = `{"state":"queued","github_id":42,"repository":"example-org/notice"}`
	if err := s.QueueSecurityAdvance(ctx, p, intent); err != nil {
		t.Fatal(err)
	}
	d := Departure{Class: DepartureLeftService, Effective: "2026-12-01"}
	if queued, err := s.RequestOffboardDeparture(ctx, p.ID, "admin@example.org", "", d); err != nil || !queued {
		t.Fatalf("queue departure: queued=%v err=%v", queued, err)
	}
	if next, err := s.ProcessSecurityAdvance(ctx, "", func(context.Context, *Proposal, []json.RawMessage) (json.RawMessage, error) {
		t.Fatal("invitation sent after departure")
		return nil, nil
	}); next != nil || err != nil {
		t.Fatalf("process security advance: proposal=%+v err=%v", next, err)
	}
}

func TestSecurityAdvanceStoragePreservesThePreviousProposalSchema(t *testing.T) {
	dsn := pgtest.DSN(t)
	s, err := Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = s.Close() })
	p := newProposalIn(t, s, ProposalOnboarded)
	const intent = `{"source":"security-advance-explicit","state":"queued","repository":"example-org/notices","github_id":42}`
	if _, err := s.db.ExecContext(t.Context(), `ALTER TABLE onboard_proposals
	    ADD COLUMN security_advance_pending TEXT NOT NULL DEFAULT ''`); err != nil {
		t.Fatal(err)
	}
	if _, err := s.db.ExecContext(t.Context(), `UPDATE onboard_proposals SET security_advance_pending=$1 WHERE id=$2`, intent, p.ID); err != nil {
		t.Fatal(err)
	}
	upgraded, err := Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = upgraded.Close() })
	var proposal Proposal
	if err := s.db.GetContext(t.Context(), &proposal, `SELECT * FROM onboard_proposals WHERE id=$1`, p.ID); err != nil {
		t.Fatalf("whole-row proposal scan after schema upgrade: %v", err)
	}
	if proposal.SecurityAdvancePending != "" {
		t.Fatal("the invitation queue must not be stored in the proposal")
	}
	stored, err := upgraded.GetProposal(t.Context(), p.ID)
	if err != nil || stored.SecurityAdvancePending != intent {
		t.Fatalf("the upgraded store did not preserve the approved intent: %+v, %v", stored, err)
	}
}
