package registry_test

// Schema version 2, the multi-writer schema (ADR 1165 step B): the rules each
// site applies on its own. What two sites do to each other across a cut is
// the partition harness's (ops/postgres/spock/tests/partition-harness,
// scenarios portal-*); these tests hold the single-site half of each rule.

import (
	"errors"
	"os"
	"regexp"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registry"
	"github.com/usareur-af/goatcore/ops/goat-zenoh-portal/internal/registrytest"
)

func TestMigrationsAreNumberedInOrder(t *testing.T) {
	if len(registry.Migrations) < 2 {
		t.Fatalf("want version 1 and the multi-writer version, got %d migrations", len(registry.Migrations))
	}
	for i, m := range registry.Migrations {
		if m.Version != i+1 {
			t.Fatalf("migration %d has version %d; versions must run 1, 2, 3, ... with no gap", i, m.Version)
		}
	}
}

// run.sh in the partition harness applies migrations/ in glob order, which is
// the version order only while every name starts with four digits.
func TestMigrationFileNamesAreZeroPadded(t *testing.T) {
	entries, err := os.ReadDir("migrations")
	if err != nil {
		t.Fatal(err)
	}
	re := regexp.MustCompile(`^\d{4}_[a-z0-9_]+\.sql$`)
	for _, e := range entries {
		if !re.MatchString(e.Name()) {
			t.Errorf("migration file %q: name it NNNN_what.sql", e.Name())
		}
	}
	// Versions 1 to 4 are SQL constants in Go (schema.sql, leaves.go,
	// carriage.go); every later version is one file.
	const inGo = 4
	if len(entries) != len(registry.Migrations)-inGo {
		t.Errorf("%d files in migrations/, %d versions after %d embedded", len(entries), len(registry.Migrations)-inGo, inGo)
	}
}

func TestVendorPrefixIsUniqueButNotTheKey(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	v := &registry.Vendor{Prefix: "aardwolf", DisplayName: "Aardwolf", APIKeyHash: "h", APIKeySHA256: "d0"}
	if err := r.CreateVendor(ctx, v); err != nil {
		t.Fatal(err)
	}
	if v.ID == "" {
		t.Fatal("CreateVendor set no id")
	}
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "aardwolf", DisplayName: "again"}); !errors.Is(err, registry.ErrVendorExists) {
		t.Fatalf("second org under one prefix: %v, want ErrVendorExists", err)
	}
	got, err := r.GetVendor(ctx, "aardwolf")
	if err != nil || got.ID != v.ID || got.APIKeyHash != "" || got.APIKeySHA256 != "" {
		t.Fatalf("org row = %+v, %v; want id %s and no key on the row", got, err, v.ID)
	}
	if _, err := r.DB().ExecContext(ctx, `UPDATE vendors SET api_key_hash = 'x' WHERE prefix = 'aardwolf'`); err == nil {
		t.Fatal("a key written onto the org row was accepted")
	}
}

func TestRotationRetiresEveryOlderKey(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "bongo", DisplayName: "Bongo", APIKeyHash: "h0", APIKeySHA256: "d0"}); err != nil {
		t.Fatal(err)
	}
	if err := r.UpdateVendorAPIKey(ctx, "bongo", "h1", "d1"); err != nil {
		t.Fatal(err)
	}
	if _, err := r.VendorByAPIKeySHA256(ctx, "d0"); !errors.Is(err, registry.ErrNotFound) {
		t.Fatalf("old key after rotation: %v, want ErrNotFound", err)
	}
	if v, err := r.VendorByAPIKeySHA256(ctx, "d1"); err != nil || v.Prefix != "bongo" {
		t.Fatalf("new key after rotation = %+v, %v", v, err)
	}
	if err := r.UpdateVendorAPIKey(ctx, "nobody", "h", "d"); !errors.Is(err, registry.ErrNotFound) {
		t.Fatalf("rotating an unknown org: %v, want ErrNotFound", err)
	}
	var revoked int
	if err := r.DB().GetContext(ctx, &revoked,
		`SELECT count(*) FROM goat_revocations WHERE kind = 'portal.api_key' AND action = 'revoke'`); err != nil || revoked != 1 {
		t.Fatalf("revocation rows = %d, %v; want 1", revoked, err)
	}
	if _, err := r.DB().ExecContext(ctx, `UPDATE vendor_api_keys SET api_key_sha256 = 'd0'`); err == nil {
		t.Fatal("an update of a key row was accepted; key rows are insert-only")
	}
}

