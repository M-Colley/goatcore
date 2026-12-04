package onboardstore

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jmoiron/sqlx"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgtest"
)

func collisionsFor(t *testing.T, s *Store, table, value string) []string {
	t.Helper()
	var kinds []string
	if err := s.DB().SelectContext(context.Background(), &kinds,
		`SELECT kind || ' ' || detail FROM value_collisions WHERE table_name = $1 AND value = $2 ORDER BY 1`, table, value); err != nil {
		t.Fatalf("read value_collisions: %v", err)
	}
	return kinds
}

// An ssh key row's id is derived from the handle and the key body, so two
// sites that take one key for one person write one row (inventory C23). The
// id is the one the partition harness computes in SQL.
func TestSSHKeyIDIsDerivedFromHandleAndBody(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	k := submittedSSHKey(t, a)
	if k.ID != SSHKeyID(k.Handle, k.KeyBody) {
		t.Fatalf("id = %q, want SSHKeyID = %q", k.ID, SSHKeyID(k.Handle, k.KeyBody))
	}
	var inSQL string
	if err := a.DB().GetContext(ctx, &inSQL,
		`SELECT 'sshk-' || left(encode(sha256(convert_to($1 || E'\n' || $2, 'UTF8')), 'hex'), 16)`, k.Handle, k.KeyBody); err != nil {
		t.Fatal(err)
	}
	if inSQL != k.ID {
		t.Fatalf("SQL form = %q, Go form = %q", inSQL, k.ID)
	}
	if other := SSHKeyID(k.Handle+"x", k.KeyBody); other == k.ID {
		t.Fatalf("another handle gave the same id %q", other)
	}
}

// With a site the unique index on live operator keys is gone (version 4), and
// a single-site store keeps it.
func TestOperatorKeysLiveIndexOnlyWithoutASite(t *testing.T) {
	ctx := context.Background()
	hasIndex := func(s *Store) bool {
		t.Helper()
		var n int
		if err := s.DB().GetContext(ctx, &n,
			`SELECT count(*) FROM pg_indexes WHERE schemaname = current_schema() AND indexname = 'operator_keys_live'`); err != nil {
			t.Fatal(err)
		}
		return n == 1
	}
	single, err := Open(pgtest.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = single.Close() })
	if !hasIndex(single) {
		t.Fatal("single-site store: operator_keys_live missing")
	}
	if a := openAt(t, pgtest.DSN(t), siteHub); hasIndex(a) {
		t.Fatal("store with a site: operator_keys_live still there")
	}
}

// Without the index, concurrent requests for one person and goatnet at one
// site still make one live row: the check runs under a lock on the pair.
func TestRequestOperatorKeyKeepsOneLiveKeyUnderALock(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	handle := fmt.Sprintf("op-lock-%d", time.Now().UnixNano())
	const n = 8
	ids := make([]string, n)
	errs := make([]error, n)
	var wg sync.WaitGroup
	for i := range n {
		wg.Add(1)
		go func() {
			defer wg.Done()
			k, err := a.RequestOperatorKey(ctx, &OperatorKey{Handle: handle, Env: "zagros"})
			errs[i] = err
			if k != nil {
				ids[i] = k.ID
			}
		}()
	}
	wg.Wait()
	for i := range n {
		if errs[i] != nil {
			t.Fatalf("request %d: %v", i, errs[i])
		}
		if ids[i] != ids[0] {
			t.Fatalf("request %d returned %q, request 0 %q: want one row", i, ids[i], ids[0])
		}
	}
	var rows int
	if err := a.DB().GetContext(ctx, &rows, `SELECT count(*) FROM operator_keys WHERE handle = $1`, handle); err != nil || rows != 1 {
		t.Fatalf("rows for %s = %d, %v; want 1", handle, rows, err)
	}
}

