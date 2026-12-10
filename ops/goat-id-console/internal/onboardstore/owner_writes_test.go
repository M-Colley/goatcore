package onboardstore

import (
	"context"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

// ownedWrite is one owner-checked write. prepare brings a fresh row, made and
// (for an action) claimed through the store `by`, to the state the write
// needs, and returns the write as a function of the store that attempts it.
type ownedWrite struct {
	name    string
	prepare func(t *testing.T, by *Store) func(at *Store) error
}

// rowSeq keeps handles, emails and hold identities distinct within a test run.
var rowSeq int

func newProposalIn(t *testing.T, by *Store, status string) *Proposal {
	t.Helper()
	rowSeq++
	h := fmt.Sprintf("w%d-%d", time.Now().UnixNano(), rowSeq)
	p := &Proposal{Sponsor: "op", Env: "zagros", Handle: h, Email: h + "@example.org", ManifestJSON: "{}", Status: status}
	if err := by.CreateProposal(context.Background(), p); err != nil {
		t.Fatalf("create proposal: %v", err)
	}
	return p
}

// claimedReissue queues a handset reissue for a fresh onboarded proposal and
// claims it as runner "runner", all through by.
func claimedReissue(t *testing.T, by *Store) *Action {
	t.Helper()
	ctx := context.Background()
	p := newProposalIn(t, by, ProposalOnboarded)
	a, err := by.EnqueueAction(ctx, p.ID, ActionReissueHandset, "admin@example.org")
	if err != nil {
		t.Fatalf("enqueue: %v", err)
	}
	if err := by.ClaimAction(ctx, a.ID, "runner"); err != nil {
		t.Fatalf("claim action: %v", err)
	}
	return a
}

var ownedWrites = []ownedWrite{
	{"RecordSponsorApproval", func(t *testing.T, by *Store) func(*Store) error {
		p := newProposalIn(t, by, ProposalProposed)
		return func(at *Store) error { return at.RecordSponsorApproval(context.Background(), p.ID, "sponsor") }
	}},
	{"DecideProposal", func(t *testing.T, by *Store) func(*Store) error {
		p := newProposalIn(t, by, ProposalSponsorApproved)
		return func(at *Store) error {
			return at.DecideProposal(context.Background(), p.ID, ProposalApproved, "admin", "ok")
		}
	}},
	{"SetProposalStatus", func(t *testing.T, by *Store) func(*Store) error {
		p := newProposalIn(t, by, ProposalApproved)
		return func(at *Store) error { return at.SetProposalStatus(context.Background(), p.ID, ProposalOnboarded) }
	}},
	{"SetProposalResult", func(t *testing.T, by *Store) func(*Store) error {
		p := newProposalIn(t, by, ProposalOnboarding)
		return func(at *Store) error {
			return at.SetProposalResult(context.Background(), p.ID, ProposalOnboarded, "key", "", "", "", "", false)
		}
	}},
	{"AddressInvite", func(t *testing.T, by *Store) func(*Store) error {
		inv := &Invite{Sponsor: "op", Env: "zagros", ExpiresAt: time.Now().Add(time.Hour).Unix()}
		if _, err := by.MintInvite(context.Background(), inv); err != nil {
			t.Fatal(err)
		}
		return func(at *Store) error { return at.AddressInvite(context.Background(), inv.ID, "pat@example.org") }
	}},
	{"RecordInviteSend", func(t *testing.T, by *Store) func(*Store) error {
		inv := &Invite{Sponsor: "op", Env: "zagros", ExpiresAt: time.Now().Add(time.Hour).Unix()}
		if _, err := by.MintInvite(context.Background(), inv); err != nil {
			t.Fatal(err)
		}
		return func(at *Store) error {
			return at.RecordInviteSend(context.Background(), inv.ID, "pat@example.org", SentViaEmail, 0)
		}
	}},
	{"SetActionResult", func(t *testing.T, by *Store) func(*Store) error {
		a := claimedReissue(t, by)
		return func(at *Store) error { return at.SetActionResult(context.Background(), a.ID, "", ActionDone, "{}", "") }
	}},
	{"SetReleaseActionResult", func(t *testing.T, by *Store) func(*Store) error {
		ctx := context.Background()
		rowSeq++
		entered := time.Date(2026, time.October, 21, 12, 0, 0, 0, time.UTC)
		peer := fmt.Sprintf("peer-%d-%d", time.Now().UnixNano(), rowSeq)
		params := `{"site":"zagros","peer_id":"` + peer + `","hold_entered_at":"` + entered.Format(time.RFC3339) + `"}`
		a, err := by.EnqueueHoldAction(ctx, "zagros", peer, entered, "handle", "admin@example.org", params)
		if err != nil {
			t.Fatal(err)
		}
		if err := by.ClaimAction(ctx, a.ID, "runner"); err != nil {
			t.Fatal(err)
		}
		token := claimedActionToken(t, by, a.ID)
		return func(at *Store) error {
			return at.SetReleaseActionResult(ctx, a.ID, token, ActionDone, "{}", "", peer, entered, "admin@example.org", false)
		}
	}},
	{"BeginReissueDelivery", func(t *testing.T, by *Store) func(*Store) error {
		a := claimedReissue(t, by)
		return func(at *Store) error {
			_, err := at.BeginReissueDelivery(context.Background(), a.ID, "runner", ActionDone, "{}", "", "", "handset")
			return err
		}
	}},
	{"RecordActionDelivery", func(t *testing.T, by *Store) func(*Store) error {
		a := claimedReissue(t, by)
		if _, err := by.BeginReissueDelivery(context.Background(), a.ID, "runner", ActionDone, "{}", "", "", "handset"); err != nil {
			t.Fatalf("begin delivery: %v", err)
		}
		return func(at *Store) error {
			return at.RecordActionDelivery(context.Background(), a.ID, `{"welcome_resend":"ok"}`)
		}
	}},
}

// Each owner-checked write, at each kind of site: the owner writes; any other
// site, the hub included, is refused; a row with no owner is the hub's; and a
// single-site console writes as it always did, on the version 1 schema.
func TestOwnedWrites(t *testing.T) {
	for _, w := range ownedWrites {
		t.Run(w.name, func(t *testing.T) {
			t.Run("single-site unchanged", func(t *testing.T) {
				s, err := Open(pgtest.DSN(t))
				if err != nil {
					t.Fatal(err)
				}
				t.Cleanup(func() { _ = s.Close() })
				if err := w.prepare(t, s)(s); err != nil {
					t.Fatalf("single-site write: %v", err)
				}
				if v := schemaVersion(t, s); v != 1 {
					t.Fatalf("schema version = %d, want 1", v)
				}
			})

			dsn := pgtest.DSN(t)
			single, err := Open(dsn)
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() { _ = single.Close() })
			// Rows with no owner, made (and claimed) before any site is set.
			unownedForOther := w.prepare(t, single)
			unownedForHub := w.prepare(t, single)
			a := openAt(t, dsn, siteHub)
			b := openAt(t, dsn, siteOther)

			t.Run("owner succeeds", func(t *testing.T) {
				if err := w.prepare(t, b)(b); err != nil {
					t.Fatalf("write at the owner: %v", err)
				}
			})
			t.Run("non-owner refused", func(t *testing.T) {
				write := w.prepare(t, b)
				if err := write(a); !errors.Is(err, ErrNotOwnerSite) {
					t.Fatalf("write at the hub of a site_b row: err = %v, want ErrNotOwnerSite", err)
				}
				// The refusal changed nothing: the owner's write still lands.
				if err := write(b); err != nil {
					t.Fatalf("write at the owner after the refusal: %v", err)
				}
				if err := w.prepare(t, a)(b); !errors.Is(err, ErrNotOwnerSite) {
					t.Fatalf("write at site_b of a site_a row: err = %v, want ErrNotOwnerSite", err)
				}
			})
			t.Run("empty owner is hub-only", func(t *testing.T) {
				if err := unownedForOther(b); !errors.Is(err, ErrNotOwnerSite) {
					t.Fatalf("write at site_b of an unowned row: err = %v, want ErrNotOwnerSite", err)
				}
				if err := unownedForHub(a); err != nil {
					t.Fatalf("write at the hub of an unowned row: %v", err)
				}
			})
		})
	}
}

