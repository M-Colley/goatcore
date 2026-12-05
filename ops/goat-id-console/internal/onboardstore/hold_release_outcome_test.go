package onboardstore

import (
	"errors"
	"net/url"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

// siteDB is one cut-off site: its store and the schema its tables are in.
type siteDB struct {
	*Store
	schema string
}

func openSiteDB(t *testing.T, site siteid.Identity) siteDB {
	t.Helper()
	dsn := pgtest.DSN(t)
	u, err := url.Parse(dsn)
	if err != nil {
		t.Fatal(err)
	}
	return siteDB{openAt(t, dsn, site), u.Query().Get("search_path")}
}

// heal makes from's copy of the action row win at to, as Spock's last write
// wins does on insert_exists, and brings over every outcome row to lacks.
func heal(t *testing.T, from, to siteDB, actionID string) {
	t.Helper()
	ctx := t.Context()
	if _, err := to.db.ExecContext(ctx, `DELETE FROM onboard_actions WHERE id = $1`, actionID); err != nil {
		t.Fatal(err)
	}
	if _, err := to.db.ExecContext(ctx, `INSERT INTO onboard_actions SELECT * FROM `+from.schema+`.onboard_actions WHERE id = $1`, actionID); err != nil {
		t.Fatal(err)
	}
	if _, err := to.db.ExecContext(ctx, `INSERT INTO onboard_action_outcomes SELECT * FROM `+from.schema+`.onboard_action_outcomes o
		WHERE o.action_id = $1 ON CONFLICT DO NOTHING`, actionID); err != nil {
		t.Fatal(err)
	}
}

// A release finished at A and asked again at B while cut off is one action
// after heal, whichever site's action row last write wins keeps: A's outcome
// is at both sites, the action reads done with A's result, and B's runner has
// nothing to claim, so the release is not carried out a second time.
func TestHoldReleaseOutcomeSurvivesHealInEitherOrder(t *testing.T) {
	for _, keep := range []string{"site_a's action row", "site_b's action row"} {
		t.Run(keep, func(t *testing.T) {
			ctx := t.Context()
			a := openSiteDB(t, siteHub)
			b := openSiteDB(t, siteOther)
			entered := time.Date(2027, 1, 15, 8, 0, 0, 0, time.UTC)
			params := `{"site":"zagros","peer_id":"peer-1","hold_entered_at":"2027-01-15T08:00:00Z"}`
			atA, err := a.EnqueueHoldAction(ctx, "zagros", "peer-1", entered, "pat", "ops-a@example.org", params)
			if err != nil {
				t.Fatal(err)
			}
			if err := a.ClaimAction(ctx, atA.ID, "runner-a"); err != nil {
				t.Fatal(err)
			}
			if err := a.SetReleaseActionResult(ctx, atA.ID, claimedActionToken(t, a.Store, atA.ID), ActionDone,
				`{"release":{"outcome":"released"}}`, "", "peer-1", entered, "ops-a@example.org", false); err != nil {
				t.Fatal(err)
			}
			atB, err := b.EnqueueHoldAction(ctx, "zagros", "peer-1", entered, "pat", "ops-b@example.org", params)
			if err != nil {
				t.Fatal(err)
			}
			if atB.ID != atA.ID {
				t.Fatalf("site_b's ask is %s, not site_a's release %s", atB.ID, atA.ID)
			}

			if keep == "site_a's action row" {
				heal(t, a, b, atA.ID)
				heal(t, b, a, atA.ID) // no outcome at B to bring; A's row already there
			} else {
				heal(t, b, a, atA.ID)
				heal(t, a, b, atA.ID)
			}
			for _, s := range []siteDB{a, b} {
				got, err := s.GetAction(ctx, atA.ID)
				if err != nil {
					t.Fatal(err)
				}
				if got.Status != ActionDone || got.ResultJSON != `{"release":{"outcome":"released"}}` || got.FinishedAt == nil {
					t.Fatalf("%s after heal keeping %s: action %+v; want site_a's done release", s.schema, keep, got)
				}
				queued, err := s.ListActions(ctx, ActionQueued)
				if err != nil {
					t.Fatal(err)
				}
				if len(queued) != 0 {
					t.Fatalf("%s after heal keeping %s: %d queued actions, want none", s.schema, keep, len(queued))
				}
			}
			if err := b.ClaimAction(ctx, atA.ID, "runner-b"); !errors.Is(err, ErrActionNotQueued) && !errors.Is(err, ErrNotOwnerSite) {
				t.Fatalf("site_b's runner claims the finished release: %v", err)
			}
			if _, err := b.EnqueueHoldAction(ctx, "zagros", "peer-1", entered, "pat", "ops-b@example.org", params); err != nil {
				t.Fatalf("a release asked after the finished one: %v", err)
			}
		})
	}
}

// A release outcome is never changed or taken away: heal can only add one.
func TestHoldReleaseOutcomeIsInsertOnly(t *testing.T) {
	ctx := t.Context()
	a := openSiteDB(t, siteHub)
	entered := time.Date(2027, 1, 15, 8, 0, 0, 0, time.UTC)
	act, err := a.EnqueueHoldAction(ctx, "zagros", "peer-1", entered, "pat", "ops@example.org",
		`{"site":"zagros","peer_id":"peer-1","hold_entered_at":"2027-01-15T08:00:00Z"}`)
	if err != nil {
		t.Fatal(err)
	}
	if err := a.ClaimAction(ctx, act.ID, "runner"); err != nil {
		t.Fatal(err)
	}
	token := claimedActionToken(t, a.Store, act.ID)
	if err := a.SetReleaseActionResult(ctx, act.ID, token, ActionFailed, `{}`, "mesh unreachable", "peer-1", entered, "ops@example.org", false); err != nil {
		t.Fatal(err)
	}
	if err := a.SetReleaseActionResult(ctx, act.ID, token, ActionDone, `{}`, "", "peer-1", entered, "ops@example.org", false); !errors.Is(err, ErrActionNotClaimed) {
		t.Fatalf("second result for a finished release: want ErrActionNotClaimed, got %v", err)
	}
	if _, err := a.db.ExecContext(ctx, `UPDATE onboard_action_outcomes SET status = 'done'`); err == nil {
		t.Fatal("an outcome was updated")
	}
	if _, err := a.db.ExecContext(ctx, `DELETE FROM onboard_action_outcomes`); err == nil {
		t.Fatal("an outcome was deleted")
	}
	if moved, err := a.requeueStaleReleaseClaimsAt(ctx, time.Nanosecond, time.Now().Add(time.Hour)); err != nil || moved != 0 {
		t.Fatalf("requeue of a finished release moved=%d err=%v, want none", moved, err)
	}
}
