package onboardstore

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

func submittedSSHKey(t *testing.T, by *Store) *SSHKey {
	t.Helper()
	rowSeq++
	f := strings.Fields(mustGenerateEd25519AuthorizedKey("person@laptop"))
	k, err := by.SubmitSSHKey(context.Background(), &SSHKey{
		Handle: fmt.Sprintf("key-%d-%d", time.Now().UnixNano(), rowSeq), KeyType: f[0], KeyBody: f[1], Comment: f[2], Env: "zagros",
	}, 90)
	if err != nil {
		t.Fatalf("submit ssh key: %v", err)
	}
	return k
}

func requestedOperatorKey(t *testing.T, by *Store) *OperatorKey {
	t.Helper()
	rowSeq++
	k, err := by.RequestOperatorKey(context.Background(), &OperatorKey{
		Handle: fmt.Sprintf("op-%d-%d", time.Now().UnixNano(), rowSeq), Env: "zagros"})
	if err != nil {
		t.Fatalf("request operator key: %v", err)
	}
	return k
}

func openReactivation(t *testing.T, by *Store) ReactivationRequest {
	t.Helper()
	rowSeq++
	peer := fmt.Sprintf("peer-%d-%d", time.Now().UnixNano(), rowSeq)
	req, created, err := by.RequestReactivation(context.Background(), peer, "peer", "handle", time.Unix(1_760_000_000, 0))
	if err != nil || !created {
		t.Fatalf("request reactivation: created=%v err=%v", created, err)
	}
	return req
}

// The decisions on ssh keys, operator keys and reactivation requests that the
// write inventory puts in class 2 (C24 approve and reject, C27, C22 decline).
// TestOwnedWrites runs them with the rest.
func init() {
	ownedWrites = append(ownedWrites,
		ownedWrite{"ApproveSSHKey", func(t *testing.T, by *Store) func(*Store) error {
			k := submittedSSHKey(t, by)
			return func(at *Store) error { return at.ApproveSSHKey(context.Background(), k.ID, "admin") }
		}},
		ownedWrite{"RejectSSHKey", func(t *testing.T, by *Store) func(*Store) error {
			k := submittedSSHKey(t, by)
			return func(at *Store) error { return at.RejectSSHKey(context.Background(), k.ID, "admin") }
		}},
		ownedWrite{"ApproveOperatorKey", func(t *testing.T, by *Store) func(*Store) error {
			k := requestedOperatorKey(t, by)
			return func(at *Store) error {
				_, err := at.ApproveOperatorKey(context.Background(), k.ID, "admin", nil)
				return err
			}
		}},
		ownedWrite{"RejectOperatorKey", func(t *testing.T, by *Store) func(*Store) error {
			k := requestedOperatorKey(t, by)
			return func(at *Store) error {
				_, err := at.RejectOperatorKey(context.Background(), k.ID, "admin", "no", nil)
				return err
			}
		}},
		ownedWrite{"CollectOperatorKey", func(t *testing.T, by *Store) func(*Store) error {
			k := requestedOperatorKey(t, by)
			if _, err := by.ApproveOperatorKey(context.Background(), k.ID, "admin", nil); err != nil {
				t.Fatalf("approve: %v", err)
			}
			return func(at *Store) error {
				secret, err := at.CollectOperatorKey(context.Background(), k.ID, k.Handle)
				if err == nil && secret == "" {
					return errors.New("collected an empty key")
				}
				return err
			}
		}},
		ownedWrite{"DeclineReactivationRequest", func(t *testing.T, by *Store) func(*Store) error {
			req := openReactivation(t, by)
			return func(at *Store) error {
				return applied(at.DeclineReactivationRequest(context.Background(), req.ID, "admin", "not yet"))
			}
		}},
	)
}