// An action is queued only at the proposal's owner site, and is owned by it.
// Queued at two sites while they are cut off, one request would otherwise
// become two actions, and the owner's runner would mint for both after heal
// (review of the owner-filtered claim). A proposal with no owner is the hub's.
func TestActionIsQueuedOnlyAtTheProposalOwner(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	single, err := Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = single.Close() })
	unowned := newProposalIn(t, single, ProposalOnboarded)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)

	p := newProposalIn(t, b, ProposalOnboarded)
	if _, err := a.EnqueueAction(ctx, p.ID, ActionReissueHandset, "admin@example.org"); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("enqueue at the hub for a site_b proposal: err = %v, want ErrNotOwnerSite", err)
	}
	act, err := b.EnqueueAction(ctx, p.ID, ActionReissueHandset, "admin@example.org")
	if err != nil {
		t.Fatalf("enqueue at the proposal's owner: %v", err)
	}
	if err := b.ClaimAction(ctx, act.ID, "runner-b"); err != nil {
		t.Fatalf("claim at the proposal's owner: %v", err)
	}

	if _, err := b.EnqueueAction(ctx, unowned.ID, ActionReissueHandset, "admin@example.org"); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("enqueue at site_b for an unowned proposal: err = %v, want ErrNotOwnerSite", err)
	}
	if _, err := a.EnqueueAction(ctx, unowned.ID, ActionReissueHandset, "admin@example.org"); err != nil {
		t.Fatalf("enqueue at the hub for an unowned proposal: %v", err)
	}
}