func TestLegacyKeyDigestIsLearntLocally(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "civet", DisplayName: "Civet", APIKeyHash: "bcrypt"}); err != nil {
		t.Fatal(err)
	}
	if n, err := r.CountVendorsAwaitingAPIKeyDigest(ctx); err != nil || n != 1 {
		t.Fatalf("awaiting digest = %d, %v; want 1", n, err)
	}
	k, err := r.LegacyAPIKeyFor(ctx, "civet")
	if err != nil || k.APIKeyHash != "bcrypt" {
		t.Fatalf("legacy key = %+v, %v", k, err)
	}
	if err := r.LearnAPIKeyDigest(ctx, k.ID, "dc"); err != nil {
		t.Fatal(err)
	}
	if v, err := r.VendorByAPIKeySHA256(ctx, "dc"); err != nil || v.Prefix != "civet" {
		t.Fatalf("lookup by the learnt digest = %+v, %v", v, err)
	}
	if _, err := r.LegacyAPIKeyFor(ctx, "civet"); !errors.Is(err, registry.ErrNotFound) {
		t.Fatalf("legacy key after learning its digest: %v, want ErrNotFound", err)
	}
	if n, err := r.CountVendorsAwaitingAPIKeyDigest(ctx); err != nil || n != 0 {
		t.Fatalf("awaiting digest = %d, %v; want 0", n, err)
	}
	// A rotation retires the legacy key: its learnt digest stops working.
	if err := r.UpdateVendorAPIKey(ctx, "civet", "h1", "d1"); err != nil {
		t.Fatal(err)
	}
	if _, err := r.VendorByAPIKeySHA256(ctx, "dc"); !errors.Is(err, registry.ErrNotFound) {
		t.Fatalf("learnt digest of a retired key: %v, want ErrNotFound", err)
	}
}

func TestDecisionAtTheOwnerSiteOnly(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	req := &registry.DataAccessRequest{RequesterID: "u1", Producer: "dingo", GranteeKind: "principal", GranteeID: "u1"}
	if err := r.CreateRequest(ctx, req); err != nil {
		t.Fatal(err)
	}
	got, err := r.GetRequest(ctx, req.ID)
	if err != nil || got.OwnerSite != "site_a" || got.Status != registry.RequestPending {
		t.Fatalf("new request = %+v, %v; want pending, owned by site_a", got, err)
	}
	grant := func() *registry.Grant {
		return &registry.Grant{GranteeKind: "principal", GranteeID: "u1", Producer: "dingo", GrantedBy: "custodian"}
	}

	// At another site: refused, and nothing minted.
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	err = r.DecideRequest(ctx, req.ID, registry.RequestDeclined, "custodian", "", "")
	if !errors.Is(err, registry.ErrNotOwnerSite) || !strings.Contains(err.Error(), "site_a") {
		t.Fatalf("decline at site_b: %v, want ErrNotOwnerSite naming site_a", err)
	}
	if err := r.ApproveRequest(ctx, req.ID, "custodian", "", grant()); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("approve at site_b: %v, want ErrNotOwnerSite", err)
	}
	if _, err := r.GetGrant(ctx, registry.GrantIDForRequest(req.ID)); !errors.Is(err, registry.ErrNotFound) {
		t.Fatalf("grant after a refused approval: %v, want ErrNotFound", err)
	}

	// At the owner: once.
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	g := grant()
	if err := r.ApproveRequest(ctx, req.ID, "custodian", "ok", g); err != nil {
		t.Fatal(err)
	}
	if g.ID != registry.GrantIDForRequest(req.ID) {
		t.Fatalf("grant id = %s, want the id derived from the request", g.ID)
	}
	got, err = r.GetRequest(ctx, req.ID)
	if err != nil || got.Status != registry.RequestApproved || got.GrantID == nil || *got.GrantID != g.ID || got.Note != "ok" {
		t.Fatalf("approved request = %+v, %v", got, err)
	}
	if err := r.DecideRequest(ctx, req.ID, registry.RequestDeclined, "custodian", "", ""); !errors.Is(err, registry.ErrRequestNotPending) {
		t.Fatalf("second decision: %v, want ErrRequestNotPending", err)
	}
	if err := r.DecideRequest(ctx, "dar-missing", registry.RequestDeclined, "custodian", "", ""); !errors.Is(err, registry.ErrNotFound) {
		t.Fatalf("deciding an unknown request: %v, want ErrNotFound", err)
	}
}

