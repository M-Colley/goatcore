package registry

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"testing"
	"time"

	_ "github.com/jackc/pgx/v5/stdlib"
)

func openLockTest(t *testing.T) (*Registry, string) {
	t.Helper()
	dsn := templateDSN(t)
	r, err := Open(dsn)
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	t.Cleanup(func() { _ = r.Close() })
	return r, dsn
}

// As many collections as the main pool has connections, each holding its
// slot's lock, leave the main pool free for the work they do under it.
func TestCollectionLocksDoNotTakeTheMainPool(t *testing.T) {
	r, _ := openLockTest(t)
	ctx := t.Context()
	var unlocks []func()
	defer func() {
		for _, u := range unlocks {
			u()
		}
	}()
	for i := 0; i < collectionLockConns; i++ {
		u, err := r.LockSlotCollection(ctx, fmt.Sprintf("slot-%d", i))
		if err != nil {
			t.Fatalf("lock %d: %v", i, err)
		}
		unlocks = append(unlocks, u)
	}
	qctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	if _, err := r.SlotRanges(qctx); err != nil {
		t.Fatalf("a read while %d collection locks are held: %v", collectionLockConns, err)
	}
}

// A second collection of a held slot waits its bound and is told the slot is
// busy, not that the database failed.
func TestASecondCollectionOfAHeldSlotIsBusy(t *testing.T) {
	r, _ := openLockTest(t)
	r.lockWait = 300 * time.Millisecond
	ctx := t.Context()
	u, err := r.LockSlotCollection(ctx, "slot-x")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := r.LockSlotCollection(ctx, "slot-x"); !errors.Is(err, ErrCollectionBusy) {
		t.Fatalf("second lock of a held slot: %v, want ErrCollectionBusy", err)
	}
	u()
	u2, err := r.LockSlotCollection(ctx, "slot-x")
	if err != nil {
		t.Fatalf("lock after release: %v", err)
	}
	u2()
}

// A release that fails ends the lock's session, so the lock does not stay
// held on a connection handed back to the pool.
func TestAFailedReleaseEndsTheLock(t *testing.T) {
	r, dsn := openLockTest(t)
	ctx := t.Context()
	saved := unlockSQL
	unlockSQL = `SELECT 1/0 WHERE $1::text IS NOT NULL`
	t.Cleanup(func() { unlockSQL = saved })
	u, err := r.LockSlotCollection(ctx, "slot-y")
	if err != nil {
		t.Fatal(err)
	}
	u()
	other, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = other.Close() }()
	deadline := time.Now().Add(5 * time.Second)
	for {
		var got bool
		if err := other.QueryRowContext(ctx,
			`SELECT pg_try_advisory_lock(hashtextextended('portal-collect:' || $1, 0))`, "slot-y").Scan(&got); err != nil {
			t.Fatal(err)
		}
		if got {
			return
		}
		if time.Now().After(deadline) {
			t.Fatal("the lock is still held after its release failed")
		}
		time.Sleep(100 * time.Millisecond)
	}
}