// A refused operator-key approval at a site that does not own the request
// mints nothing: the row keeps its requested state and carries no fingerprint.
func TestRefusedOperatorKeyApprovalMintsNothing(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)
	k := requestedOperatorKey(t, b)
	if _, err := a.ApproveOperatorKey(ctx, k.ID, "admin", nil); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("approve at site_a: err = %v, want ErrNotOwnerSite", err)
	}
	got, err := b.OperatorKey(ctx, k.ID)
	if err != nil || got.Status != OperatorKeyRequested || got.Fingerprint != "" || got.Secret != "" {
		t.Fatalf("request after the refused approval = %+v, %v; want still requested, nothing minted", got, err)
	}
	// A caller who is not the requester learns nothing at either site.
	if _, err := a.CollectOperatorKey(ctx, k.ID, "somebody-else"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("collect by another handle at site_a: err = %v, want ErrNotFound", err)
	}
}

// Writes on these tables that the inventory puts in another class stay open
// at every site: a submission or request (unique by value, new rows), an
// installer's report, and a revoke.
func TestKeyWritesOfOtherClassesAreNotOwnerFiltered(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)

	// C24 installer reports (X9), then C25 revoke (class 3), on site_b's key.
	k := submittedSSHKey(t, b)
	if err := b.ApproveSSHKey(ctx, k.ID, "admin"); err != nil {
		t.Fatal(err)
	}
	if err := a.RecordSSHKeySkip(ctx, k.ID, "installer", "no manifest"); err != nil {
		t.Fatalf("skip report at site_a: %v", err)
	}
	if err := a.MarkSSHKeyInstalled(ctx, k.ID, "installer"); err != nil {
		t.Fatalf("installed report at site_a: %v", err)
	}
	if err := a.RevokeSSHKey(ctx, k.ID, "admin"); err != nil {
		t.Fatalf("ssh key revoke at site_a: %v", err)
	}

	// C23: the same person resubmits a rejected key at the other site.
	rejected := submittedSSHKey(t, b)
	if err := b.RejectSSHKey(ctx, rejected.ID, "admin"); err != nil {
		t.Fatal(err)
	}
	again, err := a.SubmitSSHKey(ctx, &SSHKey{Handle: rejected.Handle, KeyType: rejected.KeyType, KeyBody: rejected.KeyBody, Env: "zagros"}, 90)
	if err != nil || again.ID != rejected.ID || again.Status != SSHKeySubmitted || again.OwnerSite != "site_b" {
		t.Fatalf("resubmission at site_a = %+v, %v; want the same row reopened and still owned by site_b", again, err)
	}

	// C26 request at any site returns the live row; C28 revoke at any site.
	op := requestedOperatorKey(t, b)
	same, err := a.RequestOperatorKey(ctx, &OperatorKey{Handle: op.Handle, Env: "zagros"})
	if err != nil || same.ID != op.ID {
		t.Fatalf("repeat request at site_a = %+v, %v; want the existing row", same, err)
	}
	if _, err := b.ApproveOperatorKey(ctx, op.ID, "admin", nil); err != nil {
		t.Fatal(err)
	}
	if row, err := a.RevokeOperatorKey(ctx, op.ID, "admin", "left"); err != nil || row.Status != OperatorKeyRevoked {
		t.Fatalf("operator key revoke at site_a = %+v, %v; want revoked", row, err)
	}

	// C21: a declined request reopened at the other site keeps its owner.
	req := openReactivation(t, b)
	if ok, err := b.DeclineReactivationRequest(ctx, req.ID, "admin", "not yet"); err != nil || !ok {
		t.Fatal(ok, err)
	}
	reopened, created, err := a.RequestReactivation(ctx, req.PeerID, "peer", "handle", time.Unix(req.HoldEnteredAt, 0))
	if err != nil || !created || reopened.ID != req.ID {
		t.Fatalf("reopen at site_a = %+v, created=%v, %v; want the same row reopened", reopened, created, err)
	}
	var owner string
	if err := a.DB().GetContext(ctx, &owner, `SELECT owner_site FROM probation_reactivation_requests WHERE id = $1`, req.ID); err != nil || owner != "site_b" {
		t.Fatalf("owner after the reopen = %q, %v; want site_b", owner, err)
	}
}