func TestGrantRevocationIsALedgerRow(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	g := &registry.Grant{GranteeKind: "org", GranteeID: "o", Producer: "eland", GrantedBy: "custodian"}
	if err := r.CreateGrant(ctx, g); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if err := r.RevokeGrant(ctx, g.ID, "custodian"); err != nil {
			t.Fatal(err)
		}
	}
	got, err := r.GetGrant(ctx, g.ID)
	if err != nil || got.Status != registry.GrantRevoked || got.RevokedAt == nil || got.RevokedBy == nil || *got.RevokedBy != "custodian" {
		t.Fatalf("revoked grant = %+v, %v", got, err)
	}
	var rows int
	if err := r.DB().GetContext(ctx, &rows,
		`SELECT count(*) FROM goat_revocations WHERE kind = 'portal.grant' AND subject_id = $1`, g.ID); err != nil || rows != 1 {
		t.Fatalf("ledger rows = %d, %v; want 1 (a repeat revoke at one site adds none)", rows, err)
	}
	if _, err := r.DB().ExecContext(ctx, `UPDATE grants SET status = 'active' WHERE id = $1`, g.ID); err == nil {
		t.Fatal("an update of a grant row was accepted; grant rows are insert-only")
	}
	if err := r.RevokeGrant(ctx, "grant-missing", "custodian"); !errors.Is(err, registry.ErrNotFound) {
		t.Fatalf("revoking an unknown grant: %v, want ErrNotFound", err)
	}
}

func TestSlotRangesAndCollectOnce(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	if _, err := r.InitializeSlotPool(ctx, "salt", 4); err != nil {
		t.Fatal(err)
	}
	ranges, err := registry.ParseSlotRanges("site_a:0-1, site_b:2-3")
	if err != nil {
		t.Fatal(err)
	}
	if err := r.EnsureSlotRanges(ctx, ranges); err != nil {
		t.Fatal(err)
	}
	registrytest.RecordSite(t, r.DB(), "site_b")
	if err := r.SetSite(ctx, "site_b"); err != nil {
		t.Fatal(err)
	}
	s, err := r.AllocateSlot(ctx, "sys-b")
	if err != nil || s.Idx != 2 || s.AssignmentID == nil {
		t.Fatalf("claim at site_b = %+v, %v; want idx 2 with an assignment", s, err)
	}
	registrytest.RecordSite(t, r.DB(), "site_a")
	if err := r.SetSite(ctx, "site_a"); err != nil {
		t.Fatal(err)
	}
	a, err := r.AllocateSlot(ctx, "sys-a")
	if err != nil || a.Idx != 0 {
		t.Fatalf("claim at site_a = %+v, %v; want idx 0", a, err)
	}
	// site_a may not collect site_b's slot.
	if err := r.RequireSlotOwner(ctx, s.SlotID); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("owner check of site_b's slot at site_a: %v", err)
	}
	if err := r.StampSlotCollectedAt(ctx, s.SlotID, s.Generation, ""); !errors.Is(err, registry.ErrNotOwnerSite) {
		t.Fatalf("collect site_b's slot at site_a: %v, want ErrNotOwnerSite", err)
	}
	// Its own, once.
	if err := r.StampSlotCollectedAt(ctx, a.SlotID, a.Generation, ""); err != nil {
		t.Fatal(err)
	}
	if err := r.StampSlotCollectedAt(ctx, a.SlotID, a.Generation, ""); !errors.Is(err, registry.ErrAlreadyDone) {
		t.Fatalf("second collection: %v, want ErrAlreadyDone", err)
	}
	got, err := r.LiveSlotForAlias(ctx, "sys-a")
	if err != nil || got.CollectedAt == nil {
		t.Fatalf("collected slot = %+v, %v; want CollectedAt set", got, err)
	}
	// site_a's range is full; it does not take site_b's slot 3.
	if _, err := r.AllocateSlot(ctx, "sys-a2"); err != nil {
		t.Fatalf("second claim at site_a: %v", err)
	}
	if _, err := r.AllocateSlot(ctx, "sys-a3"); !errors.Is(err, registry.ErrSlotPoolExhausted) {
		t.Fatalf("claim at site_a with its range full: %v, want ErrSlotPoolExhausted", err)
	}
}

