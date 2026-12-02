package onboardstore

import (
	"context"
	"errors"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// A result written with an offboard-leg status still goes only to the
// proposal's owner: the offboard leg has its own method (SetOffboardResult),
// so SetProposalResult and SetProposalStatus exempt nothing (review of the
// owner-only writes).
func TestProposalResultWithAnOffboardStatusIsOwnerOnly(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)
	p := newProposalIn(t, a, ProposalOnboarded)
	if err := b.SetProposalResult(ctx, p.ID, ProposalOffboarded, "key-from-b", "", "", "", "", false); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("SetProposalResult(offboarded) at site_b on a site_a row: err = %v, want ErrNotOwnerSite", err)
	}
	if err := b.SetProposalStatus(ctx, p.ID, ProposalOffboarded); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("SetProposalStatus(offboarded) at site_b on a site_a row: err = %v, want ErrNotOwnerSite", err)
	}
}

// The runner-queue check (GHSA-7788) is applied before the owner check, so a
// request it refuses is refused, and audited, as such at every site, owner or
// not (review of the owner-only writes).
func TestReenterApprovedRunsTheRunnerQueueCheckBeforeTheOwnerCheck(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)
	p := newProposalIn(t, a, ProposalFailed)
	b.SetRunnerQueueCheck7788(func(context.Context, *Proposal) error {
		return &RunnerQueueRefusal{Msg: "refused by the runner-queue check"}
	})
	err := b.RetryProposal(ctx, p.ID)
	var rq *RunnerQueueRefusal
	if !errors.As(err, &rq) {
		t.Fatalf("RetryProposal at site_b on a site_a row: err = %v, want the runner-queue refusal", err)
	}
	b.SetRunnerQueueCheck7788(nil)
	if err := b.RetryProposal(ctx, p.ID); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("RetryProposal at site_b with no runner-queue check: err = %v, want ErrNotOwnerSite", err)
	}
}

// A failed reissue result writes only the action row, so the site that owns
// the action records it even when the proposal is another site's. Refusing it
// would leave the action claimed, and a claimed reissue blocks the person's
// offboard at every site (review of the owner-only writes).
func TestFailedReissueIsRecordedByTheActionOwner(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)
	p := newProposalIn(t, a, ProposalOnboarded)
	act, err := a.EnqueueAction(ctx, p.ID, ActionReissueHandset, "admin@example.org")
	if err != nil {
		t.Fatalf("enqueue at site_a: %v", err)
	}
	// An action owned by another site than its proposal: a row written before
	// actions were queued only at the proposal's owner.
	if _, err := a.DB().ExecContext(ctx, `UPDATE onboard_actions SET owner_site = 'site_b' WHERE id = $1`, act.ID); err != nil {
		t.Fatal(err)
	}
	if err := b.ClaimAction(ctx, act.ID, "runner-b"); err != nil {
		t.Fatalf("claim at site_b, the action's owner: %v", err)
	}
	if _, err := b.FinishReissue(ctx, act.ID, ActionFailed, "", "mint failed", "", ""); err != nil {
		t.Fatalf("failed reissue result at site_b: %v", err)
	}
	if err := a.ClaimOffboard(ctx, p.ID); errors.Is(err, ErrReissueRunning) {
		t.Fatalf("offboard blocked by a reissue that already failed: %v", err)
	}
}
