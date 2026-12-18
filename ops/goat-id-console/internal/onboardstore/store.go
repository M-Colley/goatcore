// Package onboardstore is the persistent store for the three-stage delegated
// candidate onboarding (ADR 1062/1071), extracted out of the data-fabric portal
// (goat-zenoh-portal) into the identity plane (goat-id-console) per
// docs/design/onboarding-extraction-plan.md.
//
// It owns the console's durable workflow tables: onboarding proposals and
// invites, credential requests, follow-up actions, and the separate probation
// reactivation-request lane. The org/slot/cert registry stays elsewhere; this
// package never mutates mesh membership.
//
// Backed by jmoiron/sqlx over Postgres through pgx's database/sql driver (ADR
// 1165 step A: the SQLite tables moved unchanged). All SQL is raw, no ORM.
//
// Concurrency: single statements are atomic, and every read-then-write path
// runs in one transaction that locks what it read (SELECT ... FOR UPDATE, or an
// advisory lock where no row exists yet), so two console processes, or two
// requests in one, cannot interleave. On SQLite one open connection
// (SetMaxOpenConns(1)) and the file lock gave the same guarantee.
package onboardstore

import (
	"context"
	_ "embed"
	"fmt"

	"github.com/jmoiron/sqlx"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/pgstore"
	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

//go:embed schema.sql
var schemaSQL string

// Migrations is the store's versioned schema. Version 1 is the SQLite schema,
// tables and columns unchanged. Versions 2 and 3 add owner_site (owner.go),
// version 4 the value_collisions view (valuecollisions.go), version 5 the
// revocation ledger goat_revocations (ledger.go), version 6 the release
// outcomes onboard_action_outcomes (outcomes.go), versions 7 and 8 this site's
// own tables (local.go), version 9 the operator keys' secrets held at the
// approving site (operatorkey_secret.go), version 10 a person's NetBird keys
// held at the proposal's owner site (proposal_keys.go); they are applied
// only by a store opened with a site (WithSite): a single-site
// console stays at version 1, which is the schema cmd/store-migrate copies.
var Migrations = []pgstore.Migration{
	{Version: 1, SQL: schemaSQL},
	{Version: 2, SQL: ownerSiteSQL},
	{Version: 3, SQL: ownerSiteKeysSQL},
	{Version: 4, SQL: valueCollisionsSQL},
	{Version: 5, SQL: revocationLedgerSQL},
	{Version: 6, SQL: actionOutcomesSQL},
	{Version: 7, SQL: localTablesSQL},
	{Version: 8, SQL: offboardClaimsSQL},
	{Version: 9, SQL: operatorKeySecretsSQL},
	{Version: 10, SQL: proposalKeysSQL},
}

// Tables are the store's tables in version 1, in foreign-key order (a table
// comes after every table it references). cmd/store-migrate copies them in
// this order.
var Tables = []string{"onboard_proposals", "onboard_invites", "ssh_keys", "operator_keys", "onboard_actions", "probation_reactivation_requests"}

// ReplicatedTables are tables that replicate between sites with Tables but
// that cmd/store-migrate never copies. operator_key_requesters records who
// filed each operator-key request: every site needs it to check the
// two-person rule (inventory C27), and a checkpoint import must still carry
// no filer (GHSA-2w7v), so it is not in Tables. Its rows are insert-only.
// goat_revocations is the revocation ledger (ledger.go), present in a store
// opened with a site; its rows are insert-only too, as are those of
// onboard_action_outcomes, a release's outcome (outcomes.go).
// admin_invites holds the console's admin invites and admin_invite_uses each
// site's accept of one, insert-only (admin_invites.go).
// recovery_code_mints records every recovery code minted, and the three
// recovery_mint_* tables a code that needs a second person, all insert-only
// (recovery_mints.go, recovery_requests.go).
var ReplicatedTables = []string{"operator_key_requesters", "goat_revocations", "onboard_action_outcomes", "admin_invites", "admin_invite_uses", "recovery_code_mints", "recovery_mint_requests", "recovery_mint_approvals", "recovery_mint_request_uses"}

// Store wraps the Postgres handle for the onboarding tables.
type Store struct {
	db *sqlx.DB
	// site is this console's site and the goatnet's hub; the zero value is
	// single-site (owner.go).
	site siteid.Identity
	// ledger is whether the database holds goat_revocations (ledger.go).
	ledger bool
	// outcomes is whether the database holds onboard_action_outcomes
	// (outcomes.go).
	outcomes bool
	// localSecrets is whether the database holds operator_key_secrets
	// (operatorkey_secret.go).
	localSecrets bool
	// localProposalKeys is whether the database holds onboard_proposal_keys
	// (proposal_keys.go).
	localProposalKeys bool
	// serviceOperatorHandles are the configured service handles no person's
	// operator key is filed under (operatorkeys.go).
	serviceOperatorHandles []string
}

// Option configures Open.
type Option func(*Store)

// WithSite opens the store as one site of a goatnet: new rows are owned by
// that site, and claims and reapers act only on rows it owns (owner.go). A
// single-site identity changes nothing.
func WithSite(site siteid.Identity) Option {
	return func(s *Store) { s.site = site }
}

// Open connects to the Postgres database at dsn and applies any migration not
// yet recorded. Safe to call repeatedly and from more than one process.
func Open(dsn string, opts ...Option) (*Store, error) {
	st := &Store{}
	for _, o := range opts {
		o(st)
	}
	ctx := context.Background()
	db, err := pgstore.Open(ctx, dsn)
	if err != nil {
		return nil, err
	}
	// A database migrated by a later image is refused before anything is
	// written to it. The bound is every version this binary has, not only the
	// ones this Open applies: a single-site console reads a version 2 database.
	if err := pgstore.RefuseNewerSchema(ctx, db, pgstore.MaxVersion(Migrations)); err != nil {
		_ = db.Close()
		return nil, fmt.Errorf("onboarding store: %w", err)
	}
	before, err := pgstore.SchemaVersion(ctx, db)
	if err != nil {
		_ = db.Close()
		return nil, fmt.Errorf("read schema version: %w", err)
	}
	migrations := Migrations[:1]
	if !st.site.SingleSite() {
		migrations = Migrations
	}
	if err := pgstore.Migrate(ctx, db, migrations); err != nil {
		_ = db.Close()
		return nil, fmt.Errorf("apply schema: %w", err)
	}
	// A store at version 2 whose tables replicate belongs to a goatnet whose
	// sites own their rows. A console started there with no site would claim
	// and reap every site's rows (owner.go), and two sites would mint for one
	// proposal, so it does not start. With no replication (a goatnet back to
	// one site) the version 2 columns are left in place and not read.
	if st.site.SingleSite() {
		if err := pgstore.RefuseSiteLessOnReplicated(ctx, db, 2, "onboard_proposals", "onboarding store"); err != nil {
			_ = db.Close()
			return nil, err
		}
	}
	logOwnerSiteMigration(before, st.site)
	if err := pgstore.RequireTables(ctx, db, Tables...); err != nil {
		_ = db.Close()
		return nil, err
	}
	// Additive columns, kept from the SQLite build where they brought an older
	// database up to the current shape. Version 1 already has every one of them,
	// so on Postgres these are checks that find the column and do nothing.
	for _, m := range []struct{ table, column, decl string }{
		{"onboard_proposals", "escalated", "BIGINT NOT NULL DEFAULT 0"},
		{"onboard_proposals", "complete", "BIGINT NOT NULL DEFAULT 1"},
		{"onboard_proposals", "petitions", `TEXT COLLATE "C" NOT NULL DEFAULT '[]'`},
		{"onboard_proposals", "tier", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "setup_key", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "handset_key", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "bundle_path", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "repo_grants", `TEXT COLLATE "C" NOT NULL DEFAULT '[]'`},
		{"onboard_proposals", "repo_overrides", `TEXT COLLATE "C" NOT NULL DEFAULT '{}'`},
		{"onboard_proposals", "sponsor_name", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "sponsor_approved_by", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "sponsor_approved_at", "BIGINT NOT NULL DEFAULT 0"},
		{"onboard_proposals", "retroactive", "BIGINT NOT NULL DEFAULT 0"},
		{"onboard_proposals", "collab_account", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "collab_activated", "BIGINT NOT NULL DEFAULT 0"},
		{"onboard_proposals", "org_source", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "restored_by", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "restored_at", "BIGINT NOT NULL DEFAULT 0"},
		{"onboard_proposals", "offboard_requested_by", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "offboard_requested_at", "BIGINT NOT NULL DEFAULT 0"},
		{"onboard_proposals", "offboard_requested_by_identity", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "offboard_operator_audit", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "offboard_reason_class", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "offboard_reason_text", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "offboard_effective", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "offboard_finished_at", "BIGINT NOT NULL DEFAULT 0"},
		{"onboard_proposals", "offboard_finished_by", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "offboard_finish_outcome", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "offboard_finish_summary", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_proposals", "claimed_at", "BIGINT NOT NULL DEFAULT 0"},
		{"onboard_invites", "sponsor_name", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_invites", "candidate_email", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_invites", "sent_at", "BIGINT"},
		{"onboard_invites", "sent_via", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_invites", "revoked_at", "BIGINT"},
		{"onboard_invites", "archived_at", "BIGINT"},
		{"onboard_actions", "params", `TEXT COLLATE "C" NOT NULL DEFAULT '{}'`},
		{"operator_keys", "holder_identity_id", `TEXT COLLATE "C" NOT NULL DEFAULT ''`}, // GHSA-mxf4
		{"onboard_actions", "target_env", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_actions", "target_handle", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"onboard_actions", "claim_token", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"probation_reactivation_requests", "decided_by", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"probation_reactivation_requests", "decided_at", "BIGINT NOT NULL DEFAULT 0"},
		{"probation_reactivation_requests", "decision_reason", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"ssh_keys", "skip_reason", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"ssh_keys", "skip_reported_by", `TEXT COLLATE "C" NOT NULL DEFAULT ''`},
		{"ssh_keys", "skip_reported_at", "BIGINT NOT NULL DEFAULT 0"},
	} {
		if err := pgstore.AddColumnIfMissing(ctx, db, m.table, m.column, m.decl); err != nil {
			_ = db.Close()
			return nil, fmt.Errorf("migrate %s.%s: %w", m.table, m.column, err)
		}
	}
	st.db = db
	if err := st.openSecurityAdvance(ctx); err != nil {
		_ = db.Close()
		return nil, fmt.Errorf("open security-notice invitations: %w", err)
	}
	// GHSA-2w7v: who filed each operator-key request. Its own table, created
	// here for new and existing databases alike, and deliberately not one of
	// the tables storemigrate copies: a request that arrives without a row
	// here (filed before this existed, or imported from a SQLite checkpoint)
	// has no recorded filer, and the two-person rule refuses to decide it.
	if _, err := db.ExecContext(ctx, `CREATE TABLE IF NOT EXISTS operator_key_requesters (
		id           TEXT COLLATE "C" PRIMARY KEY,
		requested_by TEXT COLLATE "C" NOT NULL
	)`); err != nil {
		_ = db.Close()
		return nil, fmt.Errorf("create operator_key_requesters: %w", err)
	}
	// The console's admin invites (admin_invites.go), with a site or without.
	if err := openAdminInvites(ctx, db); err != nil {
		_ = db.Close()
		return nil, err
	}
	// The record of every recovery code minted (recovery_mints.go), with a
	// site or without.
	if err := openRecoveryMints(ctx, db); err != nil {
		_ = db.Close()
		return nil, err
	}
	// The requests behind a recovery code that needs a second person
	// (recovery_requests.go), with a site or without.
	if err := openRecoveryRequests(ctx, db); err != nil {
		_ = db.Close()
		return nil, err
	}
	// Who filed a request is what the two-person rule compares the decider
	// against, so a filer row is never updated or deleted: the trigger fires
	// ALWAYS, also when replication applies a change from another site.
	// TRUNCATE is a statement, not refused here (a replication resync of the
	// table uses it). Under a lock, so two consoles opening the store at once
	// do not race on replacing the function.
	if err := guardRequesters(ctx, db); err != nil {
		_ = db.Close()
		return nil, err
	}
	// Where the proposals replicate, each is backfilled once per goatnet, at its
	// owner site, and one with no owner at the hub (inventory C30, class 5).
	// The backfill writes the whole row, so a rewrite at another site would
	// both conflict with the owner's on heal and, committed after an edit the
	// owner made while cut off, replace that edit. Where they do not
	// replicate, every row here is this site's to backfill, as single-site.
	owned := false
	if !st.site.SingleSite() {
		if owned, err = pgstore.Replicated(ctx, db, "onboard_proposals"); err != nil {
			_ = db.Close()
			return nil, fmt.Errorf("onboarding store: %w", err)
		}
	}
	scope := func(args []any) (string, []any) {
		if !owned {
			return "", args
		}
		return st.ownerFilter("owner_site", args)
	}
	if err := backfillOrgSource(ctx, db, scope); err != nil {
		_ = db.Close()
		return nil, fmt.Errorf("backfill onboard_proposals.org_source: %w", err)
	}
	if err := openValueCollisions(ctx, db); err != nil {
		_ = db.Close()
		return nil, err
	}
	if st.ledger, err = openLedger(ctx, db); err != nil {
		_ = db.Close()
		return nil, err
	}
	if st.outcomes, err = openActionOutcomes(ctx, db); err != nil {
		_ = db.Close()
		return nil, err
	}
	if st.localSecrets, err = openLocalSecrets(ctx, db); err != nil {
		_ = db.Close()
		return nil, err
	}
	if st.localProposalKeys, err = openLocalProposalKeys(ctx, db); err != nil {
		_ = db.Close()
		return nil, err
	}
	return st, nil
}

// The proposals whose invite did, and did not, pin an org. The CASE fixes the
// evaluation order, so the jsonb cast never sees a malformed prebound_json:
// such a row matches neither query and its org_source stays empty. (SQLite:
// json_valid / json_extract(prebound_json, '$.org'); Postgres 16: IS JSON /
// prebound_json::jsonb->>'org'. Both give NULL for a missing key and for a
// document that is not an object.)
const (
	backfillOrgSourceSponsor = `UPDATE onboard_proposals SET org_source = $1
		WHERE org_source = ''%s AND id IN (
			SELECT proposal_id FROM onboard_invites
			WHERE proposal_id IS NOT NULL
			  AND CASE WHEN prebound_json IS JSON
			           THEN TRIM(COALESCE(prebound_json::jsonb->>'org', '')) != '' END)`
	backfillOrgSourceTyped = `UPDATE onboard_proposals SET org_source = $1
		WHERE org_source = ''%s AND id IN (
			SELECT proposal_id FROM onboard_invites
			WHERE proposal_id IS NOT NULL
			  AND CASE WHEN prebound_json IS JSON
			           THEN TRIM(COALESCE(prebound_json::jsonb->>'org', '')) = '' END)`
)

// backfillOrgSource recovers org_source for proposals written before the column
// existed. The assembled manifest keeps no trace of a sponsor's pre-binding, but
// the invite that produced the proposal does: onboard_invites.prebound_json.org
// is the org the sponsor pinned, and onboard_invites.proposal_id links the two.
// A pinned org gives "sponsor" and an invite without one gives "typed", the same
// rule the submit path applies. A proposal with no invite behind it (API and
// batch intakes) keeps an empty value, which the review page reads as a claim:
// the conservative default, left only where the truth cannot be recovered.
//
// Runs on every Open, over the rows scope admits (Open: the rows this site
// owns where the proposals replicate, every row elsewhere), and only ever
// fills an empty value, so it is idempotent and never overwrites a recorded
// provenance.
func backfillOrgSource(ctx context.Context, db *sqlx.DB, scope func([]any) (string, []any)) error {
	for _, b := range []struct{ query, source, rows string }{
		{backfillOrgSourceSponsor, OrgSourceSponsor, "sponsor-pinned rows"},
		{backfillOrgSourceTyped, OrgSourceTyped, "typed rows"},
	} {
		filter, args := scope([]any{b.source})
		if _, err := db.ExecContext(ctx, fmt.Sprintf(b.query, filter), args...); err != nil {
			return fmt.Errorf("%s: %w", b.rows, err)
		}
	}
	return nil
}

// Close releases the database handle.
func (s *Store) Close() error { return s.db.Close() }

// DB exposes the underlying handle for tests and out-of-band queries. Not part
// of the stable surface.
func (s *Store) DB() *sqlx.DB { return s.db }

// requestersGuardLock serializes guardRequesters between consoles opening one
// database at once.
const requestersGuardLock = 0x6f706b72 // "opkr"

// guardRequesters makes operator_key_requesters insert-only: a trigger,
// enabled ALWAYS, refuses every UPDATE and DELETE of a filer row, also in
// replica mode. Idempotent.
func guardRequesters(ctx context.Context, db *sqlx.DB) error {
	tx, err := db.BeginTxx(ctx, nil)
	if err != nil {
		return fmt.Errorf("guard operator_key_requesters: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(ctx, `SELECT pg_advisory_xact_lock($1)`, requestersGuardLock); err != nil {
		return fmt.Errorf("guard operator_key_requesters: %w", err)
	}
	for _, q := range []string{
		`CREATE OR REPLACE FUNCTION operator_key_requesters_insert_only() RETURNS trigger
		LANGUAGE plpgsql AS $$
		BEGIN
			RAISE EXCEPTION 'operator_key_requesters is insert-only: % refused', TG_OP;
		END $$`,
		`CREATE OR REPLACE TRIGGER operator_key_requesters_insert_only
			BEFORE UPDATE OR DELETE ON operator_key_requesters
			FOR EACH ROW EXECUTE FUNCTION operator_key_requesters_insert_only()`,
		`ALTER TABLE operator_key_requesters ENABLE ALWAYS TRIGGER operator_key_requesters_insert_only`,
	} {
		if _, err := tx.ExecContext(ctx, q); err != nil {
			return fmt.Errorf("guard operator_key_requesters: %w", err)
		}
	}
	if err := tx.Commit(); err != nil {
		return fmt.Errorf("guard operator_key_requesters: %w", err)
	}
	return nil
}