// An invite is consumed only at its owner site. Consumed at two sites while
// they are cut off, one link would otherwise become two proposals with two
// owners, and each site's runner would mint (review of the owner-filtered
// claim). The link stays usable at the owner.
func TestInviteIsConsumedOnlyAtItsOwnerSite(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)
	tok, err := a.MintInvite(ctx, &Invite{Sponsor: "s@example.org", Env: "zagros", PreboundJSON: "{}"})
	if err != nil {
		t.Fatalf("mint at site_a: %v", err)
	}
	build := func(inv *Invite, pid string) (*Proposal, error) {
		return &Proposal{Handle: "inv-person", Email: "inv-person@example.org", ManifestJSON: "{}"}, nil
	}
	if _, err := b.ConsumeInvite(ctx, tok, build); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("consume at site_b: err = %v, want ErrNotOwnerSite", err)
	}
	p, err := a.ConsumeInvite(ctx, tok, build)
	if err != nil {
		t.Fatalf("consume at site_a, the owner: %v", err)
	}
	if p.OwnerSite != "site_a" {
		t.Fatalf("proposal owner = %q, want site_a", p.OwnerSite)
	}
}

// A reissue result writes the new key onto the proposal. If the action and its
// proposal have different owners, the result is refused and the action stays
// claimed.
func TestReissueResultRefusedWhenProposalOwnedElsewhere(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)
	act := claimedReissue(t, b)
	if _, err := b.DB().ExecContext(ctx, `UPDATE onboard_actions SET owner_site = 'site_a' WHERE id = $1`, act.ID); err != nil {
		t.Fatal(err)
	}
	if _, err := a.BeginReissueDelivery(ctx, act.ID, "runner", ActionDone, "{}", "", "", "handset"); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("result at site_a for a site_b proposal: err = %v, want ErrNotOwnerSite", err)
	}
	got, err := a.GetAction(ctx, act.ID)
	if err != nil || got.Status != ActionClaimed {
		t.Fatalf("action after the refused result = %+v, %v; want still claimed", got, err)
	}
	p, err := a.GetProposal(ctx, act.ProposalID)
	if err != nil || p.HandsetKey != "" {
		t.Fatalf("proposal after the refused result = %+v, %v; want no handset key", p, err)
	}
}