// A request whose hold has ended is closed on a read of the queue. Only the
// owner site stores that; any other site reports false with no error and
// leaves the row open.
func TestCloseReactivationRequestIsStoredOnlyAtTheOwner(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	single, err := Open(dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = single.Close() })
	unowned := openReactivation(t, single)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)
	ofB := openReactivation(t, b)

	closeAt := func(s *Store, req ReactivationRequest) (bool, error) {
		return s.CloseReactivationRequest(ctx, req.PeerID, time.Unix(req.HoldEnteredAt, 0), "system")
	}
	if ok, err := closeAt(a, ofB); ok || err != nil {
		t.Fatalf("close at site_a of a site_b request = %v, %v; want false, nil", ok, err)
	}
	if got, _ := b.GetReactivationRequest(ctx, ofB.ID); got.Status != ReactivationOpen {
		t.Fatalf("site_b's request after the read at site_a is %q, want open", got.Status)
	}
	if ok, err := closeAt(b, ofB); !ok || err != nil {
		t.Fatalf("close at the owner = %v, %v; want true, nil", ok, err)
	}
	if ok, err := closeAt(b, unowned); ok || err != nil {
		t.Fatalf("close at site_b of an unowned request = %v, %v; want false, nil", ok, err)
	}
	if ok, err := closeAt(a, unowned); !ok || err != nil {
		t.Fatalf("close at the hub of an unowned request = %v, %v; want true, nil", ok, err)
	}
	// Single-site closes any open request, as before.
	another := openReactivation(t, b)
	if ok, err := closeAt(single, another); !ok || err != nil {
		t.Fatalf("single-site close = %v, %v; want true, nil", ok, err)
	}
}

// Collection, through the method the routes call (CollectOperatorKeyAs), is
// made only at the key's owner site: the row and its secret replicate, so
// another site could otherwise hand the same secret over a second time and
// bind its holder in its own copy (review of the keys' owner_site).
func TestOperatorKeyIsCollectedOnlyAtItsOwnerSite(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)
	k := requestedOperatorKey(t, b)
	if _, err := b.ApproveOperatorKey(ctx, k.ID, "admin", nil); err != nil {
		t.Fatalf("approve at site_b, the owner: %v", err)
	}
	if _, err := a.CollectOperatorKeyAs(ctx, k.ID, k.Handle, ""); !errors.Is(err, ErrNotOwnerSite) {
		t.Fatalf("collect at site_a: err = %v, want ErrNotOwnerSite", err)
	}
	if _, err := a.CollectOperatorKeyAs(ctx, k.ID, "somebody-else", ""); !errors.Is(err, ErrNotFound) {
		t.Fatalf("collect by another handle at site_a: err = %v, want ErrNotFound", err)
	}
	secret, err := b.CollectOperatorKeyAs(ctx, k.ID, k.Handle, "")
	if err != nil || secret == "" {
		t.Fatalf("collect at site_b, the owner: %q, %v", secret, err)
	}
}

// The two-person rule is applied before the owner check, so a requester who
// tries to approve their own key is refused, and audited, as such at every
// site (review of the keys' owner_site).
func TestOperatorKeySelfDecisionIsRefusedBeforeTheOwnerCheck(t *testing.T) {
	ctx := context.Background()
	dsn := pgtest.DSN(t)
	a := openAt(t, dsn, siteHub)
	b := openAt(t, dsn, siteOther)
	k := requestedOperatorKey(t, b)
	if _, err := a.ApproveOperatorKey(ctx, k.ID, k.Handle, []string{k.Handle}); !errors.Is(err, ErrOperatorKeySelfDecision) {
		t.Fatalf("self-approval at site_a: err = %v, want ErrOperatorKeySelfDecision", err)
	}
	if _, err := a.RejectOperatorKey(ctx, k.ID, k.Handle, "no", []string{k.Handle}); !errors.Is(err, ErrOperatorKeySelfDecision) {
		t.Fatalf("self-rejection at site_a: err = %v, want ErrOperatorKeySelfDecision", err)
	}
}
