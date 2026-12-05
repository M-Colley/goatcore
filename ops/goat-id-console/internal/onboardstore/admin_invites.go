package onboardstore

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"time"

	"github.com/jmoiron/sqlx"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/store"
)

// adminInvitesSQL makes admin_invites, the console's admin invites
// (POST /invites, inventory C38, class 1: each row is a new row with a random
// id, so two sites minting while cut off write two rows that both replicate).
// Like operator_key_requesters it is made by every Open, with a site or
// without one, so a single-site console keeps its invites across a restart
// too; cmd/store-migrate never copies it (an invite is short-lived and its
// link is shown once).
//
// Only the SHA-256 of the accept token is stored. site is the site that
// minted the invite. admin_invite_uses holds one row per site that accepted
// the invite, written in the accept's transaction and insert-only, so after
// heal every site holds every site's accept: an invite accepted at two sites
// while cut off is a resolution queue entry (value_collisions, inventory
// C39, class 4). A revoke (inventory C40, class 3) sets revoked_at and,
// where the database holds the ledger, writes a goat_revocations row of kind
// console.invite whose subject is the invite's id; every read takes the
// revocation from the ledger too, so a later write to the row at another site
// does not reopen the link.
const adminInvitesSQL = `
CREATE TABLE IF NOT EXISTS admin_invites (
    id             TEXT COLLATE "C" PRIMARY KEY,
    token_hash     TEXT COLLATE "C" NOT NULL UNIQUE,
    idp_key        TEXT COLLATE "C" NOT NULL,
    preset_groups  TEXT COLLATE "C" NOT NULL DEFAULT '[]',
    email          TEXT COLLATE "C" NOT NULL DEFAULT '',
    created_by     TEXT COLLATE "C" NOT NULL,
    created_at     BIGINT NOT NULL,
    expires_at     BIGINT NOT NULL,
    used_at        BIGINT,
    used_by_email  TEXT COLLATE "C" NOT NULL DEFAULT '',
    revoked_at     BIGINT,
    site           TEXT COLLATE "C" NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS admin_invite_uses (
    invite_id      TEXT COLLATE "C" NOT NULL,
    site           TEXT COLLATE "C" NOT NULL,
    used_at        BIGINT NOT NULL,
    used_by_email  TEXT COLLATE "C" NOT NULL DEFAULT '',
    PRIMARY KEY (invite_id, site)
)`

// adminInviteUsesGuardSQL makes admin_invite_uses insert-only: a use is the
// record that an identity was created from the invite, so no later write may
// erase it. The trigger fires ALWAYS, also for a change replication applies.
var adminInviteUsesGuardSQL = []string{
	`CREATE OR REPLACE FUNCTION admin_invite_uses_insert_only() RETURNS trigger
	LANGUAGE plpgsql AS $$
	BEGIN
		RAISE EXCEPTION 'admin_invite_uses is insert-only: % refused', TG_OP;
	END $$`,
	`CREATE OR REPLACE TRIGGER admin_invite_uses_insert_only
		BEFORE UPDATE OR DELETE ON admin_invite_uses
		FOR EACH ROW EXECUTE FUNCTION admin_invite_uses_insert_only()`,
	`ALTER TABLE admin_invite_uses ENABLE ALWAYS TRIGGER admin_invite_uses_insert_only`,
}

// adminInvitesLock serializes the tables' making between consoles that open
// the store at once.
const adminInvitesLock = 0x676f617461696e76 // "goatainv"