func TestParseSlotRanges(t *testing.T) {
	for _, bad := range []string{"site_a", "site_a:1", "site_a:2-1", ":0-1", "site_a:0-5,site_b:5-9", "site_a:x-1"} {
		if _, err := registry.ParseSlotRanges(bad); err == nil {
			t.Errorf("ParseSlotRanges(%q) accepted", bad)
		}
	}
	got, err := registry.ParseSlotRanges("")
	if err != nil || len(got) != 0 {
		t.Fatalf("empty = %v, %v", got, err)
	}
}

func TestDerivedIDs(t *testing.T) {
	if a, b := registry.PoolHandleForOrg("org-1"), registry.PoolHandleForOrg("org-1"); a != b || len(a) != 16 {
		t.Fatalf("pool handle %q / %q: want one 16-hex handle per org", a, b)
	}
	if registry.PoolHandleForOrg("org-1") == registry.PoolHandleForOrg("org-2") {
		t.Fatal("two orgs share a pool handle")
	}
	if registry.GovernAdminIDFor("o", "i") != registry.GovernAdminIDFor("o", "i") ||
		registry.GovernAdminIDFor("o", "i") == registry.GovernAdminIDFor("o", "j") {
		t.Fatal("govern admin ids are not derived from (org, identity)")
	}
}

func TestSystemNominationIsOneRowAndARemovalStands(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	nominate := func() error {
		return r.NominateGovernAdmin(ctx, &registry.GovernAdmin{Org: "fossa", IdentityID: "id-1", NominatedBy: registry.SystemNominator + "govern-first-member"})
	}
	if err := nominate(); err != nil {
		t.Fatal(err)
	}
	if err := nominate(); !errors.Is(err, registry.ErrGovernAdminExists) {
		t.Fatalf("second system nomination: %v, want ErrGovernAdminExists", err)
	}
	id := registry.GovernAdminIDFor("fossa", "id-1")
	if _, err := r.DB().ExecContext(ctx, `UPDATE govern_admins SET status = 'removed' WHERE id = $1`, id); err != nil {
		t.Fatal(err)
	}
	if err := nominate(); !errors.Is(err, registry.ErrGovernAdminExists) {
		t.Fatalf("system nomination after removal: %v, want ErrGovernAdminExists (the removal stands)", err)
	}
}

func TestValueCollisionsWithoutSpock(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "genet", DisplayName: "Genet", APIKeyHash: "h0", APIKeySHA256: "d0"}); err != nil {
		t.Fatal(err)
	}
	q, err := r.ValueCollisions(ctx)
	if err != nil || len(q) != 0 {
		t.Fatalf("queue = %+v, %v; want empty", q, err)
	}
	// Two live keys for one org: what two sites rotating it while cut off leave.
	if _, err := r.DB().ExecContext(ctx,
		`INSERT INTO vendor_api_keys (vendor_id, api_key_sha256, created_at) SELECT id, 'd9', 1 FROM vendors WHERE prefix = 'genet'`); err != nil {
		t.Fatal(err)
	}
	q, err = r.ValueCollisions(ctx)
	if err != nil || len(q) != 1 || q[0].Kind != "invariant" || q[0].Value != "genet" {
		t.Fatalf("queue = %+v, %v; want the org with two live keys", q, err)
	}
}

func TestSiteNameIsLocalState(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	for _, site := range []string{"", "site_a", "site_a", "site_b"} {
		registrytest.RecordSite(t, r.DB(), site)
		if err := r.SetSite(ctx, site); err != nil {
			t.Fatal(err)
		}
		got, err := r.Site(ctx)
		if err != nil || got != site {
			t.Fatalf("site after SetSite(%q) = %q, %v", site, got, err)
		}
	}
	// A recorded name is never cleared: a restart without GOAT_SITE would
	// make every owner check pass at this site.
	if err := r.SetSite(ctx, ""); !errors.Is(err, registry.ErrSiteNameCleared) {
		t.Fatalf("clearing the site name: %v, want ErrSiteNameCleared", err)
	}
	if got, err := r.Site(ctx); err != nil || got != "site_b" {
		t.Fatalf("site after a refused clear = %q, %v; want site_b", got, err)
	}
	for _, tb := range registry.LocalTables {
		for _, rep := range registry.ReplicatedTables {
			if tb == rep {
				t.Errorf("%s is listed both local and replicated", tb)
			}
		}
	}
	if len(registry.Tables) != len(registry.LocalTables)+len(registry.ReplicatedTables) {
		t.Error("Tables is not every local and replicated table")
	}
}