// liveOperatorKeyFromElsewhere writes a second live request for k's person and
// goatnet, as replication delivers one another site took while cut off.
func liveOperatorKeyFromElsewhere(t *testing.T, s *Store, k *OperatorKey) string {
	t.Helper()
	id := k.ID + "-b"
	for _, q := range []string{
		`INSERT INTO operator_key_requesters (id, requested_by) VALUES ($1, 'direct')`,
		`INSERT INTO operator_keys (id, created_at, handle, env, status, owner_site) SELECT $1, created_at, handle, env, status, owner_site FROM operator_keys WHERE id = $2`,
	} {
		args := []any{id}
		if strings.Contains(q, "$2") {
			args = append(args, k.ID)
		}
		if _, err := s.DB().ExecContext(context.Background(), q, args...); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	return id
}

// Two live requests for one person and goatnet are one entry in the queue,
// and only one of them can become a key.
func TestTwoLiveOperatorKeysAreOneQueueEntryAndOneKey(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	k := requestedOperatorKey(t, a)
	if got := collisionsFor(t, a, "operator_keys", k.Handle); len(got) != 0 {
		t.Fatalf("one request: queue = %v, want none", got)
	}
	other := liveOperatorKeyFromElsewhere(t, a, k)
	got := collisionsFor(t, a, "operator_keys", k.Handle)
	if len(got) != 1 || !strings.HasPrefix(got[0], "invariant 2 live operator keys on zagros") {
		t.Fatalf("two requests: queue = %v, want one invariant entry", got)
	}
	if _, err := a.ApproveOperatorKey(ctx, k.ID, "admin", nil); err != nil {
		t.Fatalf("approve the first: %v", err)
	}
	if _, err := a.ApproveOperatorKey(ctx, other, "admin", nil); !errors.Is(err, ErrOperatorKeyWrongState) || !strings.Contains(err.Error(), k.ID) {
		t.Fatalf("approve the second: err = %v, want ErrOperatorKeyWrongState naming %s", err, k.ID)
	}
	row, err := a.OperatorKey(ctx, other)
	if err != nil || row.Status != OperatorKeyRequested || row.Secret != "" || row.Fingerprint != "" {
		t.Fatalf("second request after the refusal = %+v, %v; want still requested, nothing minted", row, err)
	}
}

// Two live proposals for one email, in any case, are one entry in the queue
// (inventory C1, C3); a rejected one is not live.
func TestTwoLiveProposalsForOneEmailAreOneQueueEntry(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	who := fmt.Sprintf("c4-%d", time.Now().UnixNano())
	email := who + "@example.org"
	add := func(handle, mail, status string) {
		t.Helper()
		p := &Proposal{Sponsor: "op", Env: "zagros", Handle: handle, Email: mail, ManifestJSON: "{}", Status: status}
		if err := a.CreateProposal(ctx, p); err != nil {
			t.Fatalf("create proposal: %v", err)
		}
	}
	add(who+"-a", email, ProposalProposed)
	add(who+"-r", email, ProposalRejected)
	if got := collisionsFor(t, a, "onboard_proposals", email); len(got) != 0 {
		t.Fatalf("one live proposal: queue = %v, want none", got)
	}
	add(who+"-b", strings.ToUpper(email), ProposalProposed)
	if got := collisionsFor(t, a, "onboard_proposals", email); len(got) != 1 || got[0] != "invariant 2 live proposals" {
		t.Fatalf("two live proposals: queue = %v, want one invariant entry", got)
	}
}

// An ssh key both sites wrote under its derived id is listed with its handle,
// read from the resolution Spock records (insert_exists). The test stands in
// for Spock's table with the columns the view reads; the partition harness
// scenario console-c4-ssh-key-both-sides reads Spock's own.
func TestSSHKeyResolutionIsListedByHandle(t *testing.T) {
	ctx := context.Background()
	a := openAt(t, pgtest.DSN(t), siteHub)
	k := submittedSSHKey(t, a)
	tuple := fmt.Sprintf(`{"id":%q,"created_at":1,"handle":%q,"email":"","env":"zagros"}`, k.ID, k.Handle)
	spockResolutionsStandIn(t, a.DB())
	if _, err := a.DB().ExecContext(ctx, `INSERT INTO spock.resolutions (relname, conflict_type, remote_tuple, remote_origin, log_time)
		VALUES ('public.ssh_keys', 'insert_exists', $1, 1, now()), ('public.ssh_keys', 'update_differs', $1, 1, now())`, tuple); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		_, _ = a.DB().ExecContext(context.Background(), `DELETE FROM spock.resolutions WHERE remote_tuple = $1`, tuple)
	})
	if got := collisionsFor(t, a, "ssh_keys", k.Handle); len(got) != 1 || got[0] != "collision insert_exists" {
		t.Fatalf("queue for %s = %v, want one insert_exists collision", k.Handle, got)
	}
}

// spockResolutionsStandIn creates the stand-in for Spock's resolutions table,
// shared by every test schema of the database, under a lock so that two test
// packages creating it at once do not collide.
func spockResolutionsStandIn(t *testing.T, db *sqlx.DB) {
	t.Helper()
	tx, err := db.BeginTxx(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = tx.Rollback() }()
	for _, q := range []string{
		`SELECT pg_advisory_xact_lock(hashtext('spock stand-in'))`,
		`CREATE SCHEMA IF NOT EXISTS spock`,
		`CREATE TABLE IF NOT EXISTS spock.resolutions (relname text, conflict_type text, remote_tuple text, remote_origin integer, log_time timestamptz)`,
	} {
		if _, err := tx.ExecContext(context.Background(), q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
	if err := tx.Commit(); err != nil {
		t.Fatal(err)
	}
}