// openAdminInvites makes admin_invites and admin_invite_uses and guards the
// uses, on every Open of the store.
func openAdminInvites(ctx context.Context, db *sqlx.DB) error {
	tx, err := db.BeginTxx(ctx, nil)
	if err != nil {
		return fmt.Errorf("admin invites: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(ctx, `SELECT pg_advisory_xact_lock($1)`, int64(adminInvitesLock)); err != nil {
		return fmt.Errorf("admin invites: %w", err)
	}
	for _, q := range append([]string{adminInvitesSQL}, adminInviteUsesGuardSQL...) {
		if _, err := tx.ExecContext(ctx, q); err != nil {
			return fmt.Errorf("admin invites: %w", err)
		}
	}
	return tx.Commit()
}

// AdminInvites is the console's admin invite store (store.InviteStore) on
// this onboarding store's database.
type AdminInvites struct{ s *Store }

// AdminInvites returns the admin invite store on this database.
func (s *Store) AdminInvites() *AdminInvites { return &AdminInvites{s: s} }

type adminInviteRow struct {
	ID           string        `db:"id"`
	IdPKey       string        `db:"idp_key"`
	PresetGroups string        `db:"preset_groups"`
	Email        string        `db:"email"`
	CreatedBy    string        `db:"created_by"`
	CreatedAt    int64         `db:"created_at"`
	ExpiresAt    int64         `db:"expires_at"`
	UsedAt       sql.NullInt64 `db:"used_at"`
	UsedByEmail  string        `db:"used_by_email"`
	RevokedAt    sql.NullInt64 `db:"revoked_at"`
	// LedgerRevokedAt is when the ledger first recorded the invite's revoke,
	// read with the row; the console's kinds have no reinstate.
	LedgerRevokedAt sql.NullInt64 `db:"ledger_revoked_at"`
}

func (r adminInviteRow) invite() (store.Invite, error) {
	inv := store.Invite{
		ID: r.ID, IdPKey: r.IdPKey, Email: r.Email, CreatedBy: r.CreatedBy,
		CreatedAt: time.Unix(r.CreatedAt, 0).UTC(), TTLAt: time.Unix(r.ExpiresAt, 0).UTC(),
		UsedByEmail: r.UsedByEmail,
	}
	if err := json.Unmarshal([]byte(r.PresetGroups), &inv.PresetGroups); err != nil {
		return store.Invite{}, fmt.Errorf("admin invite %s: preset_groups: %w", r.ID, err)
	}
	if r.UsedAt.Valid {
		t := time.Unix(r.UsedAt.Int64, 0).UTC()
		inv.UsedAt = &t
	}
	revoked := r.RevokedAt
	if !revoked.Valid {
		revoked = r.LedgerRevokedAt
	}
	if revoked.Valid {
		t := time.Unix(revoked.Int64, 0).UTC()
		inv.RevokedAt = &t
	}
	return inv, nil
}

// selectAdminInvites reads rows with the ledger's revoke time for each.
func (a *AdminInvites) selectAdminInvites() string {
	ledger := "NULL::bigint"
	if a.s.hasLedger() {
		ledger = `(SELECT floor(extract(epoch FROM min(r.at)))::bigint FROM goat_revocations r
		            WHERE r.kind = '` + LedgerInvite + `' AND r.subject_id = admin_invites.id AND r.action = 'revoke')`
	}
	return `SELECT id, idp_key, preset_groups, email, created_by, created_at, expires_at,
	               used_at, used_by_email, revoked_at, ` + ledger + ` AS ledger_revoked_at
	          FROM admin_invites`
}

// Create mints an invite and returns it with its token, the only time the
// token is known.
func (a *AdminInvites) Create(idpKey, createdBy, email string, presetGroups []string, ttl time.Duration) (*store.Invite, error) {
	tok, err := store.NewToken()
	if err != nil {
		return nil, err
	}
	id, err := store.NewInviteID()
	if err != nil {
		return nil, err
	}
	if presetGroups == nil {
		presetGroups = []string{}
	}
	groups, err := json.Marshal(presetGroups)
	if err != nil {
		return nil, err
	}
	now := time.Now().UTC().Truncate(time.Second)
	exp := now.Add(ttl)
	if _, err := a.s.db.ExecContext(context.Background(), `
		INSERT INTO admin_invites (id, token_hash, idp_key, preset_groups, email, created_by, created_at, expires_at, site)
		VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)`,
		id, hashInviteToken(tok), idpKey, string(groups), email, createdBy, now.Unix(), exp.Unix(), a.s.site.Site); err != nil {
		return nil, fmt.Errorf("mint admin invite: %w", err)
	}
	return &store.Invite{
		ID: id, Token: tok, IdPKey: idpKey, PresetGroups: presetGroups, TTLAt: exp,
		CreatedBy: createdBy, CreatedAt: now, Email: email,
	}, nil
}

func (a *AdminInvites) byToken(ctx context.Context, q sqlx.QueryerContext, token string) (*store.Invite, error) {
	var r adminInviteRow
	err := sqlx.GetContext(ctx, q, &r, a.selectAdminInvites()+` WHERE token_hash = $1`, hashInviteToken(token))
	if errors.Is(err, sql.ErrNoRows) {
		return nil, store.ErrInviteNotFound
	}
	if err != nil {
		return nil, fmt.Errorf("read admin invite: %w", err)
	}
	inv, err := r.invite()
	if err != nil {
		return nil, err
	}
	return &inv, nil
}

// Get returns the invite whose token this is. Its Token is left empty.
func (a *AdminInvites) Get(token string) (*store.Invite, error) {
	return a.byToken(context.Background(), a.s.db, token)
}

// acceptable converts every reason an invite cannot be accepted to its error.
func acceptable(inv *store.Invite) error {
	switch {
	case inv.RevokedAt != nil:
		return store.ErrInviteRevoked
	case inv.UsedAt != nil:
		return store.ErrInviteUsed
	case !time.Now().Before(inv.TTLAt):
		return store.ErrInviteExpired
	}
	return nil
}

// GetForAccept returns the invite, or the reason it cannot be accepted.
func (a *AdminInvites) GetForAccept(token string) (*store.Invite, error) {
	inv, err := a.Get(token)
	if err != nil {
		return nil, err
	}
	if err := acceptable(inv); err != nil {
		return nil, err
	}
	return inv, nil
}

// List returns every invite, with no tokens.
func (a *AdminInvites) List() ([]store.Invite, error) {
	var rows []adminInviteRow
	if err := a.s.db.SelectContext(context.Background(), &rows, a.selectAdminInvites()+` ORDER BY created_at DESC, id`); err != nil {
		return nil, fmt.Errorf("list admin invites: %w", err)
	}
	out := make([]store.Invite, 0, len(rows))
	for _, r := range rows {
		inv, err := r.invite()
		if err != nil {
			return nil, err
		}
		out = append(out, inv)
	}
	return out, nil
}

// MarkUsed takes the invite for its one accept, in one statement that
// holds every condition and returns the row it took, so two accepts of one
// token at this site take it once, and records this site's use in the same
// transaction. The accept route calls it before it
// creates the identity (inventory C39).
func (a *AdminInvites) MarkUsed(token, byEmail string) (*store.Invite, error) {
	ctx := context.Background()
	notRevoked := ""
	if a.s.hasLedger() {
		notRevoked = ` AND NOT goat_revoked('` + LedgerInvite + `', id)`
	}
	now := time.Now().UTC().Unix()
	tx, err := a.s.db.BeginTxx(ctx, nil)
	if err != nil {
		return nil, fmt.Errorf("accept admin invite: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	var r adminInviteRow
	err = tx.GetContext(ctx, &r, `
		UPDATE admin_invites SET used_at = $2, used_by_email = $3
		 WHERE token_hash = $1 AND used_at IS NULL AND revoked_at IS NULL AND expires_at > $2`+notRevoked+`
		RETURNING id, idp_key, preset_groups, email, created_by, created_at, expires_at,
		          used_at, used_by_email, revoked_at, NULL::bigint AS ledger_revoked_at`,
		hashInviteToken(token), now, byEmail)
	if err == nil {
		if _, err := tx.ExecContext(ctx, `
			INSERT INTO admin_invite_uses (invite_id, site, used_at, used_by_email) VALUES ($1, $2, $3, $4)`,
			r.ID, a.s.site.Site, now, byEmail); err != nil {
			return nil, fmt.Errorf("accept admin invite %s: record the use: %w", r.ID, err)
		}
		if err := tx.Commit(); err != nil {
			return nil, fmt.Errorf("accept admin invite: %w", err)
		}
		inv, err := r.invite()
		if err != nil {
			return nil, err
		}
		return &inv, nil
	}
	if !errors.Is(err, sql.ErrNoRows) {
		return nil, fmt.Errorf("accept admin invite: %w", err)
	}
	inv, err := a.Get(token)
	if err != nil {
		return nil, err
	}
	if err := acceptable(inv); err != nil {
		return nil, err
	}
	return nil, fmt.Errorf("accept admin invite %s: no row changed", inv.ID)
}

// Revoke revokes the invite with this id. A revoke of a revoked invite
// succeeds; a used one is refused.
func (a *AdminInvites) Revoke(id, byEmail string) error {
	ctx := context.Background()
	tx, err := a.s.db.BeginTxx(ctx, nil)
	if err != nil {
		return fmt.Errorf("revoke admin invite: %w", err)
	}
	defer func() { _ = tx.Rollback() }()
	var used sql.NullInt64
	err = tx.GetContext(ctx, &used, `SELECT used_at FROM admin_invites WHERE id = $1 FOR UPDATE`, id)
	if errors.Is(err, sql.ErrNoRows) {
		return store.ErrInviteNotFound
	}
	if err != nil {
		return fmt.Errorf("revoke admin invite: %w", err)
	}
	if used.Valid {
		return store.ErrInviteUsed
	}
	if _, err := tx.ExecContext(ctx, `UPDATE admin_invites SET revoked_at = $2 WHERE id = $1 AND revoked_at IS NULL`,
		id, time.Now().UTC().Unix()); err != nil {
		return fmt.Errorf("revoke admin invite: %w", err)
	}
	if a.s.hasLedger() {
		if err := a.s.writeRevocation(ctx, tx, LedgerInvite, id, byEmail); err != nil {
			return err
		}
	}
	if err := tx.Commit(); err != nil {
		return fmt.Errorf("revoke admin invite: %w", err)
	}
	return nil
}