// Revocations may be made at any site (write inventory class 3), so these
// stay unfiltered: the offboard mark, request, claim and result (through
// SetOffboardResult, the offboard leg's own method), and an invite revoke.
func TestRevocationsAreNotOwnerFiltered(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)

	p := newProposalIn(t, b, ProposalOnboarded)
	if ok, err := a.RequestOffboard(ctx, p.ID, "admin@example.org"); err != nil || !ok {
		t.Fatalf("offboard request at site_a of a site_b proposal: %v, %v", ok, err)
	}
	if err := a.ClaimOffboard(ctx, p.ID); err != nil {
		t.Fatalf("offboard claim at site_a: %v", err)
	}
	if err := a.SetOffboardResult(ctx, p.ID, ProposalOffboarded, "", ""); err != nil {
		t.Fatalf("offboard result at site_a: %v", err)
	}
	p2 := newProposalIn(t, b, ProposalOnboarded)
	if ok, err := a.MarkOffboardedFrom(ctx, p2.ID, "admin@example.org", "left"); err != nil || !ok {
		t.Fatalf("offboard mark at site_a of a site_b proposal: %v, %v", ok, err)
	}
	p3 := newProposalIn(t, b, ProposalOffboarding)
	if err := a.SetOffboardResult(ctx, p3.ID, ProposalOffboardFailed, "cut failed", ""); err != nil {
		t.Fatalf("offboard-failed result at site_a: %v", err)
	}

	inv := &Invite{Sponsor: "op", Env: "zagros", ExpiresAt: time.Now().Add(time.Hour).Unix()}
	if _, err := b.MintInvite(ctx, inv); err != nil {
		t.Fatal(err)
	}
	if err := a.RevokeInvite(ctx, inv.ID); err != nil {
		t.Fatalf("invite revoke at site_a of a site_b invite: %v", err)
	}
}

// An invite edit for an id that does not exist stays a silent no-op with a
// site configured, as it is single-site.
func TestInviteEditOfUnknownIDStaysSilent(t *testing.T) {
	b := openAt(t, pgtest.DSN(t), siteOther)
	if err := b.AddressInvite(context.Background(), "inv-unknown", "pat@example.org"); err != nil {
		t.Fatalf("AddressInvite of an unknown id: %v", err)
	}
	if err := b.RecordInviteSend(context.Background(), "inv-unknown", "pat@example.org", SentViaEmail, 0); err != nil {
		t.Fatalf("RecordInviteSend of an unknown id: %v", err)
	}
}

// applied turns a (moved, error) result into one error: a write that matched
// no row without saying why did not do what the test asked of it.
func applied(ok bool, err error) error {
	if err != nil {
		return err
	}
	if !ok {
		return errors.New("the write matched no row")
	}
	return nil
}