// An org's offboarding is a revocation (design §3.1 class 3, kind portal.vendor,
// inventory row P8). The delete appends a ledger row naming the org's id, not
// its prefix, so a replay of the row after the prefix names a new org leaves
// the new org. The ledger row arriving from another site removes the org there
// with everything that references it: Spock's apply runs with
// session_replication_role = replica, where foreign-key cascades do not run.
// Neither writes a second ledger row.
func TestVendorOffboardIsALedgerRow(t *testing.T) {
	r := open(t)
	ctx := t.Context()
	db := r.DB()
	rows := func(id string) int {
		t.Helper()
		var n int
		if err := db.GetContext(ctx, &n,
			`SELECT count(*) FROM goat_revocations WHERE kind = 'portal.vendor' AND subject_id = $1 AND action = 'revoke'`, id); err != nil {
			t.Fatal(err)
		}
		return n
	}
	orgID := func(prefix string) string {
		t.Helper()
		var id string
		if err := db.GetContext(ctx, &id, `SELECT id FROM vendors WHERE prefix = $1`, prefix); err != nil {
			t.Fatal(err)
		}
		return id
	}
	// asReplica runs stmt as Spock's apply does.
	asReplica := func(stmt string, args ...any) {
		t.Helper()
		tx, err := db.BeginTxx(ctx, nil)
		if err != nil {
			t.Fatal(err)
		}
		defer func() { _ = tx.Rollback() }()
		if _, err := tx.ExecContext(ctx, `SET LOCAL session_replication_role = replica`); err != nil {
			t.Fatal(err)
		}
		if _, err := tx.ExecContext(ctx, stmt, args...); err != nil {
			t.Fatal(err)
		}
		if err := tx.Commit(); err != nil {
			t.Fatal(err)
		}
	}
	// withChildren gives the org a row in every table that references it,
	// directly or through its topic.
	withChildren := func(prefix string) {
		t.Helper()
		if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: prefix, DisplayName: prefix}); err != nil {
			t.Fatal(err)
		}
		topic, err := r.CreateTopic(ctx, &registry.Topic{VendorPrefix: prefix, KeyPattern: prefix + "/sys/x/v1", Format: "json"})
		if err != nil {
			t.Fatal(err)
		}
		for _, q := range []string{
			`INSERT INTO topic_schemas (topic_id, version, file_path, size_bytes, sha256, uploaded_at, uploaded_by) VALUES ($1::bigint, 'v1', 'f', 1, 's', 1, 'u')`,
			`INSERT INTO topic_code_examples (topic_id, language, code, updated_at, updated_by) VALUES ($1::bigint, 'go', 'c', 1, 'u')`,
		} {
			if _, err := db.ExecContext(ctx, q, topic); err != nil {
				t.Fatal(err)
			}
		}
		for _, q := range []string{
			`INSERT INTO envelopes (anchor, min_msgs_per_s, mean_msgs_per_s, high_msgs_per_s, max_msgs_per_s,
			   min_bytes_per_s, mean_bytes_per_s, high_bytes_per_s, max_bytes_per_s, created_at, updated_at)
			 VALUES ($1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1)`,
			`INSERT INTO vendor_topic_activity (prefix, topic, first_seen_at, last_seen_at) VALUES ($1, 't', 1, 1)`,
			`INSERT INTO vendor_api_keys (vendor_id, api_key_sha256, created_at) SELECT id, 'd-' || prefix, 1 FROM vendors WHERE prefix = $1`,
		} {
			if _, err := db.ExecContext(ctx, q, prefix); err != nil {
				t.Fatal(err)
			}
		}
	}
	// children names the tables that still hold a row of the org.
	children := func(prefix, id string) []string {
		t.Helper()
		var left []string
		for _, q := range []string{
			`SELECT count(*) FROM topics WHERE vendor_prefix = $1`,
			`SELECT count(*) FROM topic_schemas WHERE topic_id IN (SELECT portal_derived_id('topic', $1, $1 || '/sys/x/v1'))`,
			`SELECT count(*) FROM topic_code_examples WHERE topic_id IN (SELECT portal_derived_id('topic', $1, $1 || '/sys/x/v1'))`,
			`SELECT count(*) FROM envelopes WHERE anchor = $1`,
			`SELECT count(*) FROM vendor_topic_activity WHERE prefix = $1`,
		} {
			var n int
			if err := db.GetContext(ctx, &n, q, prefix); err != nil {
				t.Fatal(err)
			}
			if n > 0 {
				left = append(left, q)
			}
		}
		var n int
		if err := db.GetContext(ctx, &n, `SELECT count(*) FROM vendor_api_keys WHERE vendor_id = $1`, id); err != nil {
			t.Fatal(err)
		}
		if n > 0 {
			left = append(left, "vendor_api_keys")
		}
		return left
	}

	// Offboarding here: one ledger row, naming the org's id.
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "civet", DisplayName: "civet"}); err != nil {
		t.Fatal(err)
	}
	civet := orgID("civet")
	if err := r.DeleteVendor(ctx, "civet"); err != nil {
		t.Fatal(err)
	}
	if n := rows(civet); n != 1 {
		t.Fatalf("ledger rows for an offboarded org = %d, want 1", n)
	}

	// Another site's offboarding of dingo arrives, after dingo gained rows here.
	withChildren("dingo")
	dingo := orgID("dingo")
	if left := children("dingo", dingo); len(left) != 6 {
		t.Fatalf("the org's rows were made in %d of 6 tables", len(left))
	}
	asReplica(`INSERT INTO goat_revocations (kind, subject_id, action, site) VALUES ('portal.vendor', $1, 'revoke', 'site_b')`, dingo)
	if _, err := r.GetVendor(ctx, "dingo"); !errors.Is(err, registry.ErrNotFound) {
		t.Fatalf("org after another site's offboarding arrived: %v, want ErrNotFound", err)
	}
	if left := children("dingo", dingo); len(left) > 0 {
		t.Fatalf("rows of the org left after its offboarding arrived: %v", left)
	}
	if n := rows(dingo); n != 1 {
		t.Fatalf("ledger rows after the arrival = %d, want 1 (removing the org here records nothing more)", n)
	}

	// The other site's delete of the org row arrives first (no edit here).
	withChildren("emu")
	emu := orgID("emu")
	asReplica(`DELETE FROM vendors WHERE id = $1`, emu)
	if left := children("emu", emu); len(left) > 0 {
		t.Fatalf("rows of the org left after its delete arrived: %v", left)
	}

	// The hub's re-issue of an org row deletes and re-inserts it: its rows stay.
	withChildren("fossa")
	fossa := orgID("fossa")
	if _, err := db.ExecContext(ctx, `SELECT portal_resave_vendor($1)`, fossa); err != nil {
		t.Fatal(err)
	}
	if kept := children("fossa", fossa); len(kept) != 6 {
		t.Fatalf("rows of a re-issued org kept in %d of 6 tables, want all", len(kept))
	}

	// A prefix back in the pool can name a new org; its offboarding is recorded
	// too, and a replay of the old org's ledger row leaves the new org.
	if err := r.CreateVendor(ctx, &registry.Vendor{Prefix: "civet", DisplayName: "again"}); err != nil {
		t.Fatal(err)
	}
	asReplica(`INSERT INTO goat_revocations (kind, subject_id, action, site) VALUES ('portal.vendor', $1, 'revoke', 'site_a')`, civet)
	if _, err := r.GetVendor(ctx, "civet"); err != nil {
		t.Fatalf("new org on a reused prefix after the old org's ledger row was replayed: %v, want kept", err)
	}
	civet2 := orgID("civet")
	if err := r.DeleteVendor(ctx, "civet"); err != nil {
		t.Fatal(err)
	}
	if n := rows(civet2); n != 1 {
		t.Fatalf("ledger rows for the new org on a reused prefix = %d, want 1", n)
	}

	// The kind check names every portal kind.
	for _, k := range []string{"portal.api_key", "portal.grant", "portal.network_admin", "portal.carriage_rule", "portal.vendor"} {
		if _, err := db.ExecContext(ctx, `INSERT INTO goat_revocations (kind, subject_id, action) VALUES ($1, 'kind-check', 'revoke')`, k); err != nil {
			t.Errorf("kind %s refused: %v", k, err)
		}
	}
}