// The other writes on a proposal: manifest and draft edits (inventory C5), the
// GitHub login and repository grants (C6), archive, restore and retry (C9) and
// the enrolled mark (C20). TestOwnedWrites runs them with the rest.
func init() {
	withManifest := func(t *testing.T, by *Store, status string) *Proposal {
		t.Helper()
		p := newProposalIn(t, by, ProposalProposed)
		ctx := context.Background()
		if _, err := by.DB().ExecContext(ctx, `UPDATE onboard_proposals SET manifest_json = $1, status = $2 WHERE id = $3`,
			validRestoreManifest, status, p.ID); err != nil {
			t.Fatal(err)
		}
		return p
	}
	ownedWrites = append(ownedWrites,
		ownedWrite{"UpdateProposalManifest", func(t *testing.T, by *Store) func(*Store) error {
			p := newProposalIn(t, by, ProposalProposed)
			return func(at *Store) error { return at.UpdateProposalManifest(context.Background(), p.ID, `{"a":1}`) }
		}},
		ownedWrite{"SetProposalOrgSource", func(t *testing.T, by *Store) func(*Store) error {
			p := newProposalIn(t, by, ProposalSponsorApproved)
			return func(at *Store) error { return at.SetProposalOrgSource(context.Background(), p.ID, OrgSourceOperator) }
		}},
		ownedWrite{"CompleteProposal", func(t *testing.T, by *Store) func(*Store) error {
			p := newProposalIn(t, by, ProposalProposed) // Complete is false: a draft
			return func(at *Store) error {
				return at.CompleteProposal(context.Background(), p.ID, p.Handle, `{"a":1}`, "draft completed")
			}
		}},
		ownedWrite{"UpdateDraftNote", func(t *testing.T, by *Store) func(*Store) error {
			p := newProposalIn(t, by, ProposalProposed)
			return func(at *Store) error { return at.UpdateDraftNote(context.Background(), p.ID, "still incomplete") }
		}},
		ownedWrite{"SetProposalGitHub", func(t *testing.T, by *Store) func(*Store) error {
			p := withManifest(t, by, ProposalOnboarded)
			return func(at *Store) error {
				_, err := at.SetProposalGitHub(context.Background(), p.ID, "octo-login")
				return err
			}
		}},
		ownedWrite{"SetProposalRepoGrants", func(t *testing.T, by *Store) func(*Store) error {
			p := newProposalIn(t, by, ProposalOnboarded)
			return func(at *Store) error { return at.SetProposalRepoGrants(context.Background(), p.ID, `[]`) }
		}},
		ownedWrite{"SetProposalRepoOverrides", func(t *testing.T, by *Store) func(*Store) error {
			p := newProposalIn(t, by, ProposalOnboarded)
			return func(at *Store) error { return at.SetProposalRepoOverrides(context.Background(), p.ID, `{}`) }
		}},
		ownedWrite{"ArchiveProposal", func(t *testing.T, by *Store) func(*Store) error {
			p := newProposalIn(t, by, ProposalOnboarded)
			return func(at *Store) error {
				return applied(at.ArchiveProposal(context.Background(), p.ID, "never redeemed"))
			}
		}},
		ownedWrite{"RestoreProposal", func(t *testing.T, by *Store) func(*Store) error {
			p := withManifest(t, by, ProposalArchived)
			return func(at *Store) error { return applied(at.RestoreProposal(context.Background(), p.ID, "admin")) }
		}},
		ownedWrite{"RetryProposal", func(t *testing.T, by *Store) func(*Store) error {
			p := withManifest(t, by, ProposalFailed)
			return func(at *Store) error { return at.RetryProposal(context.Background(), p.ID) }
		}},
		ownedWrite{"MarkEnrolled", func(t *testing.T, by *Store) func(*Store) error {
			p := newProposalIn(t, by, ProposalOnboarded)
			return func(at *Store) error { return applied(at.MarkEnrolled(context.Background(), p.ID)) }
		}},
	)
}

// A guarded write keeps its old answer when the row is this site's and the
// status is what refuses it: false or the status error, never ErrNotOwnerSite.
func TestOwnedGuardedWritesKeepTheirStatusAnswers(t *testing.T) {
	ctx := context.Background()
	b := openAt(t, pgtest.DSN(t), siteOther)
	p := newProposalIn(t, b, ProposalProposed)
	if ok, err := b.ArchiveProposal(ctx, p.ID, "x"); ok || err != nil {
		t.Fatalf("archive of a proposed row = %v, %v; want false, nil", ok, err)
	}
	if ok, err := b.RestoreProposal(ctx, p.ID, "admin"); ok || err != nil {
		t.Fatalf("restore of a proposed row = %v, %v; want false, nil", ok, err)
	}
	if err := b.RetryProposal(ctx, p.ID); !errors.Is(err, ErrProposalNotFailed) {
		t.Fatalf("retry of a proposed row: err = %v, want ErrProposalNotFailed", err)
	}
	if ok, err := b.MarkEnrolled(ctx, p.ID); ok || err != nil {
		t.Fatalf("enrolled mark of a proposed row = %v, %v; want false, nil", ok, err)
	}
	if ok, err := b.ArchiveProposal(ctx, "prop-unknown", "x"); ok || err != nil {
		t.Fatalf("archive of an unknown id = %v, %v; want false, nil", ok, err)
	}
	if err := b.UpdateProposalManifest(ctx, "prop-unknown", `{"a":1}`); !errors.Is(err, ErrNotFound) {
		t.Fatalf("manifest edit of an unknown id: err = %v, want ErrNotFound", err)
	}
}
